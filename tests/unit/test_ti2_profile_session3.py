"""What Ti2-E session 3 measured (2026-11-10, #401), as the shipped ``profiles/nikon-ti2.toml`` holds it.

The session declared the first-lock keys by hand on the stand's copy of the profile, and a
``git checkout -- profiles\\nikon-ti2.toml`` before the next pull would have dropped them: the
first lock from the floor would have been refused again. These tests run the layer on the
*shipped* file, so that what the stand measured is in git and a first lock needs no hand edit.

The Ti2-E fake is the one of ``test_engage_guard.py`` (the plane PFS drives Z to follows the
offset); only what the fake lacks is changed in the profile (its roles, and a shorter settle).
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import cast

import pytest
from pymmcore_plus import CMMCorePlus, DeviceType
from test_engage_guard import LOCK_TIMEOUT_S, _plane_follows_the_offset, _stand
from test_mm_autofocus import Stand, _ti2_core

from smc.hardware import Microscope
from smc.hardware.capabilities import ObjectiveTurret
from smc.hardware.errors import SafetyRefusedError
from smc.hardware.profile import Profile, RolesSection
from smc.testing import FakeCore, FakeDevice

PROFILES = Path(__file__).resolve().parents[2] / "profiles"
TI2 = PROFILES / "nikon-ti2.toml"
#: Session 3's by-eye focus at the 10x, PFS off (step 5): the plane it focused on.
BY_EYE_Z_UM = 4132.38
FOUR_X, TEN_X, FORTY_X = (
    "1-Plan Fluor 4x",
    "2-Plan Fluor 10x",
    "3-Plan Apo LmbdD0.25 40x",
)


def _shipped() -> Profile:
    """The shipped Ti2-E profile, on the fake's devices.

    The fake has no ``FilterTurret2``, so the role overrides are dropped (the roles
    resolve from what the fake has), and the settle is 0.05 s instead of 1 s: only
    timing differs from the file; every limit and every key is the shipped one.
    """
    shipped = Profile.load(TI2)
    return shipped.model_copy(
        update={
            "roles": RolesSection(),
            "autofocus": shipped.autofocus.model_copy(
                update={"settle_s": 0.05, "lock_timeout_s": LOCK_TIMEOUT_S}
            ),
        }
    )


def _nosepiece_labels() -> list[str]:
    text = (PROFILES / "nikon-ti2.cfg").read_text(encoding="utf-8")
    return re.findall(r"^Label,Nosepiece,\d+,(.+)$", text, flags=re.MULTILINE)


def test_the_profile_declares_the_first_lock_keys_the_stand_measured() -> None:
    loaded = Profile.load(TI2)

    # #98: seen from the side, a falling Z lowers the nosepiece, away from the sample.
    assert loaded.safety.z_away_from_sample == "decreasing"
    # 0 to 20000 read back as written; 30000 read back 24370, where the stand clamps.
    assert loaded.safety.autofocus_offset_soft_limits == (0.0, 20000.0)


def test_a_first_lock_from_the_floor_runs_on_the_shipped_profile_alone() -> None:
    profile = _shipped()
    assert profile.safety.autofocus_offset_soft_limits is not None
    floor = profile.safety.autofocus_offset_soft_limits[0]

    with _stand(profile, offset=floor, z_um=BY_EYE_Z_UM) as stand:
        _plane_follows_the_offset(stand)
        assert stand.af.engage() is True
        # Away from the sample by more than the 50 µm a symmetric band would allow: the
        # one-sided band of a declared direction is what lets the drop through (m2 §12.10 D5).
        assert BY_EYE_Z_UM - stand.z.position_um() > 1000.0


@pytest.mark.parametrize("key", ["autofocus_offset_soft_limits", "z_away_from_sample"])
def test_a_first_lock_is_refused_when_the_profile_lacks_a_key_session_3_declared(
    key: str,
) -> None:
    # Without either key the stand refuses a first lock and names the key: the state of
    # a profile whose hand edit was dropped by a checkout. It proves the test above can fail.
    profile = _shipped()
    bare = profile.model_copy(
        update={"safety": profile.safety.model_copy(update={key: None})}
    )

    with _stand(bare, offset=0.0, z_um=BY_EYE_Z_UM) as stand:
        _plane_follows_the_offset(stand)
        with pytest.raises(SafetyRefusedError, match=re.escape(f"[safety] {key}")):
            stand.af.engage()
        assert stand.core.log == []


def test_every_objective_the_profile_names_is_a_label_of_the_nosepiece() -> None:
    # A label that is not the stand's own is an objective that is unknown, silently.
    labels = _nosepiece_labels()
    assert labels[:3] == [FOUR_X, TEN_X, FORTY_X]

    loaded = Profile.load(TI2)
    named = {
        *loaded.camera.pixel_size_um,
        *loaded.autofocus.offset_per_um,
        *loaded.autofocus.offset_law,
    }
    assert named <= set(labels), sorted(named - set(labels))


@pytest.mark.parametrize(
    ("label", "size_um"),
    [(FOUR_X, 2.73909), (TEN_X, 1.12447), (FORTY_X, 0.276136)],
)
def test_the_turret_gives_the_pixel_size_session_3_calibrated(
    label: str, size_um: float
) -> None:
    # camera-calibration with the lever at 1.0x and binning 1, each at its own step (900,
    # 350 and 100 µm); the fake has no magnifier, so the factor is 1.0 and nothing divides.
    core = FakeCore.demo_like()
    microscope = Microscope.from_core(cast("CMMCorePlus", core), _shipped())
    try:
        turret = microscope.require(ObjectiveTurret)
        assert turret.pixel_size_um(label) == size_um
        # The positions nobody calibrated stay unknown, never a nominal size.
        assert turret.pixel_size_um("4-") == 0.0
    finally:
        microscope.close()


def test_only_the_three_calibrated_objectives_have_a_pixel_size() -> None:
    # The whole table: a size entered for "5-" or "6-" would be a guess that the layer
    # reports as measured (FM-45: a whole value, not the entries one thought of).
    assert Profile.load(TI2).camera.pixel_size_um == {
        FOUR_X: 2.73909,
        TEN_X: 1.12447,
        FORTY_X: 0.276136,
    }


def test_the_shipped_profile_holds_the_10x_offset_law_of_session_8() -> None:
    # The whole table (FM-45): a law for the 40x, or a below_um or probe_below_um not the
    # owner's, would seed a first lock that nothing measured (m2 §12.14 D20, D28, #925, #1047).
    laws = Profile.load(TI2).autofocus.offset_law
    assert {label: law.model_dump() for label, law in laws.items()} == {
        TEN_X: {
            "intercept_um": 3020.3,
            "um_per_unit": 0.1575,
            "z_range_um": (3018.8, 4259.7),
            "below_um": 10.0,
            "probe_below_um": 80.0,
            "measured": (
                "Ti2-E session 8 (2026-12-07, #836, #839), C3 of a Greiner 662892 "
                "24-well plate; the constant moved by -66 to +57 um on the plates of "
                "2026-12-09, 2026-12-10 and 2026-12-15 (#1047), so a first lock reads it "
                "first"
            ),
        }
    }


@contextmanager
def _shipped_law_stand(z_um: float, *, shift_um: float = 0.0) -> Iterator[Stand]:
    """The shipped profile with its 10x law re-keyed to the fake's "10x", PFS following the law.

    The profile -> Microscope -> MMAutofocus hop with the shipped values; PFS, once locked,
    drives Z to the plane the law names, moved by ``shift_um`` where a plate puts it elsewhere.
    """
    profile = _shipped()
    law = profile.autofocus.offset_law[TEN_X]
    keyed = profile.model_copy(
        update={
            "autofocus": profile.autofocus.model_copy(
                update={"offset_law": {"10x": law}}
            )
        }
    )
    with _stand(keyed, offset=0.0, z_um=z_um) as stand:
        core = stand.core
        core.autofocus_target_um = lambda: (
            law.intercept_um
            + shift_um
            + law.um_per_unit * core.getPosition("PFSOffset")
        )
        yield stand


def test_the_shipped_10x_law_seeds_session_9s_lock() -> None:
    # Two locks (m2 §12.14.4): the probe 7201, 80 µm under, then, on the law's own plane, the
    # constant 3020.30 again and the second seed 7646, as one lock gave before.
    with _shipped_law_stand(4234.60) as stand:
        assert stand.af.engage() is True

        assert stand.af.offset_native() == 7646.0
        assert stand.z.position_um() == pytest.approx(4224.545)
        writes = [entry for entry in stand.core.log if "PFSOffset" in entry]
        assert writes == [
            "setPosition('PFSOffset', 7201.0)",
            "setPosition('PFSOffset', 7646.0)",
        ]


def test_the_shipped_10x_law_seeds_the_plate_of_2026_12_09_above_the_old_range() -> (
    None
):
    # Z by eye 4250.2 µm, above the old range's 4239.8, and the plane 52 µm over the law: the
    # probe floor((4250.2 - 80 - 3020.3) / 0.1575) = 7300 lands at 4222.05, the constant reads
    # 3072.30, and the second seed floor((4240.2 - 3072.3) / 0.1575) = 7415 lands 10.04 µm under.
    with _shipped_law_stand(4250.2, shift_um=52.0) as stand:
        assert stand.af.engage() is True

        assert stand.af.offset_native() == 7415.0
        assert stand.z.position_um() == pytest.approx(4240.1625)
        writes = [entry for entry in stand.core.log if "PFSOffset" in entry]
        assert writes == [
            "setPosition('PFSOffset', 7300.0)",
            "setPosition('PFSOffset', 7415.0)",
        ]


def test_locked_at_the_40x_an_offset_write_is_bounded_by_the_z_soft_limit() -> None:
    # What the 40x's factor changes (m2 §12.10 D6): without it a locked offset write at the
    # 40x was refused for want of a factor; with it, the implied-Z check (FM-90) is what bounds
    # the write, by [safety] z_soft_limits_um. The test makes that consequence visible: the
    # day #402 is decided and the 40x line leaves the profile, this test goes with it.
    profile = _shipped()
    assert profile.safety.z_soft_limits_um is not None
    z_um = profile.safety.z_soft_limits_um[1] - 50.0
    nosepiece = FakeDevice(
        "Nosepiece", DeviceType.State, state_labels=tuple(_nosepiece_labels())
    )
    core = _ti2_core(turret=False, extra=[nosepiece])

    with _stand(profile, offset=5388.0, z_um=z_um, core=core) as stand:
        stand.core.setState("Nosepiece", 2)  # the 40x
        stand.engage_directly()
        assert stand.af.is_locked() is True
        stand.core.log.clear()

        # +14612 units at 112.6 units/µm imply +129.8 µm: 4429.8 µm, past the 4350 µm limit.
        with pytest.raises(
            SafetyRefusedError,
            match=r"Z target 4429\.\d+ µm is outside the soft limits \[10\.0, 4350\.0\] µm",
        ):
            stand.af.set_offset_native(20000.0)
        assert stand.core.log == []

        # +4000 units imply +35.5 µm: 4335.5 µm, inside it.
        assert stand.af.set_offset_native(9388.0) == 9388.0
