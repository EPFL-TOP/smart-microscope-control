"""The replay stand on the demo devices: a recorded run's frames at the positions they were taken at (#741).

The recording is the ``replay_set`` fixture: a 3 x 3 scan of well E7 that the demo-sample stand
wrote (``plate-registration``, ``scan-plan``, ``scan``, ``cells detector=blobs``), so what a replay
must give back is known to the byte: the frame files, and the cells counted on them. The stand is
opened from a profile as a tool opens it, so what these tests open is what ``smc ui plate -p
replay-<set>`` and ``smc run -p replay-<set>`` open (m1 §8, "The replay stand").
"""

from __future__ import annotations

import json
import logging
import re
import shutil
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import Any, cast

import numpy as np
import pytest
from pymmcore_plus import CMMCorePlus
from typer.testing import CliRunner

import smc.hardware.microscope as microscope_module
from smc.cli import app
from smc.data import Scan, load_scan
from smc.hardware.capabilities import Camera, ObjectiveTurret, XYStage, ZStage
from smc.hardware.core import close_core, open_core
from smc.hardware.errors import HardwareError, MicroscopeHaltedError, ProfileError
from smc.hardware.microscope import Microscope
from smc.hardware.profile import Profile
from smc.testing.fakes import FakeCore
from smc.testing.fixtures import REPLAY_SET_REFS
from smc.testing.replay_stand import ReplayCamera, label_turret, load_replay_set

pytestmark = pytest.mark.demo

runner = CliRunner(env={"COLUMNS": "200", "SMC_PROFILE": None, "SMC_PROFILES": None})

TEN = "Nikon 10X S Fluor"
FORTY = "Nikon 40X Plan Fluor ELWD"


@pytest.fixture(autouse=True)
def _restore_smc_logging() -> Iterator[None]:
    # The root callback of the CLI replaces the smc logger's handler and level.
    logger = logging.getLogger("smc")
    saved = (logger.level, list(logger.handlers), logger.propagate)
    yield
    logger.setLevel(saved[0])
    logger.handlers[:] = saved[1]
    logger.propagate = saved[2]


def _recording(replay_set: Path) -> Scan:
    return load_scan(replay_set)


def _copy_of_the_recording(replay_set: Path, tmp_path: Path, name: str) -> Path:
    """A copy of the recording's folder; the session-scoped one is never written into."""
    target = tmp_path / name
    shutil.copytree(replay_set.parent, target)
    return target / "run.json"


def _edit_the_scan(document: Path, edit: Callable[[dict[str, Any]], None]) -> None:
    """Rewrite a copy's ``scan`` record: ``edit`` gets the record's dict."""
    data = json.loads(document.read_text(encoding="utf-8"))
    edit(data["stages"]["scan"])
    document.write_text(json.dumps(data), encoding="utf-8")


def _profile_with_runs(
    replay_profile: Path, runs: Sequence[Path | str], tmp_path: Path, name: str = "p"
) -> Path:
    """The replay profile with other ``runs``, written next to the test's own files."""
    text = replay_profile.read_text(encoding="utf-8")
    listed = ", ".join(
        f'"{run.as_posix() if isinstance(run, Path) else run}"' for run in runs
    )
    changed = re.sub(r"^runs = .*$", f"runs = [{listed}]", text, flags=re.M)
    assert changed != text  # the line this helper changes is still there
    path = tmp_path / f"{name}.toml"
    path.write_text(changed, encoding="utf-8")
    return path


def _opened(profile: Path) -> Iterator[Microscope]:
    microscope = Microscope.open(profile)
    try:
        yield microscope
    finally:
        microscope.close()


def _at(microscope: Microscope, x_um: float, y_um: float) -> None:
    microscope.require(XYStage).move_to_um(x_um, y_um)


def test_the_profile_opens_a_stand_whose_camera_is_the_replay_camera(
    replay_microscope: Microscope,
) -> None:
    camera = replay_microscope.require(Camera)

    assert isinstance(camera, ReplayCamera)
    assert replay_microscope.profile.microscope.name == "replay-demo"
    # The frame's shape and pixel size are the recording's, never the demo's.
    assert camera.image_shape() == (512, 512)
    assert camera.pixel_size_um() == 1.0


def test_every_recorded_position_snaps_the_recorded_pixels(
    replay_set: Path, replay_microscope: Microscope
) -> None:
    scan = _recording(replay_set)
    camera = replay_microscope.require(Camera)

    for frame in scan.frames():
        _at(replay_microscope, frame.x_um, frame.y_um)
        snapped = camera.snap()
        recorded = scan.image(frame)
        assert snapped.dtype == recorded.dtype, frame.name
        assert np.array_equal(snapped, recorded), frame.name


def test_a_position_between_recorded_fields_is_cut_from_them(
    replay_set: Path, replay_microscope: Microscope
) -> None:
    scan = _recording(replay_set)
    centre = scan.frames()[4]
    camera = replay_microscope.require(Camera)
    # 7 µm to the right and 3 µm up: whole pixels at 1 µm each (the matrix is
    # (1, 0), (0, -1): +X is the image's right, +Y its top).
    _at(replay_microscope, centre.x_um + 7.0, centre.y_um + 3.0)

    snapped = camera.snap()

    recorded = scan.image(centre)
    # The request's pixel (row r, column c) is the centre frame's (r - 3, c + 7):
    # the 3 top rows and the 7 right columns come from the neighbours.
    assert np.array_equal(snapped[3:, :-7], recorded[:-3, 7:])
    assert not np.array_equal(snapped, recorded)


def test_a_replayed_chain_finds_the_recorded_cells_on_the_same_frames(
    replay_set: Path, replay_profile: Path, tmp_path: Path
) -> None:
    recorded = _recording(replay_set)
    document = tmp_path / "replayed.json"

    for stage, params in (
        ("plate-registration", [f"refs={REPLAY_SET_REFS}"]),
        ("scan-plan", ["wells=E7", "rows=3", "columns=3"]),
        ("scan", []),
        ("cells", ["detector=blobs"]),
    ):
        args = ["run", stage, "-p", str(replay_profile), "--run-doc", str(document)]
        for param in params:
            args += ["--param", param]
        result = runner.invoke(app, args)
        assert result.exit_code == 0, f"{stage}: {result.output}"

    replayed = load_scan(document)
    # The run document says it was a replay, at every stage (criterion 4).
    stages = json.loads(document.read_text(encoding="utf-8"))["stages"]
    assert {record["profile"] for record in stages.values()} == {"replay-demo"}
    # The same frames: every replayed file equals the recorded one, pixel by pixel.
    assert len(replayed.frames()) == len(recorded.frames()) == 9
    for new, old in zip(replayed.frames(), recorded.frames(), strict=True):
        assert np.array_equal(replayed.image(new), recorded.image(old)), new.name
        # The place the recording says each frame was taken, to the demo's rounding.
        assert (new.x_um, new.y_um) == pytest.approx((old.x_um, old.y_um), abs=0.5)
    # The same cells: the counts per well, and where they are in each frame.
    assert recorded.cells_result is not None
    assert replayed.cells_result is not None
    assert replayed.cells_result.counts == recorded.cells_result.counts
    assert sum(sum(c.values()) for c in replayed.cells_result.counts.values()) > 0
    assert recorded.cells is not None
    assert replayed.cells is not None
    assert [(c.frame, c.box_px) for c in replayed.cells] == [
        (c.frame, c.box_px) for c in recorded.cells
    ]


def test_the_turret_carries_the_recorded_objectives_with_the_first_in_place(
    replay_set: Path, replay_profile: Path, tmp_path: Path
) -> None:
    second = _copy_of_the_recording(replay_set, tmp_path, "second")
    _edit_the_scan(second, lambda scan: scan["result"].update(objective="Second 20x"))
    profile = _profile_with_runs(replay_profile, [replay_set, second], tmp_path)

    for microscope in _opened(profile):
        turret = microscope.require(ObjectiveTurret)
        camera = microscope.require(Camera)
        scan = _recording(replay_set)
        centre = scan.frames()[4]

        # The demo opens at position 1: the first recorded objective is in place
        # there, the next one follows it, and every other position is empty.
        assert turret.current() == TEN
        assert turret.labels() == [
            "Empty-0",
            TEN,
            "Second 20x",
            "Empty-3",
            "Empty-4",
            "Empty-5",
        ]
        # A turn to the second objective serves the second scan's frames.
        _at(microscope, centre.x_um, centre.y_um)
        turret.select("Second 20x", confirm=True)
        assert camera.image_shape() == (512, 512)
        assert np.array_equal(camera.snap(), scan.image(centre))


@pytest.mark.parametrize(
    "demo_label",
    [
        # Held by position 0, which is relabelled before position 1 takes it ...
        FORTY,
        # ... and by position 3, which is still holding it when position 1 does.
        "Nikon 20X Plan Fluor ELWD",
    ],
)
def test_a_recorded_objective_that_has_a_demo_label_is_relabelled_without_corrupting_the_map(
    replay_set: Path, replay_profile: Path, tmp_path: Path, demo_label: str
) -> None:
    # The first recorded objective carries a label the demo gives another
    # position, and the turret opens at position 1.
    first = _copy_of_the_recording(replay_set, tmp_path, "first")
    _edit_the_scan(first, lambda scan: scan["result"].update(objective=demo_label))
    profile = _profile_with_runs(replay_profile, [first, replay_set], tmp_path)

    for microscope in _opened(profile):
        turret = microscope.require(ObjectiveTurret)

        labels = turret.labels()
        assert labels == ["Empty-0", demo_label, TEN, "Empty-3", "Empty-4", "Empty-5"]
        assert turret.current() == demo_label
        assert len(set(labels)) == len(labels)
        # The core's own read, which is what a corrupted map breaks.
        assert list(microscope.core.getStateLabels("Objective")) == labels


class _Watching:
    """A core that reads the turret's whole label map after every label it is given."""

    def __init__(self, core: CMMCorePlus) -> None:
        self._core = core
        self.unreadable: list[tuple[int, str, str]] = []

    def __getattr__(self, name: str) -> Any:
        return getattr(self._core, name)

    def defineStateLabel(self, device: str, state: int, label: str) -> None:  # noqa: N802 (MMCore's name)
        self._core.defineStateLabel(device, state, label)
        try:
            self._core.getStateLabels(device)
        except Exception as exc:
            self.unreadable.append((state, label, str(exc)))


@pytest.mark.parametrize("demo_label", [FORTY, "Nikon 20X Plan Fluor ELWD"])
def test_the_turret_is_never_left_unreadable_while_it_is_relabelled(
    demo_label: str, mm_available: bool
) -> None:
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    # Giving a position a label that another one holds corrupts the map:
    # getStateLabels raises ("Cannot get position label at index 3") until the
    # other position is relabelled too (measured 2026-12-03), which the final map
    # does not show. The temporary labels keep every step whole, and the position
    # 3 of the demo still holds the 20X when the first objective takes it.
    core = open_core(None)
    try:
        watching = _Watching(core)

        label_turret(cast("CMMCorePlus", watching), [demo_label, TEN])

        assert watching.unreadable == []
        assert list(core.getStateLabels("Objective")) == [
            "Empty-0",
            demo_label,
            TEN,
            "Empty-3",
            "Empty-4",
            "Empty-5",
        ]
    finally:
        close_core(core)


def test_a_snap_off_the_recording_is_a_hardware_error_naming_the_wells(
    replay_microscope: Microscope,
) -> None:
    camera = replay_microscope.require(Camera)
    # The plastic at the plate's corner, which nobody recorded.
    _at(replay_microscope, -40000.0, 25000.0)

    with pytest.raises(HardwareError) as info:
        camera.snap()

    message = str(info.value)
    assert "E7" in message
    assert f"'{TEN}'" in message
    assert "pixels (100 %) were never recorded" in message


def test_a_snap_under_an_objective_not_recorded_names_the_recorded_ones(
    replay_set: Path, replay_microscope: Microscope
) -> None:
    centre = _recording(replay_set).frames()[4]
    _at(replay_microscope, centre.x_um, centre.y_um)
    replay_microscope.require(ObjectiveTurret).select("Empty-3", confirm=True)
    camera = replay_microscope.require(Camera)

    with pytest.raises(HardwareError) as info:
        camera.snap()

    assert "'Empty-3'" in str(info.value)
    assert f"'{TEN}'" in str(info.value)
    # Under an objective it holds nothing of, the camera is the stand's own: the
    # demo reads no pixel size under a label it has no preset for.
    assert camera.pixel_size_um() == 0.0


def test_a_snap_while_halted_is_refused(replay_microscope: Microscope) -> None:
    # The snap goes through the Executor: a replay that skipped it would return
    # a frame from a stopped stand.
    replay_microscope.stop()

    with pytest.raises(MicroscopeHaltedError):
        replay_microscope.require(Camera).snap()


def test_z_beyond_the_tolerance_blurs_and_within_it_does_not(
    replay_set: Path, replay_microscope: Microscope
) -> None:
    scan = _recording(replay_set)
    centre = scan.frames()[4]
    recorded = scan.image(centre)
    camera = replay_microscope.require(Camera)
    z = replay_microscope.require(ZStage)
    z_at_record = z.position_um()

    # Within the 10 um tolerance of the recorded Z, on either side: as recorded.
    for offset_um in (9.0, -9.0):
        z.move_to_um(z_at_record + offset_um)
        assert np.array_equal(camera.snap(), recorded), offset_um

    # 60 um away: sigma = (60 - 10) / 10 = 5 pixels, and the frame is softer.
    for offset_um in (60.0, -60.0):
        z.move_to_um(z_at_record + offset_um)
        blurred = camera.snap()
        assert blurred.dtype == recorded.dtype
        assert blurred.shape == recorded.shape
        assert float(blurred.astype(np.float64).var()) < 0.9 * float(
            recorded.astype(np.float64).var()
        ), offset_um
        # Blurring keeps the light: the mean moves by a fraction of a count.
        assert abs(float(blurred.mean()) - float(recorded.mean())) < 5.0


def test_load_refuses_two_scans_of_one_objective_with_different_matrices(
    replay_set: Path, replay_profile: Path, tmp_path: Path
) -> None:
    other = _copy_of_the_recording(replay_set, tmp_path, "other")

    def rescale(scan: dict[str, Any]) -> None:
        scan["result"]["matrix_um_per_px"][0][0] *= 1.01

    _edit_the_scan(other, rescale)
    profile = Profile.load(
        _profile_with_runs(replay_profile, [replay_set, other], tmp_path)
    )

    with pytest.raises(ProfileError) as info:
        load_replay_set(profile)

    message = str(info.value)
    assert replay_set.as_posix() in message
    assert other.as_posix() in message
    assert "different cameras" in message


def test_load_takes_two_scans_of_one_objective_with_the_same_matrix(
    replay_set: Path, replay_profile: Path, tmp_path: Path
) -> None:
    other = _copy_of_the_recording(replay_set, tmp_path, "other")
    profile = Profile.load(
        _profile_with_runs(replay_profile, [replay_set, other], tmp_path)
    )

    loaded = load_replay_set(profile)

    assert list(loaded.objectives) == [TEN]
    # In `runs` order, then each scan's: the 9 of the first, the 9 of the copy.
    assert len(loaded.objectives[TEN].frames) == 18
    assert loaded.objectives[TEN].wells == ("E7",)


def test_load_refuses_a_dry_run_scan_naming_the_run_as_typed(
    replay_set: Path, replay_profile: Path, tmp_path: Path
) -> None:
    dry = _copy_of_the_recording(replay_set, tmp_path, "dry")
    _edit_the_scan(dry, lambda scan: scan.update(dry_run=True))
    typed = dry.as_posix()
    profile = Profile.load(_profile_with_runs(replay_profile, [typed], tmp_path))

    with pytest.raises(ProfileError) as info:
        load_replay_set(profile)

    assert f"{typed!r}" in str(info.value)
    assert "dry run" in str(info.value)


def test_load_refuses_a_scan_with_no_objective(
    replay_set: Path, replay_profile: Path, tmp_path: Path
) -> None:
    blind = _copy_of_the_recording(replay_set, tmp_path, "blind")
    _edit_the_scan(blind, lambda scan: scan["result"].update(objective=None))
    profile = Profile.load(_profile_with_runs(replay_profile, [blind], tmp_path))

    with pytest.raises(ProfileError, match="records no objective"):
        load_replay_set(profile)


def test_a_missing_recording_is_refused_at_open_and_leaves_no_core(
    replay_profile: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    missing = "../nowhere/run.json"
    profile = _profile_with_runs(replay_profile, [missing], tmp_path)
    opened: list[Any] = []

    def spy(*args: Any, **kwargs: Any) -> Any:
        core = open_core(*args, **kwargs)
        opened.append(core)
        return core

    monkeypatch.setattr(microscope_module, "open_core", spy)

    with pytest.raises(ProfileError) as info:
        Microscope.open(profile)

    # The run as the profile types it, and the file the OS was asked for.
    assert f"{missing!r}" in str(info.value)
    assert "nowhere" in str(info.value)
    # One core was opened for it, and it was released: no device is loaded.
    assert len(opened) == 1
    assert set(opened[0].getLoadedDevices()) <= {"Core"}


def test_from_core_closes_the_core_it_was_given_when_the_recording_is_refused(
    replay_profile: Path, tmp_path: Path
) -> None:
    # `open` closes a core it opened when `from_core` raises, so this is the
    # direct caller's view: the facade owns the core from the call on, and the
    # caller never gets it back to close (m1 §8).
    profile = Profile.load(
        _profile_with_runs(replay_profile, ["../nowhere/run.json"], tmp_path)
    )
    core = open_core(None)

    with pytest.raises(ProfileError, match="nowhere"):
        Microscope.from_core(core, profile)

    assert set(core.getLoadedDevices()) <= {"Core"}


def test_from_core_closes_the_facade_when_the_camera_cannot_be_installed(
    replay_profile: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*args: Any, **kwargs: Any) -> Any:
        raise ProfileError("no camera to replace the pixels of")

    monkeypatch.setattr("smc.testing.replay_stand.install_replay", refuse)
    core = open_core(None)

    with pytest.raises(ProfileError, match="no camera to replace"):
        Microscope.from_core(core, Profile.load(replay_profile))

    # The facade existed (the turret was labelled, the roles resolved) and was closed.
    assert set(core.getLoadedDevices()) <= {"Core"}


def test_a_profile_pixel_size_that_disagrees_with_the_recording_is_refused(
    replay_profile: Path, tmp_path: Path
) -> None:
    text = replay_profile.read_text(encoding="utf-8")
    wrong = re.sub(
        r"^pixel_size_um = .*$",
        f'pixel_size_um = {{ "{TEN}" = 0.65 }}',
        text,
        flags=re.M,
    )
    assert wrong != text
    path = tmp_path / "wrong.toml"
    path.write_text(wrong, encoding="utf-8")

    with pytest.raises(ProfileError) as info:
        Microscope.open(path)

    message = str(info.value)
    assert f"'{TEN}'" in message
    assert "0.65" in message
    assert "1.0" in message


def test_a_frame_file_cut_short_is_a_hardware_error_naming_the_frame(
    replay_set: Path, replay_profile: Path, tmp_path: Path
) -> None:
    copy = _copy_of_the_recording(replay_set, tmp_path, "cut")
    scan = load_scan(copy)
    victim = scan.frames()[2]
    # A power cut leaves the start of the file and nothing after it.
    path = copy.parent / victim.file
    path.write_bytes(path.read_bytes()[:64])
    profile = _profile_with_runs(replay_profile, [copy], tmp_path)

    for microscope in _opened(profile):
        _at(microscope, victim.x_um, victim.y_um)
        with pytest.raises(HardwareError) as info:
            microscope.require(Camera).snap()

        assert victim.name in str(info.value)
        assert copy.as_posix() in str(info.value)


def test_a_replay_over_a_fake_core_is_refused(replay_profile: Path) -> None:
    profile = Profile.load(replay_profile)
    core = FakeCore.demo_like()

    # A FakeCore has no state labels to define: the stand runs on the demo devices.
    with pytest.raises(ProfileError, match="FakeCore"):
        Microscope.from_core(core, profile)  # type: ignore[arg-type]
