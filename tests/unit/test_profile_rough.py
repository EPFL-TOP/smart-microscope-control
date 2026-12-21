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
ROUGH_ZEISS = '[rough]\nlike = "zeiss-observer7"\n'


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


def test_the_unknown_catalogue_message_lists_both(tmp_path: Path) -> None:
    body = '[sample]\n[rough]\nlike = "zeiss-axio"\n'

    problem = _problem(_error(tmp_path, body), "rough.like")

    assert "nikon-ti2" in problem
    assert "zeiss-observer7" in problem


def test_the_zeiss_catalogue_loads_over_a_cfg_a_fake_mtb_and_a_sample(
    tmp_path: Path,
) -> None:
    # m1 section 8 D15, rule 1: the Zeiss's rough stand is the Zeiss-like demo's three tables
    # and its own; the .cfg is [fake_mtb]'s own validator's business, so a .cfg is accepted here.
    body = CFG + "[sample]\n[fake_mtb]\n" + ROUGH_ZEISS

    profile = Profile.load(_write(tmp_path, body))

    assert profile.rough == RoughSection(like="zeiss-observer7")
    assert profile.rough is not None
    assert profile.rough.off == ()
    assert profile.fake_mtb is not None


def test_the_zeiss_catalogue_loads_the_names_left_off(tmp_path: Path) -> None:
    body = (
        CFG
        + "[sample]\n[fake_mtb]\n"
        + '[rough]\nlike = "zeiss-observer7"\noff = ["login-hangs"]\n'
    )

    profile = Profile.load(_write(tmp_path, body))

    assert profile.rough is not None
    assert profile.rough.off == ("login-hangs",)


def test_the_zeiss_catalogue_is_refused_without_a_fake_mtb(tmp_path: Path) -> None:
    # The demo configuration with a sample and no [fake_mtb]: the catalogue's devices are the
    # Python ones over a fake, and without [fake_mtb] there is none to serve them.
    problem = _problem(_error(tmp_path, "[sample]\n" + ROUGH_ZEISS), "rough")

    assert "[rough]" in problem
    assert "[fake_mtb]" in problem
    assert "zeiss-observer7" in problem


def test_the_zeiss_catalogue_is_refused_without_a_sample(tmp_path: Path) -> None:
    problem = _problem(_error(tmp_path, CFG + "[fake_mtb]\n" + ROUGH_ZEISS), "rough")

    assert "[rough] needs [sample]" in problem


def test_the_zeiss_catalogue_is_refused_beside_a_replay(tmp_path: Path) -> None:
    # `[replay]` and `[fake_mtb]` cannot both load (a replay needs the demo configuration and
    # `[fake_mtb]` a .cfg), so the replay is what [rough] sees here, and what it names first.
    body = '[replay]\nruns = ["run.json"]\n' + ROUGH_ZEISS

    problem = _problem(_error(tmp_path, body), "rough")

    assert "[rough] cannot go with [replay]" in problem


def test_the_zeiss_catalogue_leaves_a_fake_mtb_that_failed_its_own_error_alone(
    tmp_path: Path,
) -> None:
    # `[fake_mtb]` over the demo configuration is refused by its own validator; [rough]
    # must not add "needs [fake_mtb]" to an error about the fake itself (as for `[sample]`).
    body = "[sample]\n[fake_mtb]\n" + ROUGH_ZEISS

    msg = _error(tmp_path, body)

    assert any(line.startswith("  - fake_mtb") for line in msg.splitlines())
    assert not any(line.startswith("  - rough") for line in msg.splitlines())


def test_the_ti2_catalogue_is_still_refused_beside_a_fake_mtb(tmp_path: Path) -> None:
    # The Zeiss's rule must not have loosened the Ti2's: its catalogue is FakeCore's, and a
    # [fake_mtb] makes it two stands, whichever catalogue the [rough] names.
    body = CFG + "[sample]\n[fake_mtb]\n" + ROUGH

    problem = _problem(_error(tmp_path, body), "rough")

    assert "[rough] cannot go with [fake_mtb]" in problem
    assert "remove [rough] or [fake_mtb]" in problem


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


def _differing_keys(rough: Profile, sample: Profile) -> dict[str, set[str]]:
    """Per table, the keys whose value is not demo-sample's: the whole of what the copy changed."""
    own, kept = rough.model_dump(), sample.model_dump()
    differing: dict[str, set[str]] = {}
    for table in own.keys() | kept.keys():
        if own.get(table) == kept.get(table):
            continue
        a, b = own.get(table), kept.get(table)
        assert isinstance(a, dict), table
        # `rough` is a table the kind stand does not have: all of its keys are the copy's.
        differing[table] = {
            key
            for key in a.keys() | (b or {}).keys()
            if a.get(key) != (b or {}).get(key)
        }
    return differing


def test_the_rough_copy_differs_from_demo_sample_only_in_the_keys_the_design_lists() -> (
    None
):
    # The guard against drift: a key added to demo-sample.toml alone turns this red, which is
    # meant (m1 §8, D1), and a key added to the copy alone turns it red as well: D13 names each
    # one that differs, not the tables.
    sample = Profile.load(PROFILES / "demo-sample.toml")
    rough = Profile.load(PROFILES / "demo-sample-rough.toml")

    assert _differing_keys(rough, sample) == {
        "microscope": {"name", "description"},
        # D5 (the Ti2-E's declarations for what is switched on) and D13 (what the offset law needs).
        "safety": {
            "stop_refused_by",
            "max_segment_um",
            "max_z_segment_um",
            "max_autofocus_offset_jog",
            "autofocus_offset_soft_limits",
            "max_engage_excursion_um",
            "first_lock_max_rise_um",
            "z_away_from_sample",
        },
        "autofocus": {
            "offset_unit",
            "engage_drives_z_to_offset",
            "lock_timeout_s",
            "offset_per_um",
            "offset_law",
        },
        "rough": {"like", "off", "plate"},
    }
    assert rough.microscope.name == "demo-sample-rough"
    assert rough.rough == RoughSection(like="nikon-ti2")
    assert sample.rough is None
    # [sample] has no depth_of_field_um in the file (D10): it could not be switched off by
    # [rough] off, and the kind stand keeps one blur law for every objective (D9).
    assert rough.sample is not None
    assert rough.sample.depth_of_field_um == {}


def test_the_stop_refusal_is_the_ti2s_minus_the_role_the_demo_lacks() -> None:
    rough = Profile.load(PROFILES / "demo-sample-rough.toml")

    assert [role.value for role in rough.safety.stop_refused_by] == [
        "xy_stage",
        "focus",
    ]
    assert rough.safety.max_segment_um == 5000.0
    assert rough.safety.max_z_segment_um == 100.0


def test_the_rough_profiles_offset_law_declarations_are_the_ti2s_with_the_chosen_ones_named() -> (
    None
):
    # D13: each key with the Ti2-E's own value, but the lock timeout (chosen: 2 s, where the
    # Ti2-E leaves the 5 s default) and the unit's wording (the demo's own).
    ti2 = Profile.load(PROFILES / "nikon-ti2.toml")
    rough = Profile.load(PROFILES / "demo-sample-rough.toml")

    for key in (
        "max_autofocus_offset_jog",
        "autofocus_offset_soft_limits",
        "max_engage_excursion_um",
        "first_lock_max_rise_um",
        "z_away_from_sample",
    ):
        assert getattr(rough.safety, key) == getattr(ti2.safety, key), key
    assert rough.autofocus.engage_drives_z_to_offset is True
    assert rough.autofocus.lock_timeout_s == 2.0
    assert ti2.autofocus.lock_timeout_s != 2.0
    assert rough.autofocus.offset_per_um == {"Nikon 10X S Fluor": 5.9}
    assert ti2.autofocus.offset_per_um["2-Plan Fluor 10x"] == 5.9
    law = rough.autofocus.offset_law["Nikon 10X S Fluor"]
    ti2_law = ti2.autofocus.offset_law["2-Plan Fluor 10x"]
    # The Ti2-E's 10x law moved into the demo's Z by -4200 um: the slope, the depths below the
    # focus and the range's width are the Ti2-E's own.
    assert law.um_per_unit == ti2_law.um_per_unit
    assert law.below_um == ti2_law.below_um
    assert law.probe_below_um == ti2_law.probe_below_um
    assert law.intercept_um - ti2_law.intercept_um == pytest.approx(-4200.0)
    assert law.z_range_um[0] - ti2_law.z_range_um[0] == pytest.approx(-4200.0)
    assert law.z_range_um[1] - ti2_law.z_range_um[1] == pytest.approx(-4200.0)
    assert "by construction" in law.measured


def test_the_rough_profiles_declarations_are_the_ti2s() -> None:
    ti2 = Profile.load(PROFILES / "nikon-ti2.toml")
    rough = Profile.load(PROFILES / "demo-sample-rough.toml")

    assert rough.safety.max_segment_um == ti2.safety.max_segment_um
    assert rough.safety.max_z_segment_um == ti2.safety.max_z_segment_um
    assert set(rough.safety.stop_refused_by) <= set(ti2.safety.stop_refused_by)
