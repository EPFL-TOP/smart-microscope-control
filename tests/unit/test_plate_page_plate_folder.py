"""The page chooses the folder a plate is written to: the check, the switch and the estimate's layers (m5 §33 D4 to D8, #950).

``PlatePage.choose_plate_folder`` asks the session whether an activity goes (and looks at nothing
if one does, FM-238), whether the recipe has already been answered, whether the text is the folder
in use, runs the check of ``smc.ui.plate_folder`` and switches with ``StandSession.new_run``, giving
the wells tapped back (they were chosen for this plate). Each layer of one value is tested with a
different value at each: what the page reads from ``plate_walls.loop`` at the call, the basis the
session reads from the store, the wells the page holds.
"""

from __future__ import annotations

import os
import shutil
import tempfile
import threading
from collections import namedtuple
from collections.abc import Iterator
from datetime import date, datetime, timedelta, timezone
from importlib.metadata import EntryPoint
from pathlib import Path
from typing import Any, ClassVar

import pytest

from smc.hardware import Microscope
from smc.hardware.profile import HolderSection, Profile, RecipeSection
from smc.plugins.api import PluginParams, PluginResult, RunContext
from smc.plugins.kept import KeptRecord, keep, kept_path, stand_data_root
from smc.plugins.plate_walls import loop as plate_walls_loop
from smc.plugins.registry import GROUP
from smc.plugins.slots import CameraCalibration
from smc.recipes import PLATE_TO_NIS
from smc.run.document import RecipeEvent, append_recipe_event
from smc.testing import FakeCore
from smc.ui import controller
from smc.ui.controller import PlatePage
from smc.ui.plate_folder import (
    FOLDER_FIXED,
    FOLDER_HOLDS_FILES,
    FOLDER_NO_PARENT,
    Estimate,
    FrameBasis,
    PlateFolder,
    PlateFolderError,
    estimate_bytes,
)
from smc.ui.session import StandSession

# No verdict here rests on the machine's disk: 1 TB free (#1199).
pytestmark = pytest.mark.usefixtures("a_disk_with_1_tb_free")

DAY = date(2026, 12, 11)
WAIT_S = 10.0
TEN = "Nikon 10X S Fluor"
FORTY = "Nikon 40X Plan Fluor ELWD"
_Usage = namedtuple("_Usage", "total used free")


class NoParams(PluginParams):
    pass


class NoResult(PluginResult):
    pass


class Slow:
    """Runs until released or stopped: an activity that holds the page."""

    name = provides = "slow"
    summary = "A test plugin that waits."
    Params = NoParams
    Result = NoResult
    requires: tuple[type, ...] = ()
    reads: tuple[str, ...] = ()
    reads_optional: tuple[str, ...] = ()
    started: ClassVar[threading.Event] = threading.Event()
    release: ClassVar[threading.Event] = threading.Event()

    def run(self, microscope: Any, params: NoParams, ctx: RunContext) -> NoResult:
        Slow.started.set()
        while not Slow.release.is_set():
            ctx.wait_s(0.05)
        return NoResult()


@pytest.fixture(autouse=True)
def _a_fixed_day(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(controller, "_today", lambda: DAY)
    Slow.started = threading.Event()
    Slow.release = threading.Event()
    try:
        yield
    finally:
        Slow.release.set()


@pytest.fixture
def runs(tmp_path: Path) -> Path:
    folder = tmp_path / "runs"
    folder.mkdir()
    return folder


@pytest.fixture
def page(fake_microscope: Microscope, runs: Path) -> Iterator[PlatePage]:
    controller_page = PlatePage(
        fake_microscope,
        runs / "run.json",
        entry_points=[EntryPoint(name="slow", value=f"{__name__}:Slow", group=GROUP)],
    )
    try:
        yield controller_page
    finally:
        Slow.release.set()
        controller_page.close()


def _recipe_page(tmp_path: Path, *, objectives: bool = True) -> Iterator[PlatePage]:
    """A closed page whose profile names the recipe's objectives (or none): what the estimate reads its basis for."""
    update: dict[str, Any] = {
        "holder": HolderSection(
            plate_centre_xy_um=(0.0, 0.0), measured="by construction, a test"
        )
    }
    if objectives:
        update["recipe"] = RecipeSection(register_objective=TEN, scan_objective=FORTY)
    profile = Profile.demo().model_copy(update=update)
    opened: list[Microscope] = []

    def opener() -> Microscope:
        stand = Microscope.from_core(FakeCore.demo_like(), profile, dry_run=False)  # type: ignore[arg-type]
        opened.append(stand)
        return stand

    run_doc = tmp_path / ("runs" if objectives else "plain-runs") / "run.json"
    run_doc.parent.mkdir()
    closed = PlatePage.closed(profile, run_doc, opener=opener)
    try:
        yield closed
    finally:
        closed.close()
        closed.release()
        for stand in opened:
            stand.close()


@pytest.fixture
def recipe_page(tmp_path: Path) -> Iterator[PlatePage]:
    yield from _recipe_page(tmp_path)


@pytest.fixture
def plain_page(tmp_path: Path) -> Iterator[PlatePage]:
    yield from _recipe_page(tmp_path, objectives=False)


def _keep_at(
    label: str,
    *,
    profile: str,
    shape: tuple[int, int] = (512, 512),
    days: float = 1.0,
    pixel_size_um: float = 1.0,
    of: str | None = None,
) -> Path:
    """A kept camera calibration at ``label``, measured ``days`` ago, in ``$SMC_STAND_DATA``; its result is of ``of`` when given."""
    return keep(
        KeptRecord(
            kind="camera-calibration",
            profile=profile,
            objective=label,
            measured_utc=datetime.now(timezone.utc) - timedelta(days=days),
            run_doc=None,
            result=CameraCalibration(
                objective=of or label,
                image_shape_px=shape,
                matrix_um_per_px=((pixel_size_um, 0.0), (0.0, pixel_size_um)),
                pixel_size_um=pixel_size_um,
                rotation_deg=0.0,
                mirrored=False,
                residual_um=0.1,
                response=0.9,
                return_error_um=None,
                step_um=300.0,
            ).model_dump(mode="json"),
        )
    )


def _stamp(page: PlatePage, kind: str, step: str, **fields: Any) -> None:
    append_recipe_event(
        page.run_doc,
        recipe=PLATE_TO_NIS.name,
        version=PLATE_TO_NIS.version,
        event=RecipeEvent(
            utc=datetime.now(timezone.utc),
            kind=kind,  # type: ignore[arg-type]
            step=step,
            action=None,
            **fields,
        ),
    )


def _answer_the_plate(page: PlatePage) -> None:
    """The stand and the plate's step ended done: the recipe's next step is a later one, from which the folder is fixed."""
    for step in ("stand", "plate-on"):
        _stamp(page, "started", step)
        _stamp(page, "ended", step, how="done")


def _data(tmp_path: Path) -> Path:
    """A folder of the operator's that holds no plate yet: the plates folder a chosen folder is in."""
    data = tmp_path / "data"
    data.mkdir()
    return data


# ---------------------------------------------------------------- the switch


def test_a_use_switches_the_document_keeps_the_wells_and_sets_the_plates_folder(
    page: PlatePage, tmp_path: Path
) -> None:
    page.choose_plate("24-well")
    page.select_text("A1:B2")
    wells = page.selection
    assert wells
    chosen = _data(tmp_path) / "plate-A"

    result = page.choose_plate_folder(str(chosen))

    assert result == chosen / "run.json"
    assert page.run_doc == chosen / "run.json"
    assert page.plate_folder == chosen
    assert chosen.is_dir()
    # The wells were chosen for this plate: unlike *Start a new plate*, they stay.
    assert page.selection == wells
    assert (page.plate, page.plate_chosen) == ("24-well", True)
    assert page.session.plates_folder == tmp_path / "data"
    found = page.last_folder_check
    assert found is not None
    assert found.path == chosen
    # The page posts nothing: the document is not written (the view posts the question).
    assert not (chosen / "run.json").exists()
    # The next plate is made beside the chosen folder, in its parent, never inside it.
    following = page.new_plate()
    assert following == tmp_path / "data" / "plate-2026-12-11-1" / "run.json"
    assert not (chosen / "plate-2026-12-11-1").exists()
    assert (
        page.selection == ()
    )  # *Start a new plate* forgets the wells, as it always did
    # And what the last use found is the last plate's: a new document says nothing of it (FM-322).
    assert page.last_folder_check is None


def test_a_folder_chosen_left_and_chosen_again_is_accepted_with_its_journal(
    page: PlatePage, tmp_path: Path
) -> None:
    # The actions made in a chosen folder leave a journal there (m5 §44 D11): that file is
    # not the operator's, and it must not make the folder "hold files" when chosen again.
    page.record_actions()
    data = _data(tmp_path)
    first, other = data / "plate-A", data / "plate-B"
    page.choose_plate_folder(str(first))
    page.toggle("A1")
    assert page.journal._flush(WAIT_S)
    assert (first / "run.journal.jsonl").is_file()
    page.choose_plate_folder(str(other))

    assert page.choose_plate_folder(str(first)) == first / "run.json"


def test_a_use_is_refused_while_an_activity_goes_and_looks_at_nothing(
    page: PlatePage, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # FM-238: the check stats, lists, probes and asks the disk, and a press of an operator whose
    # scan goes must touch nothing. The spies see every call; only the typed folder is asserted
    # on, since the page's own status poll reads other paths.
    typed = _data(tmp_path) / "typed"
    page.run("slow", [])
    assert Slow.started.wait(WAIT_S)
    looked: list[str] = []

    def spy(name: str, original: Any) -> Any:
        def call(self: Path, *args: Any, **kwargs: Any) -> Any:
            looked.append(f"{name} {self}")
            return original(self, *args, **kwargs)

        return call

    for name in ("exists", "iterdir", "mkdir", "is_dir"):
        monkeypatch.setattr(Path, name, spy(name, getattr(Path, name)))
    usage = shutil.disk_usage
    probes: list[object] = []

    def disk(path: Any) -> Any:
        looked.append(f"disk_usage {path}")
        return usage(path)

    def probe(*args: Any, **kwargs: Any) -> Any:
        probes.append(kwargs.get("dir"))
        raise AssertionError("no probe is written while an activity goes")

    monkeypatch.setattr(shutil, "disk_usage", disk)
    monkeypatch.setattr(tempfile, "TemporaryFile", probe)

    with pytest.raises(RuntimeError, match=r"^slow is running$"):
        page.choose_plate_folder(str(typed))
    with pytest.raises(RuntimeError, match=r"^slow is running$"):
        page.check_plate_folder(str(typed))

    assert not [line for line in looked if str(typed) in line]
    assert probes == []
    assert not typed.exists()
    assert page.session.plates_folder is None


def test_a_use_is_refused_once_the_recipe_was_answered(
    page: PlatePage, tmp_path: Path
) -> None:
    # From the plate's answer on the folder is fixed: the recipe writes in it, and the run
    # document names its files relative to it. A stale tab's press says so and changes nothing.
    page.choose_plate("24-well")
    page.select_text("A1")
    _answer_the_plate(page)
    assert not page.plate_folder_open
    before = page.run_doc
    typed = _data(tmp_path) / "late"

    with pytest.raises(RuntimeError) as error:
        page.choose_plate_folder(str(typed))

    assert str(error.value) == FOLDER_FIXED.format(folder=before.parent)
    assert page.run_doc == before
    assert not typed.exists()
    assert page.selection == ("A1",)


def test_the_folder_is_open_until_the_plate_is_answered_and_a_document_nobody_can_read_is_open(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert page.plate_folder_open
    _stamp(page, "started", "stand")
    assert page.plate_folder_open
    _answer_the_plate(page)
    assert not page.plate_folder_open
    # A document a sync client holds for a moment reads as unreadable: nothing was answered on it.
    monkeypatch.setattr(
        StandSession,
        "document",
        lambda self: (None, "it is held by another program"),
    )
    assert page.plate_folder_open


def test_the_folder_in_use_is_not_a_change(
    page: PlatePage, runs: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    page.choose_plate("24-well")
    page.select_text("A1:A2")
    switched: list[Path] = []
    real = StandSession.new_run
    monkeypatch.setattr(
        StandSession,
        "new_run",
        lambda self, path: switched.append(path) or real(self, path),
    )
    # The plate's own question is in the folder in use: the check would call it another plate's.
    _stamp(page, "started", "stand")
    assert (runs / "run.json").exists()
    before = page.run_doc

    for spelling in (str(runs), str(runs) + os.sep, f'"{runs}"'):
        assert page.choose_plate_folder(spelling) == before

    assert switched == []
    assert page.run_doc == before
    assert page.selection == ("A1", "A2")
    assert page.session.plates_folder is None
    assert page.last_folder_check is None


def test_a_refusal_makes_no_folder_and_leaves_the_session_on_its_document(
    page: PlatePage, runs: Path, tmp_path: Path
) -> None:
    page.choose_plate("24-well")
    page.select_text("A1")
    before = page.run_doc
    full = _data(tmp_path) / "full"
    full.mkdir()
    (full / "notes.txt").write_text("a lab's own file", encoding="utf-8")
    deep = tmp_path / "nowhere" / "plate-1"

    with pytest.raises(PlateFolderError) as holds:
        page.choose_plate_folder(str(full))
    with pytest.raises(PlateFolderError) as missing:
        page.choose_plate_folder(str(deep))
    with pytest.raises(PlateFolderError, match="not a full path"):
        page.choose_plate_folder("plate-1")

    # The dated folder inside the typed one is offered, as the operator can type it.
    assert str(holds.value) == FOLDER_HOLDS_FILES.format(
        folder=full, suggestion=full / "plate-2026-12-11-1"
    )
    assert str(missing.value) == FOLDER_NO_PARENT.format(parent=deep.parent, drive="")
    assert not deep.parent.exists()
    assert page.run_doc == before
    assert page.selection == ("A1",)
    assert page.session.plates_folder is None
    assert sorted(p.name for p in full.iterdir()) == ["notes.txt"]
    assert sorted(p.name for p in runs.iterdir()) == []


def test_a_press_that_races_an_activity_is_the_sessions_refusal(
    page: PlatePage, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The page's busy check passed, the check passed, and an activity began before the switch:
    # ``new_run`` asks again, before it makes the folder, and the line is its own.
    page.choose_plate("24-well")
    page.select_text("A1")
    before = page.run_doc
    typed = _data(tmp_path) / "plate-A"
    real = controller.check_plate_folder

    def check_then_start(*args: Any, **kwargs: Any) -> PlateFolder:
        found = real(*args, **kwargs)
        page.run("slow", [])
        assert Slow.started.wait(WAIT_S)
        return found

    monkeypatch.setattr(controller, "check_plate_folder", check_then_start)

    with pytest.raises(RuntimeError, match=r"^slow is running$"):
        page.choose_plate_folder(str(typed))

    assert page.run_doc == before
    assert not typed.exists()
    assert page.session.plates_folder is None
    assert page.selection == ("A1",)


def test_a_new_plate_without_a_chosen_folder_is_made_as_it_always_was(
    page: PlatePage, runs: Path
) -> None:
    # An operator who changes nothing gets the folders of today.
    assert page.session.plates_folder is None
    assert page.new_plate() == runs / "plate-2026-12-11-1" / "run.json"


# ---------------------------------------------------------------- the layers of one value


def test_the_page_passes_the_limit_it_reads_from_plate_walls_loop_at_the_call(
    page: PlatePage, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[int | None] = []
    real = controller.check_plate_folder

    def spy(*args: Any, **kwargs: Any) -> PlateFolder:
        seen.append(kwargs["max_path"])
        return real(*args, **kwargs)

    monkeypatch.setattr(controller, "check_plate_folder", spy)
    typed = str(_data(tmp_path) / "plate-A")

    monkeypatch.setattr(plate_walls_loop, "ON_WINDOWS", True)
    monkeypatch.setattr(plate_walls_loop, "MAX_PATH", 4096)
    page.check_plate_folder(typed)
    monkeypatch.setattr(plate_walls_loop, "MAX_PATH", 4095)
    page.check_plate_folder(typed)
    monkeypatch.setattr(plate_walls_loop, "ON_WINDOWS", False)
    page.check_plate_folder(typed)

    assert seen == [4096, 4095, None]
    # And the limit is applied: a folder at the patched limit is refused through the page.
    monkeypatch.setattr(plate_walls_loop, "ON_WINDOWS", True)
    monkeypatch.setattr(plate_walls_loop, "MAX_PATH", len(typed) + 91)
    with pytest.raises(PlateFolderError, match="characters long"):
        page.check_plate_folder(typed)


def test_the_estimate_is_made_from_the_map_objectives_kept_calibration(
    recipe_page: PlatePage, plain_page: PlatePage, tmp_path: Path
) -> None:
    profile = recipe_page.session.profile.microscope.name
    session = recipe_page.session
    # Nothing kept.
    assert session.map_frame_basis() is None
    # One kept at the map objective: its pixel size and frame, whatever its age.
    _keep_at(TEN, profile=profile, pixel_size_um=1.25, shape=(480, 640), days=400.0)
    assert session.map_frame_basis() == FrameBasis(TEN, 1.25, (480, 640))
    # The scan objective's calibration is not the map's.
    _keep_at(FORTY, profile=profile, pixel_size_um=0.2)
    assert session.map_frame_basis() == FrameBasis(TEN, 1.25, (480, 640))
    # A result that is of another objective, or not a calibration, is no basis.
    _keep_at(TEN, profile=profile, of=FORTY)
    assert session.map_frame_basis() is None
    keep(
        KeptRecord(
            kind="camera-calibration",
            profile=profile,
            objective=TEN,
            measured_utc=datetime.now(timezone.utc),
            run_doc=None,
            result={"not": "a calibration"},
        )
    )
    assert session.map_frame_basis() is None
    # A record that cannot be read is a note and not an error.
    kept_path(stand_data_root(), "camera-calibration", profile, TEN).write_text(
        "{ not json", encoding="utf-8"
    )
    assert session.map_frame_basis() is None
    # A profile that names no recipe objectives has no map objective to read.
    assert plain_page.session.map_frame_basis() is None


def test_a_stand_data_root_that_cannot_be_found_is_no_basis_and_no_error(
    recipe_page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SMC_STAND_DATA", "relative/store")
    assert recipe_page.session.map_frame_basis() is None


def test_the_estimate_counts_the_wells_tapped_and_one_well_when_none(
    recipe_page: PlatePage, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Three wells need up to 3.0 GB: the module's disk has 1 TB free, so the check refuses
    # neither estimate whatever the runner's disk holds (#1199).
    page = recipe_page
    _keep_at(TEN, profile=page.session.profile.microscope.name)
    page.choose_plate("24-well")
    estimates: list[Estimate | None] = []
    real = controller.check_plate_folder

    def spy(*args: Any, **kwargs: Any) -> PlateFolder:
        estimates.append(kwargs["estimate"])
        return real(*args, **kwargs)

    monkeypatch.setattr(controller, "check_plate_folder", spy)
    typed = str(_data(tmp_path) / "plate-A")

    page.check_plate_folder(typed)
    page.select_text("A1:A3")
    page.check_plate_folder(typed)

    one, three = estimates
    assert one is not None
    assert three is not None
    assert one.wells == ("A1",)
    assert three.wells == ("A1", "A2", "A3")
    assert one.basis == FrameBasis(TEN, 1.0, (512, 512))
    assert three.need_bytes > one.need_bytes
    assert one == estimate_bytes("24-well", ("A1",), one.basis)


def test_no_basis_is_no_estimate_and_the_check_still_passes(
    plain_page: PlatePage, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    found = plain_page.check_plate_folder(str(_data(tmp_path) / "plate-A"))
    assert found.note  # FOLDER_SPACE_UNKNOWN: the answer's check makes the estimate
    assert found.free_bytes is not None


def test_a_folder_that_cannot_be_searched_still_gets_the_checks_own_sentence(
    page: PlatePage, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The dated folder offered as a suggestion is found by looking into the typed one: an account
    # that may read but not search it makes that look raise ``RuntimeError``, and the check goes
    # on with the name a plate would take there, so that every refusal stays a sentence of the
    # row's own line and no error reaches the page's warning line.
    typed = _data(tmp_path) / "plate-A"
    searched = typed / "plate-2026-12-11-1"
    original = Path.exists

    def exists(self: Path, *args: Any, **kwargs: Any) -> bool:
        if self == searched:
            raise PermissionError(13, "Permission denied")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, "exists", exists)

    found = page.check_plate_folder(str(typed))

    assert found.path == typed
    # And a folder that holds files names the dated folder it would have suggested anyway.
    typed.mkdir()
    (typed / "notes.txt").write_text("a lab's own file", encoding="utf-8")
    with pytest.raises(PlateFolderError) as held:
        page.check_plate_folder(str(typed))
    assert str(held.value) == FOLDER_HOLDS_FILES.format(
        folder=typed, suggestion=searched
    )


def test_a_plate_the_estimate_does_not_know_is_no_estimate_and_not_an_error(
    recipe_page: PlatePage, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = recipe_page
    _keep_at(TEN, profile=page.session.profile.microscope.name)

    def unknown(*args: Any, **kwargs: Any) -> Estimate:
        raise ValueError("useq does not know this plate")

    monkeypatch.setattr(controller, "estimate_bytes", unknown)

    found = page.check_plate_folder(str(_data(tmp_path) / "plate-A"))

    assert found.note  # the answer's check is the one that says what is missing
    assert found.free_bytes is not None


def test_the_answer_checks_the_folder_again_with_the_wells(
    recipe_page: PlatePage, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The first check passed on a nearly empty folder with one well assumed; since then the
    # disk filled (a second PC on the share) or the folder became read-only, and the wells are
    # the operator's now. D8 checks the folder in use before anything is stamped.
    page = recipe_page
    _keep_at(TEN, profile=page.session.profile.microscope.name)
    page.choose_plate("96-well")
    page.select_text("A1:A4")
    chosen = _data(tmp_path) / "plate-A"
    page.choose_plate_folder(str(chosen))
    page.check_folder_for_the_wells()  # passes: the module's disk has 1 TB free

    need = estimate_bytes(
        "96-well", page.selection, FrameBasis(TEN, 1.0, (512, 512))
    ).need_bytes
    # A context, not ``monkeypatch.undo()``: that would undo the conftest's autouse patches too.
    with monkeypatch.context() as full_disk:
        full_disk.setattr(
            shutil,
            "disk_usage",
            lambda path: _Usage(10**12, 10**12 - need + 1, need - 1),
        )
        with pytest.raises(PlateFolderError) as full:
            page.check_folder_for_the_wells()
    assert "needs up to" in str(full.value)
    assert str(full.value).startswith(str(chosen))  # the nearest folder that exists

    def refuse(*args: Any, **kwargs: Any) -> Any:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(tempfile, "TemporaryFile", refuse)
    with pytest.raises(PlateFolderError, match="cannot be written to"):
        page.check_folder_for_the_wells()
