"""A recipe's ``Run`` flagged ``own_pairs_only`` runs with the recipe's pairs alone (m5 §30.12 D52).

Through the session, as *Run the recipe* runs it: a profile whose ``[suggest.cells]`` names
another detector and a minimum area, and a preset that sets a threshold, are the two layers a
run of the tool's own button merges under the recipe's pairs. A stand-in registered as
``cells`` takes the three keys and records what it was given; nothing moves.
"""

from __future__ import annotations

from collections.abc import Iterator
from importlib.metadata import EntryPoint
from pathlib import Path
from typing import Any, cast

import pytest

from smc.hardware import Microscope
from smc.hardware.profile import Profile, SuggestSection
from smc.plugins.api import PluginParams, PluginResult, RunContext
from smc.plugins.presets import Preset, PresetCheck, PresetFile
from smc.plugins.registry import GROUP
from smc.recipes import Recipe, Run, Step
from smc.run import RunDocument, StageRecord, StageStatus
from smc.testing import FakeCore
from smc.ui.session import LoadedPreset, StandSession

#: Bounded waits (FM-44): long enough for a slow CI runner, never forever.
WAIT_S = 10.0


class ProbeParams(PluginParams):
    detector: str = "model"
    score_threshold: float = 0.5
    min_area_px: int = 10


class ProbeResult(PluginResult):
    pass


class Probe:
    """A stand-in for the cells stage: it takes the three keys and does nothing with them."""

    name = provides = "cells"
    Params = ProbeParams
    Result = ProbeResult
    requires: tuple[type, ...] = ()
    reads: tuple[str, ...] = ()
    reads_optional: tuple[str, ...] = ()
    summary = "A test stand-in for the cells stage."

    def run(self, microscope: Any, params: ProbeParams, ctx: RunContext) -> ProbeResult:
        return ProbeResult()


def _recipe(*, own_pairs_only: bool) -> Recipe:
    return Recipe(
        name="own-pairs",
        version=1,
        title="The recipe's pairs",
        steps=(
            Step(
                "objects",
                lambda f: "The objects",
                (
                    Run(
                        "cells",
                        lambda f: ("detector=dark-objects",),
                        own_pairs_only=own_pairs_only,
                    ),
                ),
                lambda f: f.unusable("cells"),
            ),
        ),
    )


def _preset() -> LoadedPreset:
    return LoadedPreset(
        file=PresetFile("weekly", Path("/p/weekly.toml"), Preset()),
        check=PresetCheck("weekly", None, None, {}, ()),
        fields={"cells": {"score_threshold": "0.9"}},
        selection=None,
        mismatches=(),
    )


@pytest.fixture
def session(tmp_path: Path) -> Iterator[StandSession]:
    profile = Profile.demo()
    # Two keys: one the recipe sets too (its pair wins by key whatever the flag), and one it
    # does not (only the flag keeps it out): without the second the profile's layer would be
    # invisible in the record.
    suggesting = profile.model_copy(
        update={
            "suggest": {
                "cells": SuggestSection(
                    params=("detector=blobs", "min_area_px=3"),
                    why="the stand's own detector",
                )
            }
        }
    )
    stand = Microscope.from_core(cast("Any", FakeCore.demo_like()), suggesting)
    held = StandSession(
        stand,
        tmp_path / "run.json",
        entry_points=[EntryPoint(name="cells", value=f"{__name__}:Probe", group=GROUP)],
    )
    try:
        yield held
    finally:
        held.close()


def _record_of_the_run(
    session: StandSession, tmp_path: Path, *, own_pairs_only: bool
) -> StageRecord:
    session.run_recipe(_recipe(own_pairs_only=own_pairs_only), preset=_preset())
    assert session.join(WAIT_S), "the recipe did not end"
    record = RunDocument.load(tmp_path / "run.json").stages["cells"]
    assert record.status is StageStatus.done, record.error
    return record


def test_own_pairs_only_drops_the_profiles_suggestion_and_the_presets_pairs(
    session: StandSession, tmp_path: Path
) -> None:
    # The suggestion passed the session's check: it is a layer the flag drops, not a
    # problem that left it out anyway.
    assert "cells" in session.suggested
    assert session.suggest_problems == ()
    params = dict(_record_of_the_run(session, tmp_path, own_pairs_only=True).params)
    assert params["detector"] == "dark-objects"
    # Neither the profile's minimum area nor the preset's threshold is read: the stage's own
    # defaults are what ran.
    assert params.get("min_area_px", 10) == 10
    assert params.get("score_threshold", 0.5) == 0.5


def test_own_pairs_only_records_no_preset(
    session: StandSession, tmp_path: Path
) -> None:
    # The record says where its parameters came from: a preset that gave none is not named,
    # or a reader comparing two lists takes the preset's values for the ones that ran.
    assert _record_of_the_run(session, tmp_path, own_pairs_only=True).preset is None


def test_without_it_the_three_layers_still_merge(
    session: StandSession, tmp_path: Path
) -> None:
    record = _record_of_the_run(session, tmp_path, own_pairs_only=False)
    params = dict(record.params)
    # The recipe's pair wins over the profile's by key; the profile's other key and the
    # preset's threshold are taken, and the preset is named.
    assert params["detector"] == "dark-objects"
    assert params["min_area_px"] == 3
    assert params["score_threshold"] == 0.9
    assert record.preset == "weekly"
