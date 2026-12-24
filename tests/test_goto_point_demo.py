"""``goto-point`` through ``run_plugin``: a stage point and its Z in, one XY move and one Z move out (timelapse §3.2, D25).

The demo stage rounds a command to 0.01 µm and travels, so a position is read after the move
has returned (FM-85) and compared within 0.02 µm. Every expected value is written here, never
read from the result's own fields (FM-124).
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path

import pytest
from typer.testing import CliRunner

from recording_autofocus import RecordingAutofocus
from smc.cli import app
from smc.hardware import Microscope
from smc.hardware.capabilities import XY, Autofocus, XYStage, ZStage
from smc.hardware.errors import SafetyRefusedError
from smc.hardware.profile import Profile
from smc.hardware.safety import ZFrame
from smc.plugins import PluginRunError, run_plugin
from smc.plugins.goto_point import (
    GotoPointParams,
    GotoPointPlugin,
    GotoPointResult,
)
from smc.plugins.goto_well import GotoWellParams, GotoWellPlugin, GotoWellResult
from smc.plugins.slots import PlateResult
from smc.run import RunDocument, StageRecord, StageStatus, write_stage

pytestmark = pytest.mark.demo

DRY_LINE = "dry run: the stage did not move; x_um and y_um are the target"
DEMO_SAMPLE = Path(__file__).resolve().parents[1] / "profiles" / "demo-sample.toml"


def _run(
    microscope: Microscope,
    tmp_path: Path,
    *,
    stop: threading.Event | None = None,
    **params: object,
) -> StageRecord:
    return run_plugin(
        GotoPointPlugin(),
        microscope,
        GotoPointParams(**params),  # type: ignore[arg-type]
        tmp_path / "run.json",
        stop=stop,
    )


def _result(record: StageRecord) -> GotoPointResult:
    assert record.status is StageStatus.done
    assert record.result is not None
    return GotoPointResult.model_validate(record.result)


def _where(microscope: Microscope) -> tuple[float, float, float]:
    xy = microscope.require(XYStage).position_um()
    return (xy.x_um, xy.y_um, microscope.require(ZStage).position_um())


def test_the_stage_ends_at_the_point_and_its_z(
    demo_microscope: Microscope, tmp_path: Path
) -> None:
    result = _result(
        _run(demo_microscope, tmp_path, x_um=1234.5, y_um=-678.25, z_um=42.5)
    )
    assert _where(demo_microscope) == pytest.approx((1234.5, -678.25, 42.5), abs=0.02)
    assert result.target_um == (1234.5, -678.25, 42.5)
    assert (result.x_um, result.y_um, result.z_um) == pytest.approx(
        (1234.5, -678.25, 42.5), abs=0.02
    )
    assert result.autofocus_switched_off is False
    assert result.assumed == ()


def test_the_readback_is_where_the_stage_is_not_the_target(
    demo_microscope: Microscope, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stage that stops short shows: the result is the readback, the target beside it (FM-85)."""
    stage = demo_microscope.require(XYStage)
    focus = demo_microscope.require(ZStage)
    real_xy = stage.move_to_um
    real_z = focus.move_to_um

    def short_xy(x_um: float, y_um: float) -> XY:
        landed = real_xy(x_um - 5.0, y_um)
        return XY(x_um=landed.x_um, y_um=landed.y_um)

    def short_z(z_um: float, *, keep_autofocus: bool = True) -> float:
        return real_z(z_um - 2.0, keep_autofocus=keep_autofocus)

    monkeypatch.setattr(stage, "move_to_um", short_xy)
    monkeypatch.setattr(focus, "move_to_um", short_z)
    result = _result(_run(demo_microscope, tmp_path, x_um=400.0, y_um=300.0, z_um=20.0))
    assert result.target_um == (400.0, 300.0, 20.0)
    assert (result.x_um, result.y_um, result.z_um) == pytest.approx(
        (395.0, 300.0, 18.0), abs=0.02
    )


def test_a_stop_before_the_move_keeps_the_autofocus_on_and_sends_nothing(
    demo_microscope: Microscope, tmp_path: Path
) -> None:
    af = RecordingAutofocus(engaged=True)
    demo_microscope.override(Autofocus, af)
    before = _where(demo_microscope)
    stop = threading.Event()
    stop.set()

    record = _run(
        demo_microscope, tmp_path, stop=stop, x_um=100.0, y_um=200.0, z_um=5.0
    )

    assert record.status is StageStatus.stopped
    assert record.result is None
    assert "disengage" not in af.calls
    assert af.engaged is True
    assert _where(demo_microscope) == before


def test_a_stop_during_the_xy_travel_does_not_send_z(
    demo_microscope: Microscope, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    focus = demo_microscope.require(ZStage)
    focus.move_to_um(17.0)
    stage = demo_microscope.require(XYStage)
    real_move = stage.move_to_um
    stop = threading.Event()

    def move_then_stop(x_um: float, y_um: float) -> XY:
        landed = real_move(x_um, y_um)
        stop.set()
        return landed

    monkeypatch.setattr(stage, "move_to_um", move_then_stop)
    record = _run(
        demo_microscope, tmp_path, stop=stop, x_um=100.0, y_um=200.0, z_um=5.0
    )

    assert record.status is StageStatus.stopped
    assert _where(demo_microscope) == pytest.approx((100.0, 200.0, 17.0), abs=0.02)


def test_a_point_with_no_z_leaves_z_where_it_was(
    demo_microscope: Microscope, tmp_path: Path
) -> None:
    demo_microscope.require(ZStage).move_to_um(17.0)
    result = _result(_run(demo_microscope, tmp_path, x_um=-300.0, y_um=400.0))
    assert _where(demo_microscope) == pytest.approx((-300.0, 400.0, 17.0), abs=0.02)
    assert result.target_um == (-300.0, 400.0, None)
    assert result.z_um is None


def test_an_engaged_autofocus_is_switched_off_before_the_move(
    demo_microscope: Microscope,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    af = RecordingAutofocus(engaged=True)
    demo_microscope.override(Autofocus, af)
    stage = demo_microscope.require(XYStage)
    real_move = stage.move_to_um

    def move(x_um: float, y_um: float) -> object:
        af.calls.append("move_to_um")
        return real_move(x_um, y_um)

    monkeypatch.setattr(stage, "move_to_um", move)
    with caplog.at_level(logging.WARNING, logger="smc"):
        result = _result(
            _run(demo_microscope, tmp_path, x_um=100.0, y_um=200.0, z_um=5.0)
        )

    # The switch-off and its read back, then the one XY move, nothing between (FM-223, FM-19).
    assert af.calls[:4] == ["is_engaged", "disengage", "is_engaged", "move_to_um"]
    assert af.engaged is False
    assert result.autofocus_switched_off is True
    assert result.assumed[0] == (
        "the autofocus was switched off before the move, so that no lock crossed a "
        "well's wall: engage it again at the point"
    )
    assert [
        r.getMessage() for r in caplog.records if r.name == "smc.plugins.goto-point"
    ] == [
        "goto-point: the autofocus was switched off before the move to (100.0, 200.0) "
        "µm, so that no lock crosses a well's wall (m2 §12.2 D2): engage it again there"
    ]


def test_an_autofocus_that_stays_on_fails_goto_point_before_the_move(
    demo_microscope: Microscope, tmp_path: Path
) -> None:
    demo_microscope.override(Autofocus, RecordingAutofocus(engaged=True, stays_on=True))
    before = _where(demo_microscope)
    with pytest.raises(PluginRunError) as info:
        _run(demo_microscope, tmp_path, x_um=100.0, y_um=200.0, z_um=5.0)
    assert str(info.value) == (
        "goto-point: the autofocus still reads on after it was switched off before the "
        "move to (100.0, 200.0) µm: the stage did not move: switch it off at the stand, "
        "then run goto-point again"
    )
    assert _where(demo_microscope) == before


def test_a_point_outside_the_soft_limits_is_the_layers_refusal(
    mm_available: bool, tmp_path: Path
) -> None:
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    profile = Profile.demo()
    limited = profile.model_copy(
        update={
            "safety": profile.safety.model_copy(
                update={"xy_soft_limits_um": ((-1000.0, 1000.0), (-500.0, 500.0))}
            )
        }
    )
    microscope = Microscope.open(limited, dry_run=False)
    try:
        before = _where(microscope)
        with pytest.raises(SafetyRefusedError) as info:
            _run(microscope, tmp_path, x_um=0.0, y_um=900.0, z_um=5.0)
        # Not forceable, recorded failed, and nothing moved: Z neither.
        assert info.value.how_to_force == ""
        stored = RunDocument.load(tmp_path / "run.json").stages["goto-point"]
        assert stored.status is StageStatus.failed
        assert stored.result is None
        assert _where(microscope) == before
    finally:
        microscope.close()


def test_a_z_outside_the_soft_limits_is_refused_before_xy_moves(
    demo_microscope: Microscope, tmp_path: Path
) -> None:
    # Profile.demo's Z limits: refused in the layer's words with nothing touched (m4 §15.4
    # D11), and the stage recorded failed (FM-64: nothing caught).
    af = RecordingAutofocus(engaged=True)
    demo_microscope.override(Autofocus, af)
    before = _where(demo_microscope)
    limits = demo_microscope.profile.safety.z_soft_limits_um
    assert limits is not None, "Profile.demo has Z soft limits"
    upper = limits[1]
    with pytest.raises(SafetyRefusedError, match="outside the soft limits"):
        _run(demo_microscope, tmp_path, x_um=10.0, y_um=20.0, z_um=upper + 100.0)
    stored = RunDocument.load(tmp_path / "run.json").stages["goto-point"]
    assert stored.status is StageStatus.failed
    assert _where(demo_microscope) == before
    assert "disengage" not in af.calls


def test_a_z_already_there_in_an_absolute_frame_is_still_sent(
    demo_microscope: Microscope, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Only a frame in doubt leaves the Z move out (m4 §15.4 D11).
    focus = demo_microscope.require(ZStage)
    here = focus.position_um()
    real_z = focus.move_to_um
    sent: list[float] = []

    def move(z_um: float, *, keep_autofocus: bool = True) -> float:
        sent.append(z_um)
        return real_z(z_um, keep_autofocus=keep_autofocus)

    monkeypatch.setattr(focus, "move_to_um", move)
    for frame in (None, ZFrame(True, 6251.949, "", "")):
        monkeypatch.setattr(demo_microscope, "z_frame", lambda frame=frame: frame)
        result = _result(
            _run(demo_microscope, tmp_path, x_um=10.0, y_um=20.0, z_um=here)
        )
        assert result.z_um == pytest.approx(here, abs=0.02)
        assert result.assumed == ()
    assert sent == [here, here]


def test_a_dry_run_says_the_stage_did_not_move(
    demo_microscope_dry: Microscope, tmp_path: Path
) -> None:
    before = _where(demo_microscope_dry)
    record = _run(demo_microscope_dry, tmp_path, x_um=1500.0, y_um=-2500.0, z_um=12.5)
    assert record.dry_run is True
    result = _result(record)
    assert result.assumed == (DRY_LINE,)
    assert (result.x_um, result.y_um, result.z_um) == pytest.approx(
        (1500.0, -2500.0, 12.5), abs=0.02
    )
    assert _where(demo_microscope_dry) == before


def test_smc_run_goto_point_moves_the_demo_sample_stage(
    mm_available: bool, tmp_path: Path
) -> None:
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    run_doc = tmp_path / "run.json"
    result = CliRunner(
        env={"COLUMNS": "200", "SMC_PROFILE": None, "SMC_PROFILES": None}
    ).invoke(
        app,
        [
            "run",
            "goto-point",
            "-p",
            str(DEMO_SAMPLE),
            "--run-doc",
            str(run_doc),
            "--param",
            "x_um=2500",
            "--param",
            "y_um=-1250.5",
            "--param",
            "z_um=33",
        ],
    )
    assert result.exit_code == 0, result.output
    done = _result(RunDocument.load(run_doc).stages["goto-point"])
    assert done.target_um == (2500.0, -1250.5, 33.0)
    assert (done.x_um, done.y_um, done.z_um) == pytest.approx(
        (2500.0, -1250.5, 33.0), abs=0.02
    )


def test_goto_well_still_says_its_well_when_it_switches_off(
    demo_microscope: Microscope, tmp_path: Path
) -> None:
    # The helper made public (D25): goto-well's words are the ones it always said.
    write_stage(
        tmp_path / "run.json",
        StageRecord.model_validate(
            {
                "plugin": "plate-registration",
                "provides": "plate",
                "attempt": "a1",
                "status": "done",
                "started_utc": "2026-12-11T09:00:00Z",
                "finished_utc": "2026-12-11T09:00:00Z",
                "profile": "demo",
                "dry_run": False,
                "smc_version": "0",
                "params": {},
                "result": PlateResult(
                    plate="96-well",
                    a1_center_xy_um=(1000.0, 2000.0),
                    rotation_deg=0.0,
                    method="seed",
                    residual_um=None,
                    scale_error=None,
                    n_refs=1,
                    objective="Nikon 10X S Fluor",
                ).model_dump(mode="json"),
            }
        ),
    )
    demo_microscope.override(Autofocus, RecordingAutofocus(engaged=True, stays_on=True))
    with pytest.raises(PluginRunError) as info:
        run_plugin(
            GotoWellPlugin(),
            demo_microscope,
            GotoWellParams(well="B2"),
            tmp_path / "run.json",
        )
    assert str(info.value) == (
        "goto-well: the autofocus still reads on after it was switched off before the "
        "move to B2: the stage did not move: switch it off at the stand, then go to the "
        "well again"
    )

    demo_microscope.override(Autofocus, RecordingAutofocus(engaged=True))
    record = run_plugin(
        GotoWellPlugin(),
        demo_microscope,
        GotoWellParams(well="B2"),
        tmp_path / "run.json",
    )
    assert record.result is not None
    done = GotoWellResult.model_validate(record.result)
    assert done.assumed[0] == (
        "the autofocus was switched off before the move, so that no lock crossed a "
        "well's wall: engage it again in B2"
    )
