"""``check_setup_paths``: the path limit of a check's frames is measured for the wells the check writes, and no others (#922).

The demo registration measures A1, H12 and A12 only, so every pair of wells a demo run can
be given holds a three-character name and the demo tests cannot tell "the wells the check
writes" from "every well the registration measured". A hand-built setup can.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

from smc.plugins.errors import PluginRunError
from smc.plugins.plate_check.loop import CheckSetup, check_setup_paths
from smc.plugins.plate_walls import loop as walls_loop
from smc.plugins.slots import WellRef
from smc.run.files import temporary_path

_TOKEN = "0" * 12
_REMEDY = "shorten the folder"


def _setup(folder_text: str | None, *wells: str) -> CheckSetup:
    """The three fields ``check_setup_paths`` reads, on a stand-in for a ``CheckSetup`` (its ``WallWalk`` takes a dozen more)."""
    return cast(
        CheckSetup,
        SimpleNamespace(
            walk=SimpleNamespace(stage="plate-check", folder_text=folder_text),
            refs=tuple(WellRef(well=w, x_um=0.0, y_um=0.0) for w in wells),
        ),
    )


def _temporary_length(run_dir: Path, name: str) -> int:
    """The length of the temporary file's path for ``name`` in the check's folder, written out from the path."""
    return len(str(temporary_path(run_dir / "plate-check" / _TOKEN / name)))


def test_wells_with_short_names_fit_a_limit_that_a_longer_registered_name_would_not(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A1 and B2 write ``A1_+X_walk7.tif``; H12, measured by the registration but not written, would make a path one character longer."""
    folder = f"plate-check/{_TOKEN}"
    fits = _temporary_length(tmp_path, "A1_+X_walk7.tif") + 1
    assert _temporary_length(tmp_path, "H12_+X_walk7.tif") == fits
    monkeypatch.setattr(walls_loop, "ON_WINDOWS", True)
    monkeypatch.setattr(walls_loop, "MAX_PATH", fits)

    check_setup_paths(_setup(folder, "A1", "B2"), tmp_path, _REMEDY)

    with pytest.raises(PluginRunError) as refused:
        check_setup_paths(_setup(folder, "A1", "H12"), tmp_path, _REMEDY)
    assert refused.value.reason == (
        f"a frame's path would reach {fits} characters while it is written, and "
        f"Windows takes {fits - 1} at most unless long paths are enabled (not "
        f"assumed): {_REMEDY}"
    )


def test_a_check_that_saves_no_frame_has_no_path_to_measure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(walls_loop, "ON_WINDOWS", True)
    monkeypatch.setattr(walls_loop, "MAX_PATH", 10)

    check_setup_paths(_setup(None, "A1", "H12"), tmp_path, _REMEDY)
