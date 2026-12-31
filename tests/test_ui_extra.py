"""The ``ui`` extra: what a fresh install of it resolves (#1245).

On 2026-12-30 ``linkify-it-py`` 3.0.0 was released. ``markdown-it-py`` calls it and says
which releases it supports, but only in its own ``linkify`` extra; Panel asks for both
with no bound and without that extra. From that hour a fresh install took 3.0.0, every
Markdown pane of the pages raised ``AttributeError``, and ``main`` was red with no commit.
"""

import sys
from importlib import metadata
from pathlib import Path

import pytest
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib

ROOT = Path(__file__).resolve().parents[1]


def test_the_ui_extra_takes_linkify_within_markdown_its_own_bound() -> None:
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    lines = data["project"]["optional-dependencies"]["ui"]
    # The names as pip compares them: `linkify_it_py<3` is a bound on linkify-it-py too.
    ui = {canonicalize_name(r.name): r for r in map(Requirement, lines)}

    assert "markdown-it-py" in ui
    assert "linkify" in ui["markdown-it-py"].extras
    # No bound of ours beside it: the day markdown-it-py moves to 3.x, a `<3` here would
    # hold the old release under it, and pip would see no conflict to report.
    assert "linkify-it-py" not in ui


def test_the_installed_linkify_is_one_the_installed_markdown_it_supports() -> None:
    pytest.importorskip("panel")
    asked = [
        r
        for r in map(Requirement, metadata.requires("markdown-it-py") or [])
        if canonicalize_name(r.name) == "linkify-it-py"
        and r.marker is not None
        and r.marker.evaluate({"extra": "linkify"})
    ]
    assert asked  # positive control: the extra still exists and names linkify-it-py

    installed = metadata.version("linkify-it-py")
    for requirement in asked:
        assert requirement.specifier.contains(installed, prereleases=True), (
            f"linkify-it-py {installed} is installed and markdown-it-py "
            f"{metadata.version('markdown-it-py')} supports {requirement.specifier}: "
            'run pip install -e ".[dev,ui]" again'
        )
