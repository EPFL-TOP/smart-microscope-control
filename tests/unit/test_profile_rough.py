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

PROFILES = Path(__file__).resolve().parents[2] / "profiles"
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


def test_the_plate_is_the_first_by_default_and_a_rough_table_may_name_another(
    tmp_path: Path,
) -> None:
    assert RoughSection(like="nikon-ti2").plate == 1
    body = '[sample]\n[rough]\nlike = "nikon-ti2"\nplate = 2\n'

    profile = Profile.load(_write(tmp_path, body))

    assert profile.rough is not None
    assert profile.rough.plate == 2


@pytest.mark.parametrize(
    ("value", "words"),
    [
        pytest.param("0", "counts from 1", id="zero"),
        pytest.param("-1", "counts from 1", id="negative"),
        pytest.param("true", "not a boolean", id="true"),
        pytest.param("false", "not a boolean", id="false"),
        pytest.param("1.5", "integer", id="a-fraction"),
        pytest.param('"one"', "integer", id="a-text"),
    ],
)
def test_rough_plate_refuses_zero_negative_and_a_bool(
    tmp_path: Path, value: str, words: str
) -> None:
    body = f'[sample]\n[rough]\nlike = "nikon-ti2"\nplate = {value}\n'

    problem = _problem(_error(tmp_path, body), "rough.plate")

    assert words in problem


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


def test_the_rough_profile_is_demo_sample_but_for_its_name_its_rough_table_and_the_ti2s_stop_refusal() -> (
    None
):
    # The guard against drift: a key added to demo-sample.toml alone turns this red,
    # which is meant (m1 §8, D1). `microscope`, `rough` and `safety` are the three
    # tables D1 and D5 give the rough stand of its own.
    sample = Profile.load(PROFILES / "demo-sample.toml")
    rough = Profile.load(PROFILES / "demo-sample-rough.toml")
    own = {"microscope", "rough", "safety"}

    assert rough.model_dump(exclude=own) == sample.model_dump(exclude=own)
    assert rough.microscope.name == "demo-sample-rough"
    assert rough.rough == RoughSection(like="nikon-ti2")
    assert sample.rough is None
    safety, safety_of_sample = rough.safety.model_dump(), sample.safety.model_dump()
    assert {k for k in safety if safety[k] != safety_of_sample[k]} == {
        "stop_refused_by",
        "max_segment_um",
        "max_z_segment_um",
    }
    # What nikon-ti2.toml declares for a misbehaviour it switches on (D5); its
    # autofocus_offset is left out: the demo has no such role.
    assert [role.value for role in rough.safety.stop_refused_by] == [
        "xy_stage",
        "focus",
    ]
    assert rough.safety.max_segment_um == 5000.0
    assert rough.safety.max_z_segment_um == 100.0


def test_the_rough_profiles_declarations_are_the_ti2s() -> None:
    ti2 = Profile.load(PROFILES / "nikon-ti2.toml")
    rough = Profile.load(PROFILES / "demo-sample-rough.toml")

    assert rough.safety.max_segment_um == ti2.safety.max_segment_um
    assert rough.safety.max_z_segment_um == ti2.safety.max_z_segment_um
    assert set(rough.safety.stop_refused_by) <= set(ti2.safety.stop_refused_by)
