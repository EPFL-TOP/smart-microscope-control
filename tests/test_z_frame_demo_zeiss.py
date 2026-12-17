"""The frame of Z on ``demo-zeiss``: a z-stack is an absolute move (#968, m4 §15.2 D5).

``demo-zeiss`` serves the Zeiss's own Python devices over ``FakeMTB`` and the
demo camera. Patched to an origin of 0.0 (``fake_mtb_session`` looks ``FakeMTB``
up at its call), it is the stand after a power-on; unpatched, the fake's default
origin keeps it absolute, so every other demo flow keeps moving.
"""

from __future__ import annotations

import functools

import pytest

import smc.testing.fake_mtb as fake_mtb
from smc.hardware import Microscope
from smc.hardware.capabilities import Camera, ZStage
from smc.hardware.errors import SafetyRefusedError
from smc.hardware.profile import Profile
from smc.hardware.stack import acquire_stack
from smc.testing.fixtures import demo_zeiss_toml

pytestmark = pytest.mark.demo


@pytest.fixture
def in_doubt(mm_available: bool, monkeypatch: pytest.MonkeyPatch) -> Microscope:
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    monkeypatch.setattr(
        fake_mtb, "FakeMTB", functools.partial(fake_mtb.FakeMTB, focus_origin_um=0.0)
    )
    return Microscope.open(Profile.load(demo_zeiss_toml()), dry_run=False)


def test_a_z_stack_in_doubt_is_refused_before_any_plane(
    in_doubt: Microscope, monkeypatch: pytest.MonkeyPatch
) -> None:
    with in_doubt as m:
        camera = m.require(Camera)
        snaps: list[int] = []
        real_snap = camera.snap

        def counted() -> object:
            snaps.append(1)
            return real_snap()

        monkeypatch.setattr(camera, "snap", counted)
        z = m.require(ZStage)
        before = z.position_um()
        with pytest.raises(SafetyRefusedError, match="the frame of Z is in doubt"):
            acquire_stack(m, [0.0, 2.0])
        assert snaps == []
        assert z.position_um() == pytest.approx(before, abs=1e-9)


def test_the_unpatched_demo_zeiss_is_absolute_and_moves(
    demo_zeiss_microscope: Microscope,
) -> None:
    frame = demo_zeiss_microscope.z_frame()
    assert frame is not None
    assert frame.absolute is True
    z = demo_zeiss_microscope.require(ZStage)
    assert z.move_to_um(10.0) == pytest.approx(10.0, abs=0.1)
