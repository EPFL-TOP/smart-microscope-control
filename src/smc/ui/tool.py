"""The operator's tool: which of five screens the recipe's position draws, and what its one button says (m5 §30, ADR-0012).

The tool at ``/`` is a view of the recipe, never a second model of the stand: the screen and the
button are a function of where the recipe stands (its run document's timeline), whether the stand
is open, and which activity goes. That function is here, with no Panel and no Bokeh, so that a rule
is tested on a timeline written by hand and the view (``smc.ui.tool_page``) only draws it.

Pure: it imports ``smc.recipes.shape``, ``smc.run.document`` and the activity's name in
``smc.ui.guide`` (a test loads it with Panel and Bokeh barred).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import PurePath, PureWindowsPath
from typing import Final, Literal

from smc.recipes.shape import (
    CHOICE_ASK,
    MARKS_ASK,
    Recipe,
    next_position,
    pending_ask,
)
from smc.run.document import RecipeEvent, RecipeTimeline
from smc.ui.guide import RUN_THE_RECIPE, TRY_AGAIN

__all__ = [
    "BENCH_LINK",
    "CHOICE_NOT_USABLE",
    "CONNECT_FIRST",
    "ENDING_LIVE",
    "LABEL_BEGIN",
    "LABEL_CONNECT",
    "LABEL_END_LIVE",
    "LABEL_FOCUSED",
    "LABEL_MARKED",
    "LABEL_NEW_PLATE",
    "LABEL_PLATE_ON",
    "LABEL_SAVE_LIST",
    "LABEL_TRY_AGAIN",
    "LIVE_ACTIVITY",
    "NO_MARK_YET",
    "OPEN_THE_BENCH",
    "PLATE_STEPS",
    "STAND_STEP",
    "ToolScreen",
    "ToolState",
    "folder_is_open",
    "short_folder",
    "tool_state",
]

ToolScreen = Literal["plate", "focus", "marks", "choice", "going", "ended", "done"]

LABEL_CONNECT: Final = "Connect the stand"
#: A held stand and a document that holds no stamp: the press posts the plate's question and
#: answers nothing, so it does not say that the plate is on (m5 §30.10 D29).
LABEL_BEGIN: Final = "Begin"
LABEL_PLATE_ON: Final = "The plate is on: go on"
LABEL_FOCUSED: Final = "In focus: go on"
#: The ``marks`` screen's button, and why it waits while the document holds no mark
#: (timelapse D27).
LABEL_MARKED: Final = "Marked: go on"
NO_MARK_YET: Final = "Mark at least one object on a well's mosaic"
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
CONNECT_FIRST: Final = "Connect the stand to begin"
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
    recipe_named: bool = True,
    marked: bool = False,
    route_problem: str | None = None,
) -> ToolState:
    """The screen the recipe's position draws and its button, from facts read once (D4, D5).

    The rules in their order: ``going`` while the recipe runs; ``done`` when no step is left
    (a dry run's last step is the recipe's ``dry_run_ends_after``); ``ended`` after a step that
    did not end ``done`` and has no question waiting; ``plate`` at the stand and the plate;
    ``focus`` at a question; any other position is ``ended``, because a step after a question
    that did not start yet is seen only between a click and the worker's first stamp, and
    ``going`` holds then. The tool never offers a step that is not next: its one button is the
    recipe's own *Run*, whatever the screen. The question whose key is ``MARKS_ASK`` is the
    ``marks`` screen and not ``focus`` (timelapse D27): its button waits for a first mark. The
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
        recipe_named: Whether the profile names the recipe's objectives. With none, the
            ``stand`` step ends the same way at every press, and its ended screen has no
            button (D32).
        marked: Whether the run document holds a mark (``StandSession.marks``): on the
            ``marks`` screen the button waits with ``NO_MARK_YET`` until it does
            (timelapse D27).
        route_problem: Why the latest ``route`` record cannot be read now (the document's
            ``unusable("route")``), ``None`` when it can: on the ``choice`` screen the button
            waits with ``CHOICE_NOT_USABLE`` until a choice ends ``done`` (m5 §34 D5).
    """
    position = next_position(recipe, timeline)
    step = None if position is None else recipe.steps[position.step].key
    if running == RUN_THE_RECIPE:
        return ToolState("going", step, None, None)
    if position is None or (dry_run and _dry_run_is_over(recipe, timeline)):
        return ToolState("done", None, None, None)
    if recipe_pressed and _the_worker_is_mid_recipe(timeline, running):
        return ToolState("going", step, None, None)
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
    blocked = ""
    if running is not None and not (
        running == LIVE_ACTIVITY and screen in ("focus", "marks")
    ):
        blocked = f"{running} is running"
    elif screen == "marks" and not marked:
        blocked = NO_MARK_YET
    elif screen == "choice" and route_problem is not None:
        blocked = CHOICE_NOT_USABLE.format(why=route_problem)
    label: str | None = labels[screen] if connected else LABEL_CONNECT
    if connected and screen == "plate" and ask is None and _no_stamp(timeline):
        label = LABEL_BEGIN
    elif connected and screen == "ended" and key == STAND_STEP and not recipe_named:
        # The stand step's check says the profile names no objectives at every press: the
        # profile does not change while the service runs, so *Try again* is a dead end (D32).
        label = None
    return ToolState(
        screen,
        step,
        None if ask is None else ask.key,
        label,
        blocked,
    )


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
