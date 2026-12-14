"""The ``demo-sample`` variant of ``well-planes``' tests: each well's cells at its own Z, a lock that follows the offset (m5 §30.13).

Not a test module: ``test_well_planes_demo``, ``test_sample_lock_demo`` and
``test_recipe_well_planes_demo`` import it. B2's cells are at 0, B3's at +15 µm and B4's at
+45 µm (``[sample] well_plane_um``, D66); the lock follows the offset (``lock_follows_offset``,
``SampleLock``, D67) at 10 units/µm under the 10x and the 40x; the offset jogs 100 units (10 µm)
at most, so that a correction of 15 µm is two moves.
"""

from __future__ import annotations

from pathlib import Path

from smc.hardware.profile import Profile

DEMO_SAMPLE = Path(__file__).resolve().parents[1] / "profiles" / "demo-sample.toml"
TEN = "Nikon 10X S Fluor"
TWENTY = "Nikon 20X Plan Fluor ELWD"
FORTY = "Nikon 40X Plan Fluor ELWD"
#: Each well's cells, µm; a well not named is at 0.
PLANES_UM = {"B3": 15.0, "B4": 45.0}
#: Offset units per µm under the 10x and the 40x; the 20x has none.
FACTOR = 10.0
#: The offset's jog limit, units: 10 µm a move at ``FACTOR``.
OFFSET_JOG = 100.0


def variant_text(text: str, planes_um: dict[str, float] | None = None) -> str:
    """``demo-sample``'s text with the planes, the lock that follows, the factors and the offset jog."""
    planes = PLANES_UM if planes_um is None else planes_um
    replacements = {
        "# offset_per_um = {}": (
            f'offset_per_um = {{ "{TEN}" = {FACTOR}, "{FORTY}" = {FACTOR} }}\n#'
        ),
        "# max_autofocus_offset_jog = 50.0": f"max_autofocus_offset_jog = {OFFSET_JOG}\n#",
        "# well_plane_um": (
            "well_plane_um = { "
            + ", ".join(f"{well} = {z}" for well, z in planes.items())
            + " }\nlock_follows_offset = true\n#"
        ),
    }
    for old, new in replacements.items():
        assert text.count(old) == 1, old
        text = text.replace(old, new)
    return text


def variant(folder: Path, planes_um: dict[str, float] | None = None) -> Path:
    """The variant written into ``folder``, loaded once to check it says what it was given."""
    path = folder / "demo-sample-planes.toml"
    path.write_text(
        variant_text(DEMO_SAMPLE.read_text(encoding="utf-8"), planes_um),
        encoding="utf-8",
    )
    loaded = Profile.load(path)
    assert loaded.sample is not None
    assert loaded.sample.well_plane_um == (
        PLANES_UM if planes_um is None else planes_um
    )
    assert loaded.sample.lock_follows_offset
    return path
