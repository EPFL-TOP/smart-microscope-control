"""The ``[rough]`` table of a profile: the Ti2-E's misbehaviours on the demo-sample stand (m1 §8, #1066).

The section is pure data, and its rules are the whole of its safety: a ``[rough]`` over
a real stand's ``.cfg`` would show a fake as that stand, and one with no sample would
leave the camera with nothing to render. No Micro-Manager is loaded here; which names
``off`` may hold is the catalogue's, checked when the stand opens
(``tests/unit/test_rough_stand.py``).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from smc.hardware.errors import ProfileError
from smc.hardware.profile import Profile, RoughSection

HEAD = '[microscope]\nname = "t"\n'
CFG = '[micromanager]\nconfig = "stand.cfg"\n'
ROUGH = '[rough]\nlike = "nikon-ti2"\n'


def _write(tmp_path: Path, body: str) -> Path:
    # The .cfg a profile names must exist for the profile to load (the loader checks).
    (tmp_path / "stand.cfg").write_text(
        "Property,Core,Initialize,0\n", encoding="utf-8"
    )
    path = tmp_path / "p.toml"
    path.write_text(HEAD + body, encoding="utf-8")
    return path


def _error(tmp_path: Path, body: str) -> str:
    with pytest.raises(ProfileError) as info:
        Profile.load(_write(tmp_path, body))
    return str(info.value)


def _problem(message: str, where: str) -> str:
    """The line of the error that is located at ``where`` (``rough``, ``rough.off``...)."""
    return next(
        line for line in message.splitlines() if line.startswith(f"  - {where}")
    )


def test_a_profile_without_a_rough_table_has_none(tmp_path: Path) -> None:
    assert Profile.load(_write(tmp_path, "")).rough is None
    assert Profile.demo().rough is None


def test_a_rough_table_over_the_sample_stand_loads_with_nothing_off(
    tmp_path: Path,
) -> None:
    profile = Profile.load(_write(tmp_path, "[sample]\n" + ROUGH))

    assert profile.rough == RoughSection(like="nikon-ti2")
    assert profile.rough is not None
    assert profile.rough.off == ()


def test_a_rough_table_loads_the_names_left_off(tmp_path: Path) -> None:
    body = (
        '[sample]\n[rough]\nlike = "nikon-ti2"\noff = ["stop-refused", "z-lands-off"]\n'
    )

    profile = Profile.load(_write(tmp_path, body))

    assert profile.rough is not None
    assert profile.rough.off == ("stop-refused", "z-lands-off")


def test_rough_is_refused_over_a_cfg(tmp_path: Path) -> None:
    # The sample is refused with a .cfg as well, but the rough table's own message
    # names its key: it is the one a person who wrote [rough] reads.
    msg = _error(tmp_path, CFG + "[sample]\n" + ROUGH)

    problem = _problem(msg, "rough")
    assert "[rough]" in problem
    assert "micromanager.config" in problem
    assert "stand.cfg" in problem


def test_rough_is_refused_without_a_sample(tmp_path: Path) -> None:
    msg = _error(tmp_path, ROUGH)

    problem = _problem(msg, "rough")
    assert "[rough] needs [sample]" in problem


def test_rough_is_refused_beside_a_replay(tmp_path: Path) -> None:
    body = '[replay]\nruns = ["run.json"]\n' + ROUGH

    problem = _problem(_error(tmp_path, body), "rough")

    assert "[rough] cannot go with [replay]" in problem


def test_rough_is_refused_beside_a_fake_mtb(tmp_path: Path) -> None:
    # A valid Zeiss-like fake: a .cfg, a sample and [fake_mtb]; [rough] makes it two stands.
    body = CFG + "[sample]\n[fake_mtb]\n" + ROUGH

    problem = _problem(_error(tmp_path, body), "rough")

    assert "[rough] cannot go with [fake_mtb]" in problem


def test_a_name_twice_in_off_is_refused(tmp_path: Path) -> None:
    body = (
        '[sample]\n[rough]\nlike = "nikon-ti2"\n'
        'off = ["stop-refused", "z-lands-off", "stop-refused"]\n'
    )

    problem = _problem(_error(tmp_path, body), "rough.off")

    assert "'stop-refused' twice" in problem


def test_a_catalogue_that_is_not_nikon_ti2_is_refused(tmp_path: Path) -> None:
    body = '[sample]\n[rough]\nlike = "zeiss-axio"\n'

    problem = _problem(_error(tmp_path, body), "rough.like")

    assert "nikon-ti2" in problem


def test_a_rough_table_needs_its_catalogue(tmp_path: Path) -> None:
    problem = _problem(_error(tmp_path, "[sample]\n[rough]\n"), "rough.like")

    assert "required" in problem.lower()


def test_an_unknown_rough_key_is_refused(tmp_path: Path) -> None:
    body = '[sample]\n[rough]\nlike = "nikon-ti2"\non = ["stop-refused"]\n'

    problem = _problem(_error(tmp_path, body), "rough.on")

    assert "unknown key in [rough]" in problem


def test_a_sample_that_failed_leaves_its_own_error_alone(tmp_path: Path) -> None:
    # `[sample]` with a boolean number is refused by its own validator; the rough
    # table then must not add "needs [sample]" to an error about the sample itself.
    body = "[sample]\ncells_per_well = true\n" + ROUGH

    msg = _error(tmp_path, body)

    assert not any(line.startswith("  - rough") for line in msg.splitlines())
