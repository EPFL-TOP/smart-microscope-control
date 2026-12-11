"""A recipe's ``Run`` flagged ``own_pairs_only`` runs with the recipe's pairs alone (m5 §30.12 D52).

Through the session, as *Run the recipe* runs it: a profile whose ``[suggest.cells]`` names
another detector, and a preset that sets a threshold, are the two layers a run of the tool's
own button merges under the recipe's pairs. A stand-in registered as ``cells`` takes the two
keys of the real stage and records what it was given; nothing moves.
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
from smc.run import RunDocument, StageStatus
from smc.testing import FakeCore
from smc.ui.session import LoadedPreset, StandSession

#: Bounded waits (FM-44): long enough for a slow CI runner, never forever.
WAIT_S = 10.0


class ProbeParams(PluginParams):
    detector: str = "model"
    score_threshold: float = 0.5


class ProbeResult(PluginResult):
    pass


class Probe:
    """A stand-in for the cells stage: it takes the two keys and does nothing with them."""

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
    suggesting = profile.model_copy(
        update={
            "suggest": {
                "cells": SuggestSection(
                    params=("detector=blobs",), why="the stand's own detector"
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


def _params_of_the_run(
    session: StandSession, tmp_path: Path, *, own_pairs_only: bool
) -> dict[str, Any]:
    session.run_recipe(_recipe(own_pairs_only=own_pairs_only), preset=_preset())
    assert session.join(WAIT_S), "the recipe did not end"
    record = RunDocument.load(tmp_path / "run.json").stages["cells"]
    assert record.status is StageStatus.done, record.error
    return dict(record.params)


def test_own_pairs_only_drops_the_profiles_suggestion_and_the_presets_pairs(
    session: StandSession, tmp_path: Path
) -> None:
    # The suggestion passed the session's check: it is a layer the flag drops, not a
    # problem that left it out anyway.
    assert "cells" in session.suggested
    assert session.suggest_problems == ()
    params = _params_of_the_run(session, tmp_path, own_pairs_only=True)
    assert params["detector"] == "dark-objects"
    # The preset's threshold is not read: the stage's own default is what ran.
    assert params.get("score_threshold", 0.5) == 0.5


def test_without_it_the_three_layers_still_merge(
    session: StandSession, tmp_path: Path
) -> None:
    params = _params_of_the_run(session, tmp_path, own_pairs_only=False)
    # The recipe's pair wins over the profile's by key; the preset's threshold is taken.
    assert params["detector"] == "dark-objects"
    assert params["score_threshold"] == 0.9
