"""The operator's tool: which of five screens the recipe's position draws, and what its one button says (m5 §30, ADR-0012).

The tool at ``/`` is a view of the recipe, never a second model of the stand: the screen and the
button are a function of where the recipe stands (its run document's timeline), whether the stand
is open, and which activity goes. That function is here, with no Panel and no Bokeh, so that a rule
is tested on a timeline written by hand and the view (``smc.ui.tool_page``) only draws it.

Pure: it imports ``smc.recipes`` (the shape, the needs, a step's key), ``smc.run.document`` and the
activity's name in ``smc.ui.guide`` (a test loads it with Panel and Bokeh barred).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePath, PureWindowsPath
from typing import TYPE_CHECKING, Final, Literal

from smc.recipes.needs import LACKS_HEADLINE
from smc.recipes.plate_to_timelapse import FIND_PLATE
from smc.recipes.shape import (
    CHOICE_ASK,
    MARKS_ASK,
    Recipe,
    next_position,
    pending_ask,
)
from smc.run.document import AskText, RecipeEvent, RecipeTimeline
from smc.ui.guide import RUN_THE_RECIPE, TRY_AGAIN

if TYPE_CHECKING:
    from smc.plugins.api import Progress

__all__ = [
    "BENCH_LINK",
    "CHOICE_NOT_USABLE",
    "CHOOSE_AND_CLICK",
    "CONNECTING",
    "CONNECT_ACTIVITY",
    "CONNECT_FIRST",
    "EDIT_CARD",
    "EDIT_CARD_CELLS",
    "ENDING_LIVE",
    "HALTED_HEADLINE",
    "HALTED_STEP",
    "HALTED_WHY",
    "LABEL_BEGIN",
    "LABEL_CONNECT",
    "LABEL_END_LIVE",
    "LABEL_FOCUSED",
    "LABEL_MARKED",
    "LABEL_NEW_PLATE",
    "LABEL_PLATE_ON",
    "LABEL_PLATE_SHOWN",
    "LABEL_SAVE_LIST",
    "LABEL_TRY_AGAIN",
    "LACKS_INSTEAD",
    "LACKS_WHY_CHOOSE",
    "LACKS_WHY_STARTED",
    "LIVE_ACTIVITY",
    "MODE_WORDS",
    "NO_TICK_YET",
    "OPEN_THE_BENCH",
    "PLATE_STEPS",
    "RECIPE_LABEL",
    "STAND_STEP",
    "STILL_LINE",
    "TAB_TITLES",
    "TIME_NOT_KNOWN",
    "RailPart",
    "RequestCard",
    "TimeLeft",
    "ToolMode",
    "ToolScreen",
    "ToolState",
    "folder_is_open",
    "halted_card",
    "lacks_card",
    "progress_words",
    "rail_parts",
    "rail_time",
    "rail_words",
    "request_card",
    "short_folder",
    "still_line",
    "time_left",
    "tool_mode",
    "tool_state",
    "turn_id",
    "xy_arrows",
]

ToolScreen = Literal["plate", "focus", "marks", "choice", "going", "ended", "done"]

#: The tool's state in one word (m5 §30.15 D98): ``working`` while the recipe runs, ``waiting``
#: where smc asks and nothing runs, ``stopped`` when the stand is halted or a step did not
#: finish, ``done`` when the recipe is over.
ToolMode = Literal["working", "waiting", "stopped", "done"]

#: What the chip in the header row says of each mode, ASCII (FM-20). The colour never carries
#: the state alone: these words do.
MODE_WORDS: Final[dict[ToolMode, str]] = {
    "working": "smc is working",
    "waiting": "smc is waiting for you",
    "stopped": "smc stopped",
    "done": "smc is done",
}

#: What an activity that never drives the stand says, and only such an activity (D103): the
#: stage and the zoom do not move, and the screen's picture is no sign of work.
STILL_LINE: Final = (
    "The stand does not move: smc is working on what it already measured."
)

LABEL_CONNECT: Final = "Connect the stand"
#: A held stand and a document that holds no stamp: the press posts the plate's question and
#: answers nothing, so it does not say that the plate is on (m5 §30.10 D29).
LABEL_BEGIN: Final = "Begin"
LABEL_PLATE_ON: Final = "The plate is on: go on"
LABEL_FOCUSED: Final = "In focus: go on"
#: The same screen where the operator shows smc a well (timelapse §4.5 D58): nothing is
#: focused there, and a button that said so would send the operator to the Z buttons.
LABEL_PLATE_SHOWN: Final = "The well is there: go on"
#: The ``marks`` screen's button, and why it waits while the document holds no ticked mark
#: (timelapse D27, D49: the time-lapse images the ticked marks only).
LABEL_MARKED: Final = "Chosen: go on"
NO_TICK_YET: Final = "Tick at least one object to image"
#: The ``choice`` screen's button (m5 §34 D1): the press answers the question of the fields and
#: the recipe writes the list from the latest ``route`` record, the choice the screen shows.
LABEL_SAVE_LIST: Final = "Save the list for NIS-Elements"
#: Why Save waits when the latest ``route`` record is not usable (a choice that was stopped or
#: failed, §34 D5): also the counts line's words under the picture. ASCII (FM-20).
CHOICE_NOT_USABLE: Final = (
    "The fields could not be chosen: {why}. Choose again, with this band or another."
)
LABEL_TRY_AGAIN: Final = TRY_AGAIN
#: The tool's own *End Live*, under the image (the bench's says ``END_LIVE_LABEL``): a line that
#: tells the operator to press it names it as the tool draws it.
LABEL_END_LIVE: Final = "End Live"
#: The done screen's own button (#858): not the one button, so not in ``ToolState`` (D7).
LABEL_NEW_PLATE: Final = "Start a new plate"
ENDING_LIVE: Final = "Ending Live, then going on"
#: The activity that opens the stand, and what the working panel says while it goes (m5 §45 D5):
#: a Zeiss whose MTB login hangs takes 60 s, and the page said it waited for the operator.
CONNECT_ACTIVITY: Final = "connect"
CONNECTING: Final = "Connecting to the stand\N{HORIZONTAL ELLIPSIS}"
CONNECT_FIRST: Final = "Connect the stand to begin"
#: The plate screen's card when no question waits (D102): the headline of the card.
CHOOSE_AND_CLICK: Final = "Choose the plate and click the wells to scan."
#: The card of a held stand with nothing stamped (m5 §30.10 D29): *Begin* only posts the plate's
#: question, which names every turn the recipe makes, and the next press answers it.
BEGIN_HEADLINE: Final = "Begin"
BEGIN_WHY: Final = "The recipe asks for the plate and the wells first, and names every turn it will make."
#: Why a stand that lacks something has no button (m5 §35 D6), after ``Why: `` on the card: while
#: the run document holds no stamp the recipe is still to choose, and nothing of it has run.
LACKS_WHY_CHOOSE: Final = (
    "Choose another recipe in the list, or ask an expert to complete the stand: nothing "
    "of this recipe has run."
)
#: The same, once a stamp fixed the recipe for this plate: choosing is no longer possible.
LACKS_WHY_STARTED: Final = (
    "This plate's run follows this recipe: ask an expert to complete the stand."
)
#: The label of the recipe select on the plate screen, and the words of the lacks card's closing
#: step that send the operator to it (m5 §38 D3.5, FM-155: one source for what a control is called).
RECIPE_LABEL: Final = "Recipe"
#: The lacks card's closing step when this stand can run another recipe and nothing is stamped
#: yet: where the other cards have a button, this one says what to choose (F5).
LACKS_INSTEAD: Final = f'Choose "{{instead}}" in the {RECIPE_LABEL} list'
BENCH_LINK: Final = "Bench (experts)"
OPEN_THE_BENCH: Final = "Open the bench"

#: The activity's name while Live goes (``StandSession.live``): the one activity that does not
#: disable the button on the focus and marks screens, since the tool ends it for the operator
#: (D6).
LIVE_ACTIVITY: Final = "live"

#: The recipe's steps that belong to the plate screen: the stand, then the plate and the wells.
PLATE_STEPS: Final = ("stand", "plate-on")

#: The recipe's first step: the one whose check reads the profile's ``[recipe]`` objectives.
STAND_STEP: Final = PLATE_STEPS[0]


@dataclass(frozen=True, slots=True)
class ToolState:
    """What the tool draws now: its screen, where the recipe stands, and its one button.

    ``step`` is the next step's key (``None`` when the recipe is done), ``ask`` the pending
    ask's key (``None`` when no question waits), ``label`` the button's words (``None``: no
    button) and ``blocked`` why the button is disabled now (``""`` when it is not).
    """

    screen: ToolScreen
    step: str | None
    ask: str | None
    label: str | None
    blocked: str = ""


def tool_state(
    recipe: Recipe,
    timeline: RecipeTimeline | None,
    *,
    connected: bool,
    dry_run: bool,
    running: str | None,
    recipe_pressed: bool = True,
    lacking: bool = False,
    marked: bool = False,
    route_problem: str | None = None,
    place_lost: bool = False,
) -> ToolState:
    """The screen the recipe's position draws and its button, from facts read once (D4, D5).

    The rules in their order: ``going`` while the recipe runs, or while the stand is being
    opened (m5 §45 D5); ``done`` when no step is left
    (a dry run's last step is the recipe's ``dry_run_ends_after``); ``ended`` after a step that
    did not end ``done`` and has no question waiting; ``plate`` at the stand and the plate;
    ``focus`` at a question; any other position is ``ended``, because a step after a question
    that did not start yet is seen only between a click and the worker's first stamp, and
    ``going`` holds then. The tool never offers a step that is not next: its one button is the
    recipe's own *Run*, whatever the screen. The question whose key is ``MARKS_ASK`` is the
    ``marks`` screen and not ``focus`` (timelapse D27): its button waits for a first ticked mark. The
    one whose key is ``CHOICE_ASK`` is the ``choice`` screen (m5 §34 D2): its button saves the
    list and waits while the latest ``route`` record is not usable.

    A closed stand takes the button's label whatever the screen: the recipe's own ``Connect``
    opens it at the first press, and after a restart of the process (the service's, a PC's) the
    timeline holds questions the stand cannot answer until it is open again. A held stand on a
    document that holds no stamp says *Begin*: the press posts the plate's question and answers
    nothing (D29).

    Args:
        recipe: The recipe whose timeline is read.
        timeline: The run document's timeline, ``None`` before any step.
        connected: Whether the page holds the stand.
        dry_run: Whether the page was served with ``--dry-run``.
        running: ``StandSession.status().running``, the activity going or ``None``.
        recipe_pressed: Whether this process ran the recipe (``StandStatus.recipe`` is not
            ``None``). An activity's name is shared by the worker's actions and the expert's
            tools, so a process that never ran the recipe has no worker to infer from it: the
            activity that goes is the operator's (D30, FM-321).
        lacking: Whether this stand lacks something the recipe needs
            (``StandSession.recipe_lacks``, m5 §35 D6). Then the screens ``plate``, ``focus``,
            ``marks``, ``choice`` and ``ended`` have no button, whatever the stand's state: a
            press could only fail the same way (a profile does not change while the service
            runs) or write what the operator could not undo. ``going`` and ``done`` are
            unchanged.
        marked: Whether the run document holds a **ticked** mark (``StandSession.marks``): on
            the ``marks`` screen the button waits with ``NO_TICK_YET`` until it does
            (timelapse D27, D49).
        route_problem: Why the latest ``route`` record cannot be read now (the document's
            ``unusable("route")``), ``None`` when it can: on the ``choice`` screen the button
            waits with ``CHOICE_NOT_USABLE`` until a choice ends ``done`` (m5 §34 D5).
        place_lost: Whether the plate was found before the stand was connected again, on a
            stand whose XY restarts (``StandSession.place_lost``, timelapse §4.5 D60). Then
            the screen is ``ended`` with no button, whatever question waits: every press of
            the recipe is refused, and *Start a new plate* is the way out. ``going`` and
            ``done`` are unchanged.
    """
    position = next_position(recipe, timeline)
    step = None if position is None else recipe.steps[position.step].key
    if running in (RUN_THE_RECIPE, CONNECT_ACTIVITY):
        return ToolState("going", step, None, None)
    if position is None or (dry_run and _dry_run_is_over(recipe, timeline)):
        return ToolState("done", None, None, None)
    if recipe_pressed and _the_worker_is_mid_recipe(timeline, running):
        return ToolState("going", step, None, None)
    if place_lost:
        return ToolState("ended", step, None, None)
    ask = pending_ask(recipe, timeline)
    key = recipe.steps[position.step].key
    screen = _screen(
        key,
        ask is not None,
        _last_own_event(timeline, key),
        running,
        recipe_pressed,
    )
    if screen == "focus" and ask is not None and ask.key == MARKS_ASK:
        screen = "marks"
    elif screen == "focus" and ask is not None and ask.key == CHOICE_ASK:
        screen = "choice"
    labels: dict[ToolScreen, str] = {
        "plate": LABEL_PLATE_ON,
        "focus": LABEL_FOCUSED,
        "marks": LABEL_MARKED,
        "choice": LABEL_SAVE_LIST,
        "ended": LABEL_TRY_AGAIN,
    }
    if lacking:
        return ToolState(screen, step, None if ask is None else ask.key, None)
    blocked = ""
    if running is not None and not (
        running == LIVE_ACTIVITY and screen in ("focus", "marks")
    ):
        blocked = f"{running} is running"
    elif screen == "marks" and not marked:
        blocked = NO_TICK_YET
    elif screen == "choice" and route_problem is not None:
        blocked = CHOICE_NOT_USABLE.format(why=route_problem)
    label: str | None = labels[screen] if connected else LABEL_CONNECT
    if connected and screen == "plate" and ask is None and _no_stamp(timeline):
        label = LABEL_BEGIN
    elif connected and screen == "focus" and ask is not None and ask.key == FIND_PLATE:
        label = LABEL_PLATE_SHOWN
    return ToolState(
        screen,
        step,
        None if ask is None else ask.key,
        label,
        blocked,
    )


def xy_arrows(
    right: str | None, back: str | None
) -> tuple[tuple[str, tuple[int, int]], ...]:
    """The four XY arrows as ``(name, (x, y))``: what the button says and the way the stage counts (timelapse §4.5 D62).

    Named for where the view goes on the plate as the operator faces it, from ``[holder]
    right`` and ``back`` (``"+X"``, ``"-Y"``...): the sign of an axis says nothing to an
    operator, and the Zeiss's back is -Y (#1037). A stand that does not state both sides
    names its axes, never a side nobody measured.
    """
    if right is None or back is None:
        return (("X -", (-1, 0)), ("X +", (1, 0)), ("Y -", (0, -1)), ("Y +", (0, 1)))
    to_right, to_back = _way(right), _way(back)
    return (
        ("Left", (-to_right[0], -to_right[1])),
        ("Right", to_right),
        ("Back", to_back),
        ("Front", (-to_back[0], -to_back[1])),
    )


def _way(direction: str) -> tuple[int, int]:
    """``"+X"`` as ``(1, 0)``, and so on for the profile's four directions."""
    sign = 1 if direction[0] == "+" else -1
    return (sign, 0) if direction[1] == "X" else (0, sign)


def tool_mode(state: ToolState, *, halted: bool) -> ToolMode:
    """The one word of the tool's state (m5 §30.15 D98), from the screen and whether the stand is halted.

    ``done`` when the recipe is over, and never ``stopped``: a halt after the end changes
    nothing the operator has to do. Else ``stopped`` when the stand is halted (STOP is pressed
    and nothing runs until *Resume*) or the screen is ``ended`` (a step did not finish); else
    ``working`` on ``going``; else ``waiting``: the screens where smc asks and nothing runs.
    Decided from the state, never from the words of a line (FM-155).
    """
    if state.screen == "done":
        return "done"
    if halted or state.screen == "ended":
        return "stopped"
    if state.screen == "going":
        return "working"
    return "waiting"


@dataclass(frozen=True, slots=True)
class RequestCard:
    """What the request card holds, as words (m5 §30.15 D99): the view numbers the steps and draws each part in its own face.

    ``steps`` have their first letter capitalised; ``press`` is the closing step,
    ``Press "<label>"`` from the state's own button (``""`` with no button); ``why`` has its
    ``Why: `` prefix (``""`` when there is none).
    """

    headline: str
    steps: tuple[str, ...]
    press: str
    why: str


#: The card of the 40x editor (m5 §38 D3.4, #1072's F6): the screen asks as every other screen
#: asks, with the keys as its steps and its one button as the closing step. The closing step is
#: the tool's own label of the choice's button, which is the editor's *Save* (a test holds the two
#: equal); the editor has no why, since its steps say what to do.
EDIT_CARD: Final = RequestCard(
    "Look at each field at the 40x",
    (
        "N and P go from field to field; a click on the frame moves the field there",
        "D deletes the field, A adds one where the stage is, Z undoes; C corrects the cells, "
        "V accepts them",
    ),
    f'Press "{LABEL_SAVE_LIST}"',
    "",
)
#: The editor's card while it corrects the cells (m5 §43 D4, #1194): a click there changes a
#: cell and moves no field, so the card says that; the headline and the one action are the same.
EDIT_CARD_CELLS: Final = RequestCard(
    EDIT_CARD.headline,
    (
        "N and P go from field to field; a click on a cell changes its class, off every cell "
        "it adds one",
        "V says every class shown is right, C goes back to the fields",
    ),
    EDIT_CARD.press,
    "",
)


def request_card(
    asked: AskText | None,
    text: str,
    state: ToolState,
    *,
    connected: bool,
    z_first: AskText | None = None,
) -> RequestCard:
    """The card for the question that waits, or for what the plate screen asks when none does (m5 §30.15 D99, D102).

    ``asked`` is the last ``asked`` event's parts and ``text`` its sentence (``""`` when the
    last event is not a question). A closed stand says to connect first whatever the document
    holds: a restart's question cannot be answered until the stand is open. A held stand with
    nothing stamped says *Begin*; a question with no parts (an older document, a recipe of a
    third party) is its text as the headline; the closing step is the state's button, always:
    the recipe never types a button's name (FM-155).

    ``z_first`` is what the operator does before anything the question asks, while the frame of
    Z is in doubt (timelapse §4.9 D83): with a question that waits, the card has its headline
    and its why, and its steps before the question's own. The question's why is kept after it:
    the press confirms every turn that line names, and the next step turns the turret under the
    plate with no other question (FM-14).
    """
    press = "" if state.label is None else f'Press "{state.label}"'
    if not connected:
        return RequestCard(CONNECT_FIRST, (), press, "")
    if state.label == LABEL_BEGIN:
        return RequestCard(BEGIN_HEADLINE, (), press, f"Why: {BEGIN_WHY}")
    if asked is not None:
        if z_first is not None:
            asked = AskText(
                headline=z_first.headline,
                steps=(*z_first.steps, *asked.steps),
                why=f"{z_first.why} {asked.why}".strip(),
            )
        return RequestCard(
            asked.headline,
            tuple(step[:1].upper() + step[1:] for step in asked.steps),
            press,
            f"Why: {asked.why}" if asked.why else "",
        )
    return RequestCard(text or CHOOSE_AND_CLICK, (), press, "")


def lacks_card(
    title: str,
    lacks: Sequence[str],
    *,
    stamped: bool,
    instead: str | None = None,
) -> RequestCard:
    """The card of a stand that lacks something the recipe needs: the headline, each lack as a step, no button (m5 §35 D6).

    Drawn instead of ``request_card`` on the screens ``plate``, ``focus``, ``marks`` and
    ``choice``, from the lacks read at that tick (FM-326), never from a press's line. There is
    no ``Press`` step: the screen has no button. The why says what the operator can do: while
    the run document holds no stamp the recipe is still the operator's to choose, and nothing
    of it has run; after a stamp the plate's run follows this recipe and only an expert can
    complete the stand.

    ``instead`` is the title of another recipe this stand can run (m5 §38 D3.5, F5): it is the
    closing step, ``Choose "<instead>" in the Recipe list``, so that the operator is not left
    with a card that says no and not what to do. It is ignored once a stamp fixed the recipe,
    where the select it names is gone.
    """
    why = LACKS_WHY_STARTED if stamped else LACKS_WHY_CHOOSE
    way_out = LACKS_INSTEAD.format(instead=instead) if instead and not stamped else ""
    return RequestCard(
        LACKS_HEADLINE.format(title=title),
        tuple(lack[:1].upper() + lack[1:] for lack in lacks),
        way_out,
        f"Why: {why}",
    )


#: The card of the ended screen after a STOP (m5 §45 D4): the way on is *Resume*, then the
#: button the screen has.
HALTED_HEADLINE: Final = "STOP was pressed"
HALTED_STEP: Final = "Press Resume (top right)"
HALTED_WHY: Final = (
    "Try again does this step again. A scan keeps the wells it finished, and takes again "
    "the one it was in."
)


def halted_card(state: ToolState) -> RequestCard:
    """The card of the ended screen of a halted stand: *Resume*, then the state's own button (m5 §45 D4, #1204).

    After a STOP the ended screen said only that the step did not finish, and the one button
    was refused until *Resume* was pressed, which nothing on the screen said. ``press`` is the
    state's label (FM-155: the card never types a button's name).
    """
    press = "" if state.label is None else f'Press "{state.label}"'
    return RequestCard(HALTED_HEADLINE, (HALTED_STEP,), press, f"Why: {HALTED_WHY}")


def still_line(running: str | None, offline: frozenset[str]) -> str:
    """``STILL_LINE`` for an activity the plugins say never drives the stand, else ``""`` (m5 §30.15 D103).

    The activity of a recipe ``Run`` is the plugin's name, so ``status.running`` is ``cells``
    during the objects step. An activity that is not in ``offline`` gets no claim at all: smc
    says the stand does not move only where a plugin says so itself.
    """
    return STILL_LINE if running is not None and running in offline else ""


def progress_words(
    progress: Progress | None, elapsed_s: float | None, left_s: float | None = None
) -> str:
    """The progress of the activity as words, with the time it has run: ``32 of 109: B3 B3_0037 (1:41 so far)`` (m5 §30.15 D103).

    The words change at every tick, which is what shows the operator that smc is working
    where nothing on the picture moves. ``{done} of {total}`` with a total, ``{done}`` without,
    the time alone with no report yet, and nothing when neither is known. The time is minutes
    and seconds, minutes unbounded, and never negative.

    ``left_s`` is the time left at the activity's own pace (m5 §40 D5), said beside the time
    so far: ``(1:41 so far, about 4:03 left at this pace)``. The caller gives it only for a
    step whose pace says something (``smc.ui.guide.pace_left_s``).
    """
    since = "" if elapsed_s is None else _clock(elapsed_s) + " so far"
    if left_s is not None:
        left = f"about {_clock(left_s)} left at this pace"
        since = f"{since}, {left}" if since else left
    if progress is None:
        return since
    counted = (
        str(progress.done)
        if progress.total is None
        else f"{progress.done} of {progress.total}"
    )
    said = f"{counted}: {progress.message}" if progress.message else counted
    return f"{said} ({since})" if since else said


#: One step of the rail (m5 §38 D2): a step done, the step the recipe is at, or a step not reached.
RailPart = Literal["done", "now", "left"]


def rail_words(
    title: str, steps: int, step: int | None, step_title: str, *, done: bool
) -> str:
    """Where the recipe is, in words, for the header's rail on every screen (m5 §38 D2, #1072's F2).

    ``step`` is ``RecipeLine.step`` (1-based), or ``None`` before the recipe's first stamp: the
    words then name the recipe the select shows and how many steps it has, and nothing says it
    has begun. While the recipe goes, waits or has stopped, the step and its title. On the done
    screen (``done``): a recipe that ended at its last step says ``Done``, one that ended before
    it, a dry run's end, says after which step, so that a dry run never reads as a finished
    recipe. No time left is in these words: it is ``rail_time``'s, on the bar's line (m5 §40 D4).

    Raises:
        ValueError: ``steps`` is below 1, ``step`` is outside ``1..steps``, or ``done`` is
            asked before any step: a recipe has steps, and a line out of range is a bug, not
            something to draw.
    """
    _check_rail(steps, step, done=done)
    if step is None:
        return f"{title}: {steps} steps"
    if done:
        if step == steps:
            return f"Done: {steps} of {steps} steps"
        return f"Ended after step {step} of {steps}"
    head = f"Step {step} of {steps}"
    return f"{head}: {step_title}" if step_title else head


def rail_parts(steps: int, step: int | None, *, done: bool) -> tuple[RailPart, ...]:
    """One part for each step of the recipe, for the rail's bar (m5 §38 D2).

    Before the first stamp (``step`` ``None``) every part is ``left``. Else the parts before
    ``step`` are ``done``, ``step`` is ``now``, and the parts after it are ``left``. On the done
    screen the step it ended at is ``done`` too: a dry run's bar then stops where the run did,
    its later steps ``left``.

    Raises:
        ValueError: As ``rail_words``.
    """
    _check_rail(steps, step, done=done)
    parts: list[RailPart] = ["left"] * steps
    if step is None:
        return tuple(parts)
    parts[: step - 1] = ["done"] * (step - 1)
    parts[step - 1] = "done" if done else "now"
    return tuple(parts)


@dataclass(frozen=True, slots=True)
class TimeLeft:
    """How long is left of the recipe, from the last finished run's times (m5 §40 D4).

    ``over`` is whether the current step has taken longer than it did then: the words then say
    ``more than``, and never count down to a zero that does not come.
    """

    seconds: float
    over: bool


def time_left(
    steps: Sequence[str], kept: Mapping[str, float], step: int | None, spent_s: float
) -> TimeLeft:
    """The seconds left of the recipe of ``steps`` (their keys), from ``kept``, the last finished run's seconds per step.

    What the current step took then, less what it has taken now (never below 0), plus all of
    the later steps; before the first stamp (``step`` ``None``), all of them. ``step`` is
    1-based, as the rail's. A step ``kept`` does not name counts 0: the caller uses times only
    when they name every step (m5 §40 D3).
    """
    if step is None:
        return TimeLeft(sum(kept.get(key, 0.0) for key in steps), False)
    current = kept.get(steps[step - 1], 0.0)
    later = sum(kept.get(key, 0.0) for key in steps[step:])
    return TimeLeft(max(0.0, current - spent_s) + later, spent_s > current)


#: What the rail says of the time where no finished run of this recipe is kept on this stand:
#: the time is not known yet, never a number (m5 §40 D4).
TIME_NOT_KNOWN: Final = "time left not known yet"


def rail_time(left: TimeLeft | None, *, done: bool, wells: int, kept_wells: int) -> str:
    """The time on the rail's bar line: ``about 4 min left``, ``time left not known yet``, or nothing when done (m5 §40 D4).

    ``left`` is ``None`` when no kept run can be used (D3). The minutes are rounded up, so
    that a page never says less than there is. ``wells`` are those the operator answered with
    now (0 while none is) and ``kept_wells`` the last run's: when they differ, or none is
    answered yet, the last run's count is said, because a scan's time goes with the wells and
    scaling it would be a guess.
    """
    if done:
        return ""
    if left is None:
        return TIME_NOT_KNOWN
    if left.seconds < 60:
        words = "longer than the last run" if left.over else "less than 1 min left"
    else:
        minutes = math.ceil(left.seconds / 60)
        if left.seconds < 3600:
            amount = f"{minutes} min"
        else:
            amount = f"{minutes // 60} h {minutes % 60:02d} min"
        words = f"{'more than' if left.over else 'about'} {amount} left"
    if wells == 0 or wells != kept_wells:
        noun = "well" if kept_wells == 1 else "wells"
        words += f" (last run: {kept_wells} {noun})"
    return words


#: The tab's title in each mode (m5 §40 D7): it follows the chip, so that a tab that is not
#: looked at says in the browser's tab strip whose turn it is.
TAB_TITLES: Final[dict[ToolMode, str]] = {
    "working": "smc: working",
    "waiting": "smc: waiting for you",
    "stopped": "smc: stopped",
    "done": "smc: done",
}


def turn_id(mode: ToolMode, timeline: RecipeTimeline | None) -> str | None:
    """What names a turn: the timeline's last stamp and ``mode``, the same in every tab; ``None`` with no stamp (m5 §40 D6).

    Two tabs that see the same turn give it the same name, which is how the browser keeps it
    to one chime (D7). A mode that changes with nothing stamped (a press refused, Live at a
    question) keeps its name.
    """
    if timeline is None or not timeline.events:
        return None
    return f"{timeline.events[-1].utc.isoformat()} {mode}"


def _check_rail(steps: int, step: int | None, *, done: bool) -> None:
    """The rail's arguments, refused when out of range (``ValueError``)."""
    if steps < 1:
        raise ValueError(f"a recipe has at least one step, not {steps}")
    if step is None:
        if done:
            raise ValueError("a recipe is not done before its first step")
        return
    if not 1 <= step <= steps:
        raise ValueError(f"step {step} is outside 1..{steps}")


def _clock(seconds: float) -> str:
    """``m:ss`` for ``seconds``, rounded down, never below ``0:00``."""
    whole = max(0, int(seconds))
    return f"{whole // 60}:{whole % 60:02d}"


def folder_is_open(recipe: Recipe, timeline: RecipeTimeline | None) -> bool:
    """Whether the plate's folder can still be changed: the recipe's next step is one of the plate screen's (m5 §33 D3).

    ``stand`` and ``plate-on`` are ``PLATE_STEPS``: a document that holds no stamp, one whose
    stand step ended without being done, and one that holds only the plate's question are all
    plates that have not begun. The question's answer is the recipe's next stamp and the next
    step is then a later one, from which the folder is fixed: the recipe has begun to write in it,
    and the run document names its files relative to it (FM-24).
    """
    position = next_position(recipe, timeline)
    return position is not None and recipe.steps[position.step].key in PLATE_STEPS


def short_folder(folder: PurePath, *, parts: int = 2) -> str:
    """The folder as the ``focus`` and ``going`` screens say it: ``...`` and the last ``parts`` components (m5 §33 D3).

    The tallest left column has one line to spare at 620 px, so the line must be one line: the
    end of the path is what tells one plate from another. ``...`` is ASCII (a console that is not
    UTF-8 draws it too), the separator is the folder's own flavour so that a Windows value is
    tested on any platform, and a path with no more components than ``parts`` is given whole.
    """
    sep = "\\" if isinstance(folder, PureWindowsPath) else "/"
    names = folder.parts[1:] if folder.anchor else folder.parts
    if len(names) <= parts:
        return str(folder)
    return "..." + sep + sep.join(names[-parts:])


def _no_stamp(timeline: RecipeTimeline | None) -> bool:
    """Whether the run document holds no stamp of the recipe: nothing was pressed on it yet (D29)."""
    return timeline is None or not timeline.events


def _screen(
    step: str,
    asking: bool,
    last: RecipeEvent | None,
    running: str | None,
    recipe_pressed: bool = True,
) -> ToolScreen:
    """``ended``, ``plate`` or ``focus`` for the next ``step``, its last own event ``last`` and whether a question waits."""
    if not asking and last is not None:
        if last.kind == "ended" and last.how != "done":
            return "ended"
        if last.kind == "started" and (running is None or not recipe_pressed):
            # The process ended in the middle of the step (a restart, a crash): nothing runs
            # for the recipe, and an activity that goes is the operator's (D30).
            return "ended"
    if step in PLATE_STEPS:
        return "plate"
    return "focus" if asking else "ended"


def _last_own_event(timeline: RecipeTimeline | None, step: str) -> RecipeEvent | None:
    """The latest event of the step itself (no action), or ``None``: how the step began or ended."""
    if timeline is None:
        return None
    for event in reversed(timeline.events):
        if event.step == step and event.action is None:
            return event
    return None


def _dry_run_is_over(recipe: Recipe, timeline: RecipeTimeline | None) -> bool:
    """Whether the recipe's last dry-run step ended ``done``: a dry run takes no frame and ends there (m5 §28.2 D9)."""
    key = recipe.dry_run_ends_after
    if key is None or timeline is None:
        return False
    return any(
        event.step == key
        and event.action is None
        and event.kind == "ended"
        and event.how == "done"
        for event in timeline.events
    )


def _the_worker_is_mid_recipe(
    timeline: RecipeTimeline | None, running: str | None
) -> bool:
    """Whether an activity that is not named for the recipe is the recipe's worker between two stamps.

    ``StandSession.status().running`` is ``Run the recipe`` only until the worker's first
    action: each action then names the activity (``connect``, ``plate-walls``, ``scan``,
    measured on the demo stand), so the recipe going is read from its own stamps as well. The
    worker's last stamp is a step or an action that began, an answer, or an action that ended
    with its step still open; a question (``asked``) and a step that ended ``failed``,
    ``stopped`` or ``refused`` are where the worker stops, so an activity going then is the
    operator's (Live at a question, a tool on the bench after a failure), which only disables
    the button.
    """
    if running is None or timeline is None or not timeline.events:
        return False
    last = timeline.events[-1]
    if last.kind in ("started", "answered"):
        return True
    return last.kind == "ended" and (last.action is not None or last.how == "done")
