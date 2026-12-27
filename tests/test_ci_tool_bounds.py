"""The CI's checking tools: what a new release of one cannot do to ``main`` (#1205).

On 2026-12-16 mypy 2.5.0 was released and every run that installed its tools from then on
was red with no commit (#1061), and ``mypy`` on Linux alone read no Windows branch of the
package at all. These tests read the files that say which release CI installs, who raises
the bound, and which platforms are type-checked.
"""

import sys
from fnmatch import fnmatch
from pathlib import Path

import pytest
import yaml  # PyYAML, which `pre-commit` of the dev extra brings
from packaging.requirements import Requirement
from packaging.version import Version

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib

ROOT = Path(__file__).resolve().parents[1]
CI_YML = ROOT / ".github" / "workflows" / "ci.yml"
DEPENDABOT = ROOT / ".github" / "dependabot.yml"
# The two tools whose new release can fail a run of unchanged code.
CHECKERS = ("ruff", "mypy")


def _dev_requirements() -> dict[str, Requirement]:
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    lines = data["project"]["optional-dependencies"]["dev"]
    return {r.name: r for r in map(Requirement, lines)}


@pytest.mark.parametrize("tool", CHECKERS)
def test_ruff_and_mypy_have_a_floor_and_a_bound_that_leaves_the_next_release_out(
    tool,
) -> None:
    specifiers = {
        s.operator: Version(s.version) for s in _dev_requirements()[tool].specifier
    }

    assert set(specifiers) == {">=", "<"}, specifiers
    assert specifiers[">="] < specifiers["<"]
    # A bound that names a minor (`<2.6`), not a major (`<3`, `<3.0`): the release that
    # turned `main` red was a minor one (mypy 2.5.0, #1061), and ruff is still 0.x. The
    # trailing zeros say nothing: `<3.0` is `<3`.
    named = list(specifiers["<"].release)
    while named and named[-1] == 0:
        named.pop()
    assert len(named) >= 2, specifiers["<"]


def test_dependabot_raises_each_bound_in_a_pull_request_of_its_own() -> None:
    # A bound nobody raises keeps CI on an old tool for good. Outside the monthly group,
    # each new release is a pull request whose run shows its findings before `main` meets
    # them, and holds back no other update.
    config = yaml.safe_load(DEPENDABOT.read_text(encoding="utf-8"))
    (pip,) = [u for u in config["updates"] if u["package-ecosystem"] == "pip"]

    ignored = {rule["dependency-name"] for rule in pip.get("ignore", [])}
    assert not ignored.intersection(CHECKERS)
    assert pip.get("allow") is None  # an allow list would leave them out
    groups = pip["groups"]
    assert groups  # positive control: there is a group to stay out of
    for name, group in groups.items():
        matched = [
            tool
            for tool in CHECKERS
            if any(fnmatch(tool, p) for p in group.get("patterns", ["*"]))
            and not any(fnmatch(tool, p) for p in group.get("exclude-patterns", []))
        ]
        assert matched == [], name


def _lint_job(text: str) -> str:
    """The text of the ``lint`` job of ``ci.yml``: from its key to the next job's."""
    return text.split("\n  lint:\n", 1)[1].split("\n  test:\n", 1)[0]


def test_the_lint_job_type_checks_the_windows_branches_too() -> None:
    # A `sys.platform == "win32"` branch is skipped by mypy on Linux: two unreachable
    # statements sat in the package for weeks, and no run could see them.
    steps = _lint_job(CI_YML.read_text(encoding="utf-8")).splitlines()
    assert "      - run: mypy" in steps
    assert "      - run: mypy --platform win32" in steps
