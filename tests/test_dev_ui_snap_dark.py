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

from smc.plugins.kept_times import read_times
from smc.recipes.plate_to_nis import PLATE_TO_NIS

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
    # The walks draw through this script (``smooth_glass``), so there is one definition of the
    # glass; what each objective's frames of a walk get is pinned under the walks' own fixture
    # (``test_the_walks_draw_each_objectives_frames_over_the_glass_it_reads``). The numbers are
    # measured (#946, #1044): a change of them is a change of what the walks see.
    assert (dark.TEXTURE_STD, dark.NOISE_STD) == (20.0, 55.0)


def test_smoothing_the_glass_wraps_the_plate_sample_in_this_process(
    dark: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    from smc.testing import sample_stand

    real = sample_stand.PlateSample
    monkeypatch.setattr(sample_stand, "PlateSample", real)  # restored at the end

    dark.smooth_glass()

    drawn = sample_stand.PlateSample
    assert isinstance(drawn, functools.partial)
    assert issubclass(drawn.func, real)
    assert drawn.keywords == {"texture_std": 20.0, "noise_std": 55.0}


def test_a_40x_frame_is_drawn_over_the_demos_own_glass_and_a_10x_frame_over_the_smooth_one(
    dark: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The survey reads the 10x's frames only; the 40x's check of the kept calibration reads the
    # glass of its own frames (#1025). The sample is the same object for both, and the pixel
    # size of the frame says which glass the call draws, so a run that turns the turret back
    # and forth gets each objective's glass every time and not the last one's.
    import numpy as np

    from smc.testing import sample_stand

    real = sample_stand.PlateSample
    monkeypatch.setattr(sample_stand, "PlateSample", real)  # restored at the end
    seen: list[tuple[float, float, float]] = []

    def spy(self: Any, *args: Any, pixel_size_um: float, **kwargs: Any) -> Any:
        seen.append((pixel_size_um, self.texture_std, self.noise_std))
        return np.zeros((2, 2), dtype=np.uint16)

    monkeypatch.setattr(real, "render", spy)
    dark.smooth_glass()
    sample = sample_stand.PlateSample("96-well")

    for pixel_um in (1.0, 0.25, 1.0, 0.25):
        sample.render(0.0, 0.0, 0.0, shape=(8, 8), pixel_size_um=pixel_um)

    assert seen == [
        (1.0, 20.0, 55.0),
        (0.25, 40.0, 20.0),
        (1.0, 20.0, 55.0),
        (0.25, 40.0, 20.0),
    ]
    assert (sample.texture_std, sample.noise_std) == (20.0, 55.0)


def test_the_threshold_between_the_glasses_lies_between_the_demo_stands_two_pixel_sizes(
    dark: ModuleType,
) -> None:
    # The glass is chosen by the pixel size that ``render`` receives, and a test that feeds it
    # literal sizes does not say what the stand hands it. The profile's sizes are the camera's
    # before the demo core's magnification factor (measured: 0.65 reaches ``render`` as 1.0 and
    # 0.1625 as 0.25, through ``StandSampleCamera.snap``): the factor scales both, so a threshold
    # between the profile's two is between the two that arrive, and a threshold that is not
    # sends the 40x back to the survey's glass or the 10x to the fine one without a test going red.
    from smc.hardware.profile import Profile

    loaded = Profile.load(ROOT / "profiles" / "demo-sample.toml")
    sizes = loaded.camera.pixel_size_um
    ten_um = sizes[str(loaded.recipe.map_label)]
    forty_um = sizes[str(loaded.recipe.scan_objective)]

    assert forty_um < dark.FINE_PIXEL_UM <= ten_um


def test_smoothing_the_glass_twice_in_a_process_replaces_the_first_and_does_not_stack(
    dark: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    # ``smooth_glass`` subclasses the sample's own class, not what the name is bound to now: a
    # second call that took the first's ``functools.partial`` for a base raised ``TypeError``.
    from smc.testing import sample_stand, synthetic

    monkeypatch.setattr(sample_stand, "PlateSample", sample_stand.PlateSample)

    dark.smooth_glass()
    first = sample_stand.PlateSample
    dark.smooth_glass()
    second = sample_stand.PlateSample

    assert isinstance(second, functools.partial)
    assert second is not first
    assert second.func.__mro__[1] is synthetic.PlateSample
    assert second.keywords == {"texture_std": 20.0, "noise_std": 55.0}


def test_a_40x_frame_that_cannot_be_rendered_leaves_the_smooth_glass_in_place(
    dark: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The sample is shared by every frame of the server: a render that raised (a blur too large
    # for the frame, a pixel size out of range) must not leave the next 10x frame over the 40x's
    # glass, which the survey would read as rough and ban.
    from smc.testing import sample_stand

    real = sample_stand.PlateSample
    monkeypatch.setattr(sample_stand, "PlateSample", real)  # restored at the end

    def refuse(self: Any, *args: Any, **kwargs: Any) -> Any:
        raise ValueError("a frame too large")

    monkeypatch.setattr(real, "render", refuse)
    dark.smooth_glass()
    sample = sample_stand.PlateSample("96-well")

    with pytest.raises(ValueError, match="too large"):
        sample.render(0.0, 0.0, 0.0, shape=(8, 8), pixel_size_um=0.25)

    assert (sample.texture_std, sample.noise_std) == (20.0, 55.0)


def test_the_checks_probes_read_a_40x_frame_of_the_walks_glass_with_room_over_the_bound(
    dark: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    # What failed a run in several (#1025): after the focus question at the scan objective the
    # recipe checks the kept calibration at B2's centre, and over the survey's glass its two
    # peaks stood 1.3 to 2.0 times the next for 1.5 asked, on 8 draws of 120. Six draws of the
    # sample's noise, each a reference frame and the two probes of the walk's kept calibration
    # (a 0.25 um pixel, 32 um probes: 128 px), must all read at twice the bound. Over the survey's
    # glass the least of six stands at about 1.4, so this test fails if the 40x is drawn over it.
    # The sample is seeded, so these are the same twelve ratios on every run (the least, 5.9); the
    # margin over other draws was measured apart (#1025: 5.0 over 100 draws, and 5.5 over 200 at
    # other offsets of the generator), which a pin over a fixed sequence does not repeat.
    import useq

    from smc.hardware.profile import Profile
    from smc.plugins.camera_calibration.algorithm import (
        MIN_PEAK_RATIO,
        check_window_px,
        measure_shift_near,
    )
    from smc.plugins.slots import well_geometry
    from smc.plugins.slots.plate import plate_definition
    from smc.testing import sample_stand

    monkeypatch.setattr(sample_stand, "PlateSample", sample_stand.PlateSample)
    dark.smooth_glass()
    section = Profile.load(ROOT / "profiles" / "demo-sample.toml").sample
    assert section is not None
    sample = sample_stand.sample_of(section)
    plan = useq.WellPlatePlan(
        plate=plate_definition(section.plate, mirrored=False),
        a1_center_xy=sample_stand.centred_a1_um(section.plate),
    )
    centre_x_um, centre_y_um = well_geometry(plan, "B2").center_um
    probe_um, pixel_um, shape = 32.0, 0.25, (512, 512)
    # The content moves against the stage: the shifts of an upright camera of that pixel.
    probes = (
        ((probe_um, 0.0), (-probe_um / pixel_um, 0.0)),
        ((0.0, probe_um), (0.0, probe_um / pixel_um)),
    )

    def frame(dx_um: float, dy_um: float) -> Any:
        return sample.render(
            centre_x_um + dx_um,
            centre_y_um + dy_um,
            0.0,
            shape=shape,
            pixel_size_um=pixel_um,
        )

    ratios: list[float] = []
    for _draw in range(6):
        reference = frame(0.0, 0.0)
        for (dx_um, dy_um), expected_px in probes:
            near = measure_shift_near(
                reference,
                frame(dx_um, dy_um),
                expected_px,
                radius_px=check_window_px(expected_px),
            )
            ratios.append(near.peak_ratio)

    assert min(ratios) >= 2 * MIN_PEAK_RATIO, ratios


def test_serving_runs_the_cli_with_the_arguments_after_the_glass_and_the_model_server(
    dark: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    import smc.cli

    order: list[object] = []
    monkeypatch.setattr(dark, "smooth_glass", lambda: order.append("glass"))
    monkeypatch.setattr(dark, "fake_cell_models", lambda: order.append("models"))
    monkeypatch.setattr(smc.cli, "main", lambda: order.append(tuple(sys.argv)))
    monkeypatch.setattr(sys, "argv", list(sys.argv))

    assert dark.serve(["ui", "plate", "--port", "5006"]) == 0

    assert order == ["glass", "models", ("smc", "ui", "plate", "--port", "5006")]


def test_the_served_cell_model_is_answered_by_a_fake_server_in_this_process(
    dark: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    # m5 §41 D11: the walk of the cells needs a model server and no torch. The real client asks
    # the address in ``SMC_MODEL_SERVER`` and opens it with ``served.open_wire``: a shim that left
    # either alone would show ``No classes: ...`` only at the next /ui-check, ten minutes in.
    import numpy as np

    from smc.inference import served
    from smc.plugins.cells.plugin import CellsParams, resolve_model
    from smc.testing import DarkCellsDetector

    monkeypatch.setenv(served.SERVER_ENV, "")  # both put back at the end
    monkeypatch.setattr(served, "open_wire", served.open_wire)

    dark.fake_cell_models()

    resolved = resolve_model(
        CellsParams.model_validate({}),
        frame_shape_px=(512, 512),
        frame_um_per_px=0.25,
    )
    rows, cols = np.ogrid[:512, :512]
    # Noisy glass: the blob detector finds nothing on a frame with no noise at all.
    glass = np.random.default_rng(0).integers(880, 920, size=(512, 512))
    frame = glass.astype(np.uint16)
    frame[(rows - 128) ** 2 + (cols - 128) ** 2 <= 24**2] = 100
    frame[(rows - 360) ** 2 + (cols - 300) ** 2 <= 24**2] = 100

    found = resolved.detector.detect(frame)

    assert tuple(resolved.detector.classes) == tuple(DarkCellsDetector().classes)
    assert len(found) == 2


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
        lambda profile, scratch, **kw: (
            seen.append(("seed", (profile, scratch, kw))) or 9
        ),
    )

    assert dark.main(["serve", "ui", "plate"]) == 7
    assert dark.main(["seed", "p.toml", "s.json"]) == 9
    assert dark.main(["seed", "p.toml", "s.json", "--no-times"]) == 9
    assert seen == [
        ("serve", ["ui", "plate"]),
        ("seed", (Path("p.toml"), Path("s.json"), {})),
        ("seed", (Path("p.toml"), Path("s.json"), {"times": False})),
    ]

    for wrong in (
        [],
        ["serve"],
        ["seed", "p.toml"],
        ["seed", "a", "b", "c"],
        ["seed", "a", "b", "--no-times", "d"],
        ["run"],
    ):
        assert dark.main(wrong) == 2
    err = capsys.readouterr().err
    assert dark.USAGE in err
    assert "[--no-times]" in dark.USAGE
    assert len(seen) == 3


class _Stand:
    """What ``Microscope.open`` answers: it records the turret's moves and that it was closed."""

    def __init__(self, *, velocity: bool = True) -> None:
        self.selected: list[tuple[str, bool]] = []
        self.properties: list[tuple[str, str, str]] = []
        self.closed = False
        # The demo's XY has a Velocity, and the rough Ti2-E's too (m1 §8 D23); a fake that
        # moves at once has none.
        self.core = SimpleNamespace(
            hasProperty=lambda device, name: (
                velocity and (device, name) == ("XY", "Velocity")
            ),
            setProperty=lambda *args: self.properties.append(args),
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
    velocity: bool = True,
) -> tuple[_Stand, list[tuple[Any, ...]]]:
    """The fakes ``seed`` reaches through its imports: a profile, a stand, the plugin and its runs."""
    import smc.hardware
    import smc.hardware.profile
    import smc.plugins
    from smc.run import StageStatus

    stand = _Stand(velocity=velocity)
    ran: list[tuple[Any, ...]] = []
    outcomes = iter(statuses if statuses is not None else ["done", "done"])
    profile = SimpleNamespace(
        microscope=SimpleNamespace(name="demo-sample"),
        recipe=SimpleNamespace(scan_objective=FORTY, map_label=map_label),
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
    # The times made up for the picture (m5 §40.4), which the rail of `tool-going-scan` draws.
    kept = read_times(
        profile="demo-sample",
        recipe=PLATE_TO_NIS.name,
        recipe_version=PLATE_TO_NIS.version,
    )
    assert kept is not None
    assert kept.wells == 2
    assert kept.seconds == {step.key: 60.0 for step in PLATE_TO_NIS.steps}


def test_the_seed_asked_for_no_times_keeps_none(
    dark: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A person's walk (walk_stand.py, #1215) shows no time left, as a first run at a stand does:
    # the calibrations are kept all the same.
    monkeypatch.setattr(dark, "smooth_glass", lambda: None)
    _, ran = _seeding(monkeypatch)

    assert dark.seed(Path("p.toml"), Path("scratch.json"), times=False) == 0

    assert len(ran) == 2
    assert (
        read_times(
            profile="demo-sample",
            recipe=PLATE_TO_NIS.name,
            recipe_version=PLATE_TO_NIS.version,
        )
        is None
    )


def test_seeding_a_stand_whose_xy_has_no_velocity_writes_no_property(
    dark: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A `FakeCore` XY that moves at once (the default, `demo_like()`) has no Velocity: the write
    # would raise, and the seed would end before its first calibration.
    monkeypatch.setattr(dark, "smooth_glass", lambda: None)
    stand, ran = _seeding(monkeypatch, velocity=False)

    assert dark.seed(Path("p.toml"), Path("scratch.json")) == 0

    assert stand.properties == []
    assert len(ran) == 2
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
    assert (
        read_times(
            profile="demo-sample",
            recipe=PLATE_TO_NIS.name,
            recipe_version=PLATE_TO_NIS.version,
        )
        is None
    )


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
