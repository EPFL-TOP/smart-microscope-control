"""The guard of ``smc.analysis`` (analysis design §1.2): it loads with no stand and no view.

The analysis track's package is used on a laptop with no Micro-Manager, from a
script or a notebook. Two checks keep it so, each blind to what the other sees:
a walk over its source (an import made only inside a function is seen), and a
subprocess that imports it and looks at what got loaded (an import through a
third module is seen). The walk is copied from ``tests/test_kit_imports.py``,
not imported from it: a test module is not a library.
"""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path

#: What no module of ``smc.analysis`` imports, itself or a submodule of it.
FORBIDDEN = ("smc.hardware", "smc.testing", "smc.ui", "pymmcore_plus", "pymmcore")

#: The view components of ``smc.ui`` that the stand track keeps free of the
#: hardware layer for the analysis track (§2.8). Empty until a view uses one
#: (#677 puts ``smc.ui.image_view`` here), and never more of ``smc.ui``.
UI_VIEWS_ALLOWED: tuple[str, ...] = ()

#: What the subprocess imports.
ANALYSIS_MODULES = ("smc.analysis", "smc.analysis.review")

PACKAGE = Path(__file__).resolve().parents[2] / "src" / "smc" / "analysis"


def _is_forbidden(name: str) -> bool:
    if any(name == view or name.startswith(view + ".") for view in UI_VIEWS_ALLOWED):
        return False
    return any(name == bad or name.startswith(bad + ".") for bad in FORBIDDEN)


def _violations(path: Path) -> list[str]:
    """The imports of ``path`` that the package does not allow, one line each, with their line number.

    ``from smc import hardware`` is read as ``smc.hardware``; a relative import
    is refused whatever it names, as in the collaborator's kit.
    """
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if _is_forbidden(alias.name):
                    found.append(f"{path.name}:{node.lineno}: import {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            if node.level > 0:
                dots = "." * node.level
                found.append(
                    f"{path.name}:{node.lineno}: relative import "
                    f"from {dots}{node.module or ''}"
                )
                continue
            module = node.module or ""
            if _is_forbidden(module):
                found.append(f"{path.name}:{node.lineno}: from {module} import ...")
                continue
            for alias in node.names:
                if _is_forbidden(f"{module}.{alias.name}"):
                    found.append(
                        f"{path.name}:{node.lineno}: from {module} import {alias.name}"
                    )
    return found


def test_analysis_modules_never_import_the_hardware_layer() -> None:
    files = sorted(PACKAGE.rglob("*.py"))
    assert files, "src/smc/analysis holds no module: the walk looks at nothing"
    found = [line for path in files for line in _violations(path)]
    assert found == []


def test_the_import_walk_sees_every_forbidden_name_and_a_relative_import(
    tmp_path: Path,
) -> None:
    # The walk is the only thing that fails the test above if it is blind: one
    # source per forbidden name, one relative import, and two clean ones.
    sources = {
        "from_import.py": "from smc import hardware\n",
        "testing.py": "def f():\n    from smc.testing.fakes import FakeCore\n",
        "ui.py": "import smc.ui.controller\n",
        "bindings_plus.py": "def f():\n    import pymmcore_plus\n",
        "bindings.py": "from pymmcore import CMMCore\n",
        "relative.py": "from . import review\n",
        "clean.py": (
            "import numpy\n"
            "from smc.data import load_scan\n"
            "from smc import hardware_notes\n"
        ),
    }
    seen = {}
    for name, text in sources.items():
        path = tmp_path / name
        path.write_text(text, encoding="utf-8")
        seen[name] = _violations(path)
    assert {name: len(found) for name, found in seen.items()} == {
        "from_import.py": 1,
        "testing.py": 1,
        "ui.py": 1,
        "bindings_plus.py": 1,
        "bindings.py": 1,
        "relative.py": 1,
        "clean.py": 0,
    }, seen


def test_the_review_loads_no_panel_and_no_pymmcore_plus(tmp_path: Path) -> None:
    # smc.hardware itself may be loaded (smc.plugins.slots imports
    # smc.hardware.microscope, algorithms.md §1); the bindings and the view
    # library may not.
    code = (
        "import json, sys\n"
        + "".join(f"import {name}\n" for name in ANALYSIS_MODULES)
        + "print(json.dumps(sorted(m for m in sys.modules "
        "if m.split('.')[0] in ('panel', 'pymmcore_plus'))))\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=tmp_path,
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout.strip().splitlines()[-1]) == []
