"""The profile's ``[focus_plane]`` table: under which objective's focus a glass plane lies (m3 §29, #731).

The Ti2-E's 40x cells and beads lay under the 10x's focus at every visit, and the one plane seen
above it held objects in suspension. The sign is stand knowledge, so it is a profile fact with its
provenance, held to the standard of every value a profile gives the layer: no blank label, no
objective checked against itself, and no relation that nobody saw at the stand.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from smc.hardware.errors import ProfileError
from smc.hardware.profile import FocusPlaneSection, Profile

PROFILES = Path(__file__).resolve().parents[2] / "profiles"
TEN_X = "2-Plan Fluor 10x"
FORTY_X = "3-Plan Apo LmbdD0.25 40x"


def _write(path: Path, body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('[microscope]\nname = "t"\n' + body, encoding="utf-8")
    return path


def _load_error(tmp_path: Path, body: str) -> str:
    with pytest.raises(ProfileError) as info:
        Profile.load(_write(tmp_path / "p.toml", body))
    return str(info.value)


def test_no_objective_is_checked_by_default() -> None:
    focus_plane = Profile.demo().focus_plane

    assert focus_plane.glass_under_focus_of == {}
    assert focus_plane.measured == ""
    assert FocusPlaneSection().glass_under_focus_of == {}


def test_a_relation_loads_from_toml_with_quoted_labels(tmp_path: Path) -> None:
    body = (
        "[focus_plane]\n"
        f'glass_under_focus_of = {{ "{FORTY_X}" = "{TEN_X}" }}\n'
        'measured = "2026-12-01, session 7 (#737, F16)"\n'
    )

    loaded = Profile.load(_write(tmp_path / "p.toml", body)).focus_plane

    # Labels with spaces, a dot and a leading digit survive as keys and values.
    assert loaded.glass_under_focus_of == {FORTY_X: TEN_X}
    assert loaded.measured == "2026-12-01, session 7 (#737, F16)"


@pytest.mark.parametrize(
    "measured", [None, '""', '"   "'], ids=["none", "empty", "blank"]
)
def test_a_relation_without_its_provenance_is_refused(
    tmp_path: Path, measured: str | None
) -> None:
    body = f'[focus_plane]\nglass_under_focus_of = {{ "{FORTY_X}" = "{TEN_X}" }}\n'
    if measured is not None:
        body += f"measured = {measured}\n"

    message = _load_error(tmp_path, body)

    assert "focus_plane" in message
    assert (
        'glass_under_focus_of needs measured = "<date>, session N (#issue)": '
        "a relation nobody saw at the stand is a guess"
    ) in message


def test_a_measured_without_a_relation_is_accepted(tmp_path: Path) -> None:
    body = '[focus_plane]\nmeasured = "2026-12-01"\n'

    assert Profile.load(_write(tmp_path / "p.toml", body)).focus_plane.measured


@pytest.mark.parametrize(
    ("entry", "words"),
    [
        (
            f'"" = "{TEN_X}"',
            "glass_under_focus_of must name an objective by its turret label: "
            'give { "<objective>" = "<its reference objective>" }, not an empty one',
        ),
        (
            f'"  " = "{TEN_X}"',
            "glass_under_focus_of must name an objective by its turret label",
        ),
        (
            f'"{FORTY_X}" = ""',
            f"glass_under_focus_of['{FORTY_X}'] must name the objective under whose "
            "focus its glass plane lies, not an empty one; remove the entry to leave "
            f"{FORTY_X!r} unchecked",
        ),
        (
            f'"{FORTY_X}" = " "',
            f"glass_under_focus_of['{FORTY_X}'] must name the objective under whose focus",
        ),
    ],
    ids=["empty-key", "blank-key", "empty-value", "blank-value"],
)
def test_a_blank_objective_label_is_refused(
    tmp_path: Path, entry: str, words: str
) -> None:
    body = f'[focus_plane]\nglass_under_focus_of = {{ {entry} }}\nmeasured = "x"\n'

    message = _load_error(tmp_path, body)

    assert "focus_plane.glass_under_focus_of" in message
    assert words in message


def test_an_objective_checked_against_its_own_focus_is_refused(tmp_path: Path) -> None:
    body = f'[focus_plane]\nglass_under_focus_of = {{ "{TEN_X}" = "{TEN_X}" }}\nmeasured = "x"\n'

    message = _load_error(tmp_path, body)

    assert (
        f"glass_under_focus_of['{TEN_X}'] names {TEN_X!r} itself: an objective's "
        "glass plane is checked against another objective's focus"
    ) in message


def test_an_unknown_key_in_focus_plane_lists_the_allowed_keys(tmp_path: Path) -> None:
    message = _load_error(tmp_path, "[focus_plane]\nglass_under = {}\n")

    assert "allowed keys: glass_under_focus_of, measured" in message


def test_the_ti2_profile_puts_the_40x_glass_plane_under_the_10x_focus() -> None:
    loaded = Profile.load(PROFILES / "nikon-ti2.toml")

    # The 4x is not named: nothing is known about it.
    assert loaded.focus_plane.glass_under_focus_of == {FORTY_X: TEN_X}
    assert "session 7 (#737, F16)" in loaded.focus_plane.measured
    # Its labels are the objectives the profile measured a pixel size for.
    named = {
        *loaded.focus_plane.glass_under_focus_of,
        *loaded.focus_plane.glass_under_focus_of.values(),
    }
    assert named <= set(loaded.camera.pixel_size_um)
