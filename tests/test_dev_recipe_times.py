"""``scripts/dev/recipe_times.py``: the minutes per step and the operator's actions, read from a run document (m5 §28.3, #772)."""

from __future__ import annotations

import importlib.util
import re
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import ModuleType

import pytest
from hypothesis import given
from hypothesis import strategies as st

from smc.plugins.scan.algorithm import sum_timing
from smc.plugins.slots import FieldTiming, ScanFrame, ScanResult
from smc.recipes import timeline_summary
from smc.run import (
    RecipeEvent,
    RecipeTimeline,
    RunDocument,
    StageRecord,
    StageStatus,
    append_recipe_event,
    write_stage,
)
from smc.run.journal import (
    ActionMade,
    JournalLine,
    Opened,
    ScreenShown,
    dump_line,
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


#: What the count's line says it leaves out: the run document holds the asks answered and no
#: jog, Live start or lock of the page (#842, #639).
NOT_RECORDED = "(jogs, Live starts and locks on the page are not in the run document)"


def _total(minutes: str, asks: int) -> str:
    return f"total: {minutes}, asks answered: {asks} {NOT_RECORDED}"


def _wall(wall: str, steps: str, recovery: str, elsewhere: str) -> str:
    return (
        f"wall: {wall} min, first stamp to last = {steps} in the steps + "
        f"{recovery} recovering from a failure + {elsewhere} elsewhere"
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
        "step       minutes  recovery  operator  ends",
        "stand          0.1       0.0       0.0  done",
        "plate-on       4.2       1.0       3.0  failed, done",
        _total("5.3 min", 1),
        _wall("5.3", "4.3", "1.0", "0.0"),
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
    assert out[-3] == "plate-on       0.0       0.0       0.0  -"
    assert out[-2] == _total("not ended", 0)
    # The six seconds of the ask the step was waiting at are in no closed pass: elsewhere.
    assert out[-1] == _wall("1.1", "1.0", "0.0", "0.1")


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


# ------------------------------- the minutes between a failed pass and its retry (#842)


def test_the_minutes_between_a_failed_pass_and_its_retry_are_the_steps_recovery(
    rt: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The shape of session 8's ``b1-2`` (Ti2-E): the registration failed and was run again
    # five minutes later, the lock failed and was run again seven minutes later, and the
    # scan ended failed. The old table added up to a third of the run; every second of the
    # run is now in a step's minutes, a step's recovery, or "elsewhere".
    run_doc = tmp_path / "run.json"
    _write(
        run_doc,
        (0, "started", "stand", None, None),
        (1, "ended", "stand", None, "done"),
        (1, "started", "plate-on", None, None),
        (2, "asked", "plate-on", "ask plate-on", None),
        (182, "answered", "plate-on", "ask plate-on", None),
        (182, "ended", "plate-on", None, "done"),
        (182, "started", "register", None, None),
        (222, "ended", "register", None, "failed"),
        (522, "started", "register", None, None),
        (560, "ended", "register", None, "done"),
        (560, "started", "lock-register", None, None),
        (561, "ended", "lock-register", None, "failed"),
        (981, "started", "lock-register", None, None),
        (982, "ended", "lock-register", None, "done"),
        (982, "started", "map", None, None),
        (1000, "ended", "map", None, "failed"),
    )

    assert rt.main([str(run_doc)]) == 0

    assert capsys.readouterr().out.splitlines() == [
        "recipe plate-to-nis v1",
        "step            minutes  recovery  operator  ends",
        "stand               0.0       0.0       0.0  done",
        "plate-on            3.0       0.0       3.0  done",
        "register            1.3       5.0       0.0  failed, done",
        "lock-register       0.0       7.0       0.0  failed, done",
        "map                 0.3       0.0       0.0  failed",
        _total("not ended", 1),
        _wall("16.7", "4.7", "12.0", "0.0"),
    ]


def test_a_retry_that_waited_at_an_ask_counts_the_wait_in_the_recovery_and_the_operator_minutes(
    rt: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # A run that fails for a well asks for it after its failed end (m5 §28.9): the ask is
    # stamped between the failed end and the retry's start, and the operator's minute is in
    # both columns, as the minutes of a step already hold its asks.
    run_doc = tmp_path / "run.json"
    _write(
        run_doc,
        (0, "started", "register", None, None),
        (60, "ended", "register", None, "failed"),
        (62, "asked", "register", "ask register B2", None),
        (122, "answered", "register", "ask register B2", None),
        (180, "started", "register", None, None),
        (240, "ended", "register", None, "done"),
    )

    assert rt.main([str(run_doc)]) == 0

    assert capsys.readouterr().out.splitlines()[2:] == [
        "register       2.0       2.0       1.0  failed, done",
        _total("4.0 min", 1),
        _wall("4.0", "2.0", "2.0", "0.0"),
    ]


def test_a_stopped_or_refused_pass_run_again_later_is_a_recovery_too(
    rt: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run_doc = tmp_path / "run.json"
    _write(
        run_doc,
        (0, "started", "plate-on", None, None),
        (30, "ended", "plate-on", None, "refused"),
        (90, "started", "plate-on", None, None),
        (150, "ended", "plate-on", None, "stopped"),
        (270, "started", "plate-on", None, None),
        (330, "ended", "plate-on", None, "done"),
    )

    assert rt.main([str(run_doc)]) == 0

    assert capsys.readouterr().out.splitlines()[2:] == [
        "plate-on       2.5       3.0       0.0  refused, stopped, done",
        _total("5.5 min", 0),
        _wall("5.5", "2.5", "3.0", "0.0"),
    ]


def test_a_run_that_ended_on_a_failure_has_no_recovery_to_count(
    rt: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # No retry yet: an interval with no end is not counted, as a pass with none is not. What
    # follows the failed end (here an ask, stamped last) is in no column but "elsewhere".
    run_doc = tmp_path / "run.json"
    _write(
        run_doc,
        (0, "started", "stand", None, None),
        (60, "ended", "stand", None, "failed"),
    )
    asked = tmp_path / "asked.json"
    _write(
        asked,
        (0, "started", "stand", None, None),
        (60, "ended", "stand", None, "failed"),
        (90, "asked", "stand", "ask stand", None),
    )

    assert rt.main([str(run_doc)]) == 0
    assert capsys.readouterr().out.splitlines()[2:] == [
        "stand       1.0       0.0       0.0  failed",
        _total("not ended", 0),
        _wall("1.0", "1.0", "0.0", "0.0"),
    ]
    assert rt.main([str(asked)]) == 0
    assert capsys.readouterr().out.splitlines()[-1] == _wall("1.5", "1.0", "0.0", "0.5")


def test_time_between_two_steps_and_a_pass_with_no_end_are_elsewhere_not_recovery(
    rt: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # A step that ended done is not a failure to recover from: the two minutes before the
    # next one starts are between steps. A pass that never ended (the process died inside
    # it, and the step started again) is not counted as the step's minutes either.
    between = tmp_path / "between.json"
    _write(
        between,
        (0, "started", "a", None, None),
        (60, "ended", "a", None, "done"),
        (180, "started", "b", None, None),
        (240, "ended", "b", None, "done"),
    )
    cut_off = tmp_path / "cut-off.json"
    _write(
        cut_off,
        (0, "started", "a", None, None),
        (60, "started", "a", None, None),
        (120, "ended", "a", None, "done"),
    )
    # The retry's own pass was cut off too (second start at 180): the minute from 120 to 180
    # is a pass with no end, and the recovery (60 to 120) is not counted a second time.
    retried = tmp_path / "retried.json"
    _write(
        retried,
        (0, "started", "a", None, None),
        (60, "ended", "a", None, "failed"),
        (120, "started", "a", None, None),
        (180, "started", "a", None, None),
        (240, "ended", "a", None, "done"),
    )

    assert rt.main([str(between)]) == 0
    assert capsys.readouterr().out.splitlines()[2:] == [
        "a          1.0       0.0       0.0  done",
        "b          1.0       0.0       0.0  done",
        _total("4.0 min", 0),
        _wall("4.0", "2.0", "0.0", "2.0"),
    ]
    assert rt.main([str(cut_off)]) == 0
    assert capsys.readouterr().out.splitlines()[2:] == [
        "a          1.0       0.0       0.0  done",
        _total("2.0 min", 0),
        _wall("2.0", "1.0", "0.0", "1.0"),
    ]
    assert rt.main([str(retried)]) == 0
    assert capsys.readouterr().out.splitlines()[2:] == [
        "a          2.0       1.0       0.0  failed, done",
        _total("4.0 min", 0),
        _wall("4.0", "2.0", "1.0", "1.0"),
    ]


def test_the_wall_lines_parts_add_up_to_its_whole_as_printed(
    rt: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # A pass of 100 s, a recovery of 100 s: each rounds to 1.7 and the run, 200 s, to 3.3.
    # The line is the one that says it adds up, so it shows 1.7 + 1.6, the tenth the whole
    # lacks given to the part with the largest remainder, not 1.7 + 1.7 under 3.3.
    run_doc = tmp_path / "run.json"
    _write(
        run_doc,
        (0, "started", "a", None, None),
        (100, "ended", "a", None, "failed"),
        (200, "started", "a", None, None),
        (200, "ended", "a", None, "done"),
    )

    assert rt.main([str(run_doc)]) == 0

    out = capsys.readouterr().out.splitlines()
    assert out[2] == "a          1.7       1.7       0.0  failed, done"
    assert out[-1] == _wall("3.3", "1.7", "1.6", "0.0")


def test_the_count_is_of_asks_answered_and_says_what_it_leaves_out(
    rt: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Session 8's ``b1`` read "2 operator actions" beside 123 Z jogs and 3 Live starts: they
    # are in the page's console, never in the run document, which holds the asks only.
    run_doc = tmp_path / "run.json"
    _write(
        run_doc,
        (0, "started", "plate-on", None, None),
        (6, "asked", "plate-on", "ask plate-on", None),
        (66, "answered", "plate-on", "ask plate-on", None),
        (66, "ended", "plate-on", None, "done"),
    )

    assert rt.main([str(run_doc)]) == 0

    total = capsys.readouterr().out.splitlines()[-2]
    assert total == (
        "total: 1.1 min, asks answered: 1 (jogs, Live starts and locks on the page "
        "are not in the run document)"
    )
    assert "operator actions" not in total


def _timeline(
    *events: tuple[float, str, str, str | None, str | None],
) -> RecipeTimeline:
    return RecipeTimeline(
        recipe="plate-to-nis",
        version=1,
        events=tuple(
            RecipeEvent(
                utc=T0 + timedelta(seconds=seconds),
                kind=kind,  # type: ignore[arg-type]
                step=step,
                action=action,
                how=how,  # type: ignore[arg-type]
            )
            for seconds, kind, step, action, how in events
        ),
    )


def test_two_stamps_out_of_order_count_no_negative_recovery(rt: ModuleType) -> None:
    # An ``answered`` carries the operator's click, not the time the worker wrote it, and a
    # coarse clock gives two stamps in one tick: the retry may be stamped before the failed
    # end by a few milliseconds. Never a minus sign in the table, never time counted twice.
    timeline = _timeline(
        (0, "started", "register", None, None),
        (10, "ended", "register", None, "failed"),
        (9.99, "started", "register", None, None),
        (20, "ended", "register", None, "done"),
    )

    assert rt.recovery_minutes(timeline) == {"register": 0.0}
    split = rt.time_split(timeline, timeline_summary(timeline))
    assert split.recovery_minutes == 0.0
    assert split.elsewhere_minutes >= 0.0
    # The wall time is the earliest stamp to the latest, not the first written to the last:
    # here the last one written is the click, stamped before the step's end.
    clicked = _timeline(
        (0, "started", "plate-on", None, None),
        (60, "ended", "plate-on", None, "done"),
        (50, "answered", "plate-on", "ask plate-on", None),
    )
    assert rt.time_split(
        clicked, timeline_summary(clicked)
    ).wall_minutes == pytest.approx(1.0)
    # ... and an early stamp written later counts, too (a coarse clock, a click's own time).
    early = _timeline(
        (60, "started", "plate-on", None, None),
        (120, "ended", "plate-on", None, "done"),
        (0, "answered", "plate-on", "ask plate-on", None),
    )
    assert rt.time_split(early, timeline_summary(early)).wall_minutes == (
        pytest.approx(2.0)
    )


def test_a_run_that_failed_inside_an_open_step_is_no_recovery(rt: ModuleType) -> None:
    # A run that fails for a well asks for it and the step stays open (m5 §28.9 D17): the
    # action ended ``failed`` and the page drives to the well while the step's own pass goes
    # on. Only the step's own failed end opens a recovery; an action's end inside the pass
    # is already in the step's minutes, so it is not counted a second time.
    timeline = _timeline(
        (0, "started", "register", None, None),
        (0, "started", "register", "plate-walls", None),
        (200, "ended", "register", "plate-walls", "failed"),
        (200.4, "started", "register", "goto-well", None),
        (201, "asked", "register", "ask register B2", None),
        (260, "answered", "register", "ask register B2", None),
        (260, "started", "register", "plate-walls", None),
        (300, "ended", "register", "plate-walls", "done"),
        (300, "ended", "register", None, "done"),
    )

    assert rt.recovery_minutes(timeline) == {}
    split = rt.time_split(timeline, timeline_summary(timeline))
    assert split.steps_minutes == pytest.approx(5.0)
    assert split.recovery_minutes == 0.0
    assert split.elsewhere_minutes == 0.0


def test_a_failed_pass_is_the_failed_steps_recovery_whichever_step_starts_next(
    rt: ModuleType,
) -> None:
    # Decided in the plan: the recovery belongs to the step that failed. The recipe retries
    # the first step not done, so it is the same step in every timeline it writes; here the
    # next start is another step's and the minute is still the failed step's.
    timeline = _timeline(
        (0, "started", "a", None, None),
        (30, "ended", "a", None, "failed"),
        (90, "started", "b", None, None),
        (120, "ended", "b", None, "done"),
    )

    assert rt.recovery_minutes(timeline) == {"a": pytest.approx(1.0)}


def test_a_timeline_with_no_event_has_a_wall_time_of_zero(rt: ModuleType) -> None:
    empty = _timeline()

    split = rt.time_split(empty, timeline_summary(empty))

    assert (split.wall_minutes, split.steps_minutes, split.recovery_minutes) == (
        0.0,
        0.0,
        0.0,
    )
    assert rt.recovery_minutes(empty) == {}


#: One pass of a generated step: the seconds before it starts, its length, how it ended
#: (``None``: it never ended) and the seconds an ask held after a failed end (``None``: no ask).
_PASS = st.tuples(
    st.integers(0, 600),
    st.integers(0, 600),
    st.sampled_from([None, "done", "failed", "stopped", "refused"]),
    st.one_of(st.none(), st.integers(0, 300)),
)


@given(steps=st.lists(st.lists(_PASS, min_size=1, max_size=4), min_size=1, max_size=5))
def test_recovery_never_overlaps_a_pass_or_the_rest_of_the_wall_time(
    rt: ModuleType, steps: list[list[tuple[int, int, str | None, int | None]]]
) -> None:
    # The stretches of time that the table names are disjoint: a pass, a recovery and the
    # rest are the whole run, never more. ``elsewhere`` is the remainder clamped at 0, so a
    # stretch counted twice would break the sum only when nothing is left to take it from;
    # the recovery is therefore also compared with what the generator knows it to be: from
    # each pass that ended otherwise than ``done`` to the next pass's start. A pass that is
    # long enough holds a ``Run`` that failed and a ``goto-well`` after it (m5 §28.9 D17):
    # action events inside an open step are no recovery.
    events: list[tuple[float, str, str, str | None, str | None]] = []
    now = 0.0
    failed_at: float | None = None
    expected = 0.0
    for index, passes in enumerate(steps):
        key = f"step-{index}"
        for lead, length, how, ask in passes:
            now += lead
            events.append((now, "started", key, None, None))
            if failed_at is not None:
                expected += (now - failed_at) / 60.0
                failed_at = None
            if length >= 3:
                events.append((now, "started", key, "plate-walls", None))
                events.append((now + 1, "ended", key, "plate-walls", "failed"))
                events.append((now + 2, "started", key, "goto-well", None))
            now += length
            if how is None:
                continue
            events.append((now, "ended", key, None, how))
            failed_at = None if how == "done" else now
            if how != "done" and ask is not None:
                now += 1
                events.append((now, "asked", key, f"ask {key}", None))
                now += ask
                events.append((now, "answered", key, f"ask {key}", None))
    timeline = _timeline(*events)

    split = rt.time_split(timeline, timeline_summary(timeline))

    assert split.recovery_minutes == pytest.approx(expected, abs=1e-6)
    assert split.elsewhere_minutes >= 0.0
    assert split.steps_minutes + split.recovery_minutes + split.elsewhere_minutes == (
        pytest.approx(split.wall_minutes, abs=1e-6)
    )
    # And as printed, to the tenth: the three parts of the line add up to its whole.
    summary = timeline_summary(timeline)
    line = rt.table("r", 1, summary, rt.recovery_minutes(timeline), split)[-1]
    shown = re.fullmatch(
        r"wall: (\S+) min, first stamp to last = (\S+) in the steps \+ (\S+) "
        r"recovering from a failure \+ (\S+) elsewhere",
        line,
    )
    assert shown is not None, line
    whole, *parts = (Decimal(value) for value in shown.groups())
    assert sum(parts) == whole, line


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
        "step   minutes  recovery  operator  ends",
        "map        2.0       0.0       0.0  done",
        f"  {MAP_SENTENCE}",
        "scan       5.0       0.0       0.0  done",
        f"  {SCAN_SENTENCE}",
        _total("10.0 min", 0),
        _wall("10.0", "7.0", "0.0", "3.0"),
    ]
    assert captured.err == ""


def test_the_wells_step_at_the_operators_focus_has_its_scan_line(
    rt: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # timelapse §4.3 D40, D43 (#1067): at a stand whose autofocus does not hold focus the wells'
    # scan is ``map-eye``'s, and it keeps no focus map: its time is the run document's own
    # ``scan`` record, whose line goes under the step as the map's does.
    run_doc = tmp_path / "run.json"
    _write(
        run_doc,
        (0, "started", "map-eye", None, None),
        (120, "ended", "map-eye", None, "done"),
    )
    write_stage(run_doc, _scan_record(_ten_frames(), finished_s=110))

    assert rt.main([str(run_doc)]) == 0

    captured = capsys.readouterr()
    assert captured.out.splitlines() == [
        "recipe plate-to-nis v1",
        "step      minutes  recovery  operator  ends",
        "map-eye       2.0       0.0       0.0  done",
        f"  {MAP_SENTENCE}",
        _total("2.0 min", 0),
        _wall("2.0", "2.0", "0.0", "0.0"),
    ]
    assert captured.err == ""


def test_a_wells_step_skipped_whole_has_no_scan_line_and_says_nothing_on_stderr(
    rt: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Where the autofocus holds focus (the Ti2-E, `demo-sample`: the recipe's ordinary run)
    # ``map-eye`` is stamped started and ended at one instant, ``not needed: ...``, and the
    # scan on record is ``map``'s, made later. Reading it as ``map-eye``'s said, on every such
    # run, that the scan ended outside the step's minutes: false (found by the review of #1067).
    from smc.recipes.plate_to_timelapse import SKIP_EYE

    run_doc = tmp_path / "run.json"
    for seconds, kind, step, how, text in (
        (0, "started", "map-eye", None, ""),
        (0, "ended", "map-eye", "done", f"not needed: {SKIP_EYE}"),
        (0, "started", "map", None, ""),
        (120, "ended", "map", "done", ""),
    ):
        append_recipe_event(
            run_doc,
            recipe="plate-to-timelapse",
            version=2,
            event=RecipeEvent(
                utc=T0 + timedelta(seconds=seconds),
                kind=kind,  # type: ignore[arg-type]
                step=step,
                how=how,  # type: ignore[arg-type]
                text=text,
            ),
        )
    write_stage(run_doc, _scan_record(_ten_frames(), finished_s=110))

    assert rt.main([str(run_doc)]) == 0

    captured = capsys.readouterr()
    assert captured.err == ""
    assert "map-eye       0.0       0.0       0.0  done" in captured.out.splitlines()
    assert MAP_SENTENCE not in captured.out
    # A step that ended `done` with another text is not a skip: its scan line is still said.
    ran = tmp_path / "ran.json"
    for seconds, kind, how in (
        (0, "started", None),
        (120, "ended", "done"),
    ):
        append_recipe_event(
            ran,
            recipe="plate-to-timelapse",
            version=2,
            event=RecipeEvent(
                utc=T0 + timedelta(seconds=seconds),
                kind=kind,  # type: ignore[arg-type]
                step="map-eye",
                how=how,  # type: ignore[arg-type]
                text="Scan: done in 2 min",
            ),
        )
    write_stage(ran, _scan_record(_ten_frames(), finished_s=110))
    assert rt.main([str(ran)]) == 0
    assert MAP_SENTENCE in capsys.readouterr().out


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
        "step   minutes  recovery  operator  ends",
        "map        2.0       0.0       0.0  done",
        "scan       5.0       0.0       0.0  done",
        _total("10.0 min", 0),
        _wall("10.0", "7.0", "0.0", "3.0"),
    ]
    assert captured.err == ""


def test_a_scan_step_with_no_record_and_no_kept_copy_is_a_row_like_any_other(
    rt: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run_doc = tmp_path / "run.json"
    _two_scan_steps(run_doc)

    assert rt.main([str(run_doc)]) == 0

    captured = capsys.readouterr()
    assert captured.out.splitlines()[2:-2] == [
        "map        2.0       0.0       0.0  done",
        "scan       5.0       0.0       0.0  done",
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
    assert captured.out.splitlines()[2:-2] == [
        "map        2.0       0.0       0.0  done",
        "scan       5.0       0.0       0.0  done",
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
    assert captured.out.splitlines()[2:-2] == [
        "map        2.0       0.0       0.0  done",
        "scan       5.0       0.0       0.0  done",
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
    assert captured.out.splitlines()[2:-2] == [
        "scan       4.2       0.8       0.0  stopped, done",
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
    assert out[2:-2] == [
        "map        2.0       0.0       0.0  done",
        f"  {MAP_SENTENCE}",
        "scan       0.0       0.0       0.0  -",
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
    assert captured.out.splitlines()[2:-2] == [
        "map        2.0       0.0       0.0  done",
        f"  {MAP_SENTENCE}",
        "scan       5.0       0.0       0.0  done",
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
    assert captured.out.splitlines()[2:-2] == [
        "map        2.0       0.0       0.0  done",
        "scan       5.0       0.0       0.0  done",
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
    assert captured.out.splitlines()[2:-2] == [
        "stand       0.1       0.0       0.0  done"
    ]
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
    assert captured.out.splitlines()[2:-2] == [
        "map        2.0       0.0       0.0  done",
        "scan       5.0       0.0       0.0  done",
        f"  {SCAN_SENTENCE}",
    ]
    (said,) = captured.err.splitlines()
    assert said.startswith("recipe_times: step map: ")
    assert "the share refused" in said


# ------------------------------------------- the journal of the actions (m5 §44 D12, #1077)


def _journal(path: Path, *lines: JournalLine) -> None:
    path.write_bytes("".join(f"{dump_line(line)}\n" for line in lines).encode("ascii"))


def _opened(seconds: float, version: str = "0.1.0", dry_run: bool = False) -> Opened:
    utc = T0 + timedelta(seconds=seconds)
    return Opened(
        utc=utc,
        last_day=utc.date(),
        smc_version=version,
        stand="Demo",
        dry_run=dry_run,
    )


def _shown(seconds: float, screen: str, step: str | None = None) -> ScreenShown:
    return ScreenShown(
        utc=T0 + timedelta(seconds=seconds), page="tool", screen=screen, step=step
    )


def _made(
    seconds: float,
    action: str,
    screen: str,
    step: str | None = None,
    how: str = "done",
) -> ActionMade:
    return ActionMade(
        utc=T0 + timedelta(seconds=seconds),
        page="tool",
        screen=screen,
        step=step,
        id=f"a{seconds}",
        action=action,
        how=how,  # type: ignore[arg-type]
    )


def _plate_run(run_doc: Path) -> None:
    _write(
        run_doc,
        (0, "started", "plate-on", None, None),
        (120, "ended", "plate-on", None, "done"),
    )


def test_the_journal_gives_the_time_and_the_actions_of_each_screen(
    rt: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run_doc = tmp_path / "run.json"
    _plate_run(run_doc)
    _journal(
        tmp_path / "run.journal.jsonl",
        _opened(0),
        _shown(0, "plate", "plate-on"),
        _made(30, "choose plate", "plate", "plate-on"),
        _made(60, "run", "plate", "plate-on", how="refused"),
        _shown(120, "fields", "choose"),
        _made(150, "add field", "fields", "choose"),
        _made(190, "add field", "fields", "choose"),
    )

    assert rt.main([str(run_doc)]) == 0

    captured = capsys.readouterr()
    out = captured.out.splitlines()
    # The journal holds the jogs, Live starts and locks: the line says no more that it does not.
    assert "total: 2.0 min, asks answered: 0" in out
    assert out[-4:] == [
        "journal: time and actions of each screen",
        "page  screen  step      minutes  refused  actions",
        "tool  plate   plate-on      2.0        1  choose plate 1, run 1",
        "tool  fields  choose        1.2        0  add field 2",
    ]
    assert captured.err == ""


def test_several_journals_are_totalled_by_version_with_dry_runs_apart(
    rt: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runs = tmp_path / "runs"
    (runs / "one").mkdir(parents=True)
    (runs / "two").mkdir()
    _journal(
        runs / "one" / "run.journal.jsonl",
        _opened(0),
        _shown(0, "plate"),
        _made(60, "run", "plate"),
    )
    # A second session of the server in one file, on another version and a dry run.
    _journal(
        runs / "two" / "run.journal.jsonl",
        _opened(0),
        _shown(0, "plate"),
        _made(120, "run", "plate"),
        _opened(1000, "0.2.0", dry_run=True),
        _shown(1000, "plate"),
        _made(1030, "snap", "plate"),
    )
    (runs / "notes.txt").write_text("not a journal", encoding="utf-8")
    loose = tmp_path / "dry.journal.jsonl"
    _journal(
        loose,
        _opened(0, dry_run=True),
        _shown(0, "plate"),
        _made(6, "z jog", "plate"),
    )

    assert rt.main(["--journals", str(runs), str(loose)]) == 0

    captured = capsys.readouterr()
    header = "page  screen  step  minutes  refused  actions"
    assert captured.out.splitlines() == [
        "smc 0.1.0: 2 journals",
        header,
        "tool  plate   -         3.0        0  run 2",
        "smc 0.1.0, dry run: 1 journal",
        header,
        "tool  plate   -         0.1        0  z jog 1",
        "smc 0.2.0, dry run: 1 journal",
        header,
        "tool  plate   -         0.5        0  snap 1",
    ]
    assert captured.err == ""

    # A line that cannot be read is said and passed; a journal whose first line cannot be
    # read has no version to count it under.
    headless = tmp_path / "headless.journal.jsonl"
    headless.write_bytes(
        b"torn\n" + dump_line(_shown(0, "plate")).encode("ascii") + b"\n"
    )
    assert rt.main(["--journals", str(headless)]) == 1
    said = capsys.readouterr().err.splitlines()
    assert said[0].endswith(
        "headless.journal.jsonl: line 1: Expecting value: line 1 column 1 (char 0)"
    )
    assert said[1].endswith("1 lines before the first opened line are left out")

    empty = tmp_path / "empty"
    empty.mkdir()
    assert rt.main(["--journals", str(empty)]) == 1
    assert "no journal line" in capsys.readouterr().err
    assert rt.main(["--journals", str(tmp_path / "absent")]) == 2
    assert "absent" in capsys.readouterr().err
    for usage in ([], [str(loose), "--journals", str(loose)]):
        with pytest.raises(SystemExit) as refused:
            rt.main(usage)
        assert refused.value.code == 2


def test_a_document_with_no_journal_prints_what_it_printed(
    rt: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run_doc = tmp_path / "run.json"
    _plate_run(run_doc)
    # Another document's journal in the same folder is not this one's.
    _journal(tmp_path / "other.journal.jsonl", _opened(0), _shown(0, "plate"))
    expected = [
        "recipe plate-to-nis v1",
        "step       minutes  recovery  operator  ends",
        "plate-on       2.0       0.0       0.0  done",
        _total("2.0 min", 0),
        _wall("2.0", "2.0", "0.0", "0.0"),
    ]

    assert rt.main([str(run_doc)]) == 0
    captured = capsys.readouterr()
    assert captured.out.splitlines() == expected
    assert captured.err == ""

    # A journal that holds no line that reads is as no journal, and says why.
    (tmp_path / "run.journal.jsonl").write_bytes(b"torn\n")
    assert rt.main([str(run_doc)]) == 0
    captured = capsys.readouterr()
    assert captured.out.splitlines() == expected
    assert captured.err.startswith("recipe_times: the journal: line 1: ")
