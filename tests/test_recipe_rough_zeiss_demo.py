"""The time-lapse recipe walked on the rough demo-zeiss stand: the Zeiss's four behaviours at once (m1 §8, #1069).

``demo-zeiss`` is the Zeiss-shaped stand with a plate where its profile says and a Z that always
lands (``test_recipe_timelapse_demo.py`` walks the recipe on it, #1067). ``demo-zeiss-rough`` is
the same stand with what sessions 2 and 3 found switched on: the rows toward +Y (#1037), XY
restarted at the last power-on (#1038), a login that hangs (#1039) and Z in a frame of its own
(#968). The recipe is walked with the page's own calls and the operator's answers supplied by the
test, as there; each walk is on a profile of its own, which says which behaviours it meets
(m1 §8 D17, D21).

A walk that cannot end where the operator would take it ends in ``WalkStoppedError`` carrying the
page's words, and a test that expects the end names its issue in a strict ``xfail``: it turns
red the day the issue is fixed and the stand reaches what it should. Nothing is caught, skipped
or loosened to pass.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from smc.hardware import Microscope
from smc.hardware.capabilities import XYStage, ZStage
from smc.hardware.profile import Profile
from smc.plugins.scan import plugin as scan_plugin
from smc.plugins.slots import PlateResult, ScanResult
from smc.recipes import PLATE_TO_TIMELAPSE
from smc.run import Mark, RunDocument, StageStatus, ordered_marks, write_stage
from smc.testing.rough_stand import reset_open_counts
from smc.ui.controller import PlatePage
from smc.ui.guide import SCAN_HALTED
from test_recipe_demo import WAIT_S, _keep_calibrations
from test_recipe_timelapse_demo import (
    EYE_FOCUS_JOG_UM,
    ZEISS_ASKS,
    ZEISS_TEN,
    _click,
    _events,
)

pytestmark = pytest.mark.demo

ROUGH = Path(__file__).resolve().parents[1] / "profiles" / "demo-zeiss-rough.toml"
#: What the fixture gives: a page over a run document, and the stands its Connect opened.
MakePage = Callable[..., tuple[PlatePage, list[Microscope]]]
#: What the page's Go to a mark may land at, µm: the drive of ``test_recipe_timelapse_demo``'s own.
XY_WITHIN_UM = 0.02
Z_WITHIN_UM = 0.01


class WalkStoppedError(Exception):
    """A press did not give the question the walk expected: the page's words, as they were."""

    def __init__(self, press: str, outcome: str) -> None:
        super().__init__(f"{press}: {outcome}")
        self.press = press
        self.outcome = outcome


def _without_the_xy_restart(profile: Profile) -> Profile:
    """``profile`` with the plate where the holder says it lies: the entry ``xy-restarts-at-power-on`` removed, the others as they are."""
    assert profile.sample is not None
    return profile.model_copy(
        update={"sample": profile.sample.model_copy(update={"a1_center_xy_um": None})}
    )


def _with_the_z_frame_absolute(profile: Profile) -> Profile:
    """``profile`` read after the objective turn that nothing was on the stage for: ``z-frame-in-doubt`` named in ``[rough] off``."""
    assert profile.rough is not None
    off = (*profile.rough.off, "z-frame-in-doubt")
    return profile.model_copy(
        update={"rough": profile.rough.model_copy(update={"off": off})}
    )


def _after_the_power_on_and_the_turn(profile: Profile) -> Profile:
    """The world of the January checklist's first line (#1067): a turn with nothing on the stage was made before smc started, so Z is absolute, and the plate lies where the holder says (the position written down was written after the power-on)."""
    return _with_the_z_frame_absolute(_without_the_xy_restart(profile))


@pytest.fixture
def make_rough_page(mm_available: bool, tmp_path: Path) -> Iterator[MakePage]:
    """A page on a rough Zeiss profile over a new run document, following the time-lapse recipe; the 10x's camera calibration kept first (the registration reads it).

    The calibration is kept on the shipped profile (its stand's name is what keeps it), and its
    open is not one of the walk's: the count of opens is cleared after it, since the login
    hangs on the second open of a process (D19).
    """
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    _keep_calibrations(tmp_path / "scratch.json", profile=ROUGH, labels=(ZEISS_TEN,))
    reset_open_counts()
    pages: list[PlatePage] = []
    opened: list[Microscope] = []

    def make(
        profile: Profile, *, run_doc: Path | None = None
    ) -> tuple[PlatePage, list[Microscope]]:
        if run_doc is None:
            run_doc = tmp_path / "run" / "run.json"
            run_doc.parent.mkdir()

        def opener() -> Microscope:
            stand = Microscope.open(profile)
            opened.append(stand)
            return stand

        page = PlatePage.closed(profile, run_doc, opener=opener)
        assert page.choose_recipe(PLATE_TO_TIMELAPSE.name) == ""
        # The preset is the demo-zeiss stand's (its `stand` key names it): the two wells with
        # embryos, each scanned whole. Its pairs apply to this stand too, and the one line it
        # says of the stand's name is the only mismatch it may have.
        loaded = page.load_preset("zeiss-embryos")
        assert all("demo-zeiss" in line for line in loaded.mismatches), (
            loaded.mismatches
        )
        pages.append(page)
        return page, opened

    try:
        yield make
    finally:
        for page in pages:
            page.close()
        for stand in opened:
            stand.close()


def _press(page: PlatePage, expected: str, which: str) -> None:
    """One click of the recipe's button; ``WalkStoppedError`` unless it ends in the question the walk expects."""
    outcome = _click(page)
    if outcome != f"Run the recipe: {expected}":
        raise WalkStoppedError(which, outcome)


def _to_the_marks(
    page: PlatePage, opened: list[Microscope], wells: str = "B2,B3"
) -> float:
    """The three presses from Connect to the marks question, as ``test_recipe_timelapse_demo``'s ``_zeiss_to_the_marks``; the Z the operator focused at.

    The plate and the wells, then the focus by eye (the Z buttons, no lock: a Zeiss-shaped
    stand's autofocus holds none), then the registration and the wells' scan in one press.
    """
    _press(page, ZEISS_ASKS["plate-on"], "the first press (connect)")
    assert page.connected
    page.choose_plate("24-well")
    page.select_text(wells)
    _press(page, ZEISS_ASKS["focus-eye"], "the second press (the focus by eye)")
    page.jog_z(EYE_FOCUS_JOG_UM)
    assert page.join(WAIT_S), "the Z jog did not end"
    focus_um = opened[-1].require(ZStage).position_um()
    assert focus_um == pytest.approx(EYE_FOCUS_JOG_UM, abs=0.01)
    _press(page, ZEISS_ASKS["marks"], "the third press (the plate and the wells' scan)")
    return focus_um


def _first_mark(page: PlatePage) -> Mark:
    """The first proposal in the plate's order: the one the visit goes to."""
    marks = ordered_marks(page.marks())
    assert marks, "the wells' step proposed no object"
    return marks[0]


def _visit(page: PlatePage, mark: Mark) -> str:
    """The *Go to a mark* click on ``mark``: the page's outcome, after the drive ended."""
    page.visit_mark(mark.name)
    assert page.join(WAIT_S), "the visit did not end"
    outcome = page.status().outcome
    assert outcome is not None
    return outcome


def _where(stand: Microscope) -> tuple[tuple[float, float], float]:
    xy = stand.require(XYStage).position_um()
    return (xy.x_um, xy.y_um), stand.require(ZStage).position_um()


# --- (1) all four on: the shipped stand ---------------------------------------------------------


def test_the_recipe_with_all_four_on_stops_at_the_plate_in_the_recipes_own_words(
    make_rough_page: MakePage,
) -> None:
    # m1 §8 D21 (1). The plate lies 8.7 mm and 4.2 mm from where the holder's centre, written
    # before the stand's last power-on, says (#1038): the registration measures wells that are
    # not under the camera, and the recipe ends at its first step in its own words, which do not
    # say that the holder's position may be older than the stand's last power-on.
    page, opened = make_rough_page(Profile.load(ROUGH))

    with pytest.raises(WalkStoppedError) as stopped:
        _to_the_marks(page, opened)

    assert stopped.value.press == "the third press (the plate and the wells' scan)"
    outcome = stopped.value.outcome
    assert outcome.startswith(
        f"Run the recipe stopped at The plate registered at {ZEISS_TEN}: "
        "Registration from the walls failed:"
    ), outcome
    assert "searched within 3900" in outcome
    # Where the holder puts each well, not where the plate lies: nothing was scanned.
    doc = RunDocument.load(page.run_doc)
    assert "scan" not in doc.stages
    assert doc.marks == ()


@pytest.mark.xfail(
    strict=True,
    raises=WalkStoppedError,
    reason=(
        "#1038: a holder position written before the stand's last power-on is used as current, "
        "and the recipe ends at the plate's registration"
    ),
)
def test_the_recipe_with_all_four_on_reaches_the_marks_and_the_click_is_refused_in_the_layers_words(
    make_rough_page: MakePage,
) -> None:
    # What the walk of the shipped stand must reach once #1038's second criterion holds (a
    # position kept before the last power-on is not used as current): the marks, and, since Z
    # is in a frame of its own for the whole life of this process (#968), a click that is refused
    # in the layer's words. It turns red as an unexpected pass the day it does, which is meant:
    # the isolated walks below are the ones that reach a click that goes.
    page, opened = make_rough_page(Profile.load(ROUGH))
    _to_the_marks(page, opened)
    stand = opened[-1]
    z_before = _where(stand)[1]

    outcome = _visit(page, _first_mark(page))

    assert outcome.startswith("Go to a mark failed: Z move to"), outcome
    assert "the frame of Z is in doubt" in outcome
    assert _where(stand)[1] == z_before


# --- (2) the XY entry removed: the walk reaches the marks and the click is refused --------------


def test_after_a_power_on_without_the_turn_the_walk_reaches_the_marks_and_the_click_is_refused_in_the_layers_words(
    make_rough_page: MakePage,
) -> None:
    # m1 §8 D21 (2). The plate where the holder says it lies, the rows toward +Y, the login that
    # hangs on the second open (this walk opens once) and Z in its own frame: the three presses
    # reach the marks, and the click that drives to the first one is refused in the layer's
    # words (they say to turn and start smc again, which a page cannot do: the world after that
    # turn is the next walk's).
    page, opened = make_rough_page(_without_the_xy_restart(Profile.load(ROUGH)))
    _to_the_marks(page, opened)
    stand = opened[-1]
    assert [e.action for e in _events(page) if e.kind == "asked"] == [
        "ask plate-on",
        "ask focus-eye",
        "ask marks",
    ]
    frame = stand.z_frame()
    assert frame is not None
    assert frame.absolute is False
    z_before = _where(stand)[1]
    first = _first_mark(page)

    outcome = _visit(page, first)

    assert outcome.startswith("Go to a mark failed: Z move to"), outcome
    assert "the frame of Z is in doubt" in outcome
    assert "start smc again" in outcome
    # Z is not moved: the layer refuses the absolute move before sending it (the target is the
    # Z the stand already stands at, which the guard does not know to be a no-op). XY is: the
    # plan expected the stage to read as before the click, and it does not (measured): the
    # `goto-point` plugin sends the XY move first and the Z move after it (its docstring), so a
    # refused Z leaves the stage over the mark. Pinned as it is, and said in the Report.
    (x_um, y_um), z_um = _where(stand)
    assert z_um == z_before
    assert (x_um, y_um) == pytest.approx((first.x_um, first.y_um), abs=XY_WITHIN_UM)


# --- (3) the XY entry removed and Z absolute: the walk reaches the marks and the click lands ----


def test_with_the_power_on_behaviours_off_the_walk_reaches_the_marks_and_the_click_lands(
    make_rough_page: MakePage,
) -> None:
    # m1 §8 D21 (3). A power-on and a turn with nothing on the stage, then smc: the plate where
    # the holder says, Z absolute. The rows toward +Y and the login that hangs stay on. The
    # walk of ``test_recipe_timelapse_demo.py`` on ``demo-zeiss`` is this one, and the click lands
    # where its own does.
    profile = _after_the_power_on_and_the_turn(Profile.load(ROUGH))
    page, opened = make_rough_page(profile)

    focus_um = _to_the_marks(page, opened)

    stand = opened[-1]
    doc = RunDocument.load(page.run_doc)
    # The plate the registration found is laid as the stand's are: rows toward +Y, read from the
    # run document's plate record, never from the profile, and the facade's profile says the same
    # (the layers a layout crosses: the file, the page's recipe facts, the facade, the record).
    plate = PlateResult.model_validate(doc.stages["plate-walls"].result)
    assert plate.mirrored is True
    assert plate.mirrored == (stand.profile.holder.stage_mirrored is True)
    assert plate.method == "wall-images"
    scan = ScanResult.model_validate(doc.stages["scan"].result)
    assert scan.objective == ZEISS_TEN
    assert {frame.well for frame in scan.frames} == {"B2", "B3"}
    assert all(frame.z_um == pytest.approx(focus_um, abs=0.01) for frame in scan.frames)
    frame = stand.z_frame()
    assert frame is not None
    assert frame.absolute is True
    first = _first_mark(page)

    outcome = _visit(page, first)

    assert outcome.startswith("Go to a mark done"), outcome
    (x_um, y_um), z_um = _where(stand)
    assert (x_um, y_um) == pytest.approx((first.x_um, first.y_um), abs=XY_WITHIN_UM)
    assert z_um == pytest.approx(first.z_um, abs=Z_WITHIN_UM)
    assert page.current_mark() == first.name


def test_a_stop_in_the_wells_scan_on_the_rough_stand_ends_the_step_stopped_and_the_next_click_continues_it(
    make_rough_page: MakePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The mechanism of ``test_a_stop_in_the_wells_scan_on_demo_zeiss_ends_the_step_stopped_and_
    # the_next_click_continues_it``, on the stand whose plate and Z are as after a power-on and a
    # turn (the walk above): STOP at the start of the second well visited ends the wells' step
    # stopped, the press after Resume continues the scan, the first well's end checked once.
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
    page, _opened = make_rough_page(
        _after_the_power_on_and_the_turn(Profile.load(ROUGH))
    )
    _press(page, ZEISS_ASKS["plate-on"], "the first press (connect)")
    page.choose_plate("24-well")
    page.select_text("B2,B3")
    _press(page, ZEISS_ASKS["focus-eye"], "the second press (the focus by eye)")
    pressed["page"] = page

    outcome = _click(page)

    title = f"The wells at {ZEISS_TEN}"
    assert outcome == f"Run the recipe stopped at {title}: Scan stopped", outcome
    assert "page" not in pressed  # the STOP was pressed, once
    stopped = RunDocument.load(page.run_doc).stages["scan"]
    assert stopped.status is StageStatus.stopped
    first = calls[0].removeprefix(" at well ")
    assert stopped.checkpoint is not None
    assert stopped.checkpoint["wells_done"] == [first]
    assert "marks" not in {e.step for e in _events(page)}
    # Before Resume: the press is refused with the halted words, and nothing is asked.
    refused = _click(page)
    assert refused == f"Run the recipe stopped at {title}: Scan: {SCAN_HALTED}", refused

    page.resume()

    assert _click(page) == f"Run the recipe: {ZEISS_ASKS['marks']}"
    assert calls.count(f" at the end of well {first}") == 1, calls
    scans = [
        e.how
        for e in _events(page)
        if e.step == "map-eye" and e.action == "scan" and e.kind == "ended"
    ]
    assert scans == ["stopped", "refused", "done"], scans
    done = ScanResult.model_validate(
        RunDocument.load(page.run_doc).stages["scan"].result
    )
    assert {frame.well for frame in done.frames} == {"B2", "B3"}
    assert all(frame.focus == "none" for frame in done.frames)


def test_a_scan_from_before_the_wells_step_is_scanned_again_on_the_rough_stand(
    make_rough_page: MakePage, tmp_path: Path
) -> None:
    # FM-236, FM-300: a ``scan`` the step did not make (another run's, of other wells) is not
    # the wells' map, and the step does not close on it. The first walk's page and stand are
    # closed and the count of opens cleared before the second opens: the login hangs on the
    # second open of a *process*, and a restarted smc is a new one (D19).
    profile = _after_the_power_on_and_the_turn(Profile.load(ROUGH))
    first, first_opened = make_rough_page(profile)
    _to_the_marks(first, first_opened)
    before = RunDocument.load(first.run_doc).stages["scan"]
    assert before.result is not None
    assert {f["well"] for f in before.result["frames"]} == {"B2", "B3"}
    first.close()
    first_opened[-1].close()
    reset_open_counts()
    second_doc = tmp_path / "second" / "run.json"
    second_doc.parent.mkdir()
    write_stage(second_doc, before)
    second, second_opened = make_rough_page(profile, run_doc=second_doc)

    _to_the_marks(second, second_opened, wells="B2,B5")

    after = RunDocument.load(second_doc).stages["scan"]
    assert after.attempt != before.attempt
    taken = ScanResult.model_validate(after.result)
    assert {frame.well for frame in taken.frames} == {"B2", "B5"}
