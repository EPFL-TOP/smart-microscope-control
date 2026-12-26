"""``plate-walls`` choosing the wells itself, on the demo devices: from the holder's estimate, no centring (m3 §33, #775).

The sibling module's stand is used as it is (``_Camera``, ``_calibrate``, ``_result``,
``_stored``, ``_kept_folder``): a 96-well ``PlateSample`` seen by a camera turned 30° and
mirrored on a 384 x 512 frame at 0.65 µm per pixel, ``camera-calibration`` run first on the
same run document. What differs is the stand: a profile whose ``[holder]`` puts the plate's
grid at the origin, which is where the plate is *estimated*; the sample's plate then lies
where a test puts it (200 µm from that and turned, or exactly there). ``refs`` is left out,
so smc chooses the wells, starts each at the holder's estimate and finds its walls.

Expected values are written here, from the plate's geometry and the arithmetic of the
design, never read from the result's own fields (FM-124). The module runs with
``RuntimeWarning`` as an error (FM-131).
"""

from __future__ import annotations

import logging
import math
import pickle
import re
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt
import pytest
import useq

from log_lines import records_of
from smc.hardware import Microscope
from smc.hardware.capabilities import Camera, XYStage
from smc.hardware.errors import MicroscopeHaltedError, SafetyRefusedError
from smc.hardware.profile import HolderSection, Profile
from smc.plugins import PluginRunError, Progress, run_plugin
from smc.plugins.plate_check.plugin import PlateCheckParams, PlateCheckPlugin
from smc.plugins.plate_walls import loop as walls_loop
from smc.plugins.plate_walls.loop import (
    AUTOFOCUS_LEFT_OFF,
    AUTOFOCUS_OFF_LINE,
    NO_LIMITS_LINE,
    WellRefused,
)
from smc.plugins.plate_walls.plugin import PlateWallsParams, PlateWallsPlugin
from smc.plugins.slots import PlateCheckResult, WellRef
from smc.plugins.slots.plate import WellPassedOver, plate_definition
from smc.run import RunDocument, StageRecord, StageStatus
from smc.run.files import temporary_path
from smc.testing.fixtures import SampleMicroscopeFactory
from smc.testing.synthetic import PlateSample
from smc.ui.guide import walls_square_wells
from test_plate_walls_demo import (
    CAMERA_DEG,
    FULL_WALK,
    LAYOUT_CLAUSE,
    LAYOUT_LINE,
    LOGGER,
    MIRRORED,
    PITCH_UM,
    PIXEL_UM,
    SHAPE,
    _calibrate,
    _Camera,
    _engaged,
    _frames_of_lost_sides,
    _here,
    _kept_folder,
    _left_on,
    _on_demo,
    _refs,
    _refused,
    _result,
    _run,
    _seed,
    _Stage,
    _stored,
)

pytestmark = [pytest.mark.demo, pytest.mark.filterwarnings("error::RuntimeWarning")]

#: The sample's plate in the first tests: its grid's centre 200 µm from the holder's, at
#: (160, 120), and turned 0.3° about it. The holder says the grid is centred at the origin.
GRID_CENTRE = (160.0, 120.0)
TURN_DEG = 0.3
#: The 96-well's grid centre, from A1: 5.5 columns and 3.5 rows of 9 000 µm.
GRID_FROM_A1 = (49500.0, -31500.0)
#: A plate exactly where the holder says: A1 at the estimate (-49 500, 31 500), not turned.
EXACT = (-49500.0, 31500.0)
CHOSEN_LINE = "wells chosen by smc from the holder's estimate, not centred by eye: "


def _orientation_line(orientation: str) -> str:
    """What a chosen registration says of the orientation it was told, right after the chosen line (m3 §33 D10): written out here, not read from the plugin."""
    return (
        f"the plate is taken to lie {orientation}, and nothing checked it: a plate "
        "lying the other way round registers as well, each well named for its opposite"
    )


#: The default orientation's line: every test below but one declares `not-turned`.
ORIENTATION_LINE = _orientation_line("not-turned")
#: What a chosen registration says next on the demo, whose profile sets no [holder]
#: back and right: the wells walked are the estimate's, laid with useq's rows, and a
#: mirrored plate's walls are found at the same places (m3 §35 D5, text 6).
ESTIMATE_LAYOUT_LINE = (
    "rows taken to run toward -Y from A1 on a plate that is not turned (the holder's "
    "estimate): this stand's profile sets no [holder] back and right, and a mirrored "
    "stand's rows run toward +Y"
)
#: The sides of a well as the stage reaches them.
OUTWARD = {"+X": (1.0, 0.0), "+Y": (0.0, 1.0), "-X": (-1.0, 0.0), "-Y": (0.0, -1.0)}
TWO_WELLS = (
    "two wells: the residual checks their distance only; a third well checks the fit"
)
NO_WALL_HINT = (
    "check that the light is on and that the plate lies where the holder puts it, or "
    "that no bubble, scratch or liquid lies at {well}'s wall"
)


def _turn(offset: tuple[float, float], degrees: float) -> tuple[float, float]:
    """``offset`` turned counter-clockwise, X right and Y up: the plate's forward model, written out."""
    angle = math.radians(degrees)
    cos, sin = math.cos(angle), math.sin(angle)
    return (cos * offset[0] - sin * offset[1], sin * offset[0] + cos * offset[1])


def _a1(
    grid_centre: tuple[float, float] = GRID_CENTRE, turn_deg: float = TURN_DEG
) -> tuple[float, float]:
    """A1 of the sample's plate: its grid's centre minus the grid's offset from A1, turned."""
    shift = _turn(GRID_FROM_A1, turn_deg)
    return (grid_centre[0] - shift[0], grid_centre[1] - shift[1])


def _index(well: str) -> tuple[int, int]:
    """A well's (column, row) index on a 96-well plate, from its name: ``H12`` is (11, 7)."""
    return (int(well[1:]) - 1, ord(well[0]) - ord("A"))


def _truth(
    well: str, a1: tuple[float, float], turn_deg: float = TURN_DEG
) -> tuple[float, float]:
    """A well's true centre: ``A1 + R(theta) * (col * pitch, -row * pitch)``."""
    column, row = _index(well)
    dx, dy = _turn((column * PITCH_UM, -row * PITCH_UM), turn_deg)
    return (a1[0] + dx, a1[1] + dy)


def _estimate(well: str) -> tuple[float, float]:
    """A well's centre where a holder at the origin puts it: the plate not turned, A1 at (-49 500, 31 500)."""
    column, row = _index(well)
    return (EXACT[0] + column * PITCH_UM, EXACT[1] - row * PITCH_UM)


def _sample(a1: tuple[float, float] = EXACT, turn_deg: float = 0.0) -> PlateSample:
    return PlateSample("96-well", a1, turn_deg, seed=11)


class _Blanks:
    """The camera's ``spoil``: blanks the frames of the walls a test loses, or every frame, once the test says so.

    It is off during the calibration, which comes first on the same camera. A wall is lost
    by where the stage read when the frame was taken: along the side's direction from the
    well's *estimated* centre by 1 000 to 5 800 µm, and within 1 000 µm across, which is
    the well's own walk on that side and no other well's.
    """

    def __init__(self) -> None:
        self.camera: _Camera | None = None
        self.lost: tuple[tuple[str, str], ...] = ()
        self.everything = False
        self.reshape_at: int | None = None
        self.blank_snap: int | None = None
        #: A snap whose frame is a ``float32`` one with a pixel that is not finite.
        self.not_finite_at: int | None = None
        self.not_finite_value = math.nan
        #: Replaces every frame's rendering (a sample's, drawn somewhere else), when set.
        self.replace: (
            Callable[[int, npt.NDArray[np.uint16]], npt.NDArray[Any]] | None
        ) = None

    def __call__(self, snap: int, frame: npt.NDArray[np.uint16]) -> npt.NDArray[Any]:
        assert self.camera is not None
        if self.replace is not None:
            return self.replace(snap, frame)
        if snap == self.reshape_at:
            return frame[:10, :10]
        if snap == self.not_finite_at:
            floating = frame.astype(np.float32)
            floating[5, 7] = self.not_finite_value
            return floating
        if self.everything or snap == self.blank_snap:
            return np.full_like(frame, 2000)
        x, y = self.camera.positions[-1]
        for well, side in self.lost:
            cx, cy = _estimate(well)
            ox, oy = OUTWARD[side]
            dx, dy = x - cx, y - cy
            if 1000.0 < dx * ox + dy * oy < 5800.0 and abs(-dx * oy + dy * ox) < 1000.0:
                return np.full_like(frame, 2000)
        return frame


Stand = Callable[..., tuple[Microscope, _Camera, _Blanks]]


@pytest.fixture
def holder_stand(mm_available: bool) -> Iterator[Stand]:
    """A demo stand whose profile has a holder at the origin, with a camera that follows the sample; closed afterwards.

    ``holder`` is ``None`` for a profile with none, ``limits`` the XY soft limits the layer
    enforces (the demo has none). The stage is fast enough to walk (the demo's own
    ``Velocity`` property, on this stand's core only). The third value is the camera's
    ``spoil``, which does nothing until a test sets what it loses.
    """
    opened: list[Microscope] = []

    def make(
        sample: PlateSample,
        *,
        holder: tuple[float, float] | None = (0.0, 0.0),
        limits: tuple[tuple[float, float], tuple[float, float]] | None = None,
        **hooks: Any,
    ) -> tuple[Microscope, _Camera, _Blanks]:
        if not mm_available:
            pytest.skip("Micro-Manager demo adapters not installed")
        profile = Profile.demo()
        update: dict[str, Any] = {}
        if holder is not None:
            update["holder"] = HolderSection(
                plate_centre_xy_um=holder, measured="a test holder at the origin"
            )
        if limits is not None:
            update["safety"] = profile.safety.model_copy(
                update={"xy_soft_limits_um": limits}
            )
        stand = Microscope.open(profile.model_copy(update=update), dry_run=False)
        opened.append(stand)
        stand.core.setProperty("XY", "Velocity", "100000")
        blanks = _Blanks()
        camera = _Camera(stand, sample, spoil=blanks, **hooks)
        blanks.camera = camera
        stand.override(Camera, camera)
        return stand, camera, blanks

    yield make
    for stand in opened:
        stand.close()


def _choose(
    stand: Microscope,
    run_doc: Path,
    *,
    on_progress: Callable[[Progress], None] | None = None,
    stop: threading.Event | None = None,
    **params: Any,
) -> StageRecord:
    """``plate-walls`` with no wells given: smc chooses them."""
    return run_plugin(
        PlateWallsPlugin(),
        stand,
        PlateWallsParams(**{"plate": "96-well", **params}),
        run_doc,
        on_progress=on_progress,
        stop=stop,
    )


def _refusal(stand: Microscope, run_doc: Path, **params: Any) -> PluginRunError:
    """The refusal of a run that chooses: raised outside any handler (FM-98), and stored as failed."""
    with pytest.raises(PluginRunError) as raised:
        _choose(stand, run_doc, **params)
    assert raised.value.plugin == "plate-walls"
    assert raised.value.__context__ is None
    assert raised.value.__cause__ is None
    assert _stored(run_doc).status is StageStatus.failed
    # A `WellRefused` never leaves `run`: the run document keeps `<Type>: <message>`, and a
    # failure that ends the run is the plain error (m3 §33.4).
    assert type(raised.value) is PluginRunError
    return raised.value


def _stage_on(stand: Microscope, **kwargs: Any) -> _Stage:
    """The stand's stage behind the counting double; the soft limits are the layer's own."""
    inner = stand.require(XYStage)
    stage = _Stage(inner, limits=inner.limits_um(), **kwargs)
    stand.override(XYStage, stage)
    return stage


# ------------------------------------------------------------------- it registers


def test_a_plate_200_um_off_the_estimate_and_turned_registers_with_no_well_given(
    holder_stand: Stand, tmp_path: Path
) -> None:
    """The issue's test (AC1, AC3): nothing centred by eye, the plate 200 µm from the holder's estimate and turned 0.3°."""
    a1 = _a1()
    stand, camera, _ = holder_stand(_sample(a1, TURN_DEG))
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)

    record = _choose(stand, run_doc)

    result = _result(record)
    # The hand-worked A1 is where the sample was built.
    assert a1 == pytest.approx((-49504.25, 31360.39), abs=0.01)
    assert result.a1_center_xy_um == pytest.approx(a1, abs=2.0)
    assert result.rotation_deg == pytest.approx(TURN_DEG, abs=0.01)
    assert result.residual_um is not None
    assert result.residual_um < 2.0
    assert result.scale_error == pytest.approx(0.0, abs=2e-4)
    # The order measured (farthest first), not the plate's A1, A9, H12.
    assert [ref.well for ref in result.refs] == ["A1", "H12", "A9"]
    for ref in result.refs:
        assert math.dist((ref.x_um, ref.y_um), _truth(ref.well, a1)) < 1.0
    assert result.walls is not None
    assert result.walls.chosen is True
    assert result.walls.passed_over == ()
    # Each well started at its estimate exactly, and the walls put it 139.7, 499.2 and
    # 237.4 µm away: the start errors this test sets up.
    for fit, distance in zip(result.walls.wells, (139.7, 499.2, 237.4), strict=True):
        assert fit.recorded_xy_um == _estimate(fit.well)
        assert math.dist(fit.center_xy_um, fit.recorded_xy_um) == pytest.approx(
            distance, abs=1.0
        )
    assert result.assumed == (
        CHOSEN_LINE + "A1, H12, A9",
        ORIENTATION_LINE,
        ESTIMATE_LAYOUT_LINE,
        NO_LIMITS_LINE,
    )
    assert _stored(run_doc) == record
    # The stage ends at the last well's fitted centre (its readback, FM-142).
    assert _here(stand) == pytest.approx(result.walls.wells[-1].center_xy_um, abs=1.0)


def test_a_mirrored_plate_on_a_stand_that_does_not_say_registers_and_says_the_layout_was_assumed(
    holder_stand: Stand, tmp_path: Path
) -> None:
    """The wells smc walks are the estimate's, so they cannot tell the layout (adversarial review of #1037).

    The plate's rows run toward +Y (the Zeiss's) on a stand whose profile sets no [holder]
    back and right. A 96-well grid lands on itself under the mirror: the walls of A1, H12
    and A9 are found where the estimate put them, the fit has no residual, and every row
    is named for its mirror. Wells off one line, which tell the layout when centred by
    eye, tell nothing here, so the result says the layout was assumed, whatever wells.
    """
    a1 = (
        -49500.0,
        -31500.0,
    )  # the mirrored 96-well's A1, its grid centred on the holder
    sample = PlateSample(plate_definition("96-well", mirrored=True), a1, 0.0, seed=11)
    stand, camera, _ = holder_stand(sample)
    assert stand.profile.holder.stage_mirrored is None
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)

    result = _result(_choose(stand, run_doc))

    # Fitted with useq's layout, as the stand does not say: B4 is the sample's G4...
    assert result.mirrored is False
    assert result.residual_um is not None
    assert result.residual_um < 2.0
    assert sample.well_at(*result.well_center_um("B4")) == "G4"
    # ... and the result says so, right after the orientation it was told.
    assert result.assumed == (
        CHOSEN_LINE + "A1, H12, A9",
        ORIENTATION_LINE,
        ESTIMATE_LAYOUT_LINE,
        NO_LIMITS_LINE,
    )


def test_a_plate_declared_the_wrong_way_round_registers_and_says_the_orientation_was_not_checked(
    holder_stand: Stand, tmp_path: Path
) -> None:
    """AC1 (m3 §33 D10, FM-217): the 96-well's grid is symmetric under a half turn, so a plate that lies turned 180° and is declared not-turned registers, with every well named for its opposite, and the record says nothing checked the orientation."""
    # The plate lies turned 180° about the holder's centre (the origin): its A1 is at the
    # +X -Y corner, (49 500, -31 500). The tool is told it is not turned, so it starts "A1"
    # at (-49 500, 31 500), which is where the plate's own H12 is.
    stand, camera, _ = holder_stand(_sample((49500.0, -31500.0), 180.0))
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)

    record = _choose(stand, run_doc, orientation="not-turned")

    result = _result(record)
    assert result.orientation == "not-turned"
    # It registers, as a right plate would: a residual under 2 µm and no rotation.
    assert result.residual_um is not None
    assert result.residual_um < 2.0
    assert result.rotation_deg == pytest.approx(0.0, abs=0.01)
    # ... and every well is named for its opposite: the tool's A1 lies at the physical H12's
    # centre, (-49 500, 31 500); its H12 at the physical A1's, (49 500, -31 500); its A9,
    # 8 columns of 9 000 µm along +X, at (22 500, 31 500).
    by_well = {ref.well: (ref.x_um, ref.y_um) for ref in result.refs}
    assert [ref.well for ref in result.refs] == ["A1", "H12", "A9"]
    assert by_well["A1"] == pytest.approx((-49500.0, 31500.0), abs=1.0)
    assert by_well["H12"] == pytest.approx((49500.0, -31500.0), abs=1.0)
    assert by_well["A9"] == pytest.approx((22500.0, 31500.0), abs=1.0)
    # The record says so, right after the chosen line: this is what the operator reads.
    assert result.assumed == (
        CHOSEN_LINE + "A1, H12, A9",
        _orientation_line("not-turned"),
        ESTIMATE_LAYOUT_LINE,
        NO_LIMITS_LINE,
    )
    assert "nothing checked it" in result.assumed[1]


def test_a_well_that_loses_its_wall_is_passed_over_and_the_next_one_is_measured(
    holder_stand: Stand, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """AC2: A1's +Y wall is lost (its +X is found), so A1 is passed over and A12, H1 and A4 are measured."""
    a1 = _a1()
    stand, camera, blanks = holder_stand(_sample(a1, TURN_DEG))
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    blanks.lost = (("A1", "+Y"),)
    progress: list[Progress] = []

    with caplog.at_level(logging.INFO, logger=LOGGER):
        record = _choose(stand, run_doc, on_progress=progress.append)

    result = _result(record)
    # A1 was tried first and is not in the registration; A12, H1 and A4 replace it.
    assert [ref.well for ref in result.refs] == ["A12", "H1", "A4"]
    assert result.residual_um is not None
    assert result.residual_um < 2.0
    assert result.a1_center_xy_um == pytest.approx(a1, abs=2.0)
    assert result.walls is not None
    assert [fit.well for fit in result.walls.wells] == ["A12", "H1", "A4"]
    assert result.walls.chosen is True
    assert result.walls.passed_over == (
        WellPassedOver(
            well="A1", recorded_xy_um=(-49500.0, 31500.0), why="no wall on the +Y side"
        ),
    )
    assert result.assumed == (
        CHOSEN_LINE + "A12, H1, A4",
        ORIENTATION_LINE,
        ESTIMATE_LAYOUT_LINE,
        "passed over: A1 (no wall on the +Y side)",
        NO_LIMITS_LINE,
    )
    # A1's +X was walked before its +Y was lost: one side, then twelve (FM-209).
    assert [(p.done, p.total, p.message) for p in progress] == [
        (1, 12, "A1 +X"),
        *[
            (2 + i, 13, f"{well} {side}")
            for i, (well, side) in enumerate(
                (w, s) for w in ("A12", "H1", "A4") for s in ("+X", "+Y", "-X", "-Y")
            )
        ],
    ]
    assert progress[-1].done == progress[-1].total == 13
    # An INFO line, never a WARNING: the rule at work (the refusal's own text follows).
    lines = [r for r in caplog.records if r.name == LOGGER]
    assert [r.levelno for r in lines] == [logging.INFO]
    assert (
        lines[0]
        .getMessage()
        .startswith(
            "plate-walls: A1 passed over (no wall on the +Y side): "
            "no wall found on A1's +Y side in "
        )
    )
    assert lines[0].getMessage().endswith(NO_WALL_HINT.format(well="A1"))
    # A1's +Y walk is kept for an expert to read (m3 §17.8), beside the frames of the wells measured.
    names = sorted(p.name for p in _kept_folder(tmp_path).iterdir())
    assert "A1_+X.tif" in names
    assert [n for n in names if n.startswith("A1_+Y_walk")]
    assert _frames_of_lost_sides(tmp_path)
    # The stage ends at the last well's fitted centre: nothing was put back for A1.
    assert _here(stand) == pytest.approx(result.walls.wells[-1].center_xy_um, abs=1.0)
    assert _stored(run_doc) == record


def test_a_wall_lost_in_the_centred_frame_is_passed_over_as_wall_lost(
    holder_stand: Stand, tmp_path: Path
) -> None:
    """The mechanism of the sibling's lost-in-the-centred-frame test: the plate is exactly at the estimate, so the walk's first frame finds the wall and the second is the centred one."""
    stand, camera, blanks = holder_stand(_sample())
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    # Snap 2 is A1's +X wall in the frame centred on it (the first frame found it).
    blanks.blank_snap = 2

    result = _result(_choose(stand, run_doc))

    assert result.walls is not None
    assert result.walls.passed_over == (
        WellPassedOver(
            well="A1",
            recorded_xy_um=(-49500.0, 31500.0),
            why="wall lost on the +X side",
        ),
    )
    assert [ref.well for ref in result.refs] == ["A12", "H1", "A4"]
    assert result.assumed[3] == "passed over: A1 (wall lost on the +X side)"
    names = sorted(p.name for p in _kept_folder(tmp_path).iterdir())
    assert "A1_+X_seen.tif" in names
    assert "A1_+X_lost.tif" in names


def test_the_frames_count_every_snap_the_wells_passed_over_included(
    holder_stand: Stand, tmp_path: Path
) -> None:
    """m3 §33 D14: ``frames`` is every frame of the walk, as ``elapsed_s`` is its time; A1's +Y is lost after its +X side, so the well passed over took frames the measured wells' sides do not hold."""
    a1 = _a1()
    stand, camera, blanks = holder_stand(_sample(a1, TURN_DEG))
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    blanks.lost = (("A1", "+Y"),)

    result = _result(_choose(stand, run_doc))

    assert result.walls is not None
    assert [passed.well for passed in result.walls.passed_over] == ["A1"]
    # The loss is on the second side, so the refusal's count must add the first side's
    # frames (the off-by-one a count of the failed side alone would make).
    assert result.walls.frames == camera.snaps
    measured = sum(wall.frames for fit in result.walls.wells for wall in fit.walls)
    assert result.walls.frames > measured
    # Before the change the record held `measured` and the stage took more.
    assert camera.snaps > measured


def test_the_frames_of_a_wall_lost_in_the_centred_frame_of_a_later_side_are_counted(
    holder_stand: Stand, tmp_path: Path
) -> None:
    """The other refusal of a side: the +X side takes snaps 1 and 2, the +Y side's walk finds its wall at snap 3 and snap 4, the frame centred on it, is blank; A1 took four frames."""
    stand, camera, blanks = holder_stand(_sample())
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    blanks.blank_snap = 4

    result = _result(_choose(stand, run_doc))

    assert result.walls is not None
    assert [(p.well, p.why) for p in result.walls.passed_over] == [
        ("A1", "wall lost on the +Y side")
    ]
    assert result.walls.frames == camera.snaps
    assert (
        camera.snaps
        - sum(wall.frames for fit in result.walls.wells for wall in fit.walls)
        == 4
    )


@pytest.mark.parametrize(
    ("constant", "tight", "why_starts", "why_ends"),
    [
        ("MAX_RMS_FRACTION", 0.02 / 3200, "wall points off a circle", ""),
        ("DIAMETER_TOLERANCE", 0.0, "measures ", " µm across"),
    ],
    ids=["a circle that does not hold", "a size off the plate's"],
)
def test_the_frames_of_a_well_refused_after_its_four_walls_are_counted(
    holder_stand: Stand,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    constant: str,
    tight: float,
    why_starts: str,
    why_ends: str,
) -> None:
    """The refusals of the fit that is not the circle's (the rms and the size) give the frames of the four sides: A1 is refused once, after its snap 8, and its eight frames are in the count."""
    loose = getattr(walls_loop, constant)
    armed: list[bool] = []

    def before(snap: int) -> None:
        # The bound is tight from A1's last frame (the check reads it after that frame) and
        # loose again from A12's first, so only A1 is refused.
        if not armed:
            return
        if snap == 8:
            monkeypatch.setattr(walls_loop, constant, tight)
        elif snap == 9:
            monkeypatch.setattr(walls_loop, constant, loose)

    stand, camera, _ = holder_stand(_sample(), before=before)
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    armed.append(True)

    result = _result(_choose(stand, run_doc))

    assert result.walls is not None
    assert [passed.well for passed in result.walls.passed_over] == ["A1"]
    why = result.walls.passed_over[0].why
    assert why.startswith(why_starts)
    assert why.endswith(why_ends)
    assert [ref.well for ref in result.refs] == ["A12", "H1", "A4"]
    # A1 took eight frames (two a side) and each measured well eight: 32 in all.
    assert camera.snaps == 32
    assert result.walls.frames == 32


def test_two_wells_measured_of_three_asked_register_and_say_so(
    holder_stand: Stand, tmp_path: Path
) -> None:
    """FM-106: three asked and one spare, two lose their wall: the plate registers from two and says that 2 of the 3 were measured."""
    stand, camera, blanks = holder_stand(_sample())
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    blanks.lost = (("A1", "+X"), ("A12", "+X"))

    result = _result(_choose(stand, run_doc, wells_to_measure=3, spare_wells=1))

    # The tries: A1, A12 (passed over), H1, then the well farthest from H1 among the rest.
    # By hand, with H1 at the plate's foot (column 1, row H): H12 is 99 000 µm away, A11 is
    # 90 000 x 63 000 = 109 860 µm and B12 99 000 x 54 000 = 112 770 µm: the farthest left
    # is B12, since A12 itself was passed over. Not H12, which a rule that took the plate's
    # corners would have given.
    assert [ref.well for ref in result.refs] == ["H1", "B12"]
    assert result.walls is not None
    assert [passed.well for passed in result.walls.passed_over] == ["A1", "A12"]
    assert result.assumed == (
        CHOSEN_LINE + "H1, B12",
        ORIENTATION_LINE,
        ESTIMATE_LAYOUT_LINE,
        "passed over: A1 (no wall on the +X side); A12 (no wall on the +X side)",
        NO_LIMITS_LINE,
        "2 of the 3 wells asked were measured: the bound of 4 wells tried was reached",
        TWO_WELLS,
    )
    assert result.residual_um is not None
    assert result.residual_um < 2.0
    assert result.a1_center_xy_um == pytest.approx(EXACT, abs=2.0)


def test_every_well_lost_ends_with_one_line_and_one_next_action_and_the_stage_stays_where_it_is(
    holder_stand: Stand, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    stand, camera, blanks = holder_stand(_sample())
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    stage = _stage_on(stand)
    blanks.everything = True

    with caplog.at_level(logging.INFO, logger=LOGGER):
        refused = _refusal(stand, run_doc)

    # Five wells tried (3 asked and 2 spare), in the order A1, A12, H1, H12, B1.
    assert refused.reason == (
        "no registration: 0 of 2 wells measured, 5 passed over: check that the light is "
        "on and the plate lies in its holder, then run again.\n"
        "Started where the holder puts each well and searched within 1600 µm of that; "
        "passed over: A1 (no wall on the +X side); A12 (no wall on the +X side); "
        "H1 (no wall on the +X side); H12 (no wall on the +X side); and 1 more. "
        "If it fails again, an expert registers the plate on the bench."
    )
    # Every move was a frame of a walk and no move came after the last well's: nothing
    # was put back (FM-88), and a WARNING says where the stage was left.
    assert stage.moves == camera.snaps == 5 * FULL_WALK
    last = camera.positions[-1]
    assert stage.targets[-1] == pytest.approx(last, abs=0.5)
    b1 = (EXACT[0], EXACT[1] - PITCH_UM)
    assert math.dist(last, b1) < 4800.0 + 1.0
    assert _here(stand) == pytest.approx(last, abs=0.1)
    warnings = [
        r.getMessage()
        for r in records_of(caplog, "smc")
        if r.levelno == logging.WARNING
    ]
    assert len(warnings) == 1
    assert warnings[0].startswith(
        "plate-walls stopped at B1's +X wall: the stage is left at ("
    )
    assert [
        r.levelno
        for r in caplog.records
        if r.name == LOGGER and r.levelno == logging.INFO
    ] == [logging.INFO] * 5


def test_a_failure_after_the_autofocus_was_switched_off_still_says_so(
    holder_stand: Stand, tmp_path: Path
) -> None:
    stand, camera, blanks = holder_stand(_sample())
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    af = _engaged(stand)
    blanks.everything = True

    refused = _refusal(stand, run_doc)

    assert refused.reason.endswith(AUTOFOCUS_LEFT_OFF)
    assert "disengage" in af.calls
    # A run that loses no well has the autofocus line first and the chosen line second.
    blanks.everything = False
    _engaged(stand)
    result = _result(_choose(stand, run_doc))
    assert result.assumed[0] == AUTOFOCUS_OFF_LINE
    assert result.assumed[1].startswith(CHOSEN_LINE)
    # ... and no focus by eye is recorded: the autofocus held Z.
    assert result.focus_z_um is None


# ------------------------------------------------------- what is never passed over


def test_a_stop_or_a_halt_in_a_well_is_never_a_well_passed_over(
    holder_stand: Stand, tmp_path: Path
) -> None:
    """FM-64: a stop, a halt, a move the layer refused and a frame of another shape end the run; no other well is tried."""
    # A stop asked at the second frame: `stopped`, nothing after the first well's walk.
    stop = threading.Event()
    armed: list[bool] = []  # the calibration comes first, on the same camera
    stand, camera, _ = holder_stand(
        _sample(), before=lambda snap: stop.set() if armed and snap == 2 else None
    )
    run_doc = tmp_path / "stop.json"
    _calibrate(stand, camera, run_doc)
    armed.append(True)

    record = _choose(stand, run_doc, stop=stop)

    assert record.status is StageStatus.stopped
    assert record.result is None
    assert camera.snaps == 2
    assert all(math.dist(p, _estimate("A1")) < 5000.0 for p in camera.positions)

    # A halt raised by the stage's fourth move passes unchanged.
    stand, camera, _ = holder_stand(_sample())
    run_doc = tmp_path / "halt.json"
    _calibrate(stand, camera, run_doc)
    stage = _stage_on(stand, raises={4: MicroscopeHaltedError()})
    with pytest.raises(MicroscopeHaltedError):
        _choose(stand, run_doc)
    assert _stored(run_doc).status is StageStatus.failed
    assert stage.moves == 4
    assert camera.snaps == 3

    # A move the layer refused ends the run as a plain error naming the well and the side.
    stand, camera, _ = holder_stand(_sample())
    run_doc = tmp_path / "refused.json"
    _calibrate(stand, camera, run_doc)
    stage = _stage_on(stand, raises={4: SafetyRefusedError("outside the soft limits")})
    refused = _refusal(stand, run_doc)
    assert type(refused) is PluginRunError
    # The plate is at the estimate, so each side takes two frames: the fourth move is the
    # centred frame of A1's +Y wall.
    assert refused.reason.startswith("A1's +Y wall: the move to (")
    assert "was refused: outside the soft limits" in refused.reason
    assert stage.moves == 4
    assert camera.snaps == 3

    # A frame of another shape ends it too: the camera's binning changed, not a well's wall.
    stand, camera, blanks = holder_stand(_sample())
    run_doc = tmp_path / "shape.json"
    _calibrate(stand, camera, run_doc)
    blanks.reshape_at = 3
    refused = _refusal(stand, run_doc)
    assert type(refused) is PluginRunError
    assert refused.reason == (
        "the frame has shape (10, 10), the calibration (384, 512): check the camera's "
        "binning and region"
    )
    assert camera.snaps == 3


@pytest.mark.parametrize("value", [math.nan, math.inf], ids=["nan", "inf"])
def test_a_frame_that_is_not_finite_is_not_a_reason_to_pass_a_well_over(
    holder_stand: Stand, tmp_path: Path, value: float
) -> None:
    """A camera that gives no numbers is the camera's, not the well's: the run ends, and no other well is tried (m3 §17.11 D3)."""
    stand, camera, blanks = holder_stand(_sample())
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    blanks.not_finite_at = 3
    blanks.not_finite_value = value

    # `_refusal` holds the type: a plain `PluginRunError`, never a `WellRefused`.
    refused = _refusal(stand, run_doc)

    # The plate is at the estimate, so each side takes two frames: the third is the
    # nominal frame of A1's +Y wall, after the +X wall's two.
    assert refused.reason == (
        "the camera's frame for A1's +Y wall has 1 of "
        f"{SHAPE[0] * SHAPE[1]} pixels that are not finite numbers (a float32 "
        "frame): give the camera a mode that returns numbers"
    )
    assert camera.snaps == 3
    assert all(math.dist(p, _estimate("A1")) < 5000.0 for p in camera.positions)


def test_a_run_folder_too_long_for_windows_is_refused_before_any_move_with_no_well_given(
    holder_stand: Stand, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The wells smc may try are the candidates: with no soft limits, all 96, and the longest name among them is a three-character one (m3 §17.11 D4)."""
    stand, camera, _ = holder_stand(_sample())
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    stage = _stage_on(stand)
    token_folder = tmp_path.resolve() / "plate-walls" / ("0" * 12)
    longest = len(str(temporary_path(token_folder / "H12_+X_walk7.tif")))
    monkeypatch.setattr(walls_loop, "ON_WINDOWS", True)
    monkeypatch.setattr(walls_loop, "MAX_PATH", longest)

    refused = _refusal(stand, run_doc)

    assert refused.reason == (
        f"a frame's path would reach {longest} characters while it is written, and "
        f"Windows takes {longest - 1} at most unless long paths are enabled (not "
        "assumed): move the run document to a shorter folder, or give "
        "save_frames=false, then run plate-walls again"
    )
    assert stage.moves == 0
    assert camera.snaps == 0
    assert not (tmp_path / "plate-walls").exists()


# ------------------------------------------------------------ the soft limits choose


def test_the_soft_limits_choose_the_wells_and_no_frame_leaves_them(
    holder_stand: Stand, tmp_path: Path
) -> None:
    """The candidates are the wells whose whole walk the stage can make: C3 to F10, 32 wells, and no frame is a move the layer refused (FM-142)."""
    limits = ((-45000.0, 45000.0), (-27000.0, 27000.0))
    stand, camera, blanks = holder_stand(_sample(), limits=limits)
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    camera.reset()

    result = _result(_choose(stand, run_doc))

    # By hand: a well keeps its walk when its centre ± 4 800 µm is inside the limits:
    # columns 3 to 10 (x from -31 500 to 31 500) and rows C to F (y from 13 500 to -13 500).
    # The corners C3, C10, F3 and F10 are equidistant from the centre: C3 first (plate's
    # order), F10 opposite, then C7 (36 000 µm from C3, 38 184 µm from F10; F6 ties, C7 first).
    assert [ref.well for ref in result.refs] == ["C3", "F10", "C7"]
    assert result.assumed == (
        CHOSEN_LINE + "C3, F10, C7",
        ORIENTATION_LINE,
        ESTIMATE_LAYOUT_LINE,
    )
    assert result.walls is not None
    assert result.walls.passed_over == ()
    for x, y in camera.positions:
        assert limits[0][0] <= x <= limits[0][1]
        assert limits[1][0] <= y <= limits[1][1]

    # With C3 passed over, the rule gives C10, F3 and C6 instead.
    blanks.lost = (("C3", "+X"),)
    run_doc = tmp_path / "second.json"
    _calibrate(stand, camera, run_doc)

    result = _result(_choose(stand, run_doc))

    assert [ref.well for ref in result.refs] == ["C10", "F3", "C6"]
    assert result.walls is not None
    assert [passed.well for passed in result.walls.passed_over] == ["C3"]


def test_fewer_than_two_wells_inside_the_travel_is_refused_before_any_move(
    holder_stand: Stand, tmp_path: Path
) -> None:
    stand, camera, _ = holder_stand(
        _sample(), limits=((-5000.0, 5000.0), (-5000.0, 5000.0))
    )
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    stage = _stage_on(stand)
    af = _engaged(stand)

    refused = _refusal(stand, run_doc)

    assert refused.reason == (
        "only 0 of the 96-well plate's wells keep their walls inside the stage's soft "
        "limits, and two are needed: give refs, or a smaller search_um"
    )
    assert stage.moves == 0
    assert camera.snaps == 0
    _left_on(af)


# ----------------------------------------------------------------- the refusals


def test_no_holder_refuses_before_any_move(holder_stand: Stand, tmp_path: Path) -> None:
    stand, camera, _ = holder_stand(_sample(), holder=None)
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    stage = _stage_on(stand)
    af = _engaged(stand)

    refused = _refusal(stand, run_doc)

    assert refused.reason == (
        "no wells given, and the profile has no [holder] plate_centre_xy_um to start "
        "from: give refs, or an expert adds the holder to the profile"
    )
    assert stage.moves == 0
    assert camera.snaps == 0
    _left_on(af)


def test_the_refusals_keep_their_order_with_no_refs(
    demo_microscope_dry: Microscope, fake_microscope: Microscope, tmp_path: Path
) -> None:
    """A dry run is refused before the holder is read, and square wells before both (m3 §33.6)."""
    # A dry run, on a stand with no holder: the dry run's refusal, not the holder's.
    run_doc = tmp_path / "dry.json"
    _seed(run_doc, demo_microscope_dry, dry_run=True)
    with pytest.raises(PluginRunError) as dry:
        run_plugin(PlateWallsPlugin(), demo_microscope_dry, PlateWallsParams(), run_doc)
    assert (
        dry.value.reason == "a dry run cannot image the walls; run it without --dry-run"
    )

    # Square wells, on a stand with no holder: the plate is judged before the holder.
    run_doc = tmp_path / "square.json"
    _seed(run_doc, fake_microscope)
    with pytest.raises(PluginRunError) as square:
        run_plugin(
            PlateWallsPlugin(),
            fake_microscope,
            PlateWallsParams(plate="384-well"),
            run_doc,
        )
    assert square.value.reason == walls_square_wells("384-well")


def test_the_walk_bound_counts_the_wells_that_may_be_tried(
    holder_stand: Stand, tmp_path: Path
) -> None:
    """FM-74: six wells asked and three spare is nine wells at 72 frames, 648 of the 600 allowed; two spare is 576."""
    stand, camera, _ = holder_stand(_sample())
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    stage = _stage_on(stand)

    refused = _refusal(stand, run_doc, wells_to_measure=6, spare_wells=3)

    # The two parameters that lower the count are named, with their values (m3 §33 D14).
    assert refused.reason == (
        "up to 648 frames: use a lower magnification or a smaller search_um, or lower "
        "wells_to_measure (6) or spare_wells (3)"
    )
    assert stage.moves == 0

    result = _result(_choose(stand, run_doc, wells_to_measure=6, spare_wells=2))

    assert result.walls is not None
    assert len(result.walls.wells) == 6
    assert result.walls.chosen is True


def test_the_walk_bound_with_refs_given_names_no_parameter_of_the_choice(
    holder_stand: Stand, tmp_path: Path
) -> None:
    """With ``refs`` the two parameters of the choice are ignored, so the refusal does not send the operator to lower them (m3 §33 D14): six wells at the search of 3 200 µm are 6 x 4 x 36 = 864 frames."""
    stand, camera, _ = holder_stand(_sample())
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    stage = _stage_on(stand)
    # Recorded where the plate puts them: the pair check of m3 §17.11 D2 comes before the
    # count, and refuses wells recorded at distances the plate cannot have.
    refs = tuple(
        WellRef(well=well, x_um=_estimate(well)[0], y_um=_estimate(well)[1])
        for well in ("A1", "A12", "H1", "H12", "D7", "B2")
    )

    refused = _refused(stand, run_doc, refs, search_um=3200.0)

    assert refused.reason == (
        "up to 864 frames: use a lower magnification or a smaller search_um"
    )
    assert stage.moves == 0


def test_refs_given_leave_the_old_behaviour_alone(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    """With refs, ``wells_to_measure`` and ``spare_wells`` are ignored, the record is what it was and one well is still refused."""
    stand, camera = _on_demo(demo_microscope_with_sample)
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)

    record = _run(stand, run_doc, _refs("A1", "H12"), wells_to_measure=6, spare_wells=3)

    result = _result(record)
    assert result.walls is not None
    assert result.walls.chosen is False
    assert [ref.well for ref in result.refs] == ["A1", "H12"]
    stored = _stored(run_doc).result
    assert stored is not None
    assert "chosen" not in stored["walls"]
    assert "passed_over" not in stored["walls"]
    assert result.assumed == (NO_LIMITS_LINE, TWO_WELLS, LAYOUT_LINE)

    refused = _refused(stand, run_doc, _refs("A1"))
    assert refused.reason == (
        "give at least two wells in refs, each with the stage position where it was "
        "centred by eye"
    )


def test_a_lost_wall_with_refs_given_is_the_plain_refusal_it_always_was(
    holder_stand: Stand, tmp_path: Path
) -> None:
    """The flag is the plugin's: with refs given a well is never passed over, and the shared loop raises the plain error the run document keeps as ``PluginRunError: ...``."""
    stand, camera, blanks = holder_stand(_sample())
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    blanks.everything = True
    refs = (
        WellRef(well="A1", x_um=EXACT[0], y_um=EXACT[1]),
        WellRef(well="H12", x_um=_estimate("H12")[0], y_um=_estimate("H12")[1]),
    )

    refused = _refused(stand, run_doc, refs)

    assert type(refused) is PluginRunError
    assert refused.reason.startswith("no wall found on A1's +X side in 17 frames")
    assert (_stored(run_doc).error or "").startswith("PluginRunError: ")
    # One well walked, the second never tried.
    assert camera.snaps == FULL_WALK


def test_a_residual_too_large_for_a_chosen_registration_names_refs(
    holder_stand: Stand, tmp_path: Path
) -> None:
    """Nobody recorded the wells, and smc chooses the same ones each run, so the fit's refusal names ``refs`` and neither "record it again" nor "run it again" (m3 §33 D12)."""
    stand, camera, _ = holder_stand(_sample())
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)

    refused = _refusal(stand, run_doc, max_residual_um=0.001)

    assert re.fullmatch(
        r"[A-H]\d+ is 0 µm from where the other wells put it \(bound 0\.001 µm\): "
        r"smc chooses the same wells each run: give refs centred by eye, or check the "
        r"plate type" + re.escape(LAYOUT_CLAUSE),
        refused.reason,
    )


def test_fewer_wells_than_asked_for_want_of_room_say_so(
    holder_stand: Stand, tmp_path: Path
) -> None:
    """Three asked, two candidates: E6 and E7 are the only wells whose walk the limits allow, and the line says that room, not the bound of tries, ended it."""
    # By hand: a well keeps its walk when its centre ± 4 800 µm is inside the limits. The
    # centres lie at x = -49 500 + 9 000 c and y = 31 500 - 9 000 r: x = -4 500 and 4 500
    # (columns 6 and 7) are inside ±9 400 with room; y = -4 500 (row E) is inside
    # (-9 300, 1 000) at its walls (-9 300 and 300), and y = 4 500 is not (9 300).
    limits = ((-9400.0, 9400.0), (-9300.0, 1000.0))
    stand, camera, _ = holder_stand(_sample(), limits=limits)
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)

    result = _result(_choose(stand, run_doc, wells_to_measure=3, spare_wells=2))

    assert [ref.well for ref in result.refs] == ["E6", "E7"]
    assert result.assumed == (
        CHOSEN_LINE + "E6, E7",
        ORIENTATION_LINE,
        ESTIMATE_LAYOUT_LINE,
        "2 of the 3 wells asked were measured: no other well keeps its walls inside the "
        "stage's soft limits",
        TWO_WELLS,
    )


def test_fewer_wells_than_asked_on_a_stage_with_no_limits_blame_the_plate(
    holder_stand: Stand, tmp_path: Path
) -> None:
    """m3 §33 D14: a 6-well with 6 asked and 1 spare has 6 wells to try for 7 tries; with no soft limits to blame, the line says the plate has no other well."""
    # The 6-well's grid is centred on the holder (the origin), so its A1 is where the holder
    # puts it: half its pitch of 39 120 µm from the origin on each axis, 1.5 columns and
    # 0.5 rows from it: (-39 120, 19 560).
    sample = PlateSample("6-well", (-39120.0, 19560.0), 0.0, seed=11)
    stand, camera, blanks = holder_stand(sample)
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    # Snap 2 is A1's +X wall in the frame centred on it: A1 is passed over.
    blanks.blank_snap = 2

    result = _result(
        _choose(
            stand,
            run_doc,
            plate="6-well",
            wells_to_measure=6,
            spare_wells=1,
            search_um=1000.0,
        )
    )

    assert result.walls is not None
    assert [(p.well, p.why) for p in result.walls.passed_over] == [
        ("A1", "wall lost on the +X side")
    ]
    assert [ref.well for ref in result.refs] == ["A3", "B1", "A2", "B2", "B3"]
    # Nothing to do with the soft limits: the stage names none, and says so in its own line.
    assert result.assumed[-1] == (
        "5 of the 6 wells asked were measured: the plate has no other well to try"
    )
    assert NO_LIMITS_LINE in result.assumed
    assert [line for line in result.assumed if "keeps its walls inside" in line] == []
    assert [line for line in result.assumed if "no other well keeps" in line] == []


def test_fewer_wells_than_asked_on_a_stage_whose_limits_cut_none_blame_the_plate(
    holder_stand: Stand, tmp_path: Path
) -> None:
    """m3 §33.12 D15: the run of the test above on a stage that names limits no well comes near; the plate has six wells for seven tries, and the limits did not end it."""
    sample = PlateSample("6-well", (-39120.0, 19560.0), 0.0, seed=11)
    stand, camera, blanks = holder_stand(
        sample, limits=((-200000.0, 200000.0), (-200000.0, 200000.0))
    )
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    blanks.blank_snap = 2

    result = _result(
        _choose(
            stand,
            run_doc,
            plate="6-well",
            wells_to_measure=6,
            spare_wells=1,
            search_um=1000.0,
        )
    )

    assert [ref.well for ref in result.refs] == ["A3", "B1", "A2", "B2", "B3"]
    # The stage names limits and they cut no well: the plate is to blame, not them.
    assert result.assumed[-1] == (
        "5 of the 6 wells asked were measured: the plate has no other well to try"
    )
    assert NO_LIMITS_LINE not in result.assumed
    assert [line for line in result.assumed if "no other well keeps" in line] == []


# ------------------------------------------- the holder, the other refusals, the bounds


@pytest.mark.parametrize(
    ("orientation", "estimates", "shift", "turn_deg"),
    [
        # By hand, the holder at (400, -325): the 96-well's grid centre is 49 500 and -31 500 µm
        # from A1, so A1 is estimated at (400 - 49 500, -325 + 31 500) = (-49 100, 31 175),
        # H12 at (-49 100 + 99 000, 31 175 - 63 000) = (49 900, -31 825) and A9 at
        # (-49 100 + 72 000, 31 175) = (22 900, 31 175).
        (
            "not-turned",
            {
                "A1": (-49100.0, 31175.0),
                "H12": (49900.0, -31825.0),
                "A9": (22900.0, 31175.0),
            },
            (150.0, -90.0),
            0.0,
        ),
        # Turned 180°, A1 is at the +X -Y corner, (400 + 49 500, -325 - 31 500) =
        # (49 900, -31 825); H12 is at the opposite corner, (-49 100, 31 175), and A9, eight
        # columns from A1 towards -X, at (49 900 - 72 000, -31 825) = (-22 100, -31 825).
        (
            "turned-180",
            {
                "A1": (49900.0, -31825.0),
                "H12": (-49100.0, 31175.0),
                "A9": (-22100.0, -31825.0),
            },
            (150.0, -90.0),
            180.0,
        ),
    ],
)
def test_the_wells_start_where_the_holder_off_the_origin_puts_them_either_way_round(
    holder_stand: Stand,
    tmp_path: Path,
    orientation: str,
    estimates: dict[str, tuple[float, float]],
    shift: tuple[float, float],
    turn_deg: float,
) -> None:
    """FM-73: with the holder off the origin and the plate turned, a swapped axis, a negated one or a dropped orientation sends the stage to the wrong wells."""
    a1 = (estimates["A1"][0] + shift[0], estimates["A1"][1] + shift[1])
    stand, camera, _ = holder_stand(_sample(a1, turn_deg), holder=(400.0, -325.0))
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)

    result = _result(_choose(stand, run_doc, orientation=orientation))

    # Worked out here: the wells' true centres are the estimates moved by the sample's shift.
    assert [ref.well for ref in result.refs] == ["A1", "H12", "A9"]
    assert result.walls is not None
    for fit in result.walls.wells:
        assert fit.recorded_xy_um == pytest.approx(estimates[fit.well], abs=1e-6)
        truth = (estimates[fit.well][0] + shift[0], estimates[fit.well][1] + shift[1])
        assert math.dist(fit.center_xy_um, truth) < 1.0
    assert result.orientation == orientation
    # The line names the orientation the run was told, whichever it is (§33 D10).
    assert result.assumed[1] == _orientation_line(orientation)
    assert result.a1_center_xy_um == pytest.approx(a1, abs=2.0)
    assert abs(abs(result.rotation_deg) - turn_deg) < 0.01
    assert result.residual_um is not None
    assert result.residual_um < 2.0


def test_a_stop_on_the_last_frame_of_the_last_well_is_a_stop_not_a_failed_registration(
    holder_stand: Stand, tmp_path: Path
) -> None:
    """FM-64: the walk checks the stop before each move; the failure's own raise checks it too."""
    stop = threading.Event()
    armed: list[bool] = []
    # Five wells tried, each 17 frames of its first side: the 85th snap is the last frame.
    stand, camera, blanks = holder_stand(
        _sample(),
        before=lambda snap: stop.set() if armed and snap == 5 * FULL_WALK else None,
    )
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    armed.append(True)
    blanks.everything = True

    record = _choose(stand, run_doc, stop=stop)

    assert camera.snaps == 5 * FULL_WALK
    assert record.status is StageStatus.stopped
    assert record.result is None


def test_a_wall_that_cannot_be_a_circle_is_passed_over_and_another_well_is_measured(
    holder_stand: Stand, tmp_path: Path
) -> None:
    """The refusal of the circle fit is a well's: A1's four walls are seen 90 µm out of place (the sibling's mechanism), and A12, H1 and A4 replace it."""
    sample = _sample()
    stand, camera, blanks = holder_stand(sample)
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    # A1 is at its estimate, so each side takes two frames and the centred one is snap 2, 4, 6
    # or 8: rendered 90 µm in from the wall, the X walls show 90 µm further out and the Y
    # walls 90 µm further in, four arcs and no circle. Every other frame is as it is.
    shifts = {2: (-90.0, 0.0), 4: (0.0, 90.0), 6: (90.0, 0.0), 8: (0.0, -90.0)}

    def oval(snap: int, frame: npt.NDArray[np.uint16]) -> npt.NDArray[Any]:
        if snap not in shifts:
            return frame
        x, y = camera.positions[-1]
        dx, dy = shifts[snap]
        return sample.render(
            x + dx,
            y + dy,
            0.0,
            shape=SHAPE,
            pixel_size_um=PIXEL_UM,
            camera_rotation_deg=CAMERA_DEG,
            mirrored=MIRRORED,
        )

    blanks.replace = oval

    result = _result(_choose(stand, run_doc))

    assert result.walls is not None
    assert [(p.well, p.why) for p in result.walls.passed_over] == [
        ("A1", "walls do not make a circle")
    ]
    assert [ref.well for ref in result.refs] == ["A12", "H1", "A4"]
    # A1 took its eight frames before the fit refused it: they are frames of the walk (§33 D14).
    assert camera.snaps == 32
    assert result.walls.frames == 32


def test_a_well_of_another_size_is_passed_over_and_named_in_the_failure(
    holder_stand: Stand, tmp_path: Path
) -> None:
    """The size check is a well's refusal: wells of 4.8 mm under a plate called a 96-well, 25 % under 6.4 mm, every one passed over."""
    narrow = PlateSample(
        useq.WellPlate(
            name="narrow-wells",
            rows=8,
            columns=12,
            well_spacing=(9.0, 9.0),
            well_size=(4.8, 4.8),
            circular_wells=True,
        ),
        EXACT,
        0.0,
        seed=11,
    )
    stand, camera, _ = holder_stand(narrow)
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)

    refused = _refusal(stand, run_doc)

    line_1, line_2 = refused.reason.split("\n")
    # Every well failed for its size, which is the plate's: the next action is the plate type,
    # not the light (m3 §33 D11). 6 400 µm is the 96-well's nominal well, twice its radius.
    assert line_1 == (
        "no registration: 0 of 2 wells measured, 5 passed over for a size off the "
        "96-well plate's 6400 µm: check the plate type, then run again."
    )
    assert line_2.startswith(
        "Started where the holder puts each well and searched within 1600 µm of that; "
        "passed over: A1 (measures 4800 µm across); A12 (measures 4800 µm across); "
        "H1 (measures 4800 µm across); H12 (measures 4800 µm across); and 1 more. "
    )


def test_the_size_failure_names_the_plate_it_was_given_and_that_plates_well(
    holder_stand: Stand, tmp_path: Path
) -> None:
    """The plate and the nominal well of line 1 are the run's own, not the 96-well's: a 48-well (11.1 mm wells, 13 mm pitch) under a sample whose wells are 8.0 mm across."""
    # By hand: the 48-well is 6 rows by 8 columns, its grid centred on the holder (the origin),
    # so A1 is 3.5 columns left and 2.5 rows above it: (-45 500, 32 500) µm. Its wall lies
    # 4 000 µm from a centre, 1 550 µm inside the nominal 5 550 µm and within a search of
    # 2 000 µm, so each well is measured, at 8 000 µm: 28 % under 11 100 µm.
    narrow = PlateSample(
        useq.WellPlate(
            name="narrow-48",
            rows=6,
            columns=8,
            well_spacing=(13.0, 13.0),
            well_size=(8.0, 8.0),
            circular_wells=True,
        ),
        (-45500.0, 32500.0),
        0.0,
        seed=11,
    )
    stand, camera, _ = holder_stand(narrow)
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)

    # Two wells asked and no spare: the two tries are all there is, and the walks are long.
    refused = _refusal(
        stand,
        run_doc,
        plate="48-well",
        search_um=2000.0,
        wells_to_measure=2,
        spare_wells=0,
    )

    first, second = refused.reason.split("\n")
    assert first == (
        "no registration: 0 of 2 wells measured, 2 passed over for a size off the "
        "48-well plate's 11100 µm: check the plate type, then run again."
    )
    assert "measures 8000 µm across" in second


def test_a_circle_that_does_not_hold_is_passed_over_and_named_in_the_failure(
    holder_stand: Stand, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The rms check is a well's refusal: a bound of 0.02 µm, which the well's own pixel noise is over (the sibling's mechanism), passes every well over."""
    stand, camera, _ = holder_stand(_sample())
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    monkeypatch.setattr("smc.plugins.plate_walls.loop.MAX_RMS_FRACTION", 0.02 / 3200)

    refused = _refusal(stand, run_doc)

    assert refused.reason.split("\n")[1].startswith(
        "Started where the holder puts each well and searched within 1600 µm of that; "
        "passed over: A1 (wall points off a circle); A12 (wall points off a circle); "
        "H1 (wall points off a circle); H12 (wall points off a circle); and 1 more. "
    )


def test_one_well_measured_of_five_tried_is_a_failure_that_names_the_four_passed_over(
    holder_stand: Stand, tmp_path: Path
) -> None:
    """One good well is not a registration: the failure counts it, and lists the four, with no `and more`."""
    stand, camera, blanks = holder_stand(_sample())
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    # The tries are A1, A12, H1, H12 (the four corners, in the plate's order) and then B1.
    blanks.lost = (("A1", "+X"), ("A12", "+X"), ("H1", "+X"), ("H12", "+X"))

    refused = _refusal(stand, run_doc)

    assert refused.reason == (
        "no registration: 1 of 2 wells measured, 4 passed over: check that the light is "
        "on and the plate lies in its holder, then run again.\n"
        "Started where the holder puts each well and searched within 1600 µm of that; "
        "passed over: A1 (no wall on the +X side); A12 (no wall on the +X side); "
        "H1 (no wall on the +X side); H12 (no wall on the +X side). "
        "If it fails again, an expert registers the plate on the bench."
    )


def test_one_well_inside_the_travel_is_refused_before_any_move(
    holder_stand: Stand, tmp_path: Path
) -> None:
    # By hand, as the test of the two wells: x = -4 500 keeps (-9 300, 300) inside (-9 400,
    # 400) and x = 4 500 does not (9 300); y = -4 500 keeps (-9 300, 300) inside (-9 300,
    # 1 000), at the edge, and the rows above and below do not: E6 alone.
    stand, camera, _ = holder_stand(
        _sample(), limits=((-9400.0, 400.0), (-9300.0, 1000.0))
    )
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    stage = _stage_on(stand)

    refused = _refusal(stand, run_doc)

    assert refused.reason == (
        "only 1 of the 96-well plate's wells keep their walls inside the stage's soft "
        "limits, and two are needed: give refs, or a smaller search_um"
    )
    assert stage.moves == 0


def test_the_wells_passed_over_are_listed_in_the_order_tried_and_the_progress_follows(
    holder_stand: Stand, tmp_path: Path
) -> None:
    """FM-209, FM-204: H12 is lost after one side and G12 after three, and each adds the sides it finished to the total; the wells keep the order they were tried in, which is not alphabetical."""
    stand, camera, blanks = holder_stand(_sample())
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    blanks.lost = (("H12", "+Y"), ("G12", "-Y"))
    progress: list[Progress] = []

    result = _result(_choose(stand, run_doc, on_progress=progress.append))

    # The tries: A1; H12 (the corner opposite; lost on +Y, after +X); G12 (the farthest from A1
    # once H12 is out, 112 770 µm; lost on -Y, after +X, +Y and -X); then H11, 109 860 µm from
    # A1, and A9, 65 523 µm from the nearer of A1 and H11, by hand.
    assert [ref.well for ref in result.refs] == ["A1", "H11", "A9"]
    assert result.walls is not None
    assert [(p.well, p.why) for p in result.walls.passed_over] == [
        ("H12", "no wall on the +Y side"),
        ("G12", "no wall on the -Y side"),
    ]
    assert result.assumed[3] == (
        "passed over: H12 (no wall on the +Y side); G12 (no wall on the -Y side)"
    )
    # A1's four sides, H12's one, G12's three, then two wells of four: sixteen sides, and
    # the total of twelve grows by one and by three when those wells are passed over.
    assert [(p.done, p.total) for p in progress] == [
        *[(i, 12) for i in range(1, 6)],
        *[(i, 13) for i in range(6, 9)],
        *[(i, 16) for i in range(9, 17)],
    ]


def test_the_wells_asked_beyond_the_candidates_end_the_progress_at_its_total(
    holder_stand: Stand, tmp_path: Path
) -> None:
    """With two candidates and three asked, the bar counts the two wells that can be measured and ends at 8 of 8 (FM-209)."""
    stand, camera, _ = holder_stand(
        _sample(), limits=((-9400.0, 9400.0), (-9300.0, 1000.0))
    )
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    progress: list[Progress] = []

    _result(_choose(stand, run_doc, wells_to_measure=3, on_progress=progress.append))

    assert [(p.done, p.total) for p in progress] == [(i, 8) for i in range(1, 9)]


# -------------------------------------------------------------------------- seams


def test_plate_check_reads_a_chosen_registration(
    holder_stand: Stand, tmp_path: Path
) -> None:
    """The seam with the next tool: plate-check reads the registration through ``walls.wells`` and measures A1 and H12, the pair farthest apart."""
    stand, camera, _ = holder_stand(_sample(_a1(), TURN_DEG))
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    _result(_choose(stand, run_doc))

    record = run_plugin(PlateCheckPlugin(), stand, PlateCheckParams(), run_doc)

    assert record.status is StageStatus.done, record.error
    assert record.result is not None
    check = PlateCheckResult.model_validate(record.result).check
    assert [well.well for well in check.wells] == ["A1", "H12"]
    assert check.worst_um < 2.0
    assert RunDocument.load(run_doc).stages["plate-check"].status is StageStatus.done


def test_a_well_refused_survives_a_worker_process() -> None:
    """The error is rebuilt through a function, as the layer's are: keyword-only arguments cannot be given by pickle."""
    refused = WellRefused(
        "plate-walls",
        "no wall found on A1's +X side",
        well="A1",
        why="no wall on the +X side",
        frames=37,
    )

    again = pickle.loads(pickle.dumps(refused))

    assert type(again) is WellRefused
    assert (again.plugin, again.reason) == (
        "plate-walls",
        "no wall found on A1's +X side",
    )
    assert (again.well, again.why) == ("A1", "no wall on the +X side")
    # The frames the well took survive too (m3 §33 D14); left out they are 0.
    assert again.frames == 37
    assert isinstance(again, PluginRunError)
    bare = pickle.loads(
        pickle.dumps(WellRefused("plate-walls", "x", well="B2", why="y"))
    )
    assert bare.frames == 0
