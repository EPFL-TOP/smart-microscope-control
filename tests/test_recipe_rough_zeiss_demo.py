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

import re
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from smc.hardware import Microscope
from smc.hardware.capabilities import XYStage, ZStage
from smc.hardware.profile import Profile
from smc.hardware.safety import ZFrame
from smc.plugins.plate_walls import plugin as walls_plugin
from smc.plugins.scan import plugin as scan_plugin
from smc.plugins.slots import PlateResult, ScanResult, TimelapseResult
from smc.plugins.timelapse import plugin as timelapse_plugin
from smc.recipes import PLATE_TO_TIMELAPSE
from smc.recipes import plate_to_timelapse as recipe_module
from smc.recipes.plate_to_timelapse import (
    ASK_FIND_PLATE,
    ASK_FOCUS_EYE,
    NO_IMAGE_TAKEN,
    PLACE_LOST,
    Z_BEFORE_THE_PLATE,
    Z_NOT_SET,
    timelapse_ended_title,
)
from smc.run import (
    Mark,
    RunDocument,
    StageRecord,
    StageStatus,
    ordered_marks,
    write_stage,
)
from smc.testing.rough_stand import reset_open_counts
from smc.ui.controller import PlatePage
from smc.ui.guide import GOTO_UNPLACED_RESTARTS, MARK_PLACED_BEFORE, SCAN_HALTED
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
#: The ``scan`` record of the walk with the power-on behaviours off, in this process, for the
#: rescan test (#1206): the same walk (profile, presses, wells), so it is what that test would
#: have walked for. Empty when the rescan test runs first, or alone, and it walks itself.
_KEPT_SCAN: list[StageRecord] = []
#: From one well of a 24-well plate to the next, um.
PITCH_UM = 19_000.0
#: How far from the middle of the well the operator leaves the light, by eye: 1.7 mm.
BY_EYE_UM = (1300.0, 1100.0)


def _find_ask(well: str) -> str:
    return ASK_FIND_PLATE.format(well=well).sentence()


class WalkStoppedError(Exception):
    """A press did not give the question the walk expected: the page's words, as they were."""

    def __init__(self, press: str, outcome: str) -> None:
        super().__init__(f"{press}: {outcome}")
        self.press = press
        self.outcome = outcome


def _without_the_xy_restart(profile: Profile) -> Profile:
    """``profile`` with the plate where the holder says it lies: the entry ``xy-restarts-at-power-on`` removed (both its keys), the others as they are."""
    assert profile.sample is not None
    return profile.model_copy(
        update={
            "sample": profile.sample.model_copy(update={"a1_center_xy_um": None}),
            "holder": profile.holder.model_copy(
                update={"xy_restarts_at_power_on": False}
            ),
        }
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


def _bring_b2(page: PlatePage, stand: Microscope) -> None:
    """The operator brings B2 under the objective with the tool's arrows, to 1.7 mm: jogs no longer than the layer allows.

    Where B2 is, is read from the sample's own A1 and the plate's pitch, with the rows toward
    +Y: from nothing the recipe computes.
    """
    sample = stand.profile.sample
    assert sample is not None
    assert sample.a1_center_xy_um is not None
    limit_um = page.jog_limits_um()[0]
    goal = [
        a1 + PITCH_UM + off
        for a1, off in zip(sample.a1_center_xy_um, BY_EYE_UM, strict=True)
    ]
    for _ in range(10):
        at = _where(stand)[0]
        by = [
            max(-limit_um, min(limit_um, g - x)) for g, x in zip(goal, at, strict=True)
        ]
        if max(abs(d) for d in by) < 1.0:
            return
        page.jog_xy(by[0], by[1])
        assert page.join(WAIT_S), "the XY jog did not end"
    raise AssertionError(f"B2 was not reached: {_where(stand)[0]}, wanted {goal}")


def _to_the_focus(
    page: PlatePage, opened: list[Microscope], wells: str, *, at_the_plate: bool = False
) -> None:
    """The presses from Connect to the focus by eye: the plate and the wells, then, on a stand whose XY restarts, B2 shown. ``at_the_plate``: the first press was made."""
    if not at_the_plate:
        _press(page, ZEISS_ASKS["plate-on"], "the first press (connect)")
    assert page.connected
    page.choose_plate("24-well")
    page.select_text(wells)
    first = wells.split(",")[0]
    if opened[-1].profile.holder.xy_restarts_at_power_on:
        _press(page, _find_ask(first), "the press that asks for a well")
        _bring_b2(page, opened[-1])
    _press(
        page,
        ASK_FOCUS_EYE.format(well=first, map=ZEISS_TEN).sentence(),
        "the second press (the focus by eye)",
    )


def _to_the_marks(
    page: PlatePage,
    opened: list[Microscope],
    wells: str = "B2,B3",
    *,
    at_the_plate: bool = False,
) -> float:
    """The three presses from Connect to the marks question, as ``test_recipe_timelapse_demo``'s ``_zeiss_to_the_marks``; the Z the operator focused at.

    The plate and the wells, then the focus by eye (the Z buttons, no lock: a Zeiss-shaped
    stand's autofocus holds none), then the registration and the wells' scan in one press. A
    stand whose XY restarts asks for one well before the focus (timelapse §4.5 D58).
    """
    _to_the_focus(page, opened, wells, at_the_plate=at_the_plate)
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


def _the_click_lands_on_xy_then_is_refused_once_z_moved(
    page: PlatePage, stand: Microscope
) -> None:
    """The two clicks of an operator while the frame of Z is in doubt (m4 §15.4 D11, #1096).

    The marks hold the Z the stand still reads: the first click moves XY and sends no Z. A jog
    then takes Z away from it, and a click on another mark is refused with nothing moved: before
    #1096 the stage was left over the mark.
    """
    first, second = ordered_marks(page.marks())[:2]
    z_before = _where(stand)[1]

    outcome = _visit(page, first)

    assert outcome.startswith("Go to a mark done"), outcome
    assert "Z was not moved: it already reads" in outcome
    assert "the frame of Z is in doubt" in outcome
    xy, z_um = _where(stand)
    assert z_um == z_before
    assert xy == pytest.approx((first.x_um, first.y_um), abs=XY_WITHIN_UM)

    page.jog_z(20.0)
    assert page.join(WAIT_S), "the Z jog did not end"
    before = _where(stand)
    assert before[1] == pytest.approx(z_before + 20.0, abs=Z_WITHIN_UM)
    assert before[0] != pytest.approx((second.x_um, second.y_um), abs=XY_WITHIN_UM)

    outcome = _visit(page, second)

    assert outcome.startswith("Go to a mark failed: Z move to"), outcome
    assert "the frame of Z is in doubt" in outcome
    assert "start smc again" in outcome
    # #1191: what stays allowed is named by the page's control, not the CLI's command.
    assert "Jogs with the Z buttons stay allowed" in outcome
    assert "smc z jog" not in outcome
    assert _where(stand) == before
    # #1172: nothing moved, so the mark never reached is not the current one (timelapse D79).
    assert page.current_mark() == first.name


# --- (1) all four on: the shipped stand ---------------------------------------------------------


def test_the_recipe_with_all_four_on_reaches_the_marks_and_no_click_sends_an_absolute_z(
    make_rough_page: MakePage,
) -> None:
    # The shipped stand, as the real Zeiss is after a power-on (#1153): the plate lies 8.7 mm and
    # 4.2 mm from where the profile's centre, written before the power-on, says (#1038), and the
    # operator shows B2 with jogs the layer allows. The marks are reached, and since Z is in a
    # frame of its own for the whole life of this process (#968) no absolute Z is sent: the
    # click to a mark at the Z the stand reads goes in XY, and one that needs Z is refused whole.
    page, opened = make_rough_page(Profile.load(ROUGH))
    _to_the_marks(page, opened)
    stand = opened[-1]

    _the_click_lands_on_xy_then_is_refused_once_z_moved(page, stand)

    assert [e.action for e in _events(page) if e.kind == "asked"] == [
        "ask plate-on",
        "ask find-plate",
        "ask focus-eye",
        "ask marks",
    ]
    # The plate is registered where the sample lies, not where the operator left the light.
    doc = RunDocument.load(page.run_doc)
    plate = PlateResult.model_validate(doc.stages["plate-walls"].result)
    assert stand.profile.sample is not None
    assert stand.profile.sample.a1_center_xy_um is not None
    assert plate.a1_center_xy_um == pytest.approx(
        stand.profile.sample.a1_center_xy_um, abs=1.0
    )
    [placed] = [
        e for e in _events(page) if e.action == "place-plate" and e.kind == "ended"
    ]
    assert placed.how == "done"
    assert placed.text.startswith("place-plate: B2 is at ("), placed.text
    # The place is kept in memory and nowhere in the document but in that line (D57).
    assert "find-plate" not in doc.stages


def test_a_well_named_one_row_off_does_not_register(make_rough_page: MakePage) -> None:
    # timelapse §4.5 D59: B2 under the objective and A2 clicked. Measured before the check: the
    # registration ended ``done`` with no residual, every well one row wrong.
    page, opened = make_rough_page(Profile.load(ROUGH))
    _to_the_focus(page, opened, "A2,B3")

    outcome = _click(page)

    assert (
        "smc found no well of row D: is the well you brought under the objective A2?"
        in (outcome)
    ), outcome
    assert "Start a new plate" in outcome
    doc = RunDocument.load(page.run_doc)
    # The plugin itself saw nothing wrong; what the check judged is withdrawn (D73), the place
    # and the record, so that nothing drives one row off.
    judged = doc.stages["plate-walls"]
    assert judged.status is StageStatus.failed
    assert judged.result is None
    assert judged.error is not None
    assert "smc found no well of row D" in judged.error
    assert opened[-1].plate_centre_um is None
    assert "scan" not in doc.stages
    assert doc.marks == ()
    where = _where(opened[-1])
    with pytest.raises(ValueError, match=f"^{re.escape(GOTO_UNPLACED_RESTARTS)}$"):
        page.goto("B2")
    assert _where(opened[-1]) == where


def test_try_again_after_a_missed_edge_measures_from_the_same_place_and_reaches_the_marks(
    make_rough_page: MakePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # timelapse §4.5.5 D73: a bubble at an edge, and not a well misnamed. *Try again* is the
    # operator saying so: the same place, a new measure, no question asked again.
    real = recipe_module.edges_missed
    named: list[str] = []

    def an_edge_once(plate: str, wells: Any) -> tuple[str, ...]:
        # The check and ``misplaced`` read it: both are of the first attempt.
        if len(named) < 2:
            named.append("row D")
            return ("row D",)
        return real(plate, wells)

    page, opened = make_rough_page(Profile.load(ROUGH))
    _to_the_focus(page, opened, "B2,B3")
    place = opened[-1].plate_centre_um
    assert place is not None
    monkeypatch.setattr(recipe_module, "edges_missed", an_edge_once)

    assert "smc found no well of row D" in _click(page)
    assert opened[-1].plate_centre_um is None
    first = RunDocument.load(page.run_doc).stages["plate-walls"]
    assert first.status is StageStatus.failed

    assert _click(page) == f"Run the recipe: {ZEISS_ASKS['marks']}"

    assert opened[-1].plate_centre_um == place
    again = RunDocument.load(page.run_doc).stages["plate-walls"]
    assert again.status is StageStatus.done
    assert again.attempt != first.attempt
    # The place came from the well shown, and the record says so (D78).
    assert again.result is not None
    assert any(
        line.startswith("wells chosen by smc from the well shown")
        for line in again.result["assumed"]
    )
    asked = [e.action for e in _events(page) if e.kind == "asked"]
    assert asked.count("ask find-plate") == 1


def test_a_reconnection_in_the_middle_of_a_plate_and_a_new_plate_reach_the_marks(
    make_rough_page: MakePage,
) -> None:
    # The way out ``PLACE_LOST`` names, walked to its end (D60, D62): it is one press on a new
    # plate, and nothing of the plate before is read.
    page, opened = make_rough_page(Profile.load(ROUGH))
    _to_the_focus(page, opened, "B2,B3")
    first_doc = page.run_doc
    page.disconnect()
    assert page.join(WAIT_S)
    reset_open_counts()
    page.connect()
    assert page.join(WAIT_S)
    assert page.connected
    assert _click(page) == f"Run the recipe: {PLACE_LOST}"

    page.new_plate()
    _to_the_marks(page, opened)

    assert page.run_doc != first_doc
    assert _first_mark(page).well in ("B2", "B3")
    plate = PlateResult.model_validate(
        RunDocument.load(page.run_doc).stages["plate-walls"].result
    )
    sample = opened[-1].profile.sample
    assert sample is not None
    assert plate.a1_center_xy_um == pytest.approx(sample.a1_center_xy_um, abs=1.0)


def test_after_a_reconnection_the_press_is_refused_and_a_new_plate_asks_for_the_well(
    make_rough_page: MakePage,
) -> None:
    # timelapse §4.5 D60: the stand released and connected again may have been switched off. The
    # count of opens is cleared before the second, which would hang on the login (#1039).
    page, opened = make_rough_page(Profile.load(ROUGH))
    _to_the_focus(page, opened, "B2,B3")
    page.disconnect()
    assert page.join(WAIT_S)
    assert not page.connected
    reset_open_counts()
    page.connect()
    assert page.join(WAIT_S)
    assert page.connected
    stamped = _events(page)
    where = _where(opened[-1])

    refused = _click(page)

    assert refused == f"Run the recipe: {PLACE_LOST}", refused
    assert _events(page) == stamped
    assert _where(opened[-1]) == where
    assert opened[-1].plate_centre_um is None

    page.new_plate()
    _press(page, ZEISS_ASKS["plate-on"], "the new plate's first press")
    page.select_text("B2,B3")
    _press(page, _find_ask("B2"), "the new plate's second press")


def test_after_a_reconnection_the_page_runs_no_tool_on_the_old_registration(
    make_rough_page: MakePage,
) -> None:
    # D60's page half, with a registration the walk made: a mark the document held at the
    # connection is refused, and XY does not move.
    page, opened = make_rough_page(Profile.load(ROUGH))
    _to_the_marks(page, opened)
    page.disconnect()
    assert page.join(WAIT_S)
    reset_open_counts()
    page.connect()
    assert page.join(WAIT_S)
    where = _where(opened[-1])

    with pytest.raises(RuntimeError) as refused:
        page.visit_mark(_first_mark(page).name)

    assert MARK_PLACED_BEFORE in str(refused.value)
    assert _where(opened[-1]) == where


def test_a_stop_in_the_registration_measures_again_and_keeps_the_place(
    make_rough_page: MakePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A STOP while the walls are measured is no reconnection: the press after Resume measures
    # them again from the place the operator showed, and asks for no well.
    real = walls_plugin.measure_well
    pressed: dict[str, PlatePage] = {}

    def stop_at_the_first_well(*args: Any, **kwargs: Any) -> Any:
        page = pressed.pop("page", None)
        if page is not None:
            page.stop()
        return real(*args, **kwargs)

    monkeypatch.setattr(walls_plugin, "measure_well", stop_at_the_first_well)
    page, opened = make_rough_page(Profile.load(ROUGH))
    _to_the_focus(page, opened, "B2,B3")
    place = opened[-1].plate_centre_um
    assert place is not None
    pressed["page"] = page

    outcome = _click(page)

    assert "The plate registered at" in outcome, outcome
    assert "page" not in pressed
    assert RunDocument.load(page.run_doc).stages["plate-walls"].status is (
        StageStatus.stopped
    )
    page.resume()
    assert _click(page) == f"Run the recipe: {ZEISS_ASKS['marks']}"
    assert opened[-1].plate_centre_um == place
    asked = [e.action for e in _events(page) if e.kind == "asked"]
    assert asked.count("ask find-plate") == 1


def test_a_stop_after_try_again_leaves_the_place_judged_wrong_unused(
    make_rough_page: MakePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # timelapse §4.5.5 D89: B2 under the objective, A2 named, refused, *Try again* and a STOP
    # during the walls. The place was left in use, and *Go to* B2 drove one row off.
    real = walls_plugin.measure_well
    pressed: dict[str, PlatePage] = {}

    def stop_at_the_first_well(*args: Any, **kwargs: Any) -> Any:
        page = pressed.pop("page", None)
        if page is not None:
            page.stop()
        return real(*args, **kwargs)

    monkeypatch.setattr(walls_plugin, "measure_well", stop_at_the_first_well)
    page, opened = make_rough_page(Profile.load(ROUGH))
    _to_the_focus(page, opened, "A2,B3")
    assert "smc found no well of row D" in _click(page)
    pressed["page"] = page

    outcome = _click(page)

    assert "The plate registered at" in outcome, outcome
    assert "page" not in pressed  # the STOP was pressed, once
    stopped = RunDocument.load(page.run_doc).stages["plate-walls"]
    assert stopped.status is StageStatus.stopped
    page.resume()
    assert opened[-1].plate_centre_um is None
    where = _where(opened[-1])
    with pytest.raises(ValueError, match=f"^{re.escape(GOTO_UNPLACED_RESTARTS)}$"):
        page.goto("B2")
    assert _where(opened[-1]) == where

    # The next press measures from it again, and asks for no well.
    assert "smc found no well of row D" in _click(page)
    again = RunDocument.load(page.run_doc).stages["plate-walls"]
    assert again.attempt != stopped.attempt
    assert opened[-1].plate_centre_um is None
    asked = [e.action for e in _events(page) if e.kind == "asked"]
    assert asked.count("ask find-plate") == 1


# --- (2) the XY entry removed: the walk reaches the marks and only a click that needs Z is refused


def test_after_a_power_on_without_the_turn_a_click_goes_in_xy_and_one_that_needs_z_is_refused_whole(
    make_rough_page: MakePage,
) -> None:
    # m1 §8 D21 (2). The plate where the holder says it lies, the rows toward +Y, the login that
    # hangs on the second open (this walk opens once) and Z in its own frame: the three presses
    # reach the marks, the click to the first one goes in XY, and one that needs Z is refused in
    # the layer's words (they say to turn and start smc again, which a page cannot do: the world
    # after that turn is the next walk's).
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

    _the_click_lands_on_xy_then_is_refused_once_z_moved(page, stand)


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
    _KEPT_SCAN.append(RunDocument.load(page.run_doc).stages["scan"])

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
    # the wells' map, and the step does not close on it. The other run's scan is the one of the
    # walk with the power-on behaviours off, or, when this test runs first, a walk of its own.
    # The first walk's page and stand are closed and the count of opens cleared before the
    # second opens: the login hangs on the second open of a *process*, and a restarted smc is a
    # new one (D19).
    profile = _after_the_power_on_and_the_turn(Profile.load(ROUGH))
    if _KEPT_SCAN:
        before = _KEPT_SCAN[0]
    else:
        first, first_opened = make_rough_page(profile)
        _to_the_marks(first, first_opened)
        before = RunDocument.load(first.run_doc).stages["scan"]
        first.close()
        first_opened[-1].close()
    assert before.result is not None
    assert {f["well"] for f in before.result["frames"]} == {"B2", "B3"}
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


# --- (4) no time-lapse while Z is in doubt, and none that ends done with no image (#1233) -------


def _tick_two(page: PlatePage) -> list[str]:
    """The operator chooses the first two proposals in the plate's order: their names."""
    names = [mark.name for mark in ordered_marks(page.marks())[:2]]
    assert len(names) == 2, "the wells' step proposed fewer than two objects"
    for name in names:
        assert page.tick_mark(name, True) == f"{name} will be imaged"
    return names


def _is_plain(words: str) -> None:
    """``words`` name no exception's class, no command, no profile key and no file of the run."""
    for foreign in ("Error", "smc z", "[safety]", "visits.jsonl"):
        assert foreign not in words, (foreign, words)


def test_in_doubt_the_page_says_it_at_the_plate_and_no_timelapse_starts(
    make_rough_page: MakePage,
) -> None:
    # The walk of the issue: every visit was refused and the recipe ended done, green. The
    # doubt is known from the plate's question on, and the last press starts nothing.
    page, opened = make_rough_page(Profile.load(ROUGH))
    assert page.status().z_in_doubt is False  # no stand yet: nothing is said of it
    _press(page, ZEISS_ASKS["plate-on"], "the first press (connect)")
    assert page.status().z_in_doubt is True
    _is_plain(Z_BEFORE_THE_PLATE.format().sentence())
    # The wells are scanned and the objects chosen all the same (D83 refuses nothing).
    _to_the_marks(page, opened, at_the_plate=True)
    _tick_two(page)
    stamped, where = _events(page), _where(opened[-1])

    refused = _click(page)

    assert refused == f"Run the recipe: {Z_NOT_SET}", refused
    _is_plain(refused)
    assert _events(page) == stamped
    assert _where(opened[-1]) == where
    assert "timelapse" not in RunDocument.load(page.run_doc).stages
    assert not list(page.run_doc.parent.rglob("timelapse"))
    # Said again at the next press, and still nothing.
    assert _click(page) == refused
    assert _events(page) == stamped


def test_a_frame_lost_after_the_marks_ends_the_recipe_failed_not_done(
    make_rough_page: MakePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The stand switched off and on behind smc once the time-lapse was asked for: the plugin
    # refuses before anything moves, the step ends failed in the recipe's words, and Try again
    # is refused by the recipe before the calibration.
    page, opened = make_rough_page(
        _after_the_power_on_and_the_turn(Profile.load(ROUGH))
    )
    _to_the_marks(page, opened)
    _tick_two(page)
    stand = opened[-1]
    where = _where(stand)
    real = timelapse_plugin._refuse_unreachable

    def lost_then_judged(*args: Any, **kwargs: Any) -> None:
        monkeypatch.setattr(
            stand._safety,
            "_z_frame",
            lambda: ZFrame(False, None, "Focus reports Frame = 'in doubt'", ""),
        )
        real(*args, **kwargs)

    monkeypatch.setattr(timelapse_plugin, "_refuse_unreachable", lost_then_judged)

    outcome = _click(page)

    said = f"{NO_IMAGE_TAKEN}: {Z_NOT_SET}"
    assert outcome.endswith(said), outcome
    assert "done" not in outcome
    _is_plain(outcome)
    doc = RunDocument.load(page.run_doc)
    assert doc.stages["timelapse"].status is StageStatus.failed
    last = _events(page)[-1]
    assert (last.kind, last.step, last.action, last.how) == (
        "ended",
        "timelapse",
        None,
        "failed",
    )
    assert timelapse_ended_title(doc) == "No image was taken"
    assert _where(stand) == where
    images = list(page.run_doc.parent.rglob("*.tif"))
    assert images, "the wells' scan wrote none: the next line would prove nothing"
    assert not [path for path in images if "timelapse" in path.parts]

    again = _click(page)

    assert again.endswith(said), again
    last = _events(page)[-1]
    assert (last.kind, last.step, last.action, last.how) == (
        "ended",
        "timelapse",
        None,
        "refused",
    )
    assert timelapse_ended_title(RunDocument.load(page.run_doc)) == "No image was taken"
    assert _where(stand) == where


def test_with_the_frame_absolute_the_same_walk_ends_done_with_images(
    make_rough_page: MakePage,
) -> None:
    # After the turn and a new smc: nothing is said of Z, and each visit writes its image.
    page, opened = make_rough_page(
        _after_the_power_on_and_the_turn(Profile.load(ROUGH))
    )
    _to_the_marks(page, opened)
    assert page.status().z_in_doubt is False
    names = _tick_two(page)

    outcome = _click(page)

    assert outcome.startswith("Run the recipe: done in "), outcome
    doc = RunDocument.load(page.run_doc)
    assert timelapse_ended_title(doc) is None
    result = TimelapseResult.model_validate(doc.stages["timelapse"].result)
    assert result.positions == tuple(names)
    assert result.time_points_done > 0
    assert result.visits == result.time_points_done * len(names)
    assert (result.visits_failed, result.first_failure) == (0, None)
    images = list((page.run_doc.parent / result.folder).rglob("*.tif"))
    assert len(images) >= result.visits
