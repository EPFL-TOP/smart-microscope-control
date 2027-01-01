"""``demo-zeiss`` with a ``Channel`` group of the test's own, for the lit-frame tests (m4 §13.7, #862).

``demo-zeiss`` has a ``Channel`` group of its own (timelapse §4.10 D93), and the
lit-frame tests need presets of their own, built from labels they choose, or no
group at all. So a test copies ``demo-zeiss.toml`` and ``.cfg`` into its
``tmp_path``, drops the ``.cfg``'s ``#py ConfigGroup,`` lines and appends ``BF``
and ``GFP`` lines built from the labels ``FakeMTB`` itself offers: read from a
throwaway open of the demo, never typed. ``lines=[]`` gives a stand with no
``Channels`` at all. ``demo-zeiss``'s own files stay untouched.
"""

from __future__ import annotations

import functools
from dataclasses import dataclass
from pathlib import Path

from smc.hardware.microscope import Microscope

PROFILES = Path(__file__).resolve().parents[1] / "profiles"
DEMO_ZEISS_TOML = PROFILES / "demo-zeiss.toml"
DEMO_ZEISS_CFG = PROFILES / "demo-zeiss.cfg"


@dataclass(frozen=True)
class ChannelLabels:
    """What ``FakeMTB`` offers, read from the core: one value of each kind for ``BF`` and ``GFP``."""

    led: str
    reflector_bf: str
    reflector_gfp: str
    sideport: str


@functools.cache
def fake_labels() -> ChannelLabels:
    """The labels of ``FakeMTB``'s Colibri, reflector and sideport, from a throwaway open of ``demo-zeiss``."""
    with Microscope.open(DEMO_ZEISS_TOML) as stand:
        core = stand.core
        leds = [
            v for v in core.getAllowedPropertyValues("Colibri", "LED") if v != "None"
        ]
        reflectors = list(core.getAllowedPropertyValues("Reflector", "Label"))
        sideports = list(core.getAllowedPropertyValues("Sideport", "Label"))
    # A cube that is not the first, so that GFP changes what BF leaves.
    assert len(set(reflectors)) >= 2
    assert len(sideports) >= 2
    assert leds
    return ChannelLabels(
        led=leds[0],
        reflector_bf=reflectors[0],
        reflector_gfp=reflectors[1],
        sideport=sideports[1],
    )


def channel_lines(
    labels: ChannelLabels, *, gfp_exposure_ms: float | None = None
) -> list[str]:
    """The ``#py ConfigGroup`` lines of ``BF`` and ``GFP``, ``Core,Shutter`` first, as the stand's ``.cfg`` writes them.

    The stand's own presets set no exposure; ``gfp_exposure_ms`` gives ``GFP``
    one, so that a test can tell a select that ran before ``--exposure-ms`` from
    one that ran after it.
    """
    rows = {
        "BF": [
            ("Core", "Shutter", "TLShutter"),
            ("Colibri", "LED", "None"),
            ("Reflector", "Label", labels.reflector_bf),
            ("Sideport", "Label", labels.sideport),
        ],
        "GFP": [
            ("Core", "Shutter", "Colibri"),
            ("Colibri", "LED", labels.led),
            ("Colibri", "Intensity", "10"),
            ("Reflector", "Label", labels.reflector_gfp),
            ("Sideport", "Label", labels.sideport),
        ],
    }
    if gfp_exposure_ms is not None:
        rows["GFP"].append(("Camera", "Exposure", f"{gfp_exposure_ms:g}"))
    return [
        f"#py ConfigGroup,Channel,{preset},{device},{prop},{value}"
        for preset, settings in rows.items()
        for device, prop, value in settings
    ]


def channel_stand(
    folder: Path,
    *,
    gfp_exposure_ms: float | None = None,
    lines: list[str] | None = None,
) -> Path:
    """A copy of ``demo-zeiss`` in ``folder`` with the channels appended; the copy's ``.toml``.

    The copy opens as ``demo-zeiss`` does (its ``[fake_mtb]`` table serves the
    Python devices, its ``.cfg`` sits beside it), with the slot on the Colibri
    and the LED the demo's own startup line chooses; a test that needs the
    stand as the real one opens, with none chosen, sets ``LED`` to ``None``.
    The ``.cfg``'s own ``#py ConfigGroup,`` lines are left out, and ``lines``
    replaces the channels built from ``FakeMTB``'s labels (a test of how the
    stand's own lines load); ``lines=[]`` gives a stand with no ``Channels``.
    """
    if lines is None:
        lines = channel_lines(fake_labels(), gfp_exposure_ms=gfp_exposure_ms)
    own = DEMO_ZEISS_CFG.read_text(encoding="utf-8").splitlines()
    cfg = [line for line in own if not line.startswith("#py ConfigGroup,")]
    (folder / "demo-zeiss.cfg").write_text(
        "\n".join([*cfg, *lines]) + "\n", encoding="utf-8"
    )
    toml = folder / "demo-zeiss.toml"
    toml.write_text(DEMO_ZEISS_TOML.read_text(encoding="utf-8"), encoding="utf-8")
    return toml
