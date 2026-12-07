"""``scripts/dev/recipe_times.py``: the minutes per step and the operator's actions, read from a run document (m5 §28.3, #772)."""

from __future__ import annotations

import importlib.util
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import ModuleType

import pytest

from smc.plugins.scan.algorithm import sum_timing
from smc.plugins.slots import FieldTiming, ScanFrame, ScanResult
from smc.run import (
    RecipeEvent,
    RunDocument,
    StageRecord,
    StageStatus,
    append_recipe_event,
    write_stage,
)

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


def test_a_timeline_that_holds_a_cut_text_is_read_as_one_that_holds_none(
    rt: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The writer keeps both ends of a long text (m5 §28.11 D25, #822); the table reads
    # stamps, kinds, steps and ends, never a text.
    events = (
        (0, "started", "stand", None, None),
        (6, "ended", "stand", None, "failed"),
    )
    plain = tmp_path / "plain.json"
    _write(plain, *events)
    cut = tmp_path / "cut.json"
    _write(cut, *events[:1])
    long = " ".join(f"w{n:03d}" for n in range(1000))
    append_recipe_event(
        cut,
        recipe="plate-to-nis",
        version=1,
        event=RecipeEvent(
            utc=T0 + timedelta(seconds=6),
            kind="ended",
            step="stand",
            how="failed",
            text=long,
        ),
    )
    assert rt.main([str(plain)]) == 0
    expected = capsys.readouterr().out
    stored = RunDocument.load(cut).recipe
    assert stored is not None
    assert " … " in stored.events[1].text

    assert rt.main([str(cut)]) == 0

    assert capsys.readouterr().out == expected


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


# ------------------------------------------- the scan's time under its step (m3 §31.5, #815)

#: (move, focus, snap, write) in seconds. The 40x scan's fields, written out as the
#: report's tests write them (FM-203): the sentence below is computed by hand from them.
A1_FIRST = (0.10, 0.02, 0.30, 0.04)
A1_SECOND = (0.20, 0.03, 0.50, 0.06)
A2_FIRST = (0.40, 0.00, 0.70, 0.08)
#: The 10x map's two fields: another well, other numbers, so that a line under the wrong step
#: is not the right one.
B2_FIRST = (0.10, 0.00, 0.20, 0.04)
B2_SECOND = (0.14, 0.02, 0.28, 0.06)

SCAN_SENTENCE = (
    "the fields' own time: 2.4 s over 3 fields in 2 wells, 810 ms a field: "
    "move 233 ms (29 %), focus 17 ms (2 %), snap 500 ms (62 %), write 60 ms (7 %)"
)
MAP_SENTENCE = (
    "the fields' own time: 0.8 s over 2 fields in 1 well, 420 ms a field: "
    "move 120 ms (29 %), focus 10 ms (2 %), snap 240 ms (57 %), write 50 ms (12 %)"
)


def _frame(well: str, index: int, parts: tuple[float, ...] | None) -> ScanFrame:
    timing = None
    if parts is not None:
        move, focus, snap, write = parts
        timing = FieldTiming(move_s=move, focus_s=focus, snap_s=snap, write_s=write)
    return ScanFrame(
        well=well,
        index=index,
        name=f"{well}_{index:04d}",
        file=f"scan/0123456789ab/{well}_{index:04d}.tif",
        x_um=1000.0 + index,
        y_um=2000.0,
        z_um=1500.0,
        focus="locked",
        pfs_offset=512.0,
        t_s=float(index),
        timing=timing,
    )


def _scan_record(
    frames: list[ScanFrame],
    *,
    finished_s: float | None,
    result: dict[str, object] | None = None,
    status: StageStatus = StageStatus.done,
    with_result: bool = True,
) -> StageRecord:
    """A ``scan`` stage whose result is what the loop writes for ``frames``, ended ``finished_s`` after ``T0``.

    ``finished_s=None`` is a record that never ended and ``with_result=False`` one that has
    no result, as a stopped or a failed scan leaves (the runner writes ``result=None`` unless done).
    """
    done = ScanResult(
        assumed=[],
        folder="scan/0123456789ab",
        objective=None,
        pixel_size_um=0.275,
        matrix_um_per_px=((0.275, 0.0), (0.0, 0.275)),
        image_shape_px=(1200, 1412),
        exposure_ms=10.0,
        frames=tuple(frames),
        failed=(),
        well_timing=sum_timing(frames),
    )
    return StageRecord(
        plugin="scan",
        provides="scan",
        attempt="scan-attempt",
        status=status,
        started_utc=T0 + timedelta(seconds=0 if finished_s is None else finished_s - 5),
        finished_utc=None if finished_s is None else T0 + timedelta(seconds=finished_s),
        profile="demo-sample",
        dry_run=False,
        smc_version="0.0.1",
        params={},
        result=(
            None
            if not with_result
            else result
            if result is not None
            else done.model_dump(mode="json")
        ),
    )


def _forty_frames(timed: bool = True) -> list[ScanFrame]:
    parts = (A1_FIRST, A1_SECOND, A2_FIRST)
    wells = ("A1", "A1", "A2")
    return [
        _frame(well, index, own if timed else None)
        for index, (well, own) in enumerate(zip(wells, parts, strict=True))
    ]


def _ten_frames(timed: bool = True) -> list[ScanFrame]:
    return [
        _frame("B2", index, own if timed else None)
        for index, own in enumerate((B2_FIRST, B2_SECOND))
    ]


def _two_scan_steps(run_doc: Path) -> None:
    """The map step (0 to 2 min) and the scan step (5 to 10 min), both ended ``done``."""
    _write(
        run_doc,
        (0, "started", "map", None, None),
        (120, "ended", "map", None, "done"),
        (300, "started", "scan", None, None),
        (600, "ended", "scan", None, "done"),
    )


def _kept_map(run_doc: Path, record: StageRecord) -> Path:
    """The page's copy of the 10x scan beside the run document (``smc.ui.guide.focus_map_file``, m5 §25 D1)."""
    kept = run_doc.with_name(f"{run_doc.stem}.focus-map.json")
    write_stage(kept, record)
    return kept


def test_the_time_of_each_scan_is_printed_under_its_step(
    rt: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run_doc = tmp_path / "run.json"
    _two_scan_steps(run_doc)
    # The 40x scan replaced the 10x's record in the run document; the page kept the 10x's.
    write_stage(run_doc, _scan_record(_forty_frames(), finished_s=590))
    _kept_map(run_doc, _scan_record(_ten_frames(), finished_s=110))

    assert rt.main([str(run_doc)]) == 0

    captured = capsys.readouterr()
    assert captured.out.splitlines() == [
        "recipe plate-to-nis v1",
        "step   minutes  operator  ends",
        "map        2.0       0.0  done",
        f"  {MAP_SENTENCE}",
        "scan       5.0       0.0  done",
        f"  {SCAN_SENTENCE}",
        "total: 10.0 min, 0 operator actions",
    ]
    assert captured.err == ""


def test_a_scan_with_no_timing_has_no_line_and_its_row_is_as_before(
    rt: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # A document written before the sums existed: the frames have no timing, so the result
    # has no ``well_timing`` key at all (m3 §31.2 D5).
    run_doc = tmp_path / "run.json"
    _two_scan_steps(run_doc)
    write_stage(run_doc, _scan_record(_forty_frames(timed=False), finished_s=590))
    _kept_map(run_doc, _scan_record(_ten_frames(timed=False), finished_s=110))
    assert "well_timing" not in (run_doc.read_text(encoding="utf-8"))

    assert rt.main([str(run_doc)]) == 0

    captured = capsys.readouterr()
    assert captured.out.splitlines() == [
        "recipe plate-to-nis v1",
        "step   minutes  operator  ends",
        "map        2.0       0.0  done",
        "scan       5.0       0.0  done",
        "total: 10.0 min, 0 operator actions",
    ]
    assert captured.err == ""


def test_a_scan_step_with_no_record_and_no_kept_copy_is_a_row_like_any_other(
    rt: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run_doc = tmp_path / "run.json"
    _two_scan_steps(run_doc)

    assert rt.main([str(run_doc)]) == 0

    captured = capsys.readouterr()
    assert captured.out.splitlines()[2:-1] == [
        "map        2.0       0.0  done",
        "scan       5.0       0.0  done",
    ]
    assert captured.err == ""


def test_a_record_that_ended_outside_the_steps_minutes_is_not_put_under_it(
    rt: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The same two scans as the first test, each placed under the other's step: the 10x
    # record is still in the run document because the 40x step failed before writing its
    # own, and the kept copy is a stale one from a scan after the map step's minutes.
    run_doc = tmp_path / "run.json"
    _two_scan_steps(run_doc)
    write_stage(run_doc, _scan_record(_ten_frames(), finished_s=110))
    _kept_map(run_doc, _scan_record(_forty_frames(), finished_s=590))

    assert rt.main([str(run_doc)]) == 0

    captured = capsys.readouterr()
    assert captured.out.splitlines()[2:-1] == [
        "map        2.0       0.0  done",
        "scan       5.0       0.0  done",
    ]
    assert captured.err.splitlines() == [
        "recipe_times: step map: the scan on record ended outside this step's minutes",
        "recipe_times: step scan: the scan on record ended outside this step's minutes",
    ]


def test_a_scan_that_does_not_read_is_said_on_stderr_and_the_table_still_prints(
    rt: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run_doc = tmp_path / "run.json"
    _two_scan_steps(run_doc)
    # A result of another shape (an older or hand-edited document), and a copy that is not JSON.
    write_stage(run_doc, _scan_record([], finished_s=590, result={"folder": "scan/x"}))
    kept = run_doc.with_name("run.focus-map.json")
    kept.write_text("not json", encoding="utf-8")

    assert rt.main([str(run_doc)]) == 0

    captured = capsys.readouterr()
    assert captured.out.splitlines()[2:-1] == [
        "map        2.0       0.0  done",
        "scan       5.0       0.0  done",
    ]
    map_said, scan_said = captured.err.splitlines()
    assert map_said.startswith("recipe_times: step map: ")
    assert scan_said.startswith(
        "recipe_times: step scan: the scan's result does not read: "
    )


def test_a_scan_resumed_in_a_later_pass_has_its_line_under_the_step(
    rt: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Stopped at 400 s and resumed at 450 s: the record is the last attempt's, which ended
    # in the second pass, after the first one's end. The step's minutes are the two passes'.
    run_doc = tmp_path / "run.json"
    _write(
        run_doc,
        (300, "started", "scan", None, None),
        (400, "ended", "scan", None, "stopped"),
        (450, "started", "scan", None, None),
        (600, "ended", "scan", None, "done"),
    )
    write_stage(run_doc, _scan_record(_forty_frames(), finished_s=590))

    assert rt.main([str(run_doc)]) == 0

    captured = capsys.readouterr()
    assert captured.out.splitlines()[2:-1] == [
        "scan       4.2       0.0  stopped, done",
        f"  {SCAN_SENTENCE}",
    ]
    assert captured.err == ""


def test_a_step_that_never_ended_has_no_line(
    rt: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The scan step is running (or was cut off): its record may be the last attempt's or
    # the 10x's still, and the step has no end to say which.
    run_doc = tmp_path / "run.json"
    _write(
        run_doc,
        (0, "started", "map", None, None),
        (120, "ended", "map", None, "done"),
        (300, "started", "scan", None, None),
    )
    write_stage(run_doc, _scan_record(_forty_frames(), finished_s=400))
    _kept_map(run_doc, _scan_record(_ten_frames(), finished_s=110))

    assert rt.main([str(run_doc)]) == 0

    out = capsys.readouterr().out.splitlines()
    assert out[2:-1] == [
        "map        2.0       0.0  done",
        f"  {MAP_SENTENCE}",
        "scan       0.0       0.0  -",
    ]


def test_a_record_that_ended_on_the_edge_of_the_steps_minutes_is_read(
    rt: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The stage's end is stamped just before the step's, and a coarse clock (Windows below
    # Python 3.13 ticks every 15.6 ms) can give two equal stamps: equal is inside.
    run_doc = tmp_path / "run.json"
    _two_scan_steps(run_doc)
    write_stage(run_doc, _scan_record(_forty_frames(), finished_s=600))
    _kept_map(run_doc, _scan_record(_ten_frames(), finished_s=0))

    assert rt.main([str(run_doc)]) == 0

    captured = capsys.readouterr()
    assert captured.out.splitlines()[2:-1] == [
        "map        2.0       0.0  done",
        f"  {MAP_SENTENCE}",
        "scan       5.0       0.0  done",
        f"  {SCAN_SENTENCE}",
    ]
    assert captured.err == ""


def test_a_record_that_ended_in_the_first_pass_of_a_step_passed_twice_is_read(
    rt: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run_doc = tmp_path / "run.json"
    _write(
        run_doc,
        (300, "started", "scan", None, None),
        (400, "ended", "scan", None, "stopped"),
        (450, "started", "scan", None, None),
        (600, "ended", "scan", None, "done"),
    )
    write_stage(run_doc, _scan_record(_forty_frames(), finished_s=390))

    assert rt.main([str(run_doc)]) == 0

    captured = capsys.readouterr()
    assert captured.out.splitlines()[3] == f"  {SCAN_SENTENCE}"
    assert captured.err == ""


def test_a_scan_that_left_no_result_or_no_end_is_a_row_with_no_line_and_no_complaint(
    rt: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # A stopped or failed scan is written with no result (a failure is the step's ``failed``,
    # not a document that does not read), and a record with no end has nothing to compare.
    run_doc = tmp_path / "run.json"
    _two_scan_steps(run_doc)
    write_stage(
        run_doc,
        _scan_record(
            _forty_frames(),
            finished_s=590,
            status=StageStatus.stopped,
            with_result=False,
        ),
    )
    _kept_map(run_doc, _scan_record(_ten_frames(), finished_s=None))

    assert rt.main([str(run_doc)]) == 0

    captured = capsys.readouterr()
    assert captured.out.splitlines()[2:-1] == [
        "map        2.0       0.0  done",
        "scan       5.0       0.0  done",
    ]
    assert captured.err == ""


def test_a_kept_copy_beside_a_timeline_with_no_map_step_is_not_opened(
    rt: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # A recipe that stopped before the map: whatever lies in the page's copy is not this
    # run's business yet, and not a line on stderr.
    run_doc = tmp_path / "run.json"
    _write(
        run_doc,
        (0, "started", "stand", None, None),
        (6, "ended", "stand", None, "done"),
    )
    run_doc.with_name("run.focus-map.json").write_text("not json", encoding="utf-8")

    assert rt.main([str(run_doc)]) == 0

    captured = capsys.readouterr()
    assert captured.out.splitlines()[2:-1] == ["stand       0.1       0.0  done"]
    assert captured.err == ""


def test_a_kept_copy_that_cannot_be_looked_at_is_said_on_stderr_and_the_scan_still_reads(
    rt: ModuleType,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # On Python before 3.14, ``Path.is_file`` raises the OSErrors it does not know (a share
    # that dropped, a placeholder that is not there): the table must still print (FM-116).
    run_doc = tmp_path / "run.json"
    _two_scan_steps(run_doc)
    write_stage(run_doc, _scan_record(_forty_frames(), finished_s=590))
    _kept_map(run_doc, _scan_record(_ten_frames(), finished_s=110))
    real = Path.is_file

    def refuse(self: Path) -> bool:
        if self.name.endswith(".focus-map.json"):
            raise PermissionError(13, "the share refused")
        return real(self)

    monkeypatch.setattr(Path, "is_file", refuse)

    assert rt.main([str(run_doc)]) == 0

    captured = capsys.readouterr()
    assert captured.out.splitlines()[2:-1] == [
        "map        2.0       0.0  done",
        "scan       5.0       0.0  done",
        f"  {SCAN_SENTENCE}",
    ]
    (said,) = captured.err.splitlines()
    assert said.startswith("recipe_times: step map: ")
    assert "the share refused" in said
