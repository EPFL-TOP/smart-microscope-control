"""pytest plugin: the demo, fake and hardware stands, and ``--profile`` (design §8).

``demo_microscope_with_sample`` is the demo stand with a camera whose frames
follow the stage (``smc.testing.synthetic``); the others give the stand as it
is.

Load it from a top-level ``conftest.py`` with
``pytest_plugins = ["smc.testing.fixtures"]``; a plugin's own repository
does the same. It imports pytest, a dev dependency, so ``smc.testing``
does not import it.

Two kinds of test use these fixtures (ADR-0005):

* **simulator tests** run on Micro-Manager's demo devices, everywhere,
  CI included. Without the adapters they *skip* locally, but *fail* when
  ``SMC_REQUIRE_MM=1`` (CI), so a broken install cannot hide behind a
  green run.
* **hardware tests** carry ``@pytest.mark.hardware`` and run only at a
  microscope: ``pytest -m hardware --profile <name>``.

``hardware_microscope`` refuses a test that is not marked ``hardware``
*before* it opens anything, so a default run, which deselects that marker,
can never reach a stand through a test that forgot it.
"""

from __future__ import annotations

import math
import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, cast

import numpy as np
import numpy.typing as npt
import pytest

from smc.hardware.backends.zeiss_mtb import session as mtb_session
from smc.hardware.capabilities import Camera
from smc.hardware.core import close_core, find_install, open_core
from smc.hardware.microscope import Microscope
from smc.hardware.profile import Profile
from smc.testing.fake_mtb import FakeMTB, fake_stand_config
from smc.testing.fakes import FakeCore
from smc.testing.synthetic import PlateSample, SampleCamera

if TYPE_CHECKING:
    from pymmcore_plus import CMMCorePlus

__all__ = [
    "demo_core",
    "demo_microscope",
    "demo_microscope_dry",
    "demo_microscope_with_sample",
    "demo_zeiss_microscope",
    "demo_zeiss_toml",
    "fake_core",
    "fake_microscope",
    "fake_mtb",
    "hardware_microscope",
    "mm_available",
    "open_zeiss_fake",
    "pytest_addoption",
    "replay_microscope",
    "replay_profile",
    "replay_set",
    "survey_microscope",
    "survey_profile",
    "survey_profile_text",
    "survey_set",
    "zeiss_fake_microscope",
]

#: Why a hardware test was skipped: it is the line a user sees at the stand.
NO_PROFILE = (
    "hardware tests need --profile <name>; run them only at the microscope (ADR-0005)"
)
#: The Zeiss profile the fake MTB stand opens (m4 §9.2).
ZEISS_PROFILE = "zeiss-observer7"
#: The Zeiss-like demo stand's profile: its Python devices over ``FakeMTB`` (m4 §9.3).
DEMO_ZEISS = "demo-zeiss"
#: The LED the fake Zeiss stand opens with (one of the Colibri's six).
ZEISS_FAKE_LED = "475nm"
#: Why a test that reaches for the stand without the marker fails.
NOT_MARKED = "hardware_microscope is only for tests marked @pytest.mark.hardware"


def pytest_addoption(parser: pytest.Parser) -> None:
    """Add ``--profile``: the stand hardware tests open, by name or path."""
    parser.addoption(
        "--profile",
        default=None,
        help="Microscope profile for hardware tests, a name or a path "
        "(e.g. nikon-ti2); `demo` rehearses on the simulator.",
    )


@pytest.fixture(scope="session")
def mm_available() -> bool:
    """Whether the Micro-Manager device adapters are installed.

    Fails the session's first user under ``SMC_REQUIRE_MM=1`` when they are
    not, so CI cannot skip its way to green.
    """
    available = find_install() is not None
    if not available and os.environ.get("SMC_REQUIRE_MM") == "1":
        pytest.fail(
            "SMC_REQUIRE_MM=1 but Micro-Manager adapters are missing — "
            "run `mmcore install --test-adapters`."
        )
    return available


def _need_mm(available: bool) -> None:
    if not available:
        pytest.skip("Micro-Manager demo adapters not installed")


@pytest.fixture
def demo_core(mm_available: bool) -> Iterator[CMMCorePlus]:
    """A fresh core loaded with the demo configuration, released afterwards."""
    _need_mm(mm_available)
    core = open_core(None)
    try:
        yield core
    finally:
        close_core(core)


def _opened(profile: Profile, *, dry_run: bool) -> Iterator[Microscope]:
    microscope = Microscope.open(profile, dry_run=dry_run)
    try:
        yield microscope
    finally:
        microscope.close()


@pytest.fixture
def demo_microscope(mm_available: bool) -> Iterator[Microscope]:
    """The demo stand, opened as a tool opens it, closed afterwards.

    ``Profile.demo()``, never ``"demo"``: ``Profile.load("demo")`` would pick
    up whatever ``demo.toml`` the working directory has.
    """
    _need_mm(mm_available)
    yield from _opened(Profile.demo(), dry_run=False)


@pytest.fixture
def demo_microscope_dry(mm_available: bool) -> Iterator[Microscope]:
    """The demo stand in dry-run: reads reach the devices, mutations are skipped."""
    _need_mm(mm_available)
    yield from _opened(Profile.demo(), dry_run=True)


class SampleMicroscopeFactory(Protocol):
    """What ``demo_microscope_with_sample`` gives a test: a function that returns the stand."""

    def __call__(
        self,
        sample: PlateSample | None = None,
        *,
        pixel_size_um: float | None = None,
        shape: tuple[int, int] | None = None,
        camera_rotation_deg: float = 0.0,
        mirrored: bool = False,
    ) -> Microscope: ...


@pytest.fixture
def demo_microscope_with_sample(
    demo_microscope: Microscope,
) -> SampleMicroscopeFactory:
    """A factory that puts a ``SampleCamera`` on the demo stand and returns the stand.

    The demo camera ignores the stage, so a test that needs frames that follow
    it asks for this instead. Call it once per test, with the sample to look
    at; the default is ``PlateSample()``, which puts A1's centre at the demo
    stage's origin. The frame shape and the pixel size are those of the camera
    the stand has *now*, read before it is replaced, unless the call gives its
    own. Calling it again replaces the sample camera.

    The sample camera bypasses the ``Executor`` (see ``SampleCamera``). On
    ``fake_microscope``, build the ``SampleCamera`` yourself.

    The returned function raises ``ValueError`` when the stand's camera reports
    no pixel size and the call gives none: a pixel size is measured or given,
    never guessed. Nothing is replaced in that case.
    """

    def make(
        sample: PlateSample | None = None,
        *,
        pixel_size_um: float | None = None,
        shape: tuple[int, int] | None = None,
        camera_rotation_deg: float = 0.0,
        mirrored: bool = False,
    ) -> Microscope:
        current = demo_microscope.require(Camera)
        if pixel_size_um is None:
            pixel_size_um = current.pixel_size_um()
            if not (math.isfinite(pixel_size_um) and pixel_size_um > 0.0):
                raise ValueError(
                    f"the stand's camera reports no pixel size ({pixel_size_um!r}), "
                    "so the sample camera cannot take it: give pixel_size_um=<um per pixel>"
                )
        camera = SampleCamera(
            demo_microscope,
            sample if sample is not None else PlateSample(),
            pixel_size_um=pixel_size_um,
            shape=current.image_shape() if shape is None else shape,
            camera_rotation_deg=camera_rotation_deg,
            mirrored=mirrored,
        )
        demo_microscope.override(Camera, camera)
        return demo_microscope

    return make


#: A1 and H12 of the centred 96-well plate: the corners the recording's registration is told.
REPLAY_SET_REFS = '[{"well":"A1","x_um":-49500,"y_um":31500},{"well":"H12","x_um":49500,"y_um":-31500}]'
#: The tables of ``demo-sample.toml`` a replay profile does not carry: the sample is what the
#: recording replaces, and the condenser it maps needs the demo condenser that ``[sample]`` loads.
_REPLAY_DROPS = ("sample", "condenser")


def _replay_demo_sample_toml() -> Path:
    """``profiles/demo-sample.toml`` of this checkout; the replay fixtures skip without it."""
    import smc

    path = Path(smc.__file__).resolve().parents[2] / "profiles" / "demo-sample.toml"
    if not path.is_file():
        pytest.skip(f"the replay fixtures read {path}, which is not here")
    return path


def _without_tables(text: str, names: tuple[str, ...]) -> str:
    """``text`` without the TOML tables ``names``: each from its header to the next table's."""
    kept: list[str] = []
    dropping = False
    for line in text.splitlines(keepends=True):
        if line.startswith("["):
            dropping = line.strip().rstrip("]").lstrip("[") in names
        if not dropping:
            kept.append(line)
    return "".join(kept)


@pytest.fixture(scope="session")
def replay_set(tmp_path_factory: pytest.TempPathFactory, mm_available: bool) -> Path:
    """The run document of a small recording made on the demo-sample stand, for the replay tests (m1 §8).

    Three fields by three of well E7 of the 96-well plate, with 400 cells per well, as
    ``plate-registration`` (the plate's two corners), ``scan-plan``, ``scan`` and ``cells
    detector=blobs`` wrote them through ``smc run`` in a temporary folder: a recording whose
    frames and counts are known to the byte, so that a replayed chain must give them back
    exactly. Session-scoped: no test may write into its folder (copy it first).
    """
    _need_mm(mm_available)
    import logging
    import re

    from typer.testing import CliRunner

    from smc.cli import app

    folder = tmp_path_factory.mktemp("replay-set")
    text = _replay_demo_sample_toml().read_text(encoding="utf-8")
    dense = re.sub(r"^cells_per_well = 40\b", "cells_per_well = 400", text, flags=re.M)
    assert dense != text  # the line this fixture changes is still there
    profile = folder / "demo-sample.toml"
    profile.write_text(dense, encoding="utf-8")
    document = folder / "run.json"
    runner = CliRunner(
        env={"COLUMNS": "200", "SMC_PROFILE": None, "SMC_PROFILES": None}
    )
    # The root callback of the CLI replaces the smc logger's handler and level.
    logger = logging.getLogger("smc")
    saved = (logger.level, list(logger.handlers), logger.propagate)
    try:
        for stage, params in (
            ("plate-registration", [f"refs={REPLAY_SET_REFS}"]),
            ("scan-plan", ["wells=E7", "rows=3", "columns=3"]),
            ("scan", []),
            ("cells", ["detector=blobs"]),
        ):
            args = ["run", stage, "-p", str(profile), "--run-doc", str(document)]
            for param in params:
                args += ["--param", param]
            result = runner.invoke(app, args)
            assert result.exit_code == 0, f"{stage}: {result.output}"
    finally:
        logger.setLevel(saved[0])
        logger.handlers[:] = saved[1]
        logger.propagate = saved[2]
    return document


def replay_profile_text(run: Path) -> str:
    """The text of a replay profile for the recording ``run``: ``demo-sample.toml`` without its sample, and a ``[replay]``.

    Named ``replay-demo``, so that a run document's profile says it was a replay. The
    recording's absolute path is written with forward slashes, which TOML takes as they are.
    ``[camera] pixel_size_um`` is the recording's own (the demo camera reads 1 µm per pixel where
    demo-sample's profile says 0.65): a replay refuses a profile whose size is not the recording's.
    Public so that a test with a recording of its own builds its replay stand the way
    ``replay_profile`` does (#777's two-well recording).
    """
    import re

    from smc.data import load_scan

    recorded = load_scan(run)
    text = _without_tables(
        _replay_demo_sample_toml().read_text(encoding="utf-8"), _REPLAY_DROPS
    )
    renamed = text.replace('name = "demo-sample"', 'name = "replay-demo"', 1)
    sized = re.sub(
        r"^pixel_size_um = .*$",
        f'pixel_size_um = {{ "{recorded.result.objective}" = {recorded.pixel_size_um!r} }}',
        renamed,
        count=1,
        flags=re.M,
    )
    # The two lines this function changes are still there.
    assert renamed != text
    assert sized != renamed
    return f'{sized}\n[replay]\nruns = ["{run.as_posix()}"]\n'


@pytest.fixture
def replay_profile(tmp_path: Path, replay_set: Path) -> Path:
    """A replay profile for ``replay_set`` (``replay_profile_text``), in the test's folder."""
    path = tmp_path / "replay-demo.toml"
    path.write_text(replay_profile_text(replay_set), encoding="utf-8")
    return path


@pytest.fixture
def replay_microscope(mm_available: bool, replay_profile: Path) -> Iterator[Microscope]:
    """The replay stand on ``replay_set``, opened as a tool opens it, its stage on the recording's centre field.

    The stage is moved to the fifth frame of the 3 x 3 grid, the centre one, so that a
    contract's moves of at most 60 µm stay on recorded pixels. The grid is 3 fields of 512 pixels
    at 1 µm per pixel, 460.8 µm apart (measured 2026-12-03), so they overlap and the recording is
    one block of 1 433.6 µm: a frame centred within 460 µm of the centre field's is covered whole.
    """
    _need_mm(mm_available)
    from smc.data import load_scan
    from smc.hardware.capabilities import XYStage

    microscope = Microscope.open(replay_profile)
    try:
        # The recording's own record of where its centre field was: a replay snaps it as recorded.
        centre = load_scan(microscope.profile.replay_runs()[0]).result.frames[4]
        microscope.require(XYStage).move_to_um(centre.x_um, centre.y_um)
        yield microscope
    finally:
        microscope.close()


# -- a synthetic survey: the replay of a probe's grid (m1 §8, "A survey as a source of frames", #865) --

#: B4's centre as the synthetic survey's plate registration is told it (a plate far from the origin).
SURVEY_B4_UM = (-7080.0, 3336.0)
#: The reference ``plate-registration`` takes for the survey's plate: one well, a seed.
SURVEY_REFS = '[{"well":"B4","x_um":-7080,"y_um":3336}]'
#: The synthetic survey's camera, none of the defaults (FM-289): 3.7 µm per pixel, turned 33.3
#: degrees, mirrored, on frames of 30 rows by 44 columns (not square, not the demo's 512).
SURVEY_PIXEL_SIZE_UM = 3.7
SURVEY_ROTATION_DEG = 33.3
SURVEY_MIRRORED = True
SURVEY_SHAPE_PX = (30, 44)
#: Not the Zeiss's ``Fluar 5x/0.25 M27``: a test that reads the shipped profile's numbers into
#: the synthetic one would be caught by the label.
SURVEY_OBJECTIVE = "Plan-Apochromat 7x/0.31 (synthetic)"
#: The grid's pitch in X and in Y, in µm. The frames are 163 µm wide upright (197 µm turned):
#: neighbours overlap by more than half, so a position between two frames is cut from them.
SURVEY_PITCH_UM = 60.0
#: Offsets of the grid's node ``(row 0, column 0)`` from B4's centre. Row 0 is at the top (+Y)
#: and a column is +X, as the probe files them. Chosen with the scan the demo test runs: see
#: ``tests/test_replay_survey_demo.py``.
SURVEY_ORIGIN_OFFSET_UM = (-60.0, 120.0)


def survey_scene(x_um: float, y_um: float) -> float:
    """A smooth plate with one landmark that is neither symmetric nor round, in grey levels.

    The background varies slowly (about 25 grey levels per µm at most), so that placing a
    frame to the nearest whole pixel costs little; the landmark is a long blob with a
    smaller one to its lower right, so that a mirror, a turn or a transposition of the
    camera puts it somewhere else. It lies at B4's centre ``SURVEY_B4_UM`` + (31, 22) µm.
    """
    landmark_x, landmark_y = SURVEY_B4_UM[0] + 31.0, SURVEY_B4_UM[1] + 22.0
    background = 20000.0 + 2500.0 * math.sin(x_um / 95.0 + 0.3) * math.cos(
        y_um / 80.0 - 0.2
    )
    main = 3000.0 * math.exp(
        -(((x_um - landmark_x) / 45.0) ** 2 + ((y_um - landmark_y) / 28.0) ** 2)
    )
    satellite = 2000.0 * math.exp(
        -(
            ((x_um - landmark_x - 50.0) / 22.0) ** 2
            + ((y_um - landmark_y + 30.0) / 22.0) ** 2
        )
    )
    return background + main + satellite


def render_survey_frame(
    matrix: tuple[tuple[float, float], tuple[float, float]],
    x_um: float,
    y_um: float,
    scene: Callable[[float, float], float] = survey_scene,
    shape_px: tuple[int, int] = SURVEY_SHAPE_PX,
) -> npt.NDArray[np.uint16]:
    """The scene as a camera of ``matrix`` at ``(x_um, y_um)`` images it: each pixel through ``stage_of_pixel``.

    A frame of ``shape_px`` (height, width; ``SURVEY_SHAPE_PX`` unless told) in ``uint16``, so
    that a transposed read, a mirror or a turn of the camera is a different array (FM-73).
    ``scene`` is ``survey_scene`` unless a test needs a texture that a phase correlation can
    hold on to, and ``shape_px`` is larger when it needs frames that correlate (a probe of a
    quarter of a 30 pixel side leaves too little of the frame to measure a shift on).
    """
    from smc.plugins.geometry import stage_of_pixel

    height, width = shape_px
    frame = np.zeros((height, width), dtype=np.uint16)
    for row in range(height):
        for col in range(width):
            x, y = stage_of_pixel(
                x_um, y_um, col, row, matrix=matrix, image_shape_px=shape_px
            )
            frame[row, col] = round(scene(x, y))
    return frame


def write_survey(
    folder: Path,
    *,
    pixel_size_um: float = SURVEY_PIXEL_SIZE_UM,
    rotation_deg: float = SURVEY_ROTATION_DEG,
    mirrored: bool = SURVEY_MIRRORED,
    scene: Callable[[float, float], float] = survey_scene,
    shape_px: tuple[int, int] = SURVEY_SHAPE_PX,
) -> Path:
    """Write the synthetic survey into ``folder`` as a probe would, and give its ``index.json``.

    16 frames in a 4 by 4 grid, ``SURVEY_PITCH_UM`` apart, of ``survey_scene`` imaged by a
    camera of the given numbers (``survey_matrix``); the defaults are the fixture's. The node
    ``(row 0, column 0)`` is at ``SURVEY_ORIGIN_OFFSET_UM`` from B4 at ``SURVEY_B4_UM``, row 0 at
    the top (+Y) and a column towards +X. The index is a list with the probe's keys; ``xy_um``
    lies 0.3 µm off ``target_um`` (the readback, as the Zeiss's lay to the nm) and ``z_um`` near
    4000, 2 µm from ``z_before_um``. Public so that a test whose survey needs another camera,
    another scene or other frames (``scene``, ``shape_px``) writes its own beside the session's.
    """
    import json

    import tifffile

    from smc.testing.replay_stand import survey_matrix

    folder.mkdir(parents=True, exist_ok=True)
    matrix = survey_matrix(pixel_size_um, rotation_deg, mirrored)
    records = []
    for row in range(4):
        for col in range(4):
            target_x = (
                SURVEY_B4_UM[0] + SURVEY_ORIGIN_OFFSET_UM[0] + SURVEY_PITCH_UM * col
            )
            target_y = (
                SURVEY_B4_UM[1] + SURVEY_ORIGIN_OFFSET_UM[1] - SURVEY_PITCH_UM * row
            )
            x_um, y_um = target_x + 0.3, target_y - 0.3
            frame = render_survey_frame(matrix, x_um, y_um, scene, shape_px)
            name = f"r{row:02d}_c{col:02d}.tif"
            tifffile.imwrite(folder / name, frame)
            records.append(
                {
                    "file": name,
                    "row": row,
                    "col": col,
                    "target_um": [target_x, target_y],
                    "xy_um": [x_um, y_um],
                    "z_before_um": 3998.0 + row + col,
                    "z_um": 4000.0 + row + col,
                    "exposure_ms": 20.0,
                    "objective": SURVEY_OBJECTIVE,
                    "move_s": 1.5,
                    "field_s": 2.1,
                    "mean": float(frame.mean()),
                }
            )
    index = folder / "index.json"
    index.write_text(json.dumps(records, indent=1), encoding="utf-8")
    return index


@pytest.fixture(scope="session")
def survey_set(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The ``index.json`` of a synthetic survey, written in the shape of a probe's: 16 frames of a scene.

    ``write_survey``'s grid with the fixture's camera (3.7 µm per pixel, turned 33.3 degrees,
    mirrored, on 30 by 44 frames), far from the stage origin, on an objective that is not the
    Zeiss's. No Micro-Manager is needed. Session-scoped: no test may write into its folder.

    **How it is laid for the scans of the tests** (``scan-plan wells=B4 rows=3 columns=3
    overlap=0.6314`` after a ``plate-registration`` of B4's centre, no calibration, so the plan
    rests on the camera's pixel size and an upright matrix): the field is 44 x 30 pixels at
    3.7 µm, 162.8 x 111.0 µm, and the plan's pitch is that times 1 - 0.6314, 60.0 x 40.9 µm.
    The nine fields lie at B4 + (-60, 0, 60) x (+40.9, 0, -40.9) µm. The survey's nodes are at
    B4 + (-60, 0, 60, 120) x (120, 60, 0, -60) µm:

    * the row y = 0 is on three nodes (x = -60, 0, 60): **3 fields on a recorded position**,
      0.42 µm from their frame's readback, inside the 1 µm match;
    * x = 0 and 60 at y = +-40.9 lie between two rows of nodes, inside the grid: **4 fields cut
      from recorded frames**;
    * x = -60 at y = +-40.9 are on the grid's left column: a turned frame centred between two
      nodes has corners that no frame covers, so **2 fields are refused** (the recording does
      not cover them).

    The plan visits the rows in serpentine, so the two refused fields are the first and the
    seventh of the nine and never follow one another: the scan's ``max_failed_in_row`` of 3
    is not reached.
    """
    return write_survey(tmp_path_factory.mktemp("survey-set"))


def survey_profile_text(
    index: Path,
    *,
    pixel_size_um: float = SURVEY_PIXEL_SIZE_UM,
    rotation_deg: float = SURVEY_ROTATION_DEG,
    mirrored: bool = SURVEY_MIRRORED,
    objective: str = SURVEY_OBJECTIVE,
    well: str = "B4",
) -> str:
    """The text of a replay profile for the survey ``index``: ``demo-sample.toml`` without its sample, and a ``[replay]`` with a ``[[replay.surveys]]``.

    Named ``replay-survey-demo``, so that a run document's profile says it was a replay of a
    survey. ``[camera] pixel_size_um`` names ``objective`` at the survey's own number: a replay
    refuses an entry that is not the recording's. The index is written with forward slashes,
    which TOML takes as they are. Public so that a test with a survey of its own builds its stand
    the way ``survey_profile`` does.
    """
    import re

    text = _without_tables(
        _replay_demo_sample_toml().read_text(encoding="utf-8"), _REPLAY_DROPS
    )
    renamed = text.replace('name = "demo-sample"', 'name = "replay-survey-demo"', 1)
    sized = re.sub(
        r"^pixel_size_um = .*$",
        f'pixel_size_um = {{ "{objective}" = {pixel_size_um!r} }}',
        renamed,
        count=1,
        flags=re.M,
    )
    # The two lines this function changes are still there.
    assert renamed != text
    assert sized != renamed
    return (
        f"{sized}\n[replay]\n\n[[replay.surveys]]\n"
        f"index = '{index.as_posix()}'\n"
        f'well = "{well}"\n'
        f"pixel_size_um = {pixel_size_um!r}\n"
        f"camera_rotation_deg = {rotation_deg!r}\n"
        f"mirrored = {str(mirrored).lower()}\n"
        'measured = "synthetic survey of smc.testing.fixtures: typed, not measured"\n'
    )


@pytest.fixture
def survey_profile(tmp_path: Path, survey_set: Path, mm_available: bool) -> Path:
    """A replay profile for ``survey_set`` (``survey_profile_text``), in the test's folder.

    Skipped without Micro-Manager's demo adapters, as ``replay_profile`` is through
    ``replay_set``: a replay profile is there to open a stand on the demo devices, and a
    test that opens one with no adapters must skip, not fail (FM-40). ``survey_set``
    itself needs none, so that the unit tests of a survey run anywhere.
    """
    _need_mm(mm_available)
    path = tmp_path / "replay-survey-demo.toml"
    path.write_text(survey_profile_text(survey_set), encoding="utf-8")
    return path


@pytest.fixture
def survey_microscope(mm_available: bool, survey_profile: Path) -> Iterator[Microscope]:
    """The replay stand on ``survey_set``, opened as a tool opens it, its stage on the survey's first frame.

    The stage is moved to the first record of the index, where a snap is the file's pixels.
    """
    _need_mm(mm_available)
    from smc.hardware.capabilities import XYStage
    from smc.testing.replay_survey import load_survey

    microscope = Microscope.open(survey_profile)
    try:
        first = load_survey(microscope.profile.replay_surveys()[0]).frames[0]
        microscope.require(XYStage).move_to_um(first.x_um, first.y_um)
        yield microscope
    finally:
        microscope.close()


@pytest.fixture
def fake_core() -> FakeCore:
    """``FakeCore.demo_like()``: the demo's devices, without Micro-Manager."""
    return FakeCore.demo_like()


@pytest.fixture
def fake_microscope(fake_core: FakeCore) -> Iterator[Microscope]:
    """The facade over ``fake_core`` with the demo profile, closed afterwards.

    Building it logs ``setTimeoutMs`` on the fake; clear ``fake_core.log``
    before asserting on it.
    """
    # The facade types its core as CMMCorePlus; the fake is structural.
    microscope = Microscope.from_core(cast("CMMCorePlus", fake_core), Profile.demo())
    try:
        yield microscope
    finally:
        microscope.close()


@pytest.fixture
def fake_mtb() -> FakeMTB:
    """The Observer 7's MTB in Python, for ``zeiss_fake_microscope`` (m4 §9.1)."""
    return FakeMTB()


@contextmanager
def open_zeiss_fake(
    fake: FakeMTB,
    tmp_path: Path,
    *,
    z_soft_limits_um: tuple[float, float] | None = None,
    dry_run: bool = False,
) -> Iterator[Microscope]:
    """The ``zeiss-observer7`` profile on ``fake``, opened as a tool opens it (m4 §9.2, §15.2 D8).

    The profile's own ``.cfg`` runs, without its PVCAM camera
    (``fake_stand_config``), inside ``session.use_api_factory``, so the stand
    needs neither pythonnet nor a Micro-Manager adapter and leaves no MTB
    session behind (FM-46). ``z_soft_limits_um``, when given, replaces the
    profile's ``[safety] z_soft_limits_um``. A test opens two processes in
    turn with it (``fake`` then ``fake.next_process()``); a second block
    nested inside the first is refused, as a second session is.
    """
    profile = Profile.load(ZEISS_PROFILE)
    cfg = profile.config_path()
    assert cfg is not None, f"{ZEISS_PROFILE} names no .cfg"
    stand_cfg = fake_stand_config(cfg, tmp_path)
    update: dict[str, object] = {
        "micromanager": profile.micromanager.model_copy(
            update={"config": str(stand_cfg)}
        )
    }
    if z_soft_limits_um is not None:
        update["safety"] = profile.safety.model_copy(
            update={"z_soft_limits_um": tuple(z_soft_limits_um)}
        )
    fake_profile = profile.model_copy(update=update)
    with mtb_session.use_api_factory(lambda: fake):
        microscope = Microscope.open(fake_profile, dry_run=dry_run)
        try:
            # The Colibri lights nothing until an LED is chosen (m4 §7.6), as
            # an operator does before imaging; the contracts open the shutter.
            microscope.core.setProperty("Colibri", "LED", ZEISS_FAKE_LED)
            yield microscope
        finally:
            microscope.close()


@pytest.fixture
def zeiss_fake_microscope(fake_mtb: FakeMTB, tmp_path: Path) -> Iterator[Microscope]:
    """The ``zeiss-observer7`` profile on ``FakeMTB``, opened as a tool opens it (m4 §9.2).

    ``open_zeiss_fake`` with the profile as it is. It has no camera. Its
    autofocus is Definite Focus 2 (``MMFocusStabilizer``, m4 §11.7), one shot
    at a time: it refuses ``engage()`` and a non-zero offset.
    """
    with open_zeiss_fake(fake_mtb, tmp_path) as microscope:
        yield microscope


def demo_zeiss_toml() -> Path:
    """``profiles/demo-zeiss.toml`` of this checkout; the Zeiss-like stand's fixtures skip without it.

    Found from the package, as ``_replay_demo_sample_toml`` finds its profile: a
    plugin's own repository, with ``smc`` installed from a wheel, has no
    ``profiles/`` folder, and its tests then skip instead of failing on a stand
    this repository ships.
    """
    import smc

    path = Path(smc.__file__).resolve().parents[2] / "profiles" / f"{DEMO_ZEISS}.toml"
    if not path.is_file():
        pytest.skip(f"the Zeiss-like demo fixtures read {path}, which is not here")
    return path


@pytest.fixture
def demo_zeiss_microscope(mm_available: bool) -> Iterator[Microscope]:
    """``profiles/demo-zeiss.toml`` opened as a tool opens it: the Zeiss's Python devices over ``FakeMTB``, the demo camera, a 24-well sample (m1 §8).

    ``Microscope.open`` serves the devices with a fake MTB and ``close()`` logs it
    out, so the stand leaves no MTB session behind (FM-46); only one of these, or
    of ``zeiss_fake_microscope``, can be open in a process (a second is refused
    with a ``CoreError`` that names the stand holding the session). Its
    autofocus is Definite Focus 2, one shot at a time (it refuses ``engage()``),
    and its camera renders the synthetic plate at the stage's position. The
    fake's knobs are not reachable from here: a test that needs them uses
    ``zeiss_fake_microscope``.
    """
    _need_mm(mm_available)
    yield from _opened(Profile.load(demo_zeiss_toml()), dry_run=False)


@pytest.fixture
def hardware_microscope(request: pytest.FixtureRequest) -> Iterator[Microscope]:
    """The stand ``--profile`` names, opened for a hardware test, closed afterwards.

    Checked in this order, before anything is opened: the test must be
    marked ``@pytest.mark.hardware`` (else it fails), and ``--profile`` must
    be given (else it skips). ``--profile demo`` rehearses on the simulator.
    """
    if request.node.get_closest_marker("hardware") is None:
        pytest.fail(NOT_MARKED)
    profile = cast("str | None", request.config.getoption("--profile"))
    if not profile:
        pytest.skip(NO_PROFILE)
    yield from _opened(Profile.load(profile), dry_run=False)
