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
import math
import re
import shutil
import weakref
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import Any, cast

import numpy as np
import pytest
import tifffile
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
from smc.testing import sample_stand
from smc.testing.fakes import FakeCore
from smc.testing.fixtures import REPLAY_SET_REFS
from smc.testing.replay_stand import ReplayCamera, label_turret, load_replay_set
from smc.testing.synthetic import gaussian_blur

pytestmark = [
    pytest.mark.demo,
    # The demo's XY travels at 100 000 mm/s, not its 10: no test sleeps on it (#1206).
    pytest.mark.usefixtures("fast_demo_xy"),
]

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
    replay_profile: Path,
    runs: Sequence[Path | str],
    tmp_path: Path,
    name: str = "p",
    extra: str = "",
) -> Path:
    """The replay profile with other ``runs`` (and ``extra`` lines of ``[replay]``), written next to the test's own files."""
    text = replay_profile.read_text(encoding="utf-8")
    listed = ", ".join(
        f'"{run.as_posix() if isinstance(run, Path) else run}"' for run in runs
    )
    replacement = f"runs = [{listed}]\n{extra}".rstrip("\n")
    # A function, so that a backslash in a typed run is not read as a group reference.
    changed = re.sub(r"^runs = .*$", lambda _: replacement, text, flags=re.M)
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

    assert f"'{typed}'" in str(info.value)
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
    assert f"'{missing}'" in str(info.value)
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


# -- Z: the recording's minus the origin, and the numbers of [replay] -----------------


def _at_a_real_z(scan: dict[str, Any]) -> None:
    """The nine frames at Z 4200.0, 4200.5, ... 4204.0 um, as a Ti2-E's are (the demo's own are 0)."""
    for index, frame in enumerate(scan["result"]["frames"]):
        frame["z_um"] = 4200.0 + 0.5 * index


def _a_recording_at_a_real_z(replay_set: Path, tmp_path: Path) -> Path:
    document = _copy_of_the_recording(replay_set, tmp_path, "z4200")
    _edit_the_scan(document, _at_a_real_z)
    return document


def test_the_origin_defaults_to_the_median_recorded_z(
    replay_set: Path, replay_profile: Path, tmp_path: Path
) -> None:
    document = _a_recording_at_a_real_z(replay_set, tmp_path)
    profile = Profile.load(_profile_with_runs(replay_profile, [document], tmp_path))

    loaded = load_replay_set(profile)

    # Nine frames from 4200.0 to 4204.0: the fifth, 4202.0.
    assert loaded.z_origin_um == 4202.0
    # And the demo's own recording, whose frames are all at 0, has 0.
    assert load_replay_set(Profile.load(replay_profile)).z_origin_um == 0.0


def test_the_demos_z_is_the_recordings_minus_its_origin(
    replay_set: Path, replay_profile: Path, tmp_path: Path
) -> None:
    document = _a_recording_at_a_real_z(replay_set, tmp_path)
    profile = _profile_with_runs(replay_profile, [document], tmp_path)
    scan = load_scan(document)

    for microscope in _opened(profile):
        camera = microscope.require(Camera)
        # The stand opens at the demo's Z of 0 um, the recording's median 4202 um: every
        # frame is within 2 um of its own plane, so every frame is as recorded. A sign
        # slip, or an origin of 0, puts them 4200 um from it and blurs them all.
        assert microscope.require(ZStage).position_um() == pytest.approx(0.0, abs=0.5)
        for frame in scan.frames():
            _at(microscope, frame.x_um, frame.y_um)
            assert np.array_equal(camera.snap(), scan.image(frame)), frame.name


def test_an_origin_in_the_profile_moves_the_plane_of_focus(
    replay_set: Path, replay_profile: Path, tmp_path: Path
) -> None:
    document = _a_recording_at_a_real_z(replay_set, tmp_path)
    profile = _profile_with_runs(
        replay_profile, [document], tmp_path, extra="z_origin_um = 4000.0"
    )
    scan = load_scan(document)
    centre = scan.frames()[4]  # at 4202 um: the demo's 202 um

    for microscope in _opened(profile):
        camera = microscope.require(Camera)
        z = microscope.require(ZStage)
        _at(microscope, centre.x_um, centre.y_um)
        # At the demo's 0 um the stage is 202 um from the plane: far out of focus.
        assert not np.array_equal(camera.snap(), scan.image(centre))
        z.move_to_um(202.0)
        assert np.array_equal(camera.snap(), scan.image(centre))


def test_a_tolerance_in_the_profile_sets_how_far_from_its_plane_a_frame_stays_sharp(
    replay_set: Path, replay_profile: Path, tmp_path: Path
) -> None:
    document = _a_recording_at_a_real_z(replay_set, tmp_path)
    profile = _profile_with_runs(
        replay_profile, [document], tmp_path, extra="z_tolerance_um = 2.0"
    )
    scan = load_scan(document)
    centre = scan.frames()[4]

    for microscope in _opened(profile):
        camera = microscope.require(Camera)
        z = microscope.require(ZStage)
        _at(microscope, centre.x_um, centre.y_um)
        z.move_to_um(1.0)  # within 2 um of the plane
        assert np.array_equal(camera.snap(), scan.image(centre))
        # 7 um: inside the default tolerance of 10 um and outside this one.
        z.move_to_um(7.0)
        assert not np.array_equal(camera.snap(), scan.image(centre))


def test_a_match_in_the_profile_sets_how_near_a_position_gets_the_recorded_frame(
    replay_set: Path, replay_profile: Path, tmp_path: Path
) -> None:
    profile = _profile_with_runs(
        replay_profile, [replay_set], tmp_path, extra="match_um = 5.0"
    )
    scan = _recording(replay_set)
    centre = scan.frames()[4]

    for microscope in _opened(profile):
        _at(microscope, centre.x_um + 3.0, centre.y_um)
        # 3 um from the recorded position, inside 5 um: the frame as it was recorded.
        # (With the default 1 um it would be cut from its neighbours, 3 pixels over.)
        assert np.array_equal(microscope.require(Camera).snap(), scan.image(centre))


def _like_the_sample(frame: Any, sigma_px: float) -> Any:
    """What the synthetic sample's blur makes of ``frame``: padded by ``4 sigma`` with reflection, rounded."""
    pad = math.ceil(4.0 * sigma_px)
    padded = np.pad(frame.astype(np.float64), pad, mode="reflect")
    blurred = gaussian_blur(padded, sigma_px)[pad:-pad, pad:-pad]
    return np.rint(np.clip(blurred, 0.0, 65535.0)).astype(frame.dtype)


@pytest.mark.parametrize(
    ("z_um", "sigma_px"),
    [
        # 30 um from the plane, 0 um of tolerance: 30 / 10 = 3 pixels.
        (130.0, 3.0),
        # 349 um from it: 34.9 pixels, which the sample's cap holds to 32.
        (-249.0, 32.0),
    ],
)
def test_the_blur_is_the_synthetic_samples_rule_on_the_excess(
    replay_set: Path,
    replay_profile: Path,
    tmp_path: Path,
    z_um: float,
    sigma_px: float,
) -> None:
    profile = _profile_with_runs(
        replay_profile,
        [replay_set],
        tmp_path,
        extra="z_origin_um = -100.0\nz_tolerance_um = 0.0",
    )
    scan = _recording(replay_set)
    centre = scan.frames()[4]  # at 0 um: the demo's 100 um, with that origin

    for microscope in _opened(profile):
        _at(microscope, centre.x_um, centre.y_um)
        microscope.require(ZStage).move_to_um(z_um)

        snapped = microscope.require(Camera).snap()

        assert snapped.dtype == np.uint16
        assert np.array_equal(snapped, _like_the_sample(scan.image(centre), sigma_px))


# -- the recording's own shape and pixel size ----------------------------------------


def _cropped_to_480_by_400(document: Path) -> None:
    """Every frame of a copy cropped to 480 rows by 400 columns, and its scan record to match, at 0.9 um."""
    data = json.loads(document.read_text(encoding="utf-8"))
    result = data["stages"]["scan"]["result"]
    for frame in result["frames"]:
        path = document.parent / frame["file"]
        tifffile.imwrite(path, tifffile.imread(path)[:480, :400])
    result["image_shape_px"] = [480, 400]
    result["pixel_size_um"] = 0.9
    result["matrix_um_per_px"] = [[0.9, 0.0], [0.0, -0.9]]
    document.write_text(json.dumps(data), encoding="utf-8")


def test_the_camera_has_the_recordings_shape_and_pixel_size_not_the_demos(
    replay_set: Path, replay_profile: Path, tmp_path: Path
) -> None:
    # The demo camera is 512 x 512 at 1.0 um: a recording of another camera is the only way
    # to tell its answers from the demo's (FM-73).
    document = _copy_of_the_recording(replay_set, tmp_path, "cropped")
    _cropped_to_480_by_400(document)
    profile = _profile_with_runs(replay_profile, [document], tmp_path)
    text = profile.read_text(encoding="utf-8")
    # 0.9004 um is within 0.1 % of the recorded 0.9: accepted, and the recording's is served.
    sized = re.sub(
        r"^pixel_size_um = .*$",
        f'pixel_size_um = {{ "{TEN}" = 0.9004 }}',
        text,
        flags=re.M,
    )
    assert sized != text
    profile.write_text(sized, encoding="utf-8")
    scan = load_scan(document)
    frame = scan.frames()[4]

    for microscope in _opened(profile):
        camera = microscope.require(Camera)
        _at(microscope, frame.x_um, frame.y_um)

        snapped = camera.snap()

        assert camera.image_shape() == (480, 400)
        assert camera.pixel_size_um() == 0.9
        assert snapped.shape == camera.image_shape()
        assert np.array_equal(snapped, scan.image(frame))


def test_load_takes_two_scans_of_one_objective_whose_matrices_differ_within_the_tolerance(
    replay_set: Path, replay_profile: Path, tmp_path: Path
) -> None:
    other = _copy_of_the_recording(replay_set, tmp_path, "drift")

    def drift(scan: dict[str, Any]) -> None:
        scan["result"]["matrix_um_per_px"][0][0] *= 1.0001

    _edit_the_scan(other, drift)
    profile = Profile.load(
        _profile_with_runs(replay_profile, [replay_set, other], tmp_path)
    )

    assert len(load_replay_set(profile).objectives[TEN].frames) == 18


# -- the refusals of load_replay_set, one each -----------------------------------------


def test_load_refuses_a_frame_at_infinity_naming_the_run(
    replay_set: Path, replay_profile: Path, tmp_path: Path
) -> None:
    # The run document refuses a literal NaN, but `1e999` is a number to JSON and an
    # infinity to Python: a frame at infinity is nearer to nothing (FM-32).
    broken = _copy_of_the_recording(replay_set, tmp_path, "infinite")
    _edit_the_scan(
        broken, lambda scan: scan["result"]["frames"][0].update(x_um=123456789.5)
    )
    text = broken.read_text(encoding="utf-8")
    assert text.count("123456789.5") == 1
    broken.write_text(text.replace("123456789.5", "1e999"), encoding="utf-8")
    profile = Profile.load(_profile_with_runs(replay_profile, [broken], tmp_path))

    with pytest.raises(ProfileError, match="Input should be a finite number"):
        load_replay_set(profile)


def test_load_refuses_two_scans_of_one_objective_with_different_frame_shapes(
    replay_set: Path, replay_profile: Path, tmp_path: Path
) -> None:
    other = _copy_of_the_recording(replay_set, tmp_path, "shape")
    _edit_the_scan(other, lambda scan: scan["result"].update(image_shape_px=[512, 511]))
    profile = Profile.load(
        _profile_with_runs(replay_profile, [replay_set, other], tmp_path)
    )

    with pytest.raises(ProfileError, match="different cameras"):
        load_replay_set(profile)


def test_load_refuses_a_scan_with_no_frame(
    replay_set: Path, replay_profile: Path, tmp_path: Path
) -> None:
    empty = _copy_of_the_recording(replay_set, tmp_path, "empty")
    _edit_the_scan(empty, lambda scan: scan["result"].update(frames=[]))
    profile = Profile.load(_profile_with_runs(replay_profile, [empty], tmp_path))

    with pytest.raises(ProfileError, match="no frame"):
        load_replay_set(profile)


def test_load_refuses_more_objectives_than_the_turret_has_positions(
    replay_set: Path, replay_profile: Path, tmp_path: Path
) -> None:
    runs = [replay_set]
    for number in range(6):
        copy = _copy_of_the_recording(replay_set, tmp_path, f"objective{number}")
        _edit_the_scan(
            copy,
            lambda scan, number=number: scan["result"].update(  # type: ignore[misc]
                objective=f"Objective {number}"
            ),
        )
        runs.append(copy)
    profile = _profile_with_runs(replay_profile, runs, tmp_path)

    # Seven objectives and six positions: refused, and the core released.
    with pytest.raises(ProfileError, match=r"7 objectives .* 6 positions"):
        Microscope.open(profile)


def test_the_turret_wraps_the_recorded_objectives_past_its_last_position(
    mm_available: bool,
) -> None:
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    core = open_core(None)
    try:
        # The demo opens at position 1: six objectives take 1, 2, 3, 4, 5 and then 0.
        label_turret(core, [f"O{n}" for n in range(6)])

        assert list(core.getStateLabels("Objective")) == [
            "O5",
            "O0",
            "O1",
            "O2",
            "O3",
            "O4",
        ]
        assert core.getStateLabel("Objective") == "O0"
    finally:
        close_core(core)


def test_a_core_without_the_demo_turret_is_refused(mm_available: bool) -> None:
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    core = open_core(None)
    try:
        core.unloadDevice("Objective")

        with pytest.raises(ProfileError, match="no DemoCamera device is labelled"):
            label_turret(core, [TEN])
    finally:
        close_core(core)


# -- the facade's own behaviour with the replay camera ---------------------------------


def test_an_installed_replay_camera_frees_the_facade(
    replay_profile: Path, no_cyclic_gc: None
) -> None:
    # FM-92: the facade holds the camera as its Camera, and the camera holds the facade
    # weakly: a strong reference back is a cycle through the core, freed only by the
    # cyclic collector, which is not where a command ends.
    microscope = Microscope.open(replay_profile)
    watched = weakref.ref(microscope)
    microscope.close()

    del microscope

    assert watched() is None


def test_the_replay_camera_refuses_once_its_microscope_is_gone(
    replay_profile: Path, no_cyclic_gc: None
) -> None:
    microscope = Microscope.open(replay_profile)
    camera = microscope.require(Camera)
    microscope.close()
    del microscope

    with pytest.raises(HardwareError, match="no longer exists"):
        camera.snap()


def test_a_close_that_fails_does_not_replace_the_refusal_of_a_missing_recording(
    replay_profile: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # FM-49: the operator needs the refusal; a core that will not close is a warning.
    profile = Profile.load(
        _profile_with_runs(replay_profile, ["../nowhere/run.json"], tmp_path)
    )
    core = open_core(None)

    def refuse_to_close(_: Any) -> None:
        raise RuntimeError("the core will not close")

    monkeypatch.setattr(microscope_module, "close_core", refuse_to_close)
    try:
        with (
            caplog.at_level(logging.WARNING, logger="smc.hardware.microscope"),
            pytest.raises(ProfileError, match="nowhere"),
        ):
            Microscope.from_core(core, profile)
    finally:
        monkeypatch.undo()
        close_core(core)

    assert "also failed (the core will not close)" in caplog.text


def test_a_facade_that_will_not_close_does_not_replace_the_refusal_of_the_install(
    replay_profile: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    def refuse(*args: Any, **kwargs: Any) -> Any:
        raise ProfileError("no camera to replace the pixels of")

    def refuse_to_close(self: Microscope) -> None:
        raise RuntimeError("the facade will not close")

    monkeypatch.setattr("smc.testing.replay_stand.install_replay", refuse)
    monkeypatch.setattr(Microscope, "close", refuse_to_close)
    core = open_core(None)
    try:
        with (
            caplog.at_level(logging.WARNING, logger="smc.hardware.microscope"),
            pytest.raises(ProfileError, match="no camera to replace"),
        ):
            Microscope.from_core(core, Profile.load(replay_profile))
    finally:
        monkeypatch.undo()
        close_core(core)

    assert "also failed (the facade will not close)" in caplog.text


def test_a_camera_that_is_not_the_demos_is_refused_naming_the_replay_table(
    replay_profile: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sample_stand, "_DEMO_CAMERA_LIBRARY", "SomeOtherLibrary")

    with pytest.raises(ProfileError) as info:
        Microscope.open(replay_profile)

    assert "[replay] replaces the pixels of the demo camera" in str(info.value)
    assert "or remove [replay]" in str(info.value)


def test_a_dry_run_open_labels_the_turret_too(
    replay_set: Path, replay_profile: Path, tmp_path: Path
) -> None:
    # Labels are set and nothing moves: a dry run opens the stand the recording asks for.
    # A recording of an objective the demo has no label for would otherwise leave the
    # demo's 10X in place, and every snap would be refused for an objective not recorded.
    other = _copy_of_the_recording(replay_set, tmp_path, "second")
    _edit_the_scan(other, lambda scan: scan["result"].update(objective="Second 20x"))
    profile = _profile_with_runs(replay_profile, [other], tmp_path)

    microscope = Microscope.open(profile, dry_run=True)
    try:
        assert microscope.require(ObjectiveTurret).current() == "Second 20x"
    finally:
        microscope.close()
