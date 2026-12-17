"""The ``[replay]`` table of a profile: a recorded run's frames over the demo stand (m1 §8, #741).

The section is pure data and the validators here are the whole of its safety:
recorded frames over a real stage would look like a working stand, and a number
out of bounds (or a boolean that pydantic reads as a number) would be a replay
that matches nothing, or everything, with no key named (FM-32, FM-104).
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from scipy.ndimage import gaussian_filter, uniform_filter

from smc.hardware.errors import ProfileError
from smc.hardware.profile import (
    Profile,
    ReplaySection,
    ReplaySurveySection,
    list_profiles,
)
from smc.plugins.camera_calibration.algorithm import Shift, measure_shift
from smc.plugins.geometry import Matrix2, pixel_of_stage
from smc.plugins.slots.plate import holder_estimate
from smc.testing.replay_stand import survey_matrix
from smc.testing.replay_survey import Survey, load_survey

HEAD = '[microscope]\nname = "t"\n'


def _write(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "p.toml"
    path.write_text(HEAD + body, encoding="utf-8")
    return path


def _error(tmp_path: Path, body: str) -> str:
    with pytest.raises(ProfileError) as info:
        Profile.load(_write(tmp_path, body))
    return str(info.value)


def test_a_profile_without_a_replay_table_has_none(tmp_path: Path) -> None:
    profile = Profile.load(_write(tmp_path, ""))

    assert profile.replay is None
    assert profile.replay_runs() == ()
    assert Profile.demo().replay is None


def test_a_replay_table_loads_with_its_defaults(tmp_path: Path) -> None:
    profile = Profile.load(_write(tmp_path, '[replay]\nruns = ["run.json"]\n'))

    assert profile.replay == ReplaySection(runs=("run.json",))
    assert profile.replay is not None
    assert (profile.replay.match_um, profile.replay.z_tolerance_um) == (1.0, 10.0)
    assert profile.replay.z_origin_um is None


def test_a_replay_table_loads_every_key_it_has(tmp_path: Path) -> None:
    body = (
        "[replay]\n"
        'runs = ["a.json", "b/run.json"]\n'
        "match_um = 2.5\n"
        "z_origin_um = -3\n"
        "z_tolerance_um = 0\n"
    )

    replay = Profile.load(_write(tmp_path, body)).replay

    assert replay is not None
    assert replay.runs == ("a.json", "b/run.json")
    assert (replay.match_um, replay.z_origin_um, replay.z_tolerance_um) == (
        2.5,
        -3.0,
        0.0,
    )


def test_replay_is_refused_with_a_real_config(tmp_path: Path) -> None:
    msg = _error(
        tmp_path,
        '[micromanager]\nconfig = "stand.cfg"\n[replay]\nruns = ["run.json"]\n',
    )

    problem = next(line for line in msg.splitlines() if line.startswith("  - replay:"))
    assert "stand.cfg" in problem
    assert "demo configuration" in problem


def test_replay_is_refused_beside_a_sample(tmp_path: Path) -> None:
    msg = _error(tmp_path, '[sample]\n[replay]\nruns = ["run.json"]\n')

    problem = next(line for line in msg.splitlines() if line.startswith("  - replay:"))
    # Both replace the camera's pixels: the message names both tables.
    assert "[sample]" in problem
    assert "[replay]" in problem


def test_a_replay_beside_a_micromanager_that_failed_reports_only_that_error(
    tmp_path: Path,
) -> None:
    # `micromanager` is absent from `info.data` when it failed: the replay has
    # nothing to compare with and the real problem stands alone.
    msg = _error(
        tmp_path,
        '[micromanager]\ndevice_timeout_ms = -1\n[replay]\nruns = ["run.json"]\n',
    )

    assert "1 problem(s)" in msg
    assert "micromanager.device_timeout_ms" in msg
    assert "  - replay:" not in msg


@pytest.mark.parametrize(
    ("line", "key"),
    [
        ("match_um = 0", "match_um"),
        ("match_um = -1.0", "match_um"),
        ("match_um = 100.5", "match_um"),
        ("match_um = nan", "match_um"),
        ("match_um = true", "match_um"),
        ("z_tolerance_um = -1", "z_tolerance_um"),
        ("z_tolerance_um = 1000.5", "z_tolerance_um"),
        ("z_tolerance_um = nan", "z_tolerance_um"),
        ("z_tolerance_um = false", "z_tolerance_um"),
        ("z_origin_um = inf", "z_origin_um"),
        ("z_origin_um = 2e6", "z_origin_um"),
        ("z_origin_um = -2e6", "z_origin_um"),
        ("z_origin_um = true", "z_origin_um"),
    ],
)
def test_replay_numbers_refuse_booleans_and_values_out_of_bounds(
    tmp_path: Path, line: str, key: str
) -> None:
    msg = _error(tmp_path, f'[replay]\nruns = ["run.json"]\n{line}\n')

    assert f"  - replay.{key}:" in msg


@pytest.mark.parametrize("runs", ['[""]', '["  "]', '["a.json", ""]'])
def test_replay_runs_refuse_an_empty_entry(tmp_path: Path, runs: str) -> None:
    msg = _error(tmp_path, f"[replay]\nruns = {runs}\n")

    assert "  - replay.runs:" in msg


@pytest.mark.parametrize(
    "body", ["[replay]\nmatch_um = 1.0\n", "[replay]\nruns = []\n"]
)
def test_a_replay_with_no_run_and_no_survey_is_refused_naming_both_keys(
    tmp_path: Path, body: str
) -> None:
    # `runs` is no longer required (a survey is a recording too): the section says
    # what a replay lacks in one message that names the two ways to give it.
    msg = _error(tmp_path, body)

    problem = next(line for line in msg.splitlines() if line.startswith("  - replay:"))
    assert "runs" in problem
    assert "[[replay.surveys]]" in problem


def test_a_replay_key_that_does_not_exist_names_the_ones_that_do(
    tmp_path: Path,
) -> None:
    msg = _error(tmp_path, '[replay]\nruns = ["run.json"]\nmatch = 1.0\n')

    assert "unknown key in [replay]" in msg
    for key in ("runs", "surveys", "match_um", "z_origin_um", "z_tolerance_um"):
        assert key in msg


def test_replay_runs_follow_the_profile_file(tmp_path: Path) -> None:
    folder = tmp_path / "profiles"
    folder.mkdir()
    path = folder / "p.toml"
    absolute = tmp_path / "elsewhere" / "run.json"
    path.write_text(
        HEAD + f'[replay]\nruns = ["../scans/run.json", "{absolute.as_posix()}"]\n',
        encoding="utf-8",
    )

    runs = Profile.load(path).replay_runs()

    # A relative entry follows the profile file, not the working directory; an
    # absolute one stays as it is. Neither is checked: the recording may live
    # on another machine (the stand opens it, not the load).
    assert runs[0] == (tmp_path / "scans" / "run.json").resolve()
    assert runs[1] == absolute
    assert not runs[0].exists()


def test_a_replay_entry_that_cannot_be_expanded_names_its_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _write(tmp_path, '[replay]\nruns = ["run.json", "~nosuchuser/run.json"]\n')
    profile = Profile.load(path)

    def no_home(self: Path) -> Path:
        raise RuntimeError("Could not determine home directory.")

    # "~nosuchuser" does this on POSIX; Windows has no such failure to provoke.
    monkeypatch.setattr(Path, "expanduser", no_home)
    with pytest.raises(ProfileError) as info:
        profile.replay_runs()

    msg = str(info.value)
    assert f"{path.resolve()}: replay.runs[0]: cannot expand '~' in run.json " in msg


# -- [[replay.surveys]]: a probe's folder of frames, with the camera typed (#865) ------

#: A survey table whose every value differs from its default (FM-289): a pixel size that is
#: not 1.0, a rotation that is neither 0 nor a multiple of 90, a mirror that is true.
SURVEY = (
    "[[replay.surveys]]\n"
    'index = "grid/index.json"\n'
    'well = "b4"\n'
    "pixel_size_um = 3.7\n"
    "camera_rotation_deg = 33.3\n"
    "mirrored = true\n"
    'measured = "2026-12-11, estimated from the grid (#865)"\n'
)


def _survey(**changes: str | None) -> str:
    """``SURVEY`` with some lines replaced by ``key = value`` (``None`` removes the key)."""
    lines = []
    for line in SURVEY.splitlines():
        key = line.split(" = ")[0]
        if key in changes:
            if changes[key] is None:
                continue
            line = f"{key} = {changes[key]}"
        lines.append(line)
    return "\n".join(lines) + "\n"


def test_a_survey_table_loads_every_key_it_has(tmp_path: Path) -> None:
    replay = Profile.load(_write(tmp_path, SURVEY)).replay

    assert replay is not None
    (survey,) = replay.surveys
    # The well is read as a person types it: `b4` is B4.
    assert survey == ReplaySurveySection(
        index="grid/index.json",
        well="B4",
        pixel_size_um=3.7,
        camera_rotation_deg=33.3,
        mirrored=True,
        measured="2026-12-11, estimated from the grid (#865)",
    )


def test_a_survey_with_only_its_required_keys_is_an_upright_camera(
    tmp_path: Path,
) -> None:
    body = _survey(camera_rotation_deg=None, mirrored=None)

    survey = Profile.load(_write(tmp_path, body)).replay
    assert survey is not None

    assert (survey.surveys[0].camera_rotation_deg, survey.surveys[0].mirrored) == (
        0.0,
        False,
    )


def test_a_replay_with_a_survey_and_no_runs_loads_and_one_with_neither_is_refused(
    tmp_path: Path,
) -> None:
    for runs in ("", "runs = []\n"):
        replay = Profile.load(_write(tmp_path, f"[replay]\n{runs}{SURVEY}")).replay
        assert replay is not None
        assert replay.runs == ()
        assert len(replay.surveys) == 1
    both = Profile.load(
        _write(tmp_path, f'[replay]\nruns = ["run.json"]\n{SURVEY}')
    ).replay
    assert both is not None
    assert both.runs == ("run.json",)
    assert len(both.surveys) == 1

    assert "  - replay:" in _error(tmp_path, "[replay]\nmatch_um = 2.0\n")


@pytest.mark.parametrize(
    ("line", "key"),
    [
        ("pixel_size_um = 0", "pixel_size_um"),
        ("pixel_size_um = -1", "pixel_size_um"),
        ("pixel_size_um = 100.5", "pixel_size_um"),
        ("pixel_size_um = nan", "pixel_size_um"),
        ("pixel_size_um = inf", "pixel_size_um"),
        ("pixel_size_um = true", "pixel_size_um"),
        ("camera_rotation_deg = 180.5", "camera_rotation_deg"),
        ("camera_rotation_deg = -180.5", "camera_rotation_deg"),
        ("camera_rotation_deg = inf", "camera_rotation_deg"),
        ("camera_rotation_deg = nan", "camera_rotation_deg"),
        ("camera_rotation_deg = true", "camera_rotation_deg"),
        ("mirrored = 1", "mirrored"),
        ('mirrored = "true"', "mirrored"),
    ],
)
def test_survey_numbers_refuse_booleans_nan_and_values_out_of_bounds(
    tmp_path: Path, line: str, key: str
) -> None:
    changed = _survey(**{line.split(" = ")[0]: line.split(" = ")[1]})

    msg = _error(tmp_path, changed)

    assert f"  - replay.surveys.0.{key}:" in msg


def test_a_survey_at_the_edges_of_its_bounds_loads(tmp_path: Path) -> None:
    # Both ends of the turn: `fit` gives a rotation in (-180, 180], so +180 is one a
    # calibration can write.
    for line in (
        "pixel_size_um = 100",
        "camera_rotation_deg = -180",
        "camera_rotation_deg = 180",
    ):
        key, _, value = line.partition(" = ")
        survey = Profile.load(_write(tmp_path, _survey(**{key: value}))).replay
        assert survey is not None
        assert getattr(survey.surveys[0], key) == float(value)


def test_a_survey_without_its_measured_line_or_with_two_lines_is_refused(
    tmp_path: Path,
) -> None:
    missing = _error(tmp_path, _survey(measured=None))
    blank = _error(tmp_path, _survey(measured='"   "'))
    two_lines = _error(tmp_path, _survey(measured='"""one\ntwo"""'))

    assert "  - replay.surveys.0.measured: required but missing" in missing
    assert "  - replay.surveys.0.measured: measured must say when and how" in blank
    assert "  - replay.surveys.0.measured: measured must be one line" in two_lines


def test_a_blank_well_or_index_is_refused(tmp_path: Path) -> None:
    for key in ("well", "index"):
        for blank in ('""', '"  "'):
            msg = _error(tmp_path, _survey(**{key: blank}))
            assert f"  - replay.surveys.0.{key}: {key} is blank" in msg
        assert f"replay.surveys.0.{key}: required but missing" in _error(
            tmp_path, _survey(**{key: None})
        )


def test_a_survey_key_that_does_not_exist_names_the_ones_that_do(
    tmp_path: Path,
) -> None:
    msg = _error(tmp_path, SURVEY + "pixel_size = 2.0\n")

    assert "unknown key in [replay.surveys.0]" in msg
    for key in (
        "index",
        "well",
        "pixel_size_um",
        "camera_rotation_deg",
        "mirrored",
        "measured",
    ):
        assert key in msg


def test_survey_indexes_follow_the_profile_file_and_a_refusal_names_its_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "profiles"
    folder.mkdir()
    path = folder / "p.toml"
    absolute = tmp_path / "elsewhere" / "index.json"
    second = _survey(index=f'"{absolute.as_posix()}"')
    first = _survey(index='"../local/s/index.json"')
    path.write_text(HEAD + "[replay]\n" + first + second, encoding="utf-8")
    profile = Profile.load(path)

    indexes = profile.replay_surveys()

    # A relative index follows the profile file, an absolute one stays; neither
    # is checked (the recording is private and may be on another machine).
    assert indexes == (
        (tmp_path / "local" / "s" / "index.json").resolve(),
        absolute,
    )
    assert not indexes[0].exists()
    assert Profile.demo().replay_surveys() == ()

    def no_home(self: Path) -> Path:
        raise RuntimeError("Could not determine home directory.")

    monkeypatch.setattr(Path, "expanduser", no_home)
    with pytest.raises(ProfileError) as info:
        profile.replay_surveys()
    assert f"{path.resolve()}: replay.surveys[0].index: cannot expand '~'" in str(
        info.value
    )


# -- profiles/replay-2026-12-01.toml: session 7's plate 1 ------------------------

REPO_ROOT = Path(__file__).resolve().parents[2]
REPLAY_2026_12_01 = REPO_ROOT / "profiles" / "replay-2026-12-01.toml"


def test_a_replay_profile_loads_without_its_recording(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The recording is `local/scans/`, which is not in git: the profile loads and is
    # listed on a machine that does not hold it, and the stand's open says so.
    monkeypatch.delenv("SMC_PROFILES", raising=False)
    monkeypatch.chdir(REPO_ROOT)

    profile = Profile.load("replay-2026-12-01")

    assert profile.source == REPLAY_2026_12_01.resolve()
    assert profile.microscope.name == "replay-2026-12-01"
    assert profile.micromanager.config == ""
    assert profile.sample is None
    assert "replay-2026-12-01" in [name for name, _ in list_profiles()]


def test_the_session_7_profile_names_the_two_scans_of_plate_1() -> None:
    profile = Profile.load(REPLAY_2026_12_01)

    runs = profile.replay_runs()

    scans = (REPO_ROOT / "local" / "scans" / "2026-12-01").resolve()
    assert runs == (scans / "run-10x.json", scans / "run.json")
    assert profile.replay is not None
    assert (profile.replay.match_um, profile.replay.z_tolerance_um) == (1.0, 10.0)
    # The demo's Z stops at +-300 um: the soft limits keep a move inside it.
    assert profile.safety.z_soft_limits_um == (-250.0, 250.0)


def test_the_session_7_profile_carries_the_recorded_pixel_sizes_and_the_ti2_holder() -> (
    None
):
    profile = Profile.load(REPLAY_2026_12_01)
    ti2 = Profile.load(REPO_ROOT / "profiles" / "nikon-ti2.toml")

    assert profile.camera.pixel_size_um == {
        "2-Plan Fluor 10x": 1.125513948092703,
        "3-Plan Apo LmbdD0.25 40x": 0.2775545385723288,
    }
    # The holder is the recording's stand's: copied, so it must not drift from it.
    assert profile.holder.plate_centre_xy_um == ti2.holder.plate_centre_xy_um
    assert (profile.holder.back, profile.holder.right) == (
        ti2.holder.back,
        ti2.holder.right,
    )
    assert profile.holder.measured.startswith(ti2.holder.measured)
    assert profile.holder.measured.endswith("(the recording's stand)")


# -- profiles/replay-zeiss-2026-12-10.toml: Zeiss session 2's grid of B4 (#865) ------------

REPLAY_ZEISS = REPO_ROOT / "profiles" / "replay-zeiss-2026-12-10.toml"


def test_the_zeiss_replay_profile_names_the_session_2_grid_and_its_camera() -> None:
    profile = Profile.load(REPLAY_ZEISS)

    grid = (
        REPO_ROOT / "local" / "surveys" / "zeiss-observer7" / "session2" / "well1"
    ).resolve()
    assert profile.replay_runs() == ()
    assert profile.replay_surveys() == (grid / "index.json",)
    assert profile.replay is not None
    (survey,) = profile.replay.surveys
    assert survey.well == "B4"
    assert (survey.pixel_size_um, survey.camera_rotation_deg, survey.mirrored) == (
        2.127,
        -177.6,
        True,
    )
    # Typed and not read from the frames, with both sources of the numbers named: the line
    # that a doctor prints says where they come from (#1040).
    assert "typed" in survey.measured
    assert "camera-calibration" in survey.measured
    assert "overlaps" in survey.measured
    # The one camera of the objective: the [camera] entry is the survey's size, as it must be,
    assert profile.camera.pixel_size_um == {"Fluar 5x/0.25 M27": 2.127}
    # and the Zeiss's own profile's to half a percent: the two typings of the 5x drifted apart
    # by 3 % once (session 2's estimate, #1040), and nothing but this line compares them.
    zeiss = Profile.load(REPO_ROOT / "profiles" / "zeiss-observer7.toml")
    assert survey.pixel_size_um == pytest.approx(
        zeiss.camera.pixel_size_um["Fluar 5x/0.25 M27"], rel=5e-3
    )
    assert profile.micromanager.config == ""
    assert profile.sample is None
    assert profile.safety.z_soft_limits_um == (-250.0, 250.0)


#: Pairs of neighbouring fields of session 2's grid, (row, column) of the first and of the second,
#: whose overlap holds the well's wall or bottom, which is where the grid's shift is rigid. The
#: pairs inside the well do not register on one camera (a larva above that plane, or something
#: that moved between two snaps, 948 to 962 columns where 939 are expected): they are not here.
#: Measured 2026-12-16 (#1040): at 2.127 each of these four registers to within 1.1 px with a
#: response of 0.75 or more; at 2.066 two are 27 px off and two do not register at all.
OVERLAPPING_PAIRS = (
    ((3, 0), (3, 1)),
    ((4, 0), (4, 1)),
    ((4, 0), (5, 0)),
    ((3, 1), (4, 1)),
)
#: The tolerance on what is left of the shift, in px (1.1 measured), and the response that says
#: the two overlaps are the same scene (0.75 to 0.92 measured at 2.127, 0.06 to 0.27 at 2.066).
REGISTERED_PX = 2.0
REGISTERED_RESPONSE = 0.6


def _overlap_shift_left(
    survey: Survey, first: tuple[int, int], second: tuple[int, int], camera: Matrix2
) -> Shift:
    """What is left of the shift between two fields' overlap once a camera of ``camera`` lays them on each other.

    The stage moved from the first field to the second, so the content moved by the
    pixels that ``pixel_of_stage`` gives for the second's position seen from the
    first, negated. The overlap is cut from both at that offset, rounded to whole
    pixels, after a high pass that takes each frame's own illumination fall-off away,
    and ``measure_shift`` finds on it what the camera got wrong: nothing for the
    right matrix, the whole error of the size or of the mirror for another. The frames of
    this recording are square (1200 x 1200), so the order of ``(height, width)`` below is
    not proved by it; the non-square path of the same arithmetic is ``compose``'s, in
    ``test_replay_compose.py``.
    """
    frames = {frame.file: frame for frame in survey.frames}
    one = frames[f"r{first[0]:02d}_c{first[1]:02d}.tif"]
    two = frames[f"r{second[0]:02d}_c{second[1]:02d}.tif"]
    shape = survey.image_shape_px
    centre_col, centre_row = pixel_of_stage(
        one.x_um, one.y_um, one.x_um, one.y_um, matrix=camera, image_shape_px=shape
    )
    there_col, there_row = pixel_of_stage(
        one.x_um, one.y_um, two.x_um, two.y_um, matrix=camera, image_shape_px=shape
    )
    d_col, d_row = round(centre_col - there_col), round(centre_row - there_row)

    def high_passed(frame_pixels: Any) -> Any:
        pixels = frame_pixels.astype(np.float64)
        return gaussian_filter(pixels, 1.2) - gaussian_filter(pixels, 12.0)

    first_pixels, second_pixels = (
        high_passed(survey.image(one)),
        high_passed(survey.image(two)),
    )
    height, width = shape
    top, bottom = max(0, -d_row), min(height, height - d_row)
    left, right = max(0, -d_col), min(width, width - d_col)
    return measure_shift(
        first_pixels[top:bottom, left:right],
        second_pixels[top + d_row : bottom + d_row, left + d_col : right + d_col],
    )


def _registers(left_over: Shift) -> bool:
    return (
        abs(left_over.d_col_px) <= REGISTERED_PX
        and abs(left_over.d_row_px) <= REGISTERED_PX
        and left_over.response >= REGISTERED_RESPONSE
    )


def _skip_unless_recorded(index: Path) -> None:
    """Skip a test bound to the private recording when this machine does not hold all of it.

    The frames are never in git, and a folder copied by hand from the stand can stop half
    way with its ``index.json`` there: ``load_survey`` refuses that as a failure (it must,
    for a tool), which would turn the default suite red on a machine that merely holds a
    partial copy. A corrupt index still fails.
    """
    if not index.is_file():
        pytest.skip(f"the recording is private and absent here: {index}")
    names = [record["file"] for record in json.loads(index.read_text(encoding="utf-8"))]
    absent = [name for name in names if not (index.parent / name).is_file()]
    if absent:
        pytest.skip(f"{len(absent)} of {len(names)} frames of {index} are absent here")


def test_a_partial_copy_of_the_recording_skips_the_tests_bound_to_it(
    tmp_path: Path,
) -> None:
    folder = tmp_path / "well1"
    folder.mkdir()
    index = folder / "index.json"
    index.write_text(
        json.dumps([{"file": "a.tif"}, {"file": "b.tif"}]), encoding="utf-8"
    )

    with pytest.raises(pytest.skip.Exception, match="2 of 2 frames"):
        _skip_unless_recorded(index)
    (folder / "a.tif").write_bytes(b"")
    with pytest.raises(pytest.skip.Exception, match="1 of 2 frames"):
        _skip_unless_recorded(index)
    (folder / "b.tif").write_bytes(b"")
    _skip_unless_recorded(index)  # the whole of it: no skip
    with pytest.raises(pytest.skip.Exception, match="absent here"):
        _skip_unless_recorded(folder / "gone.json")


def test_the_zeiss_replay_camera_registers_neighbouring_frames_at_their_overlap() -> (
    None
):
    # The profile types a camera and nothing in the profile reads the frames, so session 2's
    # size stood 3 % low (#1040): at 2.066 the neighbours of the grid were laid 27 px, 58 um,
    # away from each other. The recording is private and not in git, so this runs on the
    # machine that holds it (the laptop's) and is skipped everywhere else.
    profile = Profile.load(REPLAY_ZEISS)
    (index,) = profile.replay_surveys()
    _skip_unless_recorded(index)
    assert profile.replay is not None
    (typed,) = profile.replay.surveys
    survey = load_survey(index)
    camera = survey_matrix(
        typed.pixel_size_um, typed.camera_rotation_deg, typed.mirrored
    )

    for first, second in OVERLAPPING_PAIRS:
        left_over = _overlap_shift_left(survey, first, second, camera)
        assert _registers(left_over), (first, second, left_over)

    # The controls that must fail, or the test proves nothing: session 2's size, and the
    # profile's own size with the mirror flipped (FM-344).
    controls = {
        "session 2's 2.066": survey_matrix(2.066, -177.6, True),
        "the mirror flipped": survey_matrix(typed.pixel_size_um, 2.4, False),
    }
    for name, wrong in controls.items():
        for first, second in OVERLAPPING_PAIRS:
            left_over = _overlap_shift_left(survey, first, second, wrong)
            assert not _registers(left_over), (name, first, second, left_over)


#: The radius of B4 fitted to the wall with its centre (#1040): the maker's 7 830 um at the bottom
#: within 4 um. It is in the profile's `measured` line and nowhere that a test reads, so it is
#: typed here.
B4_RADIUS_UM = 7826.0


def _rim_samples(
    survey: Survey,
    cache: dict[str, Any],
    camera: Matrix2,
    centre: tuple[float, float],
    radius_um: float,
) -> tuple[int, int]:
    """How many points of a circle sit on the well's rim in the frames, and how many a frame holds whole.

    The rim is a step: the dark outside of the plate reads 100 to 180 counts and the first
    40 um inside the rim 800 or more (measured 2026-12-16, #1040). For every 3 degrees the
    point 40 um outside the circle and the one 40 um inside are looked up in the frame that
    holds them farthest from its border (at least 25 px), through ``camera``; the circle is
    on the rim where the first reads under 300 and the second over 600. The points that no
    frame holds are not counted: the grid does not reach the well's right and bottom.
    """
    height, width = survey.image_shape_px

    def grey(x_um: float, y_um: float) -> float | None:
        best: tuple[float, Any, float, float] | None = None
        for frame in survey.frames:
            col, row = pixel_of_stage(
                frame.x_um,
                frame.y_um,
                x_um,
                y_um,
                matrix=camera,
                image_shape_px=survey.image_shape_px,
            )
            margin = min(col, row, width - 1 - col, height - 1 - row)
            if margin >= 25 and (best is None or margin > best[0]):
                best = (margin, frame, col, row)
        if best is None:
            return None
        _, frame, col, row = best
        if frame.file not in cache:
            cache[frame.file] = uniform_filter(
                survey.image(frame).astype(np.float64), 5
            )
        return float(cache[frame.file][round(row), round(col)])

    on_the_rim = total = 0
    for degrees in range(0, 360, 3):
        cos, sin = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
        outside = grey(
            centre[0] + (radius_um + 40.0) * cos, centre[1] + (radius_um + 40.0) * sin
        )
        inside = grey(
            centre[0] + (radius_um - 40.0) * cos, centre[1] + (radius_um - 40.0) * sin
        )
        if outside is None or inside is None:
            continue
        total += 1
        on_the_rim += outside < 300.0 and inside > 600.0
    return on_the_rim, total


def test_the_zeiss_replay_holder_puts_b4_on_the_rim_the_frames_show() -> None:
    # The holder's centre and the radius were fitted to the wall through the camera (#1040);
    # nothing else reads the frames to say so, and the first fit of them (#865, centre
    # (-7080, 3336), radius 7470) was 94 um and 356 um off the rim, from a boundary no one kept.
    profile = Profile.load(REPLAY_ZEISS)
    (index,) = profile.replay_surveys()
    _skip_unless_recorded(index)
    assert profile.replay is not None
    assert profile.holder.plate_centre_xy_um is not None
    (typed,) = profile.replay.surveys
    survey = load_survey(index)
    camera = survey_matrix(
        typed.pixel_size_um, typed.camera_rotation_deg, typed.mirrored
    )
    b4 = {
        p.name: (p.x, p.y)
        for p in holder_estimate(
            "greiner-662892-24-well",
            profile.holder.plate_centre_xy_um,
            "not-turned",
            # The replay's directions are unset (m3 §35 D14): today's layout.
            mirrored=False,
        ).all_well_positions
    }["B4"]
    cache: dict[str, Any] = {}

    on_the_rim, total = _rim_samples(survey, cache, camera, b4, B4_RADIUS_UM)

    # 83 points of 120 are in frames (the left, the top and part of the bottom of the well):
    # 81 on the rim measured.
    assert total >= 60
    assert on_the_rim / total >= 0.9, (on_the_rim, total)
    # The circles that must not be on it (measured at 0, 27 and 5 of 94, 86 and 83): #865's,
    # its centre with the right radius, and the right circle through an upright camera.
    controls = {
        "#865's centre and radius": (camera, (-7080.0, 3336.0), 7470.0),
        "#865's centre, the right radius": (camera, (-7080.0, 3336.0), B4_RADIUS_UM),
        "an upright camera": (survey_matrix(2.127, 2.4, False), b4, B4_RADIUS_UM),
    }
    for name, (wrong_camera, centre, radius_um) in controls.items():
        wrong_on, wrong_total = _rim_samples(
            survey, cache, wrong_camera, centre, radius_um
        )
        assert wrong_total >= 60, name
        assert wrong_on / wrong_total < 0.5, (name, wrong_on, wrong_total)


def test_the_zeiss_replay_holder_puts_b4_on_the_well_the_wall_fit_found() -> None:
    profile = Profile.load(REPLAY_ZEISS)
    centre = profile.holder.plate_centre_xy_um
    assert centre is not None

    plan = holder_estimate(
        "greiner-662892-24-well", centre, "not-turned", mirrored=False
    )

    positions = {p.name: (p.x, p.y) for p in plan.all_well_positions}
    # The centre of the circle fitted to the wall through the refitted camera (#1040), as the
    # profile's holder says it; that the frames show a rim there is the test above.
    assert positions["B4"] == pytest.approx((-7003.0, 3282.0), abs=1.0)
    # By construction: nothing of the Zeiss's holder is measured, so no side is claimed.
    assert (profile.holder.back, profile.holder.right) == (None, None)
    assert profile.holder.directions_measured == ""
    assert "not measured" in profile.holder.measured


def test_the_zeiss_replay_profile_is_listed_without_its_recording(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # `local/surveys/` is private and not in git: the profile loads and is listed on a machine
    # that does not hold it, and the stand's open names the index as typed.
    monkeypatch.delenv("SMC_PROFILES", raising=False)
    monkeypatch.chdir(REPO_ROOT)
    # On a checkout that holds the recording (the laptop's), the file system is made to say
    # it is not there, so the test proves the same thing on every machine.
    for name in ("is_file", "is_dir", "exists"):
        real = getattr(Path, name)

        def absent(path: Path, *args: Any, _real: Any = real, **kwargs: Any) -> bool:
            if "surveys" in path.parts and "local" in path.parts:
                return False
            return bool(_real(path, *args, **kwargs))

        monkeypatch.setattr(Path, name, absent)

    profile = Profile.load("replay-zeiss-2026-12-10")

    assert not profile.replay_surveys()[0].is_file()
    assert profile.source == REPLAY_ZEISS.resolve()
    assert profile.microscope.name == "replay-zeiss-2026-12-10"
    assert "replay-zeiss-2026-12-10" in [name for name, _ in list_profiles()]


def test_nothing_outside_hardware_and_testing_learns_the_stand_is_a_replay() -> None:
    # The page and the plugins read results and capabilities, never the table: the
    # run document names the profile, and that is all a tool knows (m1 §8).
    for package in ("ui", "plugins"):
        for path in sorted((REPO_ROOT / "src" / "smc" / package).rglob("*.py")):
            assert "replay" not in path.read_text(encoding="utf-8").lower(), path
