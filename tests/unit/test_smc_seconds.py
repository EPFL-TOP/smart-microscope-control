"""smc's own seconds per step, worked out from the timeline's stamps (m5 §40 D1, #1143).

Pure: timelines written by hand, each stamp at a second of its own, so that a time that must not
count is a long one and a test that counted it says so in a large number.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from smc.recipes.times import smc_seconds, wells_answered
from smc.run import RecipeEvent, RecipeTimeline

T0 = datetime(2026, 12, 24, 9, 0, 0, tzinfo=timezone.utc)


def at(seconds: float) -> datetime:
    return T0 + timedelta(seconds=seconds)


def event(
    seconds: float,
    kind: str,
    step: str,
    action: str | None = None,
    how: str | None = None,
    **fields: object,
) -> RecipeEvent:
    return RecipeEvent(
        utc=at(seconds),
        kind=kind,  # type: ignore[arg-type]
        step=step,
        action=action,
        how=how,  # type: ignore[arg-type]
        **fields,  # type: ignore[arg-type]
    )


def timeline(*events: RecipeEvent) -> RecipeTimeline:
    return RecipeTimeline(recipe="plate-to-nis", version=10, events=events)


def test_the_wait_at_a_question_is_not_smcs_time() -> None:
    seconds = smc_seconds(
        timeline(
            event(0, "started", "focus"),
            event(1, "started", "focus", "ask focus"),
            event(2, "ended", "focus", "ask focus", "done"),
            event(3, "asked", "focus", "ask focus"),
            # An hour at the question: the operator's, not smc's.
            event(3603, "answered", "focus", "ask focus"),
            event(3608, "started", "focus", "lock"),
            event(3610, "ended", "focus", "lock", "done"),
            event(3611, "ended", "focus", how="done"),
        )
    )

    # 1 + 1 + 1 before the question, 5 + 2 + 1 after it.
    assert seconds == {"focus": pytest.approx(11.0)}


def test_a_question_set_aside_by_focus_again_is_not_smcs_time() -> None:
    # *Focus {first} again* writes no answer: an `asked` followed by a `started`.
    seconds = smc_seconds(
        timeline(
            event(0, "started", "map"),
            event(1, "started", "map", "map"),
            event(11, "ended", "map", "map", "failed"),
            event(12, "asked", "map", "ask well-plane B3"),
            event(1012, "started", "map", "map"),
            event(1022, "ended", "map", "map", "done"),
            event(1023, "ended", "map", how="done"),
        )
    )

    # 1 + 10 + 1 before the question, 10 + 1 after it.
    assert seconds == {"map": pytest.approx(23.0)}


def test_a_failed_action_and_the_wait_before_try_again_do_not_count() -> None:
    seconds = smc_seconds(
        timeline(
            event(0, "started", "cells"),
            event(1, "started", "cells", "cells"),
            # The run fails after 94 s and ends its step: the work is made again.
            event(95, "ended", "cells", "cells", "failed"),
            event(96, "ended", "cells", how="failed"),
            # The operator reads it and presses *Try again* ten minutes later.
            event(696, "started", "cells"),
            event(697, "started", "cells", "cells"),
            event(745, "ended", "cells", "cells", "done"),
            event(746, "ended", "cells", how="done"),
        )
    )

    # 1 (step to action), 1 (to the step's end), then 1 + 48 + 1 of the retry; the 94 s of the
    # failed pass and the 600 s of the wait are left out.
    assert seconds == {"cells": pytest.approx(52.0)}


def test_a_refused_action_that_ends_the_step_does_not_count() -> None:
    seconds = smc_seconds(
        timeline(
            event(0, "started", "shift"),
            event(1, "started", "shift", "objective-shift"),
            event(31, "ended", "shift", "objective-shift", "refused"),
            event(32, "ended", "shift", how="refused"),
        )
    )

    assert seconds == {"shift": pytest.approx(2.0)}


def test_a_run_that_ended_to_ask_for_a_well_counts() -> None:
    # A run that failed because it asks for a well is followed by the question, not by the
    # step's end: its time is smc's and is counted.
    seconds = smc_seconds(
        timeline(
            event(0, "started", "map"),
            event(1, "started", "map", "map"),
            event(61, "ended", "map", "map", "failed"),
            event(62, "asked", "map", "ask well-plane B3"),
            event(662, "answered", "map", "ask well-plane B3"),
            event(663, "started", "map", "map"),
            event(673, "ended", "map", "map", "done"),
            event(674, "ended", "map", how="done"),
        )
    )

    # 1 + 60 + 1 before the question, 1 + 10 + 1 after it.
    assert seconds == {"map": pytest.approx(74.0)}


def test_a_stopped_scan_and_its_continuation_both_count() -> None:
    seconds = smc_seconds(
        timeline(
            event(0, "started", "scan"),
            event(1, "started", "scan", "scan"),
            # STOP, 40 s in: the scan is continued from its checkpoint, so the part counts.
            event(41, "ended", "scan", "scan", "stopped"),
            event(42, "ended", "scan", how="stopped"),
            event(900, "started", "scan"),
            event(901, "started", "scan", "scan"),
            event(931, "ended", "scan", "scan", "done"),
            event(932, "ended", "scan", how="done"),
        )
    )

    # 1 + 40 + 1 of the stopped part and 1 + 30 + 1 of the continuation, without the 858 s
    # between them.
    assert seconds == {"scan": pytest.approx(74.0)}


def test_a_process_that_died_in_an_action_leaves_no_time() -> None:
    # A restart of the PC in the middle of an action: the next stamp is not its end.
    seconds = smc_seconds(
        timeline(
            event(0, "started", "scan"),
            event(1, "started", "scan", "scan"),
            event(5000, "started", "scan", "scan"),
            event(5010, "ended", "scan", "scan", "done"),
            event(5011, "ended", "scan", how="done"),
        )
    )

    assert seconds == {"scan": pytest.approx(1.0 + 10.0 + 1.0)}


def test_a_short_wait_at_a_question_or_before_try_again_does_not_count() -> None:
    # Five seconds, under rule 5's bound, so that only the rule for a wait leaves them out: an
    # operator who answers, or presses *Try again*, at once still takes no time of smc's.
    asked = (
        event(0, "started", "focus"),
        event(1, "asked", "focus", "ask focus"),
    )
    failed = (
        event(0, "started", "cells"),
        event(1, "ended", "cells", how="failed"),
    )
    answered = timeline(*asked, event(6, "answered", "focus", "ask focus"))
    tried = timeline(*failed, event(6, "started", "cells"))

    assert smc_seconds(answered) == {"focus": pytest.approx(1.0)}
    assert smc_seconds(tried) == {"cells": pytest.approx(1.0)}
    # The same while the wait still goes on.
    assert smc_seconds(timeline(*asked), now=at(6)) == {"focus": pytest.approx(1.0)}
    assert smc_seconds(timeline(*failed), now=at(6)) == {"cells": pytest.approx(1.0)}


def test_a_recipe_left_with_no_event_leaves_the_wait_out() -> None:
    # The run document could not be read between two actions, so the recipe stopped with no
    # event of its own; the next press stamped on ten minutes later.
    seconds = smc_seconds(
        timeline(
            event(0, "started", "map"),
            event(1, "started", "map", "goto-well"),
            event(11, "ended", "map", "goto-well", "done"),
            event(611, "started", "map", "map"),
            event(631, "ended", "map", "map", "done"),
            event(632, "ended", "map", how="done"),
        )
    )

    # 1 + 10 of the first action, 20 + 1 of the second, without the 600 s between them.
    assert seconds == {"map": pytest.approx(32.0)}


def test_nine_seconds_between_two_stamps_count_and_eleven_do_not() -> None:
    def gap(seconds: float) -> dict[str, float]:
        return smc_seconds(
            timeline(
                event(0, "started", "map"), event(seconds, "started", "map", "map")
            )
        )

    assert gap(9) == {"map": pytest.approx(9.0)}
    assert gap(10) == {"map": pytest.approx(10.0)}
    assert gap(11) == {"map": 0.0}


def test_now_leaves_out_a_recipe_that_was_left() -> None:
    left = timeline(
        event(0, "started", "map"),
        event(1, "started", "map", "goto-well"),
        event(11, "ended", "map", "goto-well", "done"),
    )

    # An hour after its last stamp nothing of this recipe is at work; nine seconds after it, the
    # step goes on to its next action.
    assert smc_seconds(left, now=at(3611)) == {"map": pytest.approx(11.0)}
    assert smc_seconds(left, now=at(20)) == {"map": pytest.approx(20.0)}


def test_an_actions_end_of_another_name_is_not_its_end() -> None:
    seconds = smc_seconds(
        timeline(
            event(0, "started", "scan"),
            event(1, "started", "scan", "scan"),
            event(500, "ended", "scan", "goto-well", "done"),
        )
    )

    assert seconds == {"scan": pytest.approx(1.0)}


def test_a_skipped_step_takes_no_time() -> None:
    # A step skipped whole is stamped started and ended done with no action (m5 §30.14 D76).
    seconds = smc_seconds(
        timeline(
            event(0, "started", "register"),
            event(1, "started", "register", "register"),
            event(3, "ended", "register", "register", "done"),
            event(4, "ended", "register", how="done"),
            event(6, "started", "map-focus"),
            event(8, "ended", "map-focus", how="done", text="not needed: one well"),
        )
    )

    assert seconds == {"register": pytest.approx(4.0), "map-focus": 0.0}


def test_time_is_never_negative() -> None:
    # An answer carries its click's time, which may be before the stamp written last.
    seconds = smc_seconds(
        timeline(
            event(10, "started", "plate-on"),
            event(5, "started", "plate-on", "ask plate-on"),
        )
    )

    assert seconds == {"plate-on": 0.0}


def test_now_counts_the_action_that_goes_and_not_a_question_that_waits() -> None:
    going = timeline(event(0, "started", "scan"), event(1, "started", "scan", "scan"))
    asked = timeline(
        event(0, "started", "focus"),
        event(1, "started", "focus", "ask focus"),
        event(2, "ended", "focus", "ask focus", "done"),
        event(3, "asked", "focus", "ask focus"),
    )
    failed = timeline(
        event(0, "started", "cells"),
        event(1, "ended", "cells", how="failed"),
    )

    assert smc_seconds(going, now=at(61)) == {"scan": pytest.approx(61.0)}
    # The wait at the question and the wait before *Try again* go on: not counted.
    assert smc_seconds(asked, now=at(3603)) == {"focus": pytest.approx(3.0)}
    assert smc_seconds(failed, now=at(3601)) == {"cells": pytest.approx(1.0)}
    # Without ``now`` the last stamp is the end of what is counted.
    assert smc_seconds(going) == {"scan": pytest.approx(1.0)}


def test_now_counts_the_answer_that_began_the_run() -> None:
    answered = timeline(
        event(0, "asked", "focus", "ask focus"),
        event(100, "answered", "focus", "ask focus"),
    )

    assert smc_seconds(answered, now=at(107)) == {"focus": pytest.approx(7.0)}


def test_an_empty_timeline_takes_no_time() -> None:
    assert smc_seconds(timeline()) == {}
    assert smc_seconds(timeline(), now=at(100)) == {}


def test_wells_answered_reads_the_latest_answer_with_wells() -> None:
    answers = timeline(
        event(0, "asked", "plate-on", "ask plate-on"),
        event(1, "answered", "plate-on", "ask plate-on", plate="96", wells=("B2",)),
        event(
            2, "answered", "plate-on", "ask plate-on", plate="96", wells=("B2", "B3")
        ),
        # A later answer with no wells (the focus) says nothing of them.
        event(3, "answered", "focus", "ask focus"),
    )

    assert wells_answered(answers) == 2
    assert wells_answered(timeline(event(0, "started", "stand"))) == 0
    assert wells_answered(None) == 0
