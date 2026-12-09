"""One scan of two recorded wells, replayed, gives one NIS list over both (#777, criterion 3).

The recording is this module's own: a 3 x 3 scan of wells E7 and E8 that the demo-sample stand
wrote through ``smc run`` (``plate-registration``, ``scan-plan``, ``scan``, ``cells
detector=blobs``), made the way ``replay_set`` makes its one-well recording. Session 7's plate 1
has no 40x frame of B5 and its 40x C5 lies on the plane above the glass (m3 §29.1), so the owner
chose a synthetic two-well recording for the criterion (2026-12-04); the next visit's recording
is tried there by hand (*Not verified*).

On the replay stand of that recording, a new run document runs the same registration and plan,
the scan, ``cells``, ``density``, ``route`` and ``nis-export``: one scan over both wells, so one
route and one list, whose stops lie in both wells, each at the Z of the nearest frame of its own
well (``route``'s rule, read in the code by #777's plan).
"""

from __future__ import annotations

import logging
import math
import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from typer.testing import CliRunner

from smc.cli import app
from smc.data import load_scan
from smc.plugins.nis_export.format import decode
from smc.plugins.slots import NisExportResult, RouteResult, ScanResult
from smc.run import RunDocument
from smc.testing.fixtures import REPLAY_SET_REFS, replay_profile_text

pytestmark = pytest.mark.demo

DEMO_SAMPLE = Path(__file__).resolve().parents[1] / "profiles" / "demo-sample.toml"
WELLS = ("E7", "E8")
PLAN = ["wells=E7,E8", "rows=3", "columns=3"]

runner = CliRunner(env={"COLUMNS": "200", "SMC_PROFILE": None, "SMC_PROFILES": None})


@pytest.fixture(autouse=True)
def _restore_smc_logging() -> Iterator[None]:
    # The root callback of the CLI replaces the smc logger's handler and level.
    logger = logging.getLogger("smc")
    saved = (logger.level, list(logger.handlers), logger.propagate)
    yield
    logger.setLevel(saved[0])
    logger.handlers[:] = saved[1]
    logger.propagate = saved[2]


def _run(profile: Path, document: Path, stage: str, params: list[str]) -> None:
    args = ["run", stage, "-p", str(profile), "--run-doc", str(document)]
    for param in params:
        args += ["--param", param]
    result = runner.invoke(app, args)
    assert result.exit_code == 0, f"{stage}: {result.output}"


@pytest.fixture(scope="module")
def two_wells(tmp_path_factory: pytest.TempPathFactory, mm_available: bool) -> Path:
    """The run document of a recording of E7 and E8, 3 x 3 fields each, 400 cells per well.

    Module-scoped: no test may write into its folder.
    """
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    folder = tmp_path_factory.mktemp("two-wells")
    text = DEMO_SAMPLE.read_text(encoding="utf-8")
    dense = re.sub(r"^cells_per_well = 40\b", "cells_per_well = 400", text, flags=re.M)
    assert dense != text  # the line this fixture changes is still there
    profile = folder / "demo-sample.toml"
    profile.write_text(dense, encoding="utf-8")
    document = folder / "run.json"
    logger = logging.getLogger("smc")
    saved = (logger.level, list(logger.handlers), logger.propagate)
    try:
        for stage, params in (
            ("plate-registration", [f"refs={REPLAY_SET_REFS}"]),
            ("scan-plan", PLAN),
            ("scan", []),
            ("cells", ["detector=blobs"]),
        ):
            _run(profile, document, stage, params)
    finally:
        logger.setLevel(saved[0])
        logger.handlers[:] = saved[1]
        logger.propagate = saved[2]
    return document


def test_the_chain_after_one_scan_of_two_recorded_wells_gives_one_nis_list_over_both(
    two_wells: Path, tmp_path: Path
) -> None:
    recorded = load_scan(two_wells)
    assert {frame.well for frame in recorded.frames()} == set(WELLS)
    profile = tmp_path / "replay-demo.toml"
    profile.write_text(replay_profile_text(two_wells), encoding="utf-8")
    document = tmp_path / "replayed.json"

    for stage, params in (
        ("plate-registration", [f"refs={REPLAY_SET_REFS}"]),
        ("scan-plan", PLAN),
        ("scan", []),
        ("cells", ["detector=blobs"]),
        ("density", []),
        ("route", []),
        ("nis-export", []),
    ):
        _run(profile, document, stage, params)

    doc = RunDocument.load(document)
    assert {record.profile for record in doc.stages.values()} == {"replay-demo"}
    scan = ScanResult.model_validate(doc.stages["scan"].result)
    assert {frame.well for frame in scan.frames} == set(WELLS)
    # One route over both wells.
    routed = RouteResult.model_validate(doc.stages["route"].result)
    stops = sorted(routed.positions, key=lambda stop: stop.order)
    assert {stop.well for stop in stops} == set(WELLS)
    # One list for NIS-Elements, one point per stop in the route's order, holding both wells.
    exported = NisExportResult.model_validate(doc.stages["nis-export"].result)
    points = decode((document.parent / exported.file).read_bytes())
    # A name is the list's position, then the route's name: unique across both wells (#919).
    assert [point.name for point in points] == [
        f"xy{place:03d}_{stop.name}" for place, stop in enumerate(stops, start=1)
    ]
    assert len({point.name for point in points}) == len(points)
    assert any(point.name.split("_")[1] == "E7" for point in points)
    assert any(point.name.split("_")[1] == "E8" for point in points)
    # Each stop at the Z of the nearest frame of its own well, as the scan recorded it.
    for point, stop in zip(points, stops, strict=True):
        own = [frame for frame in scan.frames if frame.well == stop.well]
        nearest = min(
            own, key=lambda f: math.hypot(f.x_um - stop.x_um, f.y_um - stop.y_um)
        )
        assert nearest.z_um is not None
        assert stop.z_um == nearest.z_um
        assert point.z_um == pytest.approx(nearest.z_um)
