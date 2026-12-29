"""``well-objects`` on ``demo-zeiss``: the embryos of two whole wells proposed from their frames (timelapse §4.4, #1068).

``demo-zeiss``'s plate holds three dark embryo-sized discs a well (``scatter_embryos``). Two wells
are scanned whole at the 10x once (328 fields, about 11 s) and the plugin runs on that scan in
each test, on a copy of the run document beside the frames: the frames are 0.9 GB and a test
never copies them. The stand is not opened: the plugin reads frames and moves nothing, so
``Microscope.offline`` is what ``smc run well-objects --offline`` gives it.
"""

from __future__ import annotations

import math
import shutil
import threading
from pathlib import Path

import pytest

from smc.data import DatasetError, Scan
from smc.hardware import Microscope
from smc.hardware.profile import Profile
from smc.plugins import run_plugin
from smc.plugins.slots import ScanFrame, WellObjectsResult
from smc.plugins.well_objects.plugin import (
    DRY_RUN_NOTE,
    EMBRYO_DETECTION,
    WellObjectsParams,
    WellObjectsPlugin,
)
from smc.run import RunDocument, StageRecord, StageStatus, write_stage
from smc.testing.sample_stand import sample_of, scatter_embryos
from test_tool_contracts_demo import Stand, _registration, _smc_run

pytestmark = [
    pytest.mark.demo,
    # The detector's repeated detections are read from the process's memo (#1206).
    pytest.mark.usefixtures("contrast_memo"),
]

#: The embryos' centres are placed on the stage to this: 12 pixels of the picture at 8 um.
TOLERANCE_UM = 100.0


@pytest.fixture(scope="module")
def scanned(mm_available: bool, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The run document of B2 and B3 scanned whole at the 10x on demo-zeiss, a scan no test writes into."""
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    folder = tmp_path_factory.mktemp("well-objects")
    run_doc = folder / "run.json"
    stand = Stand.named("demo-zeiss")
    for tool, pairs in (
        ("camera-calibration", []),
        ("plate-registration", _registration(stand, folder)),
        ("scan-plan", ["wells=B2,B3", "coverage=1.0"]),
        ("scan", ["check_plate=false"]),
    ):
        ran = _smc_run(stand, run_doc, tool, pairs)
        assert ran.status(tool) is StageStatus.done, ran.output
    return run_doc


@pytest.fixture
def run_doc(scanned: Path, request: pytest.FixtureRequest) -> Path:
    """A copy of the scan's document in the scan's folder, so that its frames are found and no test shares a record."""
    name = "".join(c if c.isalnum() else "-" for c in request.node.name)[:60]
    copy = scanned.parent / f"run-{name}.json"
    shutil.copy(scanned, copy)
    return copy


def _offline() -> Microscope:
    return Microscope.offline(Profile.load(Stand.named("demo-zeiss").profile))


def _result(run_doc: Path) -> WellObjectsResult:
    record = RunDocument.load(run_doc).stages["well-objects"]
    assert record.status is StageStatus.done, record.error
    return WellObjectsResult.model_validate(record.result)


def _embryos_by_well() -> dict[str, list[tuple[float, float]]]:
    """Where ``scatter_embryos`` put the embryos of each well, by the sample's own ground truth."""
    profile = Profile.load(Stand.named("demo-zeiss").profile)
    assert profile.sample is not None
    sample = sample_of(profile.sample, mirrored=True)
    by_well: dict[str, list[tuple[float, float]]] = {}
    for blob in scatter_embryos(profile.sample, mirrored=True):
        well = sample.well_at(blob.x_um, blob.y_um)
        assert well is not None
        by_well.setdefault(well, []).append((blob.x_um, blob.y_um))
    return by_well


def test_well_objects_proposes_the_embryos_of_two_whole_wells_on_demo_zeiss(
    run_doc: Path,
) -> None:
    record = run_plugin(WellObjectsPlugin(), _offline(), WellObjectsParams(), run_doc)

    assert record.status is StageStatus.done, record.error
    result = _result(run_doc)
    assert sorted(result.wells) == ["B2", "B3"]
    assert result.notes == ()
    assert result.objective == "Fluar 10x/0.50"
    assert result.detector.name == "dark-objects"
    assert result.detector.params["min_contrast"] == EMBRYO_DETECTION["min_contrast"]
    truth = _embryos_by_well()
    for well in ("B2", "B3"):
        found = [(o.x_um, o.y_um) for o in result.objects if o.well == well]
        wanted = list(truth[well])
        assert len(found) == len(wanted) == 3
        # One to one: each embryo has a proposal within the tolerance, and no proposal serves two.
        for x_um, y_um in found:
            near = [
                (wx, wy)
                for wx, wy in wanted
                if math.hypot(x_um - wx, y_um - wy) <= TOLERANCE_UM
            ]
            assert len(near) == 1, (
                f"{well}: a proposal at ({x_um:.0f}, {y_um:.0f}) is no embryo"
            )
            wanted.remove(near[0])
        assert wanted == []
    # Deepest first inside a well, the wells in the scan's order.
    for well in ("B2", "B3"):
        depths = [o.depth for o in result.objects if o.well == well]
        assert depths == sorted(depths, reverse=True)
    assert [o.well for o in result.objects] == sorted(
        (o.well for o in result.objects), key=list(result.wells).index
    )
    # The record says what it rests on, and its params are the ones as typed.
    assert result.assumed
    stored = RunDocument.load(run_doc).stages["well-objects"]
    assert stored.params["max_per_well"] == 24
    assert stored.reads["scan"] is not None


def test_a_dry_run_reads_no_frame_and_says_so(run_doc: Path) -> None:
    dry = Microscope(
        None, Profile.load(Stand.named("demo-zeiss").profile), dry_run=True
    )

    record = run_plugin(WellObjectsPlugin(), dry, WellObjectsParams(), run_doc)

    assert record.status is StageStatus.done, record.error
    result = _result(run_doc)
    assert result.objects == ()
    assert result.notes == (DRY_RUN_NOTE,)
    assert record.dry_run is True


def test_a_frame_that_cannot_be_read_is_named_in_the_notes_and_the_others_still_count(
    run_doc: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_image = Scan.image
    missing: list[str] = []

    def image(self: Scan, frame: ScanFrame) -> object:
        if frame.well == "B2" and not missing:
            missing.append(frame.name)
            raise DatasetError(
                f"frame {frame.name} ({frame.file}): the file is missing"
            )
        return real_image(self, frame)

    monkeypatch.setattr(Scan, "image", image)

    record = run_plugin(WellObjectsPlugin(), _offline(), WellObjectsParams(), run_doc)

    assert record.status is StageStatus.done, record.error
    result = _result(run_doc)
    assert len(result.notes) == 1
    assert missing[0] in result.notes[0]
    assert "the file is missing" in result.notes[0]
    # One field of 144 is a hole the median fills: every embryo is still proposed.
    assert len(result.objects) == 6


def test_a_well_with_no_frame_read_is_in_the_result_with_no_object_and_says_so(
    run_doc: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_image = Scan.image

    def image(self: Scan, frame: ScanFrame) -> object:
        if frame.well == "B3":
            raise DatasetError(f"frame {frame.name}: gone")
        return real_image(self, frame)

    monkeypatch.setattr(Scan, "image", image)

    run_plugin(WellObjectsPlugin(), _offline(), WellObjectsParams(), run_doc)

    result = _result(run_doc)
    assert "B3" in result.wells
    assert "B3: no frame read: nothing proposed" in result.notes
    assert {o.well for o in result.objects} == {"B2"}


def test_a_stop_between_wells_ends_the_stage_stopped_with_no_result(
    run_doc: Path,
) -> None:
    stop = threading.Event()

    def after_the_first_well(progress: object) -> None:
        stop.set()

    record = run_plugin(
        WellObjectsPlugin(),
        _offline(),
        WellObjectsParams(),
        run_doc,
        stop=stop,
        on_progress=after_the_first_well,
    )

    assert record.status is StageStatus.stopped
    assert record.result is None
    assert (
        RunDocument.load(run_doc).stages["well-objects"].status is StageStatus.stopped
    )


def test_a_record_of_an_older_scan_is_unusable_after_a_new_scan(run_doc: Path) -> None:
    # FM-300: the proposal follows its scan. A scan made again leaves the record stale, so the
    # recipe's step runs it again and no mark is ever adopted from the objects of another scan.
    run_plugin(WellObjectsPlugin(), _offline(), WellObjectsParams(), run_doc)
    before = RunDocument.load(run_doc)
    assert before.unusable("well-objects", profile="demo-zeiss", dry_run=False) is None

    scan = before.stages["scan"]
    write_stage(
        run_doc,
        StageRecord.model_validate(scan.model_dump() | {"attempt": "a-newer-scan"}),
    )

    after = RunDocument.load(run_doc)
    reason = after.unusable("well-objects", profile="demo-zeiss", dry_run=False)
    assert reason is not None
    assert "read its inputs from an earlier run" in reason
