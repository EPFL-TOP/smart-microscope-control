"""``scripts/dev/recipe_times.py``: the minutes per step and the operator's actions, read from a run document (m5 §28.3, #772)."""

from __future__ import annotations

import importlib.util
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import ModuleType

import pytest

from smc.run import RecipeEvent, append_recipe_event

ROOT = Path(__file__).resolve().parents[1]
T0 = datetime(2026, 12, 4, 9, 0, tzinfo=timezone.utc)


@pytest.fixture(scope="module")
def rt() -> ModuleType:
    """The script, loaded as ``tests/test_dev_point.py`` loads ``point.py``."""
    path = ROOT / "scripts" / "dev" / "recipe_times.py"
    spec = importlib.util.spec_from_file_location("recipe_times_script", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _write(
    run_doc: Path, *events: tuple[float, str, str, str | None, str | None]
) -> None:
    for seconds, kind, step, action, how in events:
        append_recipe_event(
            run_doc,
            recipe="plate-to-nis",
            version=1,
            event=RecipeEvent(
                utc=T0 + timedelta(seconds=seconds),
                kind=kind,  # type: ignore[arg-type]
                step=step,
                action=action,
                how=how,  # type: ignore[arg-type]
            ),
        )


def test_the_table_says_each_steps_minutes_the_whole_and_the_actions(
    rt: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run_doc = tmp_path / "run.json"
    _write(
        run_doc,
        (0, "started", "stand", None, None),
        (6, "ended", "stand", None, "done"),
        (6, "started", "plate-on", None, None),
        (12, "asked", "plate-on", "ask plate-on", None),
        (192, "answered", "plate-on", "ask plate-on", None),
        (198, "ended", "plate-on", None, "failed"),
        (258, "started", "plate-on", None, None),
        (318, "ended", "plate-on", None, "done"),
    )

    assert rt.main([str(run_doc)]) == 0

    assert capsys.readouterr().out.splitlines() == [
        "recipe plate-to-nis v1",
        "step       minutes  operator  ends",
        "stand          0.1       0.0  done",
        "plate-on       4.2       3.0  failed, done",
        "total: 5.3 min, 1 operator actions",
    ]


def test_a_recipe_that_has_not_ended_says_so(
    rt: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run_doc = tmp_path / "run.json"
    _write(
        run_doc,
        (0, "started", "stand", None, None),
        (60, "ended", "stand", None, "done"),
        (60, "started", "plate-on", None, None),
        (66, "asked", "plate-on", "ask plate-on", None),
    )

    assert rt.main([str(run_doc)]) == 0

    out = capsys.readouterr().out.splitlines()
    assert out[-2] == "plate-on       0.0       0.0  -"
    assert out[-1] == "total: not ended, 0 operator actions"


def test_a_document_with_no_timeline_or_none_at_all_is_said_on_stderr(
    rt: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    empty = tmp_path / "empty.json"
    empty.write_text(
        '{"schema_version": 1, "created_utc": "2026-12-04T09:00:00Z", "stages": {}}',
        encoding="utf-8",
    )
    assert rt.main([str(empty)]) == 1
    assert "holds no recipe timeline" in capsys.readouterr().err
    assert rt.main([str(tmp_path / "missing.json")]) == 2
    assert "does not exist" in capsys.readouterr().err
