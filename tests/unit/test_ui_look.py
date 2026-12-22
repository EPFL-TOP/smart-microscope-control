"""The tool's one look (m5 §38 D1): the names are there, pure, and the four modes keep D98's colours."""

from __future__ import annotations

import os
import subprocess
import sys

from smc.ui import look
from smc.ui.tool import MODE_WORDS


def test_the_look_has_a_colour_for_every_mode_the_chip_names() -> None:
    assert set(look.MODE_LOOK) == set(MODE_WORDS)
    for colour, text, tint in look.MODE_LOOK.values():
        assert colour.startswith("#")
        assert text.startswith("#")
        assert tint.startswith("#")


def test_the_look_keeps_the_four_modes_colours_of_d98() -> None:
    # Moved unchanged from ``tool_page._MODE_LOOK`` (§38 D1): the walk found no colour missing.
    assert look.MODE_LOOK["working"][0] == "#1565c0"
    assert look.MODE_LOOK["waiting"][0] == "#ffb300"
    assert look.MODE_LOOK["stopped"][0] == "#c62828"
    assert look.MODE_LOOK["done"][0] == "#2e7d32"


def test_the_look_imports_without_panel() -> None:
    # A ``None`` in ``sys.modules`` makes any import of the name raise: the look is constants.
    code = (
        "import sys\n"
        "sys.modules['panel'] = None\n"
        "sys.modules['bokeh'] = None\n"
        "import smc.ui.look\n"
    )
    done = subprocess.run(
        [sys.executable, "-X", "utf8", "-c", code],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        timeout=120,
        check=False,
    )

    assert done.returncode == 0, done.stderr
