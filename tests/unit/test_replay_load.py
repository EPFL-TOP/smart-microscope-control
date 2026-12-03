"""``load_replay_set``: what it says when a recording cannot be replayed, with no stand and no recording (m1 §8, #741).

The refusals that need a recording to copy (two cameras, a scan with no objective, a dry run) are
in ``tests/test_replay_stand_demo.py``; here is what a profile alone gives.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from smc.hardware.errors import ProfileError
from smc.hardware.profile import Profile
from smc.testing.replay_stand import load_replay_set


def test_a_missing_run_is_named_as_typed_with_its_backslashes(tmp_path: Path) -> None:
    # A lab PC writes the share as a TOML literal string: `\\lab-share\scans\run.json`.
    # The message must show what was typed, not a repr that doubles every backslash
    # (a UNC path with four leading backslashes is not a path the operator can open).
    typed = r"\\lab-share\scans\run.json"
    path = tmp_path / "p.toml"
    path.write_text(
        '[microscope]\nname = "t"\n[replay]\nruns = [' + f"'{typed}'" + "]\n",
        encoding="utf-8",
    )

    with pytest.raises(ProfileError) as info:
        load_replay_set(Profile.load(path))

    message = str(info.value)
    assert f"runs: '{typed}' cannot be replayed" in message
    assert "\\\\\\\\lab-share" not in message


def test_a_profile_with_no_replay_table_has_no_set_to_load() -> None:
    with pytest.raises(ProfileError, match=r"no \[replay\] table"):
        load_replay_set(Profile.demo())
