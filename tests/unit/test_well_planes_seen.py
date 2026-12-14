"""``well-planes`` and the scan on a declared stand: each offset is engaged only once the lock has seen it (m5 §30.13 D60, D68).

The stand is a ``FakeCore.demo_like()`` that declares what the Ti2-E declares: engaging drives Z
to the plane the offset names (``engage_drives_z_to_offset``), so the layer engages only at an
offset it has read locked with the objective in place since the stand was opened (m2 §12.2 D1).
Its autofocus drives Z to ``offset / FACTOR`` (``autofocus_target_um``), the plate's bottom at
0 in every well, and its camera draws a pattern whose contrast peaks where a well's cells are:
B2's at 0, B3's at +15 µm. Every call is in the core's log.
"""

from __future__ import annotations

import json
import math
from collections.abc import Iterator
from pathlib import Path
from typing import cast

import numpy as np
import pytest
import useq
from pymmcore_plus import CMMCorePlus

from smc.hardware import Microscope
from smc.hardware.capabilities import Autofocus, ObjectiveTurret, XYStage
from smc.hardware.profile import Profile
from smc.plugins import PluginRunError, load, parse_params, run_plugin
from smc.plugins.slots import (
    PlateResult,
    ScanResult,
    WellPlanesResult,
    WellRef,
    well_geometry,
)
from smc.run import StageStatus
from smc.testing import FakeCore
from smc.testing.sample_stand import centred_a1_um

FACTOR = 10.0
PLANES_UM = {"B3": 15.0}


def _profile(objective: str) -> Profile:
    """``Profile.demo()`` declaring the Ti2-E's engage, a factor for ``objective`` and an offset jog."""
    dumped = Profile.demo().model_dump()
    dumped["autofocus"] = {
        **dumped["autofocus"],
        "engage_drives_z_to_offset": True,
        "offset_per_um": {objective: FACTOR},
    }
    dumped["safety"] = {
        **dumped["safety"],
        "max_engage_excursion_um": 50.0,
        "max_autofocus_offset_jog": 100.0,
    }
    return Profile.model_validate(dumped)


class _Rig:
    def __init__(self, folder: Path) -> None:
        self.core = FakeCore.demo_like()
        self.core.image_shape = (64, 64)
        opened = Microscope.from_core(cast("CMMCorePlus", self.core), Profile.demo())
        objective = opened.require(ObjectiveTurret).current()
        opened.close()
        self.core = FakeCore.demo_like()
        self.core.image_shape = (64, 64)
        self.microscope = Microscope.from_core(
            cast("CMMCorePlus", self.core), _profile(objective)
        )
        self.plan = useq.WellPlatePlan(
            plate="96-well", a1_center_xy=centred_a1_um("96-well")
        )
        self.core.autofocus_target_um = lambda: self.core.getAutoFocusOffset() / FACTOR
        # The same pattern at every snap, so that only its contrast changes with Z.
        self._pattern = np.random.default_rng(0).random(self.core.image_shape)
        self.core.frame_source = self._frame
        self.run_doc = folder / "run.json"
        refs = tuple(
            WellRef(well=w, x_um=c[0], y_um=c[1])
            for w in ("A1", "H12", "A12")
            for c in (well_geometry(self.plan, w).center_um,)
        )
        entry = load("plate-registration")
        record = run_plugin(
            entry.plugin,
            self.microscope,
            entry.plugin.Params(plate="96-well", refs=refs),
            self.run_doc,
        )
        assert record.status is StageStatus.done, record.error
        assert record.result is not None
        self.plate = PlateResult.model_validate(record.result)

    def _frame(self, x_um: float, y_um: float, z_um: float) -> np.ndarray:
        """A fixed pattern whose contrast peaks at the cells' plane of the well under the stage."""
        here = next(
            (
                well
                for well in PLANES_UM
                if well_geometry(self.plan, well).contains(x_um, y_um)
            ),
            None,
        )
        dz = z_um - (PLANES_UM[here] if here is not None else 0.0)
        amplitude = 400.0 * math.exp(-((dz / 6.0) ** 2))
        return (1000.0 + amplitude * self._pattern).astype(np.uint16)

    def lock_in(self, well: str) -> None:
        """The operator's lock in ``well`` at offset 0, read by this stand (it is seen)."""
        self.microscope.require(XYStage).move_to_um(*self.plate.well_center_um(well))
        self.core.setAutoFocusOffset(0.0)
        self.core.enableContinuousFocus(True)
        assert self.microscope.require(Autofocus).is_locked()

    def run(self, name: str, *pairs: str, resume: bool = False) -> object:
        entry = load(name)
        return run_plugin(
            entry.plugin,
            self.microscope,
            parse_params(entry.plugin.Params, list(pairs)),
            self.run_doc,
            resume=resume,
        )


@pytest.fixture
def rig(tmp_path: Path) -> Iterator[_Rig]:
    made = _Rig(tmp_path)
    try:
        yield made
    finally:
        made.microscope.close()


def _planes(rig: _Rig) -> WellPlanesResult:
    wells = 'wells=["B2", "B3"]'
    with pytest.raises(PluginRunError) as asked:
        rig.run("well-planes", wells)
    assert "waiting for the operator in B3: confirm" in asked.value.reason
    record = rig.run("well-planes", wells, resume=True)
    assert record.status is StageStatus.done, record.error  # type: ignore[attr-defined]
    return WellPlanesResult.model_validate(record.result)  # type: ignore[attr-defined]


def test_each_wells_offset_is_seen_by_its_corrections_relock(rig: _Rig) -> None:
    rig.lock_in("B2")

    planes = _planes(rig)

    b3 = planes.planes[1]
    assert b3.source == "sweep"
    assert b3.pfs_offset == pytest.approx(15.0 * FACTOR, abs=FACTOR)
    # Every engage was at an offset the stand had read locked: none was refused, and the
    # corrections went through the offset, locked, never with force.
    assert not any("force" in line for line in rig.core.log)


def _plan(rig: _Rig) -> None:
    rig.run("scan-plan", "wells=B2,B3", "rows=2", "columns=2", "pixel_size_um=1.0")


def test_the_scan_engages_each_well_at_its_seen_offset(rig: _Rig) -> None:
    rig.lock_in("B2")
    offsets = {p.well: p.pfs_offset for p in _planes(rig).planes}
    _plan(rig)

    record = rig.run(
        "scan",
        "check_plate=false",
        "autofocus=required",
        f"well_offsets={json.dumps(offsets)}",
    )

    assert record.status is StageStatus.done, record.error  # type: ignore[attr-defined]
    frames = ScanResult.model_validate(record.result).frames  # type: ignore[attr-defined]
    for frame in frames:
        assert frame.pfs_offset == pytest.approx(offsets[frame.well])
        assert frame.z_um is not None
        assert abs(frame.z_um - PLANES_UM.get(frame.well, 0.0)) <= 2.0


def test_the_scan_refuses_an_offset_not_seen_with_nothing_switched_on(
    rig: _Rig,
) -> None:
    rig.lock_in("B2")
    _plan(rig)
    rig.core.log.clear()

    with pytest.raises(PluginRunError) as ended:
        rig.run(
            "scan",
            "check_plate=false",
            "autofocus=required",
            'well_offsets={"B2": 0, "B3": 230}',
        )

    assert "has not been seen locked" in ended.value.reason
    after_set = rig.core.log[rig.core.log.index("setAutoFocusOffset(230.0)") :]
    assert not any(line.startswith("enableContinuousFocus(True)") for line in after_set)
