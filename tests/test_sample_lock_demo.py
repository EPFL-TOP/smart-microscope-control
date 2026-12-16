"""``SampleLock`` and the wells' planes on the ``demo-sample`` variant (m5 §30.13 D66, D67).

The lock holds Z at the plane its offset names, as PFS holds the plate's bottom at the Ti2-E
(FM-118), and each well's cells are sharp at their own plane only. What the plugin and the
recipe rely on is checked here on the stand itself: the follow after each locked call, an XY
move and a Z move under the lock, the objective with no factor, a dry run, and the demo's own
autofocus left as it was without the key.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import numpy as np
import pytest
import useq

from smc.hardware import Microscope
from smc.hardware.capabilities import (
    Autofocus,
    Camera,
    ObjectiveTurret,
    XYStage,
    ZStage,
)
from smc.hardware.profile import Profile
from smc.plugins.cell_focus.algorithm import score_frame
from smc.plugins.slots import well_geometry
from smc.testing.sample_stand import SampleLock, centred_a1_um
from well_planes_stand import DEMO_SAMPLE, FACTOR, PLANES_UM, TWENTY, variant

pytestmark = pytest.mark.demo


@pytest.fixture
def stand(mm_available: bool, tmp_path: Path) -> Iterator[Microscope]:
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    opened = Microscope.open(Profile.load(variant(tmp_path)))
    opened.core.setProperty("XY", "Velocity", "100000")
    try:
        yield opened
    finally:
        opened.close()


def _well_centre(stand: Microscope, well: str) -> tuple[float, float]:
    """The well's centre where the sample puts it: the plate is the section's, not rotated."""
    sample = stand.profile.sample
    assert sample is not None
    plan = useq.WellPlatePlan(
        plate=sample.plate,
        a1_center_xy=centred_a1_um(sample.plate),
        rotation=sample.rotation_deg,
    )
    return well_geometry(plan, well).center_um


def _sharpness(stand: Microscope, well: str, z_um: float) -> float:
    af = stand.require(Autofocus)
    af.disengage()
    stand.require(XYStage).move_to_um(*_well_centre(stand, well))
    stand.require(ZStage).move_to_um(z_um, keep_autofocus=False)
    return score_frame(np.asarray(stand.require(Camera).snap()), "brenner")


def test_the_variant_wraps_the_autofocus_and_the_shipped_profile_does_not(
    stand: Microscope,
) -> None:
    assert isinstance(stand.require(Autofocus), SampleLock)
    with Microscope.open(Profile.load(DEMO_SAMPLE)) as shipped:
        assert not isinstance(shipped.require(Autofocus), SampleLock)


def test_a_wells_cells_are_sharp_at_its_own_plane_and_blurred_at_the_others(
    stand: Microscope,
) -> None:
    b3 = PLANES_UM["B3"]

    assert _sharpness(stand, "B3", b3) > 1.5 * _sharpness(stand, "B3", 0.0)
    assert _sharpness(stand, "B2", 0.0) > 1.5 * _sharpness(stand, "B2", b3)


def test_the_lock_holds_z_at_the_plane_its_offset_names(stand: Microscope) -> None:
    af = stand.require(Autofocus)
    z = stand.require(ZStage)
    z.move_to_um(7.0)
    assert af.offset_native() == 0.0

    assert af.engage()
    assert z.position_um() == pytest.approx(0.0)

    af.set_offset_native(150.0)
    assert z.position_um() == pytest.approx(150.0 / FACTOR)


def test_the_sample_autofocus_passes_first_lock_to_the_stands(
    stand: Microscope, monkeypatch: pytest.MonkeyPatch
) -> None:
    # m2 §12.15 D27: the stand's own autofocus knows which offsets were seen
    # locked, so the wrapper decides nothing and passes the keyword as it is.
    lock = stand.require(Autofocus)
    assert isinstance(lock, SampleLock)
    inner = cast("Any", lock)._inner
    real = inner.engage
    asked: list[bool] = []

    def engage(timeout_s: float | None = None, *, first_lock: bool = True) -> bool:
        asked.append(first_lock)
        return bool(real(timeout_s, first_lock=first_lock))

    monkeypatch.setattr(inner, "engage", engage)

    assert lock.engage(first_lock=False)
    assert stand.require(ZStage).position_um() == pytest.approx(0.0)  # followed
    assert lock.engage()
    assert asked == [False, True]


def test_a_locked_focus_by_um_is_followed_and_returns_the_z_read_after_it(
    stand: Microscope,
) -> None:
    af = stand.require(Autofocus)
    assert af.engage()

    step = af.focus_by_um(10.0)

    assert step.via == "offset"
    assert step.offset_native == pytest.approx(100.0)
    assert step.z_um == pytest.approx(10.0)
    assert stand.require(ZStage).position_um() == pytest.approx(10.0)


def test_an_xy_move_under_the_lock_keeps_z_and_a_z_move_is_undone(
    stand: Microscope,
) -> None:
    af = stand.require(Autofocus)
    z = stand.require(ZStage)
    assert af.engage()
    af.focus_by_um(5.0)

    stand.require(XYStage).move_by_um(4000.0, 0.0, force=True)
    assert z.position_um() == pytest.approx(5.0)

    z.move_to_um(1.0)
    assert z.position_um() == pytest.approx(5.0)
    assert af.is_locked()


def test_with_no_factor_for_the_objective_z_is_left_with_a_warning(
    stand: Microscope, caplog: pytest.LogCaptureFixture
) -> None:
    stand.require(ObjectiveTurret).select(TWENTY, confirm=True)
    af = stand.require(Autofocus)
    z = stand.require(ZStage)
    af.set_offset_native(150.0)
    z.move_to_um(3.0)

    with caplog.at_level(logging.WARNING):
        assert af.engage()

    assert z.position_um() == pytest.approx(3.0)
    assert any(TWENTY in record.getMessage() for record in caplog.records)


def test_a_dry_run_follows_nothing(mm_available: bool, tmp_path: Path) -> None:
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    with Microscope.open(Profile.load(variant(tmp_path)), dry_run=True) as dry:
        z = dry.require(ZStage)
        before = z.position_um()
        dry.require(Autofocus).engage()

        assert z.position_um() == pytest.approx(before)
