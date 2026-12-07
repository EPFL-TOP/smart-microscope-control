"""The spike's model, without a framework and without a browser (#781).

What they assert: the recipe's step keys, the screen, the label, never an ask's text: S2's lane
changes those texts (#813).
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import common
import pytest
from common import (
    LABEL_CONNECT,
    PLATE_STEPS,
    SPIKE_RECIPE,
    FrameMeter,
    make_page,
    next_label,
    screen_now,
)

from smc.recipes import PLATE_TO_NIS


def test_the_spike_recipe_is_the_first_six_steps_of_plate_to_nis() -> None:
    keys = [step.key for step in SPIKE_RECIPE.steps]

    assert keys == [
        "stand",
        "plate-on",
        "register-objective",
        "focus-register",
        "calibrate-register",
        "register",
    ]
    assert keys == [step.key for step in PLATE_TO_NIS.steps[:6]]
    assert SPIKE_RECIPE.name != PLATE_TO_NIS.name


def test_each_step_belongs_to_one_screen_and_done_has_none() -> None:
    keys = [step.key for step in SPIKE_RECIPE.steps]

    plate = [key for key in keys if key in PLATE_STEPS]
    registration = [key for key in keys if key not in PLATE_STEPS]

    assert plate == ["stand", "plate-on"]
    assert registration == [
        "register-objective",
        "focus-register",
        "calibrate-register",
        "register",
    ]
    assert set(plate) | set(registration) == set(keys)
    assert not set(plate) & set(registration)


def test_the_button_says_connect_before_the_stand_is_open(tmp_path: Path) -> None:
    page = make_page(tmp_path / "run" / "run.json")
    try:
        assert not page.connected
        assert next_label(page) == LABEL_CONNECT
        assert screen_now(page) == "plate"
        assert not page.connected, "reading the label opened the stand"
    finally:
        page.close()
        page.release()


def test_the_frame_meter_counts_distinct_numbers_per_window() -> None:
    now = [0.0]
    cpu = [0.0]
    meter = FrameMeter(
        window_s=10.0,
        clock=lambda: now[0],
        cpu_clock=lambda: cpu[0],
        wall_clock=lambda: 1000.0 + now[0],
    )
    for tick in range(100):
        now[0] = tick * 0.1
        cpu[0] = tick * 0.1 * 0.25
        meter.pushed(tick // 2)  # every number drawn twice
    assert meter.snapshot() is None

    now[0] = 10.0
    cpu[0] = 2.5
    meter.pushed(50)
    window = meter.snapshot()

    assert window is not None
    assert window.drawn_per_s == pytest.approx(10.1, abs=0.01)
    assert window.distinct_per_s == pytest.approx(5.1, abs=0.01)
    assert window.cpu_percent == pytest.approx(25.0)


def test_common_imports_no_panel_and_no_nicegui() -> None:
    spike = Path(common.__file__).resolve().parent
    code = (
        "import sys\n"
        "for name in ('panel', 'bokeh', 'nicegui'):\n"
        "    sys.modules[name] = None\n"
        f"sys.path.insert(0, {str(spike)!r})\n"
        "import common\n"
        "assert common.SPIKE_RECIPE\n"
        "loaded = sorted(m for m in sys.modules if m.split('.')[0] in "
        "('panel', 'bokeh', 'nicegui') and sys.modules[m] is not None)\n"
        "assert not loaded, loaded\n"
        "for name in ('smc.ui.plate_page', 'smc.ui.plate_map', 'smc.ui.image_view'):\n"
        "    assert name not in sys.modules, name\n"
    )
    done = subprocess.run(
        [sys.executable, "-I", "-c", code],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )

    assert done.returncode == 0, done.stderr
