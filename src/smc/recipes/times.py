"""smc's own seconds per step of a recipe, read from its timeline's stamps (m5 §40 D1).

The operator's tool says how long is left from the last finished run, and that time must be
what smc takes, never what the operator takes: a question waits as long as the operator is
away. The timeline already holds every stamp, so the time is worked out from them and nothing
new is measured (measured on the Ti2-E's runs: 382 s of smc's work in one run that lasted
3318 s from its first stamp to its last).

Pure: the standard library and ``smc.run``.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from smc.run import RecipeEvent, RecipeTimeline

__all__ = ["smc_seconds", "wells_answered"]

#: The longest gap between two stamps with no action going that is still smc's own time (m5 §40
#: D1, rule 5). The stamps around an action are milliseconds apart: 610 such pairs of the 17
#: timelines recorded at the Ti2-E have 0.27 s at most, so this is 37 times that. A longer gap is
#: a recipe that was left (no event says it was: the run document could not be read, or the
#: process died) and pressed again later.
_BETWEEN_STAMPS_S = 10.0


def smc_seconds(
    timeline: RecipeTimeline, *, now: datetime | None = None
) -> dict[str, float]:
    """The seconds smc itself took in each step the timeline names, never below 0 (m5 §40 D1).

    The stamps are walked by pairs ``(a, b)`` and the time between them belongs to ``b``'s
    step, except when:

    * ``a`` is a question (``asked``): the operator's wait, whatever follows it (an answer,
      or *Focus again*, which sets the question aside);
    * ``a`` is a step's own end that was not ``done``: the wait before *Try again*;
    * ``a`` is an action's start and ``b`` is not that action's end: the process died in
      between, and how long it was dead is not work;
    * ``a`` and ``b`` are an action's start and its ``failed`` or ``refused`` end, and the
      step ends not ``done`` right after: that work is made again. A run that ``failed``
      because it asks for a well is followed by a question, not by the step's end, and counts;
    * ``a`` is not an action's start and ``b`` is more than ``_BETWEEN_STAMPS_S`` after it:
      no action was going, so nothing was at work. A recipe stopped with no event of its own,
      then pressed again, leaves such a wait.

    A step that ran no action (skipped, m5 §30.14 D76) counts 0. A scan stopped by STOP
    counts, since it is continued. A scan that failed and was then continued from its
    checkpoint counts from the retry only, so it reads short (accepted, D1).

    Args:
        timeline: The recipe's timeline, events in the order they were written.
        now: The time now, to count what the step goes on with: the time since the last
            event is added to its step, unless that event is a question, a step's own end
            that was not ``done``, or no action's start and more than
            ``_BETWEEN_STAMPS_S`` ago. An action still going counts, however long it is.

    Returns:
        The seconds of each step, by its key, in the order the timeline first names them.
    """
    events = timeline.events
    seconds: dict[str, float] = {}
    for event in events:
        seconds.setdefault(event.step, 0.0)
    for index in range(len(events) - 1):
        before, after = events[index], events[index + 1]
        following = events[index + 2] if index + 2 < len(events) else None
        if _is_work(before, after, following):
            seconds[after.step] += _between(before.utc, after.utc)
    if now is not None and events:
        last = events[-1]
        if not _is_a_wait(last) and not _was_left(last, now):
            seconds[last.step] += _between(last.utc, now)
    for key in _skipped(events):
        seconds[key] = 0.0
    return seconds


def wells_answered(timeline: RecipeTimeline | None) -> int:
    """The wells of the latest answer that holds wells, or 0 when none does (m5 §40.3).

    Only an answer carries the operator's wells (m5 §30.10 D33). A scan's time goes with
    them, which is why the rail names the last run's count when this one differs.
    """
    if timeline is None:
        return 0
    for event in reversed(timeline.events):
        if event.kind == "answered" and event.wells:
            return len(event.wells)
    return 0


def _is_a_wait(event: RecipeEvent) -> bool:
    """Whether what follows ``event`` is the operator's time: a question, or a step's end that was not ``done``."""
    if event.kind == "asked":
        return True
    return event.action is None and event.kind == "ended" and event.how != "done"


def _starts_an_action(event: RecipeEvent) -> bool:
    """Whether an action is going after ``event``: smc is at work until its end is stamped."""
    return event.action is not None and event.kind == "started"


def _was_left(before: RecipeEvent, until: datetime) -> bool:
    """Whether from ``before`` to ``until`` no action was going for longer than smc ever takes between two stamps (D1, rule 5)."""
    return (
        not _starts_an_action(before)
        and _between(before.utc, until) > _BETWEEN_STAMPS_S
    )


def _is_work(
    before: RecipeEvent, after: RecipeEvent, following: RecipeEvent | None
) -> bool:
    """Whether the time from ``before`` to ``after`` is smc's work (D1's five exceptions)."""
    if _is_a_wait(before) or _was_left(before, after.utc):
        return False
    if not _starts_an_action(before):
        return True
    ends_it = (
        after.kind == "ended"
        and after.step == before.step
        and after.action == before.action
    )
    if not ends_it:
        return False
    made_again = (
        after.how in ("failed", "refused")
        and following is not None
        and following.step == after.step
        and following.action is None
        and following.kind == "ended"
        and following.how != "done"
    )
    return not made_again


def _skipped(events: Sequence[RecipeEvent]) -> set[str]:
    """The steps that ran no action and ended ``done``: skipped whole, so smc took no time in them (D1)."""
    acted = {event.step for event in events if event.action is not None}
    return {
        event.step
        for event in events
        if event.action is None
        and event.kind == "ended"
        and event.how == "done"
        and event.step not in acted
    }


def _between(start: datetime, end: datetime) -> float:
    """The seconds from ``start`` to ``end``, never below 0 (an answer carries its click's time)."""
    return max(0.0, (end - start).total_seconds())
