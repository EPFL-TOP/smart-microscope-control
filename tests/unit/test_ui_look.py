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


def test_the_look_keeps_the_sizes_the_colours_and_the_motion_of_d1() -> None:
    # The numbers the plan fixed (§38 D1): the em sizes of the four faces, the quiet grey and the
    # warning red, the rail's grey, the one action's widest and the rail's width in the header row
    # (21 px to spare at 1280 x 620), and the 150 ms fade of the colours that change.
    assert (look.HEADLINE_EM, look.LEAD_EM, look.STEP_EM, look.SMALL_EM) == (
        "1.3em",
        "1.15em",
        "1.1em",
        "0.9em",
    )
    assert (look.QUIET, look.WARNING, look.NEUTRAL) == (
        "#444444",
        "#b71c1c",
        "inherit",
    )
    assert look.RAIL_LEFT == "#dddddd"
    assert (look.ACTION_MAX_PX, look.RAIL_PX) == (480, 420)
    assert look.TRANSITION == (
        "background-color 150ms ease-out, border-color 150ms ease-out"
    )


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
