"""The CI's checking tools: what a new release of one cannot do to ``main`` (#1205).

On 2026-12-16 mypy 2.5.0 was released and every run that installed its tools from then on
was red with no commit (#1061), and ``mypy`` on Linux alone read no Windows branch of the
package at all. These tests read the files that say which release CI installs, who raises
the bound, and which platforms are type-checked.
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CI_YML = ROOT / ".github" / "workflows" / "ci.yml"


def _lint_job(text: str) -> str:
    """The text of the ``lint`` job of ``ci.yml``: from its key to the next job's."""
    return text.split("\n  lint:\n", 1)[1].split("\n  test:\n", 1)[0]


def test_the_lint_job_type_checks_the_windows_branches_too() -> None:
    # A `sys.platform == "win32"` branch is skipped by mypy on Linux: two unreachable
    # statements sat in the package for weeks, and no run could see them.
    steps = _lint_job(CI_YML.read_text(encoding="utf-8")).splitlines()
    assert "      - run: mypy" in steps
    assert "      - run: mypy --platform win32" in steps
