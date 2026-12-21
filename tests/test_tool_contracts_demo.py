"""Every registered tool, run on each demo stand: the Nikon-shaped one and the Zeiss-shaped one (#867).

``demo-sample`` behaves like the Ti2-E (an autofocus that engages and holds, one light
source); ``demo-zeiss`` is the Zeiss's own Python devices over ``FakeMTB`` (a one-shot
autofocus, a Colibri that lights one LED chosen by wavelength, m1 §8). The tools were written
for the first kind, and #583 shows what that costs at the second: a tool that ends ``done``
here on both stands will end ``done`` there too, and one that does not is a finding before a
session at the stand.

The chain of the plate tools runs once per stand through ``smc run``, as an operator types it,
and each stage is read from the run document it wrote; every other tool runs on a copy of the
chain's folder (or of another tool's, when it needs what that one registered) with the smallest
parameters its own tests use. Every case ends ``done`` on both stands today but ``well-planes``
on ``demo-zeiss``, whose autofocus never locks (#926): a ``strict`` ``xfail`` naming its issue
(D7 of #867), so that the day the cause is fixed it turns red until the mark goes; never a
``skip``. What a tool says that is not
true of the stand is a test of its own: #583's, last. The cases are not ``wallclock``: none
asserts a duration.

The demo's stage moves at 10 mm/s, which a plate's walls would take minutes at: the stand a case
opens is hurried (``_hurry``), as the recipe's and the plate check's tests do.
"""

from __future__ import annotations

import json
import logging
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
import useq
from typer.testing import CliRunner

from smc.cli import app
from smc.hardware import Microscope
from smc.hardware.capabilities import Autofocus, ObjectiveTurret, XYStage
from smc.hardware.profile import Profile
from smc.plugins import discover, run_plugin
from smc.plugins.camera_calibration.plugin import (
    CameraCalibrationParams,
    CameraCalibrationPlugin,
)
from smc.plugins.slots import PlateResult, well_geometry
from smc.run import RunDocument, StageStatus
from smc.testing.sample_stand import sample_of, sample_refs

pytestmark = pytest.mark.demo

PROFILES = Path(__file__).resolve().parents[1] / "profiles"
#: The stands of the matrix: the Nikon-shaped demo and the Zeiss-shaped one.
STANDS = ("demo-sample", "demo-zeiss")


@dataclass(frozen=True)
class Stand:
    """What the cases need of a demo stand, read from its profile and never written here."""

    name: str
    profile: Path
    #: The ``[sample]``'s plate, a useq name, and the pitch of its wells in µm.
    plate: str
    pitch_um: float
    #: A1 and the two far corners of that plate, as ``plate-registration`` takes them.
    refs: str
    #: The recipe's two objectives (``[recipe]``): the map's, in place at open, and the scan's.
    map_objective: str
    scan_objective: str

    @classmethod
    def named(cls, name: str) -> Stand:
        path = PROFILES / f"{name}.toml"
        loaded = Profile.load(path)
        assert loaded.sample is not None, f"{name} images no sample"
        assert loaded.recipe.map_objective is not None
        assert loaded.recipe.scan_objective is not None
        spacing_mm, _ = useq.WellPlate.from_str(loaded.sample.plate).well_spacing
        # The wells where the stand draws them: demo-zeiss's rows run toward +Y (#1037).
        mirrored = loaded.holder.stage_mirrored is True
        refs = [
            ref.model_dump() for ref in sample_refs(loaded.sample, mirrored=mirrored)
        ]
        return cls(
            name=name,
            profile=path,
            plate=loaded.sample.plate,
            pitch_um=spacing_mm * 1000.0,
            refs=json.dumps(refs),
            map_objective=loaded.recipe.map_objective,
            scan_objective=loaded.recipe.scan_objective,
        )


#: The ``--param`` pairs of a run, from the stand and from the folder the run document is in.
ParamsOf = Callable[[Stand, Path], list[str]]


def _fixed(*pairs: str) -> ParamsOf:
    return lambda _stand, _folder: list(pairs)


def _for_the_plate(*pairs: str) -> ParamsOf:
    """``pairs`` with the stand's own plate: the tools default to the 96-well one."""
    return lambda stand, _folder: [f"plate={stand.plate}", *pairs]


def _registration(stand: Stand, _folder: Path) -> list[str]:
    return [f"plate={stand.plate}", f"refs={stand.refs}"]


def _survey(stand: Stand, _folder: Path) -> list[str]:
    # Half a pitch between points, where the default is a third: 103 s on demo-zeiss's 24 wells.
    return [
        f"plate={stand.plate}",
        f"plates={json.dumps([stand.plate])}",
        f"step_um={stand.pitch_um / 2}",
    ]


def _offsets(stand: Stand, folder: Path) -> list[str]:
    """The scan's objective measured against the registration's, with a calibration made with it in place."""
    # The plate was registered at the map's objective, the one in place at open: its offset from
    # itself is zero, and the tool refuses it as a target.
    doc = folder / "calibration-scan.json"
    _calibrate_at(stand, stand.scan_objective, doc)
    return [
        f"targets={json.dumps([stand.scan_objective])}",
        f"calibrations={json.dumps([str(doc)])}",
        "confirm_turns=true",
    ]


def _shift(stand: Stand, folder: Path) -> list[str]:
    """The shift between the map's objective and the scan's on one well, the scan's calibrated into a document of its own.

    The map's calibration is the run document's own: the plate was registered at the map's
    objective, the one in place at open.
    """
    doc = folder / "calibration-scan.json"
    _calibrate_at(stand, stand.scan_objective, doc)
    return [
        f"origin={stand.map_objective}",
        f"target={stand.scan_objective}",
        f"wells={json.dumps(['B2'])}",
        f"calibrations={json.dumps([str(doc)])}",
        "confirm_turns=true",
    ]


def _hurry(stand: Microscope) -> Microscope:
    """The demo's stage made fast: it moves at 10 mm/s, and a plate's walls would take minutes.

    The fake MTB of ``demo-zeiss`` moves at once and has no such stage, so it is left as it is.
    """
    if "XY" in stand.core.getLoadedDevices():
        stand.core.setProperty("XY", "Velocity", "100000")
    return stand


def _calibrate_at(stand: Stand, objective: str, run_doc: Path) -> None:
    """A ``camera-calibration`` into ``run_doc`` with ``objective`` in place."""
    with _hurry(Microscope.open(Profile.load(stand.profile))) as microscope:
        microscope.require(ObjectiveTurret).select(objective, confirm=True)
        record = run_plugin(
            CameraCalibrationPlugin(), microscope, CameraCalibrationParams(), run_doc
        )
    assert record.status is StageStatus.done, record.error


#: What the operator does at the stand before a tool runs: the stand opened for the run, and the
#: folder of its run document.
Before = Callable[[Microscope, Path], None]


def _locked_in_b2(microscope: Microscope, folder: Path) -> None:
    """The operator in B2, the autofocus locked on its cells: where ``well-planes`` starts (m5 §30.13).

    B2's centre is the registered plate's, read from the run document the case runs on. A stand
    whose autofocus never locks is left unlocked, so that the tool says so in its own words.
    """
    plate = PlateResult.model_validate(
        RunDocument.load(folder / "run.json").stages["plate-registration"].result
    )
    x_um, y_um = well_geometry(plate.to_plan(), "B2").center_um
    microscope.require(XYStage).move_to_um(x_um, y_um)
    autofocus = microscope.require(Autofocus)
    if autofocus.can_engage():
        autofocus.engage()


@dataclass(frozen=True)
class ToolCase:
    """How one tool is run.

    ``in_chain`` marks a tool of the chain, whose stage is read from the chain's run document
    instead of run again. ``beside`` names the tool whose folder the case runs in a copy of, for
    a tool that reads what that one registered; the default is the chain's, ended. ``before`` is
    what the operator does on the stand the run opens, before the tool runs. ``fails_on`` names
    a stand the tool does not end ``done`` on, with the issue and the cause (D7 of #867): a
    ``strict`` ``xfail``, never a ``skip``.
    """

    params: ParamsOf
    in_chain: bool = False
    beside: str | None = None
    before: Before | None = None
    fails_on: tuple[tuple[str, str], ...] = ()
    #: The run reads the chain's scan frames, which a copy leaves out by default (69 MB a copy).
    with_frames: bool = False


#: The chain, in the order an operator runs it: each stage reads the ones before it.
CHAIN = (
    "camera-calibration",
    "plate-registration",
    "scan-plan",
    "scan",
    "cells",
    "density",
    "route",
    "report",
    "nis-export",
)

#: One case per registered tool (``test_every_registered_tool_has_a_case``).
CASES: dict[str, ToolCase] = {
    "camera-calibration": ToolCase(_fixed(), in_chain=True),
    "plate-registration": ToolCase(_registration, in_chain=True),
    "scan-plan": ToolCase(_fixed("wells=B2", "rows=5", "columns=5"), in_chain=True),
    "scan": ToolCase(_fixed("check_plate=false"), in_chain=True),
    "cells": ToolCase(_fixed("detector=blobs"), in_chain=True),
    "density": ToolCase(_fixed(), in_chain=True),
    "route": ToolCase(_fixed(), in_chain=True),
    "report": ToolCase(_fixed(), in_chain=True),
    "nis-export": ToolCase(_fixed(), in_chain=True),
    # In a copy of the chain's folder, with no edit: it gives the route's proposal (m5 §36.2 D4).
    "fields-edit": ToolCase(_fixed(), beside="nis-export"),
    "goto-well": ToolCase(_fixed("well=B3")),
    "goto-point": ToolCase(_fixed("x_um=1500", "y_um=-2500", "z_um=12.5")),
    "timing": ToolCase(_fixed("repeats=1", "with_autofocus=true")),
    # One position, two time points of three planes, under the light as it stands: demo-zeiss
    # has no Channels.
    "timelapse": ToolCase(
        _fixed(
            'positions=[{"name": "p1", "x_um": 1500, "y_um": -2500, "z_um": 0}]',
            "time_points=2",
            "z_planes=3",
        )
    ),
    "stage-report": ToolCase(_fixed()),
    # Reads the frames of the chain's scan (its 5 x 5 fields of B2): the picture it proposes
    # objects on has gaps, and the tool ends done with whatever it finds.
    "well-objects": ToolCase(_fixed(), with_frames=True),
    "focus-on-cells": ToolCase(_fixed("range_um=4", "step_um=1")),
    "plate-orientation": ToolCase(_fixed("orientation=turned-180")),
    "plate-walls": ToolCase(_for_the_plate()),
    # What the check and the offsets compare is what plate-walls measured.
    "plate-check": ToolCase(_fixed(), beside="plate-walls"),
    "objective-offsets": ToolCase(_offsets, beside="plate-walls"),
    "objective-shift": ToolCase(_shift, beside="plate-walls"),
    "plate-finding": ToolCase(_survey),
    # One well: the reference's plane, read under the operator's lock in B2. Two wells end
    # asking the operator to confirm the second's (m5 §30.13 D61), which is not ``done``: the
    # recipe's walks answer that question (tests/test_recipe_demo.py).
    "well-planes": ToolCase(
        _fixed('wells=["B2"]'),
        before=_locked_in_b2,
        fails_on=(
            (
                "demo-zeiss",
                "#861: Definite Focus 2 holds focus one shot at a time and never locks, so "
                "no well's plane can be taken as an offset (m5 §30.13); the Zeiss's own "
                "recipe focuses each well by hand",
            ),
        ),
    ),
}


@dataclass(frozen=True)
class Ran:
    """One ``smc run`` of a tool: how it exited, what it printed, and the run document it wrote."""

    exit_code: int
    output: str
    run_doc: Path

    def status(self, tool: str) -> StageStatus | None:
        stages = RunDocument.load(self.run_doc).stages if self.run_doc.exists() else {}
        record = stages.get(tool)
        return None if record is None else record.status


def _smc_run(
    stand: Stand,
    run_doc: Path,
    tool: str,
    params: list[str],
    before: Before | None = None,
) -> Ran:
    """``smc run <tool> -p <profile> --run-doc <run_doc> --param ...``, through the CLI as typed.

    ``before`` acts on the stand the run opens, as the operator would before typing the command.
    """
    args = ["run", tool, "-p", str(stand.profile), "--run-doc", str(run_doc)]
    for pair in params:
        args += ["--param", pair]
    # The CLI's root callback replaces the smc logger's handlers and level (FM-46).
    logger = logging.getLogger("smc")
    level, handlers, propagate = logger.level, list(logger.handlers), logger.propagate
    open_stand = Microscope.open

    def hurried_open(cls: type[Microscope], *a: Any, **k: Any) -> Microscope:
        opened = _hurry(open_stand(*a, **k))
        if before is not None:
            before(opened, run_doc.parent)
        return opened

    try:
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(Microscope, "open", classmethod(hurried_open))
            result = CliRunner(env={"COLUMNS": "200", "SMC_PROFILE": None}).invoke(
                app, args
            )
    finally:
        logger.setLevel(level)
        logger.handlers[:] = handlers
        logger.propagate = propagate
    return Ran(result.exit_code, result.output, run_doc)


class Matrix:
    """Runs each tool of each stand once, whoever asks: the chain first, then the others in a copy of a folder."""

    def __init__(self, root: Path) -> None:
        self._root = root
        self._ran: dict[tuple[str, str], Ran] = {}

    def of(self, stand_name: str, tool: str) -> Ran:
        """The run of ``tool`` on the stand, made now if no test has asked for it before."""
        key = (stand_name, tool)
        if key not in self._ran:
            stand = Stand.named(stand_name)
            if CASES[tool].in_chain:
                self._run_the_chain(stand)
            else:
                self._ran[key] = self._run_in_a_copy(stand, tool)
        return self._ran[key]

    def _run_the_chain(self, stand: Stand) -> None:
        folder = self._root / f"{stand.name}-chain"
        folder.mkdir()
        for tool in CHAIN:
            self._ran[(stand.name, tool)] = _smc_run(
                stand, folder / "run.json", tool, CASES[tool].params(stand, folder)
            )

    def _run_in_a_copy(self, stand: Stand, tool: str) -> Ran:
        # A tool that reads a plate, a scan or a calibration finds it in a copy of a finished
        # folder, and none writes into a folder the others share.
        case = CASES[tool]
        source = self.of(stand.name, case.beside or CHAIN[0]).run_doc.parent
        folder = self._root / f"{stand.name}-{tool}"
        # Without the frames of the chain's scan (69 MB a copy on a 1200 x 1200 stand): no tool
        # of the cases reads them, and a copy is made per tool.
        shutil.copytree(
            source,
            folder,
            ignore=None if case.with_frames else shutil.ignore_patterns("scan"),
        )
        return _smc_run(
            stand, folder / "run.json", tool, case.params(stand, folder), case.before
        )


@pytest.fixture(scope="session")
def matrix(mm_available: bool, tmp_path_factory: pytest.TempPathFactory) -> Matrix:
    """The matrix's runs, made on demand and shared by every test of the worker (none may write into them)."""
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    return Matrix(tmp_path_factory.mktemp("tool-contracts"))


def test_every_registered_tool_has_a_case() -> None:
    # A tool added to the registry fails here until it has a case, and is then run on both stands.
    # Ours only: a plugin package of another distribution in the venv is not this change's (FM-191).
    ours = {
        name
        for name, entry in discover().plugins.items()
        if entry.distribution == "smart-microscope-control"
    }
    assert sorted(ours) == sorted(CASES)
    assert sorted(CHAIN) == sorted(t for t, case in CASES.items() if case.in_chain)


def _stand_and_tool() -> list[Any]:
    """Every (stand, tool) pair, a stand the case fails on marked a ``strict`` ``xfail``."""
    return [
        pytest.param(
            stand,
            tool,
            id=f"{stand}-{tool}",
            marks=[
                pytest.mark.xfail(strict=True, raises=AssertionError, reason=why)
                for failing, why in case.fails_on
                if failing == stand
            ],
        )
        for tool, case in CASES.items()
        for stand in STANDS
    ]


@pytest.mark.parametrize(("stand", "tool"), _stand_and_tool())
def test_the_tool_ends_done_on_each_demo_stand(
    stand: str, tool: str, matrix: Matrix
) -> None:
    ran = matrix.of(stand, tool)
    assert ran.exit_code == 0, ran.output
    assert ran.status(tool) is StageStatus.done, ran.output


#: The wells ``plate-walls`` chooses when it is given none: the corner A1, the opposite
#: corner, then the third well of the largest distance from both (the 96-well plate's A9 is
#: 7.6 pitches from the nearer, the 24-well plate's A5 3.2, each first of its ties in the
#: plate's order). Written here, and the recipe's walk expects the same (``Walk.chosen``).
CHOSEN = {"demo-sample": ["A1", "H12", "A9"], "demo-zeiss": ["A1", "D6", "A5"]}


@pytest.mark.parametrize("stand", STANDS)
def test_plate_walls_chooses_the_far_corners_and_a_third_well_on_each_demo_stand(
    stand: str, matrix: Matrix
) -> None:
    ran = matrix.of(stand, "plate-walls")

    result = RunDocument.load(ran.run_doc).stages["plate-walls"].result

    assert result is not None
    assert [ref["well"] for ref in result["refs"]] == CHOSEN[stand]


#: The layout each demo stand's [holder] says, and so the one each plate tool must fit and
#: write (m3 §35 D1, D11): demo-zeiss's rows run toward +Y, as the Zeiss's do.
LAYOUT = {"demo-sample": False, "demo-zeiss": True}


@pytest.mark.parametrize("stand", STANDS)
@pytest.mark.parametrize("tool", ["plate-registration", "plate-walls", "plate-finding"])
def test_each_plate_tool_fits_the_stands_layout_and_names_the_wells_where_they_are(
    stand: str, tool: str, matrix: Matrix
) -> None:
    """#1037's issue, end to end: the plate each tool writes puts every well where the stand draws it.

    On demo-zeiss a plate fitted with useq's layout puts one row right and every other row a
    whole pitch, 19 mm, off: each well of the 24 is read back from the written result and
    checked against the sample under the stage.
    """
    ran = matrix.of(stand, tool)
    plate = PlateResult.model_validate(_stage_result(ran, tool))
    loaded = Profile.load(PROFILES / f"{stand}.toml")
    assert loaded.sample is not None
    mirrored = LAYOUT[stand]
    assert loaded.holder.stage_mirrored is mirrored

    assert plate.mirrored is mirrored
    # Written only when it says something an older smc lacks (FM-107).
    assert ("mirrored" in _stage_result(ran, tool)) is mirrored
    sample = sample_of(loaded.sample, mirrored=mirrored)
    plan = plate.to_plan()
    names = useq.WellPlate.from_str(plate.plate).all_well_names
    for name in (str(n) for row in names for n in row):
        assert sample.well_at(*well_geometry(plan, name).center_um) == name, name


def _stage_result(ran: Ran, tool: str) -> dict[str, Any]:
    """The ``result`` of ``tool``'s stage in the run document ``ran`` wrote; the stage must be done."""
    assert ran.status(tool) is StageStatus.done, ran.output
    result = RunDocument.load(ran.run_doc).stages[tool].result
    assert result is not None
    return result


def test_timing_gives_no_reason_of_an_engaging_autofocus_on_a_one_shot_one(
    matrix: Matrix,
) -> None:
    # The case that caught #583 before the Zeiss stand did: timing runs to the end on
    # demo-zeiss (its case above passes), and it once said something that is not true of that
    # stand ("engaging drives Z", as if the autofocus engaged and held). A one-shot autofocus
    # holds no lock: nothing is timed or assumed of one (m4 §11.9).
    result = _stage_result(matrix.of("demo-zeiss", "timing"), "timing")
    engaging = [line for line in result["assumed"] if "engag" in line]
    assert engaging == []
    assert result["refocus_ms"] is None


def test_the_scan_plan_after_timing_charges_no_lock_on_demo_zeiss(
    matrix: Matrix, tmp_path: Path
) -> None:
    # Measured before the change (2026-12-09): ``estimate_s`` 1.05 against 0.25 and
    # ``(2 locks)`` in the text, two locks of the assumed 400 ms that Definite Focus 2 never makes.
    timed = matrix.of("demo-zeiss", "timing")
    folder = tmp_path / "scan-plan-after-timing"
    shutil.copytree(timed.run_doc.parent, folder)

    ran = _smc_run(
        Stand.named("demo-zeiss"),
        folder / "run.json",
        "scan-plan",
        ["wells=B2,B3", "rows=2", "columns=2"],
    )

    assert ran.exit_code == 0, ran.output
    result = _stage_result(ran, "scan-plan")
    assert result["estimate_s"] is not None
    assert result["estimate_s"] == pytest.approx(result["estimate_without_autofocus_s"])
    # The plan's second text of m3 §7.4 D5, whole (FM-45): no line speaks of a lock.
    estimates = [line for line in result["assumed"] if line.startswith("estimate:")]
    assert estimates == [
        "estimate: the timed moves and snaps; it leaves out each frame's write, a "
        "channel change, the cells, the report and the export"
    ]
    assert not any("lock" in line for line in result["assumed"])


def test_plate_finding_on_demo_zeiss_does_not_advise_a_lock(matrix: Matrix) -> None:
    # It once said "lock it on the sample before the scan" (#583): DF2 cannot, and the scan
    # never uses it. The survey says nothing of the autofocus there.
    result = _stage_result(matrix.of("demo-zeiss", "plate-finding"), "plate-finding")
    assert not any("lock it" in line for line in result["assumed"])
    assert not any("autofocus" in line for line in result["assumed"])


def test_well_planes_on_demo_zeiss_fails_for_its_one_shot_autofocus_and_moves_nothing(
    matrix: Matrix,
) -> None:
    # The xfail of its case above holds for this cause and no other: the tool refuses before
    # anything moves, in words that name what the stand cannot do (m5 §30.13, FM-30).
    ran = matrix.of("demo-zeiss", "well-planes")
    assert ran.status("well-planes") is StageStatus.failed, ran.output
    record = RunDocument.load(ran.run_doc).stages["well-planes"]
    assert record.error is not None
    assert "the autofocus holds focus one shot at a time" in record.error
    assert not (ran.run_doc.parent / "well-planes").exists()


def test_the_scan_on_demo_zeiss_records_no_focus_and_no_offset(matrix: Matrix) -> None:
    # The chain's scan, as an operator runs it: DF2 is off and holds no lock, so the frames say
    # ``none`` (the stand has no autofocus that holds a lock), not ``off`` as on demo-sample.
    result = _stage_result(matrix.of("demo-zeiss", "scan"), "scan")
    assert result["frames"]
    assert {frame["focus"] for frame in result["frames"]} == {"none"}
    assert {frame["pfs_offset"] for frame in result["frames"]} == {None}


def test_focus_on_cells_on_demo_zeiss_does_not_use_the_autofocus(
    matrix: Matrix,
) -> None:
    # Once ``off`` (DF2 reads not engaged), as if a lock could be taken again after the sweep.
    # It cannot: the sweep is made with no autofocus, and says so (m4 §11.9 D5).
    result = _stage_result(matrix.of("demo-zeiss", "focus-on-cells"), "focus-on-cells")
    assert result["autofocus"] == "none"
    assert result["pfs_offset"] is None


def test_scan_autofocus_required_is_refused_on_demo_zeiss_before_a_frame_is_taken(
    matrix: Matrix, tmp_path: Path
) -> None:
    # The scan the chain ran, again, in a copy of its folder with the one value that asks for a
    # lock: DF2 never gives one, so the run ends failed with what to do instead.
    chain = matrix.of("demo-zeiss", "scan-plan")
    folder = tmp_path / "scan-autofocus-required"
    shutil.copytree(chain.run_doc.parent, folder, ignore=shutil.ignore_patterns("scan"))

    ran = _smc_run(
        Stand.named("demo-zeiss"),
        folder / "run.json",
        "scan",
        ["check_plate=false", "autofocus=required"],
    )

    assert ran.exit_code != 0, ran.output
    assert ran.status("scan") is StageStatus.failed, ran.output
    record = RunDocument.load(ran.run_doc).stages["scan"]
    assert record.error is not None
    assert "holds focus one shot at a time: it never locks" in record.error
    assert "autofocus=if-engaged or autofocus=off" in record.error
    assert not (folder / "scan").exists()
