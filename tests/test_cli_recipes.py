"""``smc recipes check``: what a stand lacks of what a recipe needs, in the words the operator's tool says (m5 §35 D7, #868).

The runner pins the width (FM-37) and clears ``SMC_PROFILE`` and ``SMC_PROFILES``, so an operator's
environment never decides which stand the command opens (FM-40). The stands are the demo ones:
``demo-sample`` has what both recipes need, ``demo-zeiss`` an autofocus that holds focus one shot
at a time (the Zeiss's DF2, ``can_engage()`` ``False``) and ``demo`` names no objective and no holder.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from typer.testing import CliRunner, Result

import smc.cli as cli
from smc.cli import app
from smc.hardware.errors import CoreError
from smc.recipes import (
    LACK_AUTOFOCUS_HOLDS,
    LACK_HOLDER_CENTRE,
    LACK_HOLDER_CENTRE_RESTARTS,
    LACK_MAP_OBJECTIVE,
    LACK_SCAN_OBJECTIVE,
    LACKS_HEADLINE,
    PLATE_TO_NIS,
    PLATE_TO_TIMELAPSE,
    RECIPES,
)

runner = CliRunner(env={"COLUMNS": "200", "SMC_PROFILE": None, "SMC_PROFILES": None})

REPO = Path(__file__).resolve().parents[1]
_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def _check(*args: str) -> Result:
    return runner.invoke(app, ["recipes", "check", *args])


def _text(result: Result) -> str:
    """The output as the operator reads it: no colour codes, whatever the CI forces (FM-72)."""
    return _ANSI.sub("", result.output)


def _lines(result: Result) -> list[str]:
    return [line.rstrip() for line in _text(result).splitlines() if line.strip()]


@pytest.fixture(autouse=True)
def _in_the_repository(monkeypatch: pytest.MonkeyPatch) -> None:
    """A profile name (``demo-sample``) is searched in ``<cwd>/profiles``: run from the repository, wherever pytest started."""
    monkeypatch.chdir(REPO)


@pytest.fixture
def demo(mm_available: bool) -> None:
    """Skips where Micro-Manager's demo adapters are absent, as every test that opens a demo stand does (CI fails instead under SMC_REQUIRE_MM)."""
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")


@pytest.fixture
def no_holder(tmp_path: Path) -> Path:
    """The ``demo-sample`` profile without its plate holder's centre: what a stand whose XY restarts at each power-on has (#1038)."""
    source = (REPO / "profiles" / "demo-sample.toml").read_text(encoding="utf-8")
    kept = [
        line
        for line in source.splitlines()
        if not line.startswith("plate_centre_xy_um")
    ]
    assert len(kept) == len(source.splitlines()) - 1
    path = tmp_path / "demo-no-holder.toml"
    path.write_text("\n".join(kept) + "\n", encoding="utf-8")
    return path


def test_check_exits_two_with_the_pages_words_on_a_profile_with_no_holder(
    no_holder: Path,
) -> None:
    # ``--no-stand``: the profile alone, judged as the tool judges it before any press.
    result = _check("plate-to-nis", "--profile", str(no_holder), "--no-stand")

    assert result.exit_code == 2, _text(result)
    assert _lines(result) == [
        f"\N{BALLOT X} {LACKS_HEADLINE.format(title=PLATE_TO_NIS.title)}",
        f"  {LACK_HOLDER_CENTRE}",
    ]
    assert "[holder] plate_centre_xy_um" in _text(result)


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_check_on_demo_zeiss_refuses_plate_to_nis_for_its_autofocus() -> None:
    # The stand is opened (the demo's, nothing moves) and judged as it is: DF2 holds focus
    # one shot at a time, which the NIS recipe's map cannot use (it locks the autofocus).
    result = _check("plate-to-nis", "--profile", "demo-zeiss")

    assert result.exit_code == 2, _text(result)
    assert _lines(result)[-2:] == [
        f"\N{BALLOT X} {LACKS_HEADLINE.format(title=PLATE_TO_NIS.title)}",
        f"  {LACK_AUTOFOCUS_HOLDS}",
    ]


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_check_on_demo_zeiss_says_the_timelapse_has_what_it_needs() -> None:
    # timelapse §4.3 D41 (#1067): the time-lapse recipe scans the wells at the operator's focus
    # where the autofocus does not hold focus, so a one-shot autofocus lacks nothing for it.
    result = _check("plate-to-timelapse", "--profile", "demo-zeiss")

    assert result.exit_code == 0, _text(result)
    assert _lines(result)[-1] == (
        f"\N{CHECK MARK} {PLATE_TO_TIMELAPSE.title}: this stand has what the recipe needs"
    )


def test_plate_to_timelapse_passes_on_the_real_zeiss_profile_with_no_stand() -> None:
    # #1153: no autofocus is declared, the scan objective is none of this recipe's (D41), and the
    # plate holder's position, which this stand cannot keep (#1038), is asked at the stand.
    result = _check("plate-to-timelapse", "--profile", "zeiss-observer7", "--no-stand")

    assert result.exit_code == 0, _text(result)
    assert PLATE_TO_TIMELAPSE.title in _lines(result)[-1]


def test_plate_to_nis_on_the_real_zeiss_profile_never_advises_writing_the_centre() -> (
    None
):
    # timelapse §4.5 D61: the key would not be used there.
    result = _check("plate-to-nis", "--profile", "zeiss-observer7", "--no-stand")

    assert result.exit_code == 2, _text(result)
    assert f"  {LACK_HOLDER_CENTRE_RESTARTS}" in _lines(result)
    assert "plate_centre_xy_um" not in _text(result)


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_check_on_demo_sample_says_the_stand_has_what_the_recipe_needs() -> None:
    for recipe in RECIPES:
        result = _check(recipe.name, "--profile", "demo-sample")

        assert result.exit_code == 0, _text(result)
        assert _lines(result)[-1] == (
            f"\N{CHECK MARK} {recipe.title}: this stand has what the recipe needs"
        ), recipe.name


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_check_names_every_lack_in_the_order_the_recipe_declares_on_the_demo_profile() -> (
    None
):
    # ``demo`` names no objective and no holder; its autofocus holds focus, so on the stand
    # the three of the profile are the whole answer, in the recipe's order.
    result = _check("plate-to-nis", "--profile", "demo")

    assert result.exit_code == 2, _text(result)
    assert _lines(result)[-4:] == [
        f"\N{BALLOT X} {LACKS_HEADLINE.format(title=PLATE_TO_NIS.title)}",
        f"  {LACK_MAP_OBJECTIVE}",
        f"  {LACK_SCAN_OBJECTIVE}",
        f"  {LACK_HOLDER_CENTRE}",
    ]
    # The time-lapse needs no scan objective.
    other = _check("plate-to-timelapse", "--profile", "demo")
    assert other.exit_code == 2, _text(other)
    assert LACK_SCAN_OBJECTIVE not in _text(other)
    assert _lines(other)[-3:] == [
        f"\N{BALLOT X} {LACKS_HEADLINE.format(title=PLATE_TO_TIMELAPSE.title)}",
        f"  {LACK_MAP_OBJECTIVE}",
        f"  {LACK_HOLDER_CENTRE}",
    ]


def test_check_with_no_stand_opens_no_stand_and_does_not_judge_the_autofocus(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A desk check: the stand is not opened (a stand that would not open changes nothing),
    # and the autofocus, which only an open stand can say, is not judged.
    def refuses(*args: object, **kwargs: object) -> None:
        raise AssertionError("the stand must not be opened")

    monkeypatch.setattr(cli.Microscope, "open", refuses)

    result = _check("plate-to-nis", "--profile", "demo-zeiss", "--no-stand")

    assert result.exit_code == 0, _text(result)
    assert _lines(result)[-1] == (
        f"\N{CHECK MARK} {PLATE_TO_NIS.title}: this stand has what the recipe needs; "
        "the stand itself was not opened (--no-stand)"
    )


def test_check_on_a_stand_that_does_not_open_exits_one_with_the_stands_words(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def refuses(*args: object, **kwargs: object) -> None:
        raise CoreError("the Micro-Manager server does not answer")

    monkeypatch.setattr(cli.Microscope, "open", refuses)

    result = _check("plate-to-nis", "--profile", "demo-sample")

    assert result.exit_code == 1, _text(result)
    assert "the Micro-Manager server does not answer" in _text(result)


def test_check_refuses_a_name_no_recipe_has_and_lists_the_recipes() -> None:
    result = _check("plate-to-nothing", "--profile", "demo-sample")

    assert result.exit_code == 2, _text(result)
    text = _text(result)
    assert "plate-to-nothing" in text
    for recipe in RECIPES:
        assert recipe.name in text
    # Nothing was said of a stand.
    assert LACKS_HEADLINE.format(title="").strip() not in text


def test_the_command_is_listed_and_its_help_says_what_it_does() -> None:
    listed = runner.invoke(app, ["recipes", "--help"])
    assert listed.exit_code == 0, _text(listed)
    assert "check" in _text(listed)

    helped = runner.invoke(app, ["recipes", "check", "--help"])
    text = _text(helped)
    assert helped.exit_code == 0, text
    assert "--no-stand" in text
    assert "--profile" in text
    # The names the command accepts are the recipes' own, so the help never falls behind them.
    for recipe in RECIPES:
        assert recipe.name in text
