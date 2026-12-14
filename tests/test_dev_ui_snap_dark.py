"""``scripts/dev/ui_snap_dark.py``, the shim that serves ``/ui-check``'s scan states over dark cells (m5 §34 D13, #947).

``tests/test_dev_ui_snap.py`` pins the command lines ``ui_snap`` builds for it; these are the
shim's own behaviour, over fakes: nothing here opens a stand or a server. A shim that did not
smooth the glass, or did not calibrate the scan objective, would show only at the next
``/ui-check`` as ``tool-choice`` not reached, ten minutes in.
"""

from __future__ import annotations

import functools
import importlib.util
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
TEN = "Nikon 10X S Fluor"
FORTY = "Nikon 40X Plan Fluor ELWD"


@pytest.fixture(scope="module")
def dark() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "ui_snap_dark_script", ROOT / "scripts" / "dev" / "ui_snap_dark.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_the_glass_is_the_one_the_demo_walks_read_as_smooth(dark: ModuleType) -> None:
    # The walks adjust the sample in-process (``test_recipe_ten_x_end_demo``); the shim does the
    # same for a server, so the two must not drift apart.
    walks = pytest.importorskip("test_recipe_ten_x_end_demo")

    assert (dark.TEXTURE_STD, dark.NOISE_STD) == (walks.TEXTURE_STD, walks.NOISE_STD)
    assert (dark.TEXTURE_STD, dark.NOISE_STD) == (20.0, 60.0)


def test_smoothing_the_glass_wraps_the_plate_sample_in_this_process(
    dark: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    from smc.testing import sample_stand

    real = sample_stand.PlateSample
    monkeypatch.setattr(sample_stand, "PlateSample", real)  # restored at the end

    dark.smooth_glass()

    drawn = sample_stand.PlateSample
    assert isinstance(drawn, functools.partial)
    assert drawn.func is real
    assert drawn.keywords == {"texture_std": 20.0, "noise_std": 60.0}


def test_serving_runs_the_cli_with_the_arguments_after_the_glass_is_smoothed(
    dark: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    import smc.cli

    order: list[object] = []
    monkeypatch.setattr(dark, "smooth_glass", lambda: order.append("glass"))
    monkeypatch.setattr(smc.cli, "main", lambda: order.append(tuple(sys.argv)))
    monkeypatch.setattr(sys, "argv", list(sys.argv))

    assert dark.serve(["ui", "plate", "--port", "5006"]) == 0

    assert order == ["glass", ("smc", "ui", "plate", "--port", "5006")]


def test_the_command_line_picks_serve_or_seed_and_refuses_anything_else(
    dark: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    seen: list[tuple[str, Any]] = []
    monkeypatch.setattr(
        dark, "serve", lambda arguments: seen.append(("serve", arguments)) or 7
    )
    monkeypatch.setattr(
        dark,
        "seed",
        lambda profile, scratch: seen.append(("seed", (profile, scratch))) or 9,
    )

    assert dark.main(["serve", "ui", "plate"]) == 7
    assert dark.main(["seed", "p.toml", "s.json"]) == 9
    assert seen == [
        ("serve", ["ui", "plate"]),
        ("seed", (Path("p.toml"), Path("s.json"))),
    ]

    for wrong in ([], ["serve"], ["seed", "p.toml"], ["seed", "a", "b", "c"], ["run"]):
        assert dark.main(wrong) == 2
    assert dark.USAGE in capsys.readouterr().err
    assert len(seen) == 2


class _Stand:
    """What ``Microscope.open`` answers: it records the turret's moves and that it was closed."""

    def __init__(self) -> None:
        self.selected: list[tuple[str, bool]] = []
        self.properties: list[tuple[str, str, str]] = []
        self.closed = False
        self.core = SimpleNamespace(
            setProperty=lambda *args: self.properties.append(args)
        )

    def require(self, capability: object) -> SimpleNamespace:
        return SimpleNamespace(
            select=lambda label, confirm: self.selected.append((label, confirm))
        )

    def close(self) -> None:
        self.closed = True


def _seeding(
    monkeypatch: pytest.MonkeyPatch,
    *,
    statuses: list[str] | None = None,
    map_label: str | None = TEN,
) -> tuple[_Stand, list[tuple[Any, ...]]]:
    """The fakes ``seed`` reaches through its imports: a profile, a stand, the plugin and its runs."""
    import smc.hardware
    import smc.hardware.profile
    import smc.plugins
    from smc.run import StageStatus

    stand = _Stand()
    ran: list[tuple[Any, ...]] = []
    outcomes = iter(statuses if statuses is not None else ["done", "done"])
    profile = SimpleNamespace(
        recipe=SimpleNamespace(scan_objective=FORTY, map_label=map_label)
    )
    monkeypatch.setattr(smc.hardware.profile.Profile, "load", lambda path: profile)
    monkeypatch.setattr(smc.hardware.Microscope, "open", lambda loaded: stand)
    monkeypatch.setattr(
        smc.plugins,
        "load",
        lambda name: SimpleNamespace(
            plugin=SimpleNamespace(name=name, Params=object), version="1"
        ),
    )
    monkeypatch.setattr(smc.plugins, "parse_params", lambda params, args: "params")

    def run_plugin(
        plugin: Any, microscope: Any, params: Any, scratch: Path, **kw: Any
    ) -> SimpleNamespace:
        ran.append((plugin.name, microscope is stand, params, scratch, kw))
        status = StageStatus(next(outcomes))
        return SimpleNamespace(status=status, error="it did not settle")

    monkeypatch.setattr(smc.plugins, "run_plugin", run_plugin)
    return stand, ran


def test_seeding_keeps_a_calibration_at_the_scan_objective_and_at_the_map_objective(
    dark: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Version 7 of the recipe checks the scan objective's kept calibration before it measures the
    # plate's shift (m5 §34 D13): a seed of the 10x alone leaves the choice unreachable.
    smoothed: list[bool] = []
    monkeypatch.setattr(dark, "smooth_glass", lambda: smoothed.append(True))
    stand, ran = _seeding(monkeypatch)

    assert dark.seed(Path("p.toml"), Path("scratch.json")) == 0

    assert smoothed == [True]
    assert [label for label, _confirmed in stand.selected] == [FORTY, TEN]
    assert all(confirmed for _label, confirmed in stand.selected)
    assert [(call[0], call[1], call[3]) for call in ran] == [
        ("camera-calibration", True, Path("scratch.json"))
    ] * 2
    # The demo moves at 10 mm/s: the seed asks the simulator for a fast stage.
    assert stand.properties == [("XY", "Velocity", "100000")]
    assert stand.closed


def test_a_seed_whose_calibration_ended_badly_says_which_and_closes_the_stand(
    dark: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(dark, "smooth_glass", lambda: None)
    stand, ran = _seeding(monkeypatch, statuses=["failed", "done"])

    assert dark.seed(Path("p.toml"), Path("scratch.json")) == 1

    err = capsys.readouterr().err
    assert f"camera-calibration at {FORTY} ended failed: it did not settle" in err
    assert len(ran) == 1  # the second objective is not tried after the first failed
    assert stand.closed


def test_a_profile_that_names_no_map_objective_seeds_nothing(
    dark: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(dark, "smooth_glass", lambda: None)
    stand, ran = _seeding(monkeypatch, map_label=None)

    assert dark.seed(Path("p.toml"), Path("scratch.json")) == 1

    assert "names no map and scan objectives" in capsys.readouterr().err
    assert ran == []
    assert stand.selected == []
