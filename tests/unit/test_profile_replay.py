"""The ``[replay]`` table of a profile: a recorded run's frames over the demo stand (m1 §8, #741).

The section is pure data and the validators here are the whole of its safety:
recorded frames over a real stage would look like a working stand, and a number
out of bounds (or a boolean that pydantic reads as a number) would be a replay
that matches nothing, or everything, with no key named (FM-32, FM-104).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from smc.hardware.errors import ProfileError
from smc.hardware.profile import Profile, ReplaySection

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
        ("z_origin_um = true", "z_origin_um"),
    ],
)
def test_replay_numbers_refuse_booleans_and_values_out_of_bounds(
    tmp_path: Path, line: str, key: str
) -> None:
    msg = _error(tmp_path, f'[replay]\nruns = ["run.json"]\n{line}\n')

    assert f"  - replay.{key}:" in msg


@pytest.mark.parametrize("runs", ["[]", '[""]', '["  "]', '["a.json", ""]'])
def test_replay_runs_refuse_an_empty_list_and_an_empty_entry(
    tmp_path: Path, runs: str
) -> None:
    msg = _error(tmp_path, f"[replay]\nruns = {runs}\n")

    assert "  - replay.runs:" in msg


def test_a_replay_without_runs_is_refused(tmp_path: Path) -> None:
    msg = _error(tmp_path, "[replay]\nmatch_um = 1.0\n")

    assert "replay.runs" in msg


def test_a_replay_key_that_does_not_exist_names_the_ones_that_do(
    tmp_path: Path,
) -> None:
    msg = _error(tmp_path, '[replay]\nruns = ["run.json"]\nmatch = 1.0\n')

    assert "unknown key in [replay]" in msg
    for key in ("runs", "match_um", "z_origin_um", "z_tolerance_um"):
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
