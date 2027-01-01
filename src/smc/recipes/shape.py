"""The shape of a recipe: its steps, each step's actions, the check that closes it and what it reuses (m5 §28.3, ADR-0012).

ADR-0012 makes a recipe **data in a pure module**, tested without a browser and run end to
end on the demo stand: a second recipe is a second module of this shape, written and reviewed
like code, never a file edited at the stand. This module holds the shape and the reading of a
recipe's timeline, and nothing that runs: the controller (``PlatePage.run_recipe``) turns each
action into a run, and the run document keeps the stamps (``RecipeTimeline``).

An action is one of seven: ``Connect``, ``Ask`` (the operator acts, and the recipe waits for the
next click), ``GoTo`` (to the first well clicked, as a click on the map), ``Turn`` (to one of the
three objectives of the recipe's roles: the registration's, the map's and the scan's, m5 §28.12
D26), ``Engage`` (the autofocus locked again at the offset the operator's lock made seen, m5
§28.8), ``PlacePlate`` (the plate's place read from the well the operator shows, timelapse
§4.5) and ``Run`` (a plugin, with its pairs, which the facts may skip). A step
is closed by its check, read once at its end on facts read then (m5 §28.2 D6).

Pure: it imports ``smc.run``, ``smc.plugins.slots``, ``smc.recipes.needs`` and the standard
library, never a backend of ``smc.hardware``, ``smc.ui`` or Panel (a test reads its imports).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Final, Literal, TypeAlias

from smc.plugins.slots.plate import PlateOrientation
from smc.recipes.needs import Need, StandSide
from smc.run import AskText, RecipeEvent, RecipeTimeline, RunDocument

__all__ = [
    "CHOICE_ASK",
    "MARKS_ASK",
    "Action",
    "Ask",
    "AskFor",
    "AskTemplate",
    "AskText",
    "Connect",
    "Engage",
    "GoTo",
    "ObjectiveRole",
    "PlacePlate",
    "Position",
    "Recipe",
    "RecipeEnd",
    "RecipeFacts",
    "Run",
    "RunFailure",
    "Step",
    "StepTime",
    "TimelineSummary",
    "Turn",
    "action_name",
    "ask_after",
    "asked_for",
    "merge_pairs",
    "next_position",
    "no_pairs",
    "parts_ask",
    "parts_ask_for",
    "pending_ask",
    "timeline_summary",
]

#: The key of the ask at which the operator marks the objects to follow on the wells' mosaics
#: (timelapse §3.3, D27): the tool draws its ``marks`` screen for it. Here and not in a recipe
#: module, so that ``smc.ui.tool`` names it without importing a recipe and a recipe names it
#: without importing ``smc.ui``.
MARKS_ASK: Final = "marks"

#: The key of the ask at which the operator checks the survey's choice on each well and saves
#: the list (m5 §34 D1): the tool draws its ``choice`` screen for it, with the band along the
#: wall and *Choose again*. Beside ``MARKS_ASK`` for the same reason.
CHOICE_ASK: Final = "choice"

ObjectiveRole = Literal["register", "map", "scan"]
RecipeEnd = Literal["done", "failed", "stopped", "refused"]
#: What kind of failure ended a run whose words ``Run.failed_words`` writes (m5 §30.14 D111):
#: ``plugin-refusal``, the plugin's own, whose sentence ends with what to do; ``no-field``,
#: ``route`` found no stop at all (``NoFieldError``). Everything else is ``None``, which says
#: nothing of the cause: unknown beats guessed.
RunFailure: TypeAlias = Literal["plugin-refusal", "no-field"]


@dataclass(frozen=True, slots=True)
class RecipeFacts:
    """What a recipe's texts, pairs and checks read: the page and the stand, read once (m5 §28.3).

    ``plate`` is the page's plate once chosen, else ``None``; ``wells`` the page's selection
    in click order; ``reachable_corners`` the wells the Plate screen suggests
    (``guide.suggested_centres``) for the page's plate; ``objective`` the turret's label read
    once for these facts, and ``objective_labels`` every position's label from the same read;
    ``scan_calibration_problem`` why the scan objective's own calibration document is not
    usable, ``None`` when it is. ``profile`` is the profile's ``microscope.name``: what a slot
    is judged usable on (``RunDocument.unusable``).
    """

    connected: bool
    dry_run: bool
    document: RunDocument
    plate: str | None
    orientation: PlateOrientation
    wells: tuple[str, ...]
    holder_centre_um: tuple[float, float] | None
    reachable_corners: tuple[str, ...]
    objective: str | None
    #: The objective of the operator's focus and lock, the map and the map's calibration
    #: (``[recipe] map_label``, m5 §28.12 D26).
    map_objective: str | None
    #: The objective the plate is registered at: the profile's override, else the rule's
    #: choice (``choose_register_objective``, D27), else the map objective (D34).
    register_objective: str | None
    scan_objective: str | None
    scan_calibration_problem: str | None
    profile: str
    objective_labels: tuple[str, ...]
    #: The autofocus reads locked; ``False`` without one, and with the stand closed; ``None``:
    #: it has one and the read failed, which is not "not locked" (m5 §28.13.5, FM-19).
    autofocus_locked: bool | None = False
    #: The autofocus can hold focus continuously (``Autofocus.can_engage()``, never a device
    #: read); ``False`` without a stand or an autofocus (m5 §28.13 D86).
    autofocus_can_engage: bool = False
    #: It reads locked with its offset at the floor, where the map's ``Engage`` never locks
    #: again (``drive.offset_at_its_floor``, m2 §12.15.5 D40, m5 §28.13.5).
    autofocus_at_floor: bool = False
    #: ``None``: the page's kept focus map is readable and was scanned at the map objective;
    #: else why not, in the words the ``map`` step closes with.
    focus_map_problem: str | None = None
    #: Why ``register_objective`` is that one, in D30's words; ``""`` when not chosen by the
    #: rule at the stand (a stand not connected).
    register_why: str = ""
    #: Why the map objective's own calibration document is not usable, ``None`` when it is,
    #: as ``scan_calibration_problem`` for the scan objective (m5 §28.12 D32).
    map_calibration_problem: str | None = None
    #: The map and the scan objectives' own calibration documents
    #: (``calibrations/position-<n>.json`` of the label's turret position), as the session
    #: has them and never resolved (FM-24, FM-50); ``None`` when the position is not known.
    #: ``objective-shift`` is given them (m3 §34 D9).
    map_calibration_document: Path | None = None
    scan_calibration_document: Path | None = None
    #: The profile's ``[recipe] measure_objective_shift``: ``False`` skips the ``shift`` step.
    measure_objective_shift: bool = True
    #: The stand's layout, ``[holder] stage_mirrored`` (a stand that does not say read as
    #: ``False``): its plate's rows run toward +Y, which places the holder's estimate
    #: (m3 §35 D9).
    mirrored: bool = False
    #: ``[holder] xy_restarts_at_power_on``: no centre in a file is used on this stand, and
    #: ``holder_centre_um`` is the place found on this connection (timelapse §4.5 D56, D57).
    xy_restarts: bool = False
    #: The focus drive says that the frame of its Z is in doubt (``Microscope.z_frame()``, read
    #: with these facts): no absolute Z is sent then, so no stack can be taken (timelapse §4.9
    #: D84). ``False`` with no stand and on a stand that declares no frame.
    z_in_doubt: bool = False
    #: What kind of failure ended the run that ``Run.failed_words`` words (m5 §30.14 D111):
    #: the session sets it on the facts it reads after a run that ended ``failed``, from the
    #: exception that ended **that** run, and never from an earlier press's. ``None`` for any
    #: other facts, and for a failure of another kind (a stand's fault, a record not written).
    run_failure: RunFailure | None = None

    def unusable(self, slot: str) -> str | None:
        """Why ``slot`` of the document cannot be read on this stand now, with the fix; ``None``: usable."""
        return self.document.unusable(slot, profile=self.profile, dry_run=self.dry_run)

    def stand_side(self) -> StandSide:
        """The facts a recipe's needs read (m5 §35 D3), so that the worker judges them as the tool and the command do."""
        return StandSide(
            connected=self.connected,
            map_objective=self.map_objective,
            scan_objective=self.scan_objective,
            holder_centre_um=self.holder_centre_um,
            autofocus_can_engage=self.autofocus_can_engage,
            xy_restarts=self.xy_restarts,
        )


def no_pairs(facts: RecipeFacts) -> tuple[str, ...]:
    """The pairs of a ``Run`` that adds none of its own: the profile's and the preset's only."""
    return ()


@dataclass(frozen=True, slots=True)
class Connect:
    """Open the profile's stand, when it is closed; done when it is open."""


@dataclass(frozen=True, slots=True)
class Ask:
    """Ask the operator to act, in one line, and wait for the next *Run the recipe*.

    The activity ends at the ask, so that the operator can use Live, the Z buttons and the
    map (m5 §28.2 D7); the next click is the answer, stamped at the click.

    ``refuse_when`` reads the facts at that click, before the stamp: a text refuses the answer,
    which is then not stamped, so the question stays asked and nothing after it runs (m5 §28.13
    D85). A question whose next step relies on what the operator did (the lock at the first
    focus) says so at once, rather than let a later step fail with another cause.

    ``request`` (m5 §30.15 D100) gives the question in the parts the tool draws as a card (the
    headline, the steps, the why); ``parts_ask`` builds an ``Ask`` whose ``text`` is derived
    from it, so the words are written once. ``None``: a question with no parts (an older
    recipe, a third party's), drawn as its ``text`` alone.
    """

    key: str
    text: Callable[[RecipeFacts], str]
    refuse_when: Callable[[RecipeFacts], str | None] | None = None
    request: Callable[[RecipeFacts], AskText] | None = None


@dataclass(frozen=True, slots=True)
class GoTo:
    """Drive to the centre of the first well clicked, as a click on the map does."""


@dataclass(frozen=True, slots=True)
class Turn:
    """Turn the turret to the facts' objective of the role ``to``, confirmed by the first ask (FM-14).

    ``map`` and ``scan`` are the profile's ``[recipe]`` labels; ``register`` is the facts'
    registration objective, the override or the rule's choice (m5 §28.12 D27).
    """

    to: ObjectiveRole


@dataclass(frozen=True, slots=True)
class Engage:
    """Lock the autofocus again at the offset the operator's lock made seen (m5 §28.8 D12).

    ``plate-walls`` switches the autofocus off for the walls and leaves it off (FM-223); the
    layer engages only at an offset it has seen locked at the objective in place, so this
    action asks no operator: it relocks where the operator locked, at the map objective's
    focus (m5 §28.12 D33).
    """


@dataclass(frozen=True, slots=True)
class PlacePlate:
    """Find the plate's place from the first well clicked, which the operator brought under the objective (timelapse §4.5 D58).

    XY is read once, right after the answer to the ask before it, and the place is kept on
    the open stand only (``Microscope.place_plate_um``). It moves nothing.
    """


@dataclass(frozen=True, slots=True)
class AskFor:
    """The question a ``Run`` ends with when its plugin waits for the operator in one well (m5 §28.9 D17).

    Which well the plugin waits for is known only at the stand, so the question is not an
    ``Ask`` written in the recipe: ``subject`` reads it from the facts after the run (``None``:
    the run waits for no well), and ``text`` words the question for that well. ``key`` names the
    question in the timeline: its ``asked`` and ``answered`` events' action is ``ask <key>
    <well>`` (``asked_for``).

    ``refuse_when`` (m5 §30.13.8 D95) reads the facts and the well at the answer's click and
    refuses it with a text, as an ``Ask``'s does (m5 §28.13 D85): nothing is stamped, nothing
    moves. ``restart`` names the subject from whose question the run's questions start again
    (``None``: none; D94): the answers stand only since that subject's latest question.
    ``restart_pairs`` are added after the recipe's own pairs to the one run that goes back to
    that subject, the press of the tool's second button (D90).

    ``request`` (m5 §30.15 D100) is the question's parts for that well, as ``Ask.request``'s
    for an ``Ask``; ``parts_ask_for`` builds an ``AskFor`` whose ``text`` is derived from it.
    """

    key: str
    subject: Callable[[RecipeFacts], str | None]  # the well waited for; None: none
    text: Callable[[RecipeFacts, str], str]  # the question, for that well
    refuse_when: Callable[[RecipeFacts, str], str | None] | None = None  # D95
    restart: Callable[[RecipeFacts], str | None] | None = None  # D94
    restart_pairs: tuple[str, ...] = ()  # D90
    request: Callable[[RecipeFacts, str], AskText] | None = None  # D100


@dataclass(frozen=True, slots=True)
class Run:
    """Run ``plugin`` with its pairs, as its own button would.

    ``pairs`` gives the recipe's pairs, the last of the three layers (the profile's
    ``[suggest]``, the preset's, the recipe's); a ``str`` refuses the run with that text.
    ``into`` is ``objective-doc`` for a camera calibration into the document of the
    objective's turret position (m5 §18.6). ``count_cells`` makes a scan count the cells as it
    goes (m5 §27). ``in_dry_run`` is the plugin run instead in a dry run, with the same pairs.
    ``asks`` is the question the run ends with when it fails waiting for the operator in one
    well (m5 §28.9 D17); the next click answers it and the run goes on.

    ``skip_when`` (m5 §28.12 D32): a text read from the facts before anything else, and the
    action ends ``done`` with ``<tool title>: not needed: <text>``, nothing prepared and nothing
    run, so no record is written (FM-236); ``None``, and it runs. A skip is an action that
    ends ``done``, which every reader of a timeline already reads, rather than a step with no
    events.

    ``rerun_unless_closed`` (m5 §28.10 D21): a record this step already made is taken, on a
    restart, only when the step's own check passes on the facts read before the action;
    otherwise the plugin runs again, a new attempt. Without it a step whose check refused what
    the step made (a map scan that kept no copy, a calibration of another objective) took the
    same record at every click and failed on the same words (FM-236's rule, #814, #800). A
    ``done`` record holds no checkpoint, so nothing is resumed and nothing reachable is lost.

    ``mosaic`` (m5 §30.11 D37): a scan that builds each well's mosaic as its frames arrive, shown
    large on the tool's right half and recorded in the run document. Only the map's scan sets it.

    ``own_pairs_only`` (m5 §30.12 D52): the recipe's pairs alone, with neither the profile's
    ``[suggest.<plugin>]`` nor the loaded preset's. The steps that run the collaborator's
    algorithm set it, so that it runs at its own defaults whatever the bench saved: a preset's
    ``model_path`` or ``selector_params`` made for another detector or selector would otherwise
    meet an algorithm that refuses them, or change it without the recipe saying so.

    ``failed_words`` (m5 §30.14 D72): the step's words for a run that ended ``failed``, from the
    plugin's own words and the facts read after the run. The plugin's sentences are written for
    the bench (move to a field with cells, run the calibration there), and the tool's operator
    has one button on the ended screen; the recipe, which knows the tool, says what to do there.
    The action's own ``ended`` event keeps the plugin's words, so the timeline still holds what
    the plugin said; only the step's ``ended`` event and the strip carry the recipe's. It is not
    applied to a run that ended ``stopped`` or ``refused``, nor to one that ended asking
    (``asks``): those say what they say. ``None`` keeps the plugin's words for both. The hook
    is given the sentence and never reads it: what ended the run is ``facts.run_failure``
    (D111), which is why a halt, a folder that cannot be made and the plugin's own refusal are
    worded apart.

    ``proposes_marks`` (timelapse §4.4 D47): the run's result is a list of objects that the
    session writes as the document's marks, unticked, when it ends ``done`` in a real run
    (``well-objects``). The session is the marks' one writer (D26), so the write is its own and
    not the plugin's; ``marks_proposed_from`` names the attempt it was made from.

    ``not_taken`` (m3 §34.10 D24): why the usable record the document holds is not taken, a
    line read from the facts once before the action, said on the recipe's line while the plugin
    runs and at the head of the action's outcome; ``None`` when there is nothing to say. It
    decides nothing: ``rerun_unless_closed`` and the step's ``closed`` do, so a ``Run`` that
    has it is one whose step's check reads the same rule, or the line would say a record is not
    used that the step goes on to take.
    """

    plugin: str
    pairs: Callable[[RecipeFacts], tuple[str, ...] | str] = no_pairs
    into: Literal["run-doc", "objective-doc"] = "run-doc"
    count_cells: bool = False
    in_dry_run: str | None = None
    asks: AskFor | None = None
    rerun_unless_closed: bool = False
    skip_when: Callable[[RecipeFacts], str | None] | None = None
    mosaic: bool = False
    own_pairs_only: bool = False
    failed_words: Callable[[RecipeFacts, str], str] | None = None
    proposes_marks: bool = False
    not_taken: Callable[[RecipeFacts], str | None] | None = None


Action: TypeAlias = Connect | Ask | GoTo | Turn | Engage | PlacePlate | Run


@dataclass(frozen=True, slots=True)
class Step:
    """One step: its key, its title, its actions in order, the check that closes it and what it reuses.

    ``closed`` is ``None`` when the step is closed, else the text that says why not, with what
    to do.

    ``skip_when`` (m5 §35 D8, §30.14 D76) skips the step whole: at a step that is not open, a
    text read from the facts writes ``started`` and ``ended``, ``done`` with ``not needed:
    <text>``, runs no action and reads no check, as ``Run.skip_when`` ends one action. A step
    already open goes on where it was. ``None``: the step runs.

    ``misplaced`` (timelapse §4.5.5 D73) says, when ``closed`` refuses, that what the step found
    shows the plate's place to be wrong: the place found on the connection and the ``plate``
    record are then withdrawn, so that nothing drives from either, and the next press gives the
    place back for the step to measure from. ``None``: a refusal withdraws nothing.
    """

    key: str
    title: Callable[[RecipeFacts], str]
    actions: tuple[Action, ...]
    closed: Callable[[RecipeFacts], str | None]
    reuses: str = ""
    skip_when: Callable[[RecipeFacts], str | None] | None = None
    misplaced: Callable[[RecipeFacts], bool] | None = None


@dataclass(frozen=True, slots=True)
class Recipe:
    """A recipe: its name and version (what a timeline is of), its title and its steps in order.

    ``dry_run_ends_after`` is the key of the last step a dry run can make: after it, a dry run
    ends with a line that says why (m5 §28.2 D9).

    ``needs`` (m5 §35 D2) is what the recipe needs of a stand, of the ``Need``
    constants of ``smc.recipes.needs``; the page says what a stand lacks of it before the first
    step. A recipe that declares none (a third party's) is judged as before.

    ``z_first`` (timelapse §4.9 D83) is what the operator does before the plate goes on while
    the frame of Z is in doubt, on a recipe that will send Z: the plate screen's card says it
    first, from the stand as read now and never from the stored question. ``None``: the card
    says nothing of it.
    """

    name: str
    version: int
    title: str
    steps: tuple[Step, ...]
    dry_run_ends_after: str | None = None
    needs: tuple[Need, ...] = ()
    z_first: AskTemplate | None = None


@dataclass(frozen=True, slots=True)
class Position:
    """Where a recipe goes on: the step's index and its action's; ``action`` equal to the step's count is its check."""

    step: int
    action: int


@dataclass(frozen=True, slots=True)
class StepTime:
    """The time of one step, from its stamps (ADR-0012 *The time budget*)."""

    step: str
    minutes: float  # its started-to-ended intervals, summed
    operator_minutes: float  # its asked-to-answered intervals, summed
    ends: tuple[RecipeEnd, ...]


@dataclass(frozen=True, slots=True)
class TimelineSummary:
    """The minutes of each step, the whole and the count of the operator's actions: what a hardware session reports."""

    steps: tuple[StepTime, ...]
    # the first event to the last step's "ended done"; None before
    total_minutes: float | None
    operator_actions: int  # the "answered" events


def action_name(action: Action) -> str:
    """What the timeline's ``action`` holds and the strip names: ``connect``, ``ask <key>``, ``goto-well``, ``turn <role>``, ``engage``, ``place-plate``, the plugin."""
    if isinstance(action, Connect):
        return "connect"
    if isinstance(action, Ask):
        return f"ask {action.key}"
    if isinstance(action, GoTo):
        return "goto-well"
    if isinstance(action, Turn):
        return f"turn {action.to}"
    if isinstance(action, Engage):
        return "engage"
    if isinstance(action, PlacePlate):
        return "place-plate"
    return action.plugin


def _key(item: str) -> str | None:
    """The key of a ``key=value`` item, ``None`` for an item with no ``=`` (``parse_params`` names it)."""
    key, separator, _value = item.partition("=")
    return key if separator else None


def merge_pairs(*layers: Sequence[str]) -> list[str]:
    """The pairs of the layers in order, a later layer's key winning over an earlier one's (m5 §28.3).

    An item whose key a later layer gives is dropped; the order of what is kept is kept, so
    the result reads as the layers do. A malformed item (no ``=``) is neither dropped nor
    drops another: it passes as it is, and ``parse_params`` names it. A key given twice in one
    layer stays twice, and ``parse_params`` refuses it: that is the layer's own mistake.
    """
    merged: list[str] = []
    for layer in layers:
        given = {key for item in layer if (key := _key(item)) is not None}
        merged = [item for item in merged if _key(item) not in given]
        merged.extend(layer)
    return merged


def _step_events(
    step: Step, timeline: RecipeTimeline | None
) -> tuple[RecipeEvent, ...]:
    """The timeline's events of ``step``, its own and its actions', in order."""
    if timeline is None:
        return ()
    return tuple(event for event in timeline.events if event.step == step.key)


def _ended_done(events: Sequence[RecipeEvent]) -> bool:
    """Whether the step's own events hold an ``ended`` that is ``done``."""
    return any(
        event.action is None and event.kind == "ended" and event.how == "done"
        for event in events
    )


def _first_action_left(step: Step, events: Sequence[RecipeEvent]) -> int:
    """The index of the step's first action that is not done; the step's count when only its check is left.

    An ``Ask`` is done once the step's history holds an ``answered`` for it: the answers given
    stand (the plate is on, the focus was made, m5 §28.2 D6). Any other action is done when an
    ``ended``, ``done`` for it follows the step's latest ``started`` **and the step has not ended
    since**: a step left open (it waited at its ask, or the process ended inside it) goes on
    where it was, and one that ended otherwise runs again from its first action that is not an
    ``Ask``.
    """
    answered = {event.action for event in events if event.kind == "answered"}
    own = [(index, event) for index, event in enumerate(events) if event.action is None]
    open_from: int | None = None
    if own and own[-1][1].kind == "started":
        open_from = own[-1][0]
    for index, action in enumerate(step.actions):
        name = action_name(action)
        if isinstance(action, Ask):
            if name in answered:
                continue
            return index
        if open_from is not None and any(
            event.kind == "ended" and event.how == "done" and event.action == name
            for event in events[open_from + 1 :]
        ):
            continue
        return index
    return len(step.actions)


def next_position(recipe: Recipe, timeline: RecipeTimeline | None) -> Position | None:
    """Where ``recipe`` goes on: its first step not ended ``done``, at its first action not done; ``None`` when every step is (m5 §28.3).

    A timeline of another recipe or version is the caller's refusal, not this function's: it
    reads the events by step key only.
    """
    for index, step in enumerate(recipe.steps):
        events = _step_events(step, timeline)
        if _ended_done(events):
            continue
        return Position(index, _first_action_left(step, events))
    return None


def asked_for(asks: AskFor, subject: str) -> Ask:
    """The ``Ask`` of ``asks`` for ``subject``: its key ``<key> <subject>``, so ``action_name`` gives ``ask <key> <subject>`` (m5 §28.9.3).

    The ``AskFor``'s ``refuse_when`` is bound to the subject as the ``Ask``'s (m5 §30.13.8
    D95), so that ``pending_ask``'s ``Ask`` refuses an answer as any ``Ask`` does.
    """
    refuse = asks.refuse_when
    request = asks.request
    return Ask(
        f"{asks.key} {subject}",
        lambda facts: asks.text(facts, subject),
        None if refuse is None else (lambda facts: refuse(facts, subject)),
        None if request is None else (lambda facts: request(facts, subject)),
    )


@dataclass(frozen=True, slots=True)
class AskTemplate:
    """The parts of a question written once, with ``{placeholders}`` (m5 §30.15 D100).

    A recipe module holds each of its questions as one of these under the constant's name,
    and ``format`` gives the ``AskText`` for the facts at hand. Each part is a ``str.format``
    template: a part with no ``{`` is returned as written, so that a plain step needs no
    escaping and a ``why`` of ``""`` stays empty.
    """

    headline: str
    steps: tuple[str, ...] = ()
    why: str = ""

    def format(self, **kwargs: str) -> AskText:
        """The question for ``kwargs``; a placeholder with no keyword is a ``KeyError`` (the recipe's mistake)."""

        def fill(part: str) -> str:
            return part.format(**kwargs) if "{" in part else part

        return AskText(
            headline=fill(self.headline),
            steps=tuple(fill(step) for step in self.steps),
            why=fill(self.why),
        )


def parts_ask(
    key: str,
    request: Callable[[RecipeFacts], AskText],
    *,
    refuse_when: Callable[[RecipeFacts], str | None] | None = None,
) -> Ask:
    """An ``Ask`` whose ``text`` is the sentence of its parts (m5 §30.15 D100), so that the words are written once."""
    return Ask(key, lambda facts: request(facts).sentence(), refuse_when, request)


def parts_ask_for(
    key: str,
    subject: Callable[[RecipeFacts], str | None],
    request: Callable[[RecipeFacts, str], AskText],
    *,
    refuse_when: Callable[[RecipeFacts, str], str | None] | None = None,
    restart: Callable[[RecipeFacts], str | None] | None = None,
    restart_pairs: tuple[str, ...] = (),
) -> AskFor:
    """An ``AskFor`` whose ``text`` is the sentence of its parts for that well (m5 §30.15 D100)."""
    return AskFor(
        key,
        subject,
        lambda facts, well: request(facts, well).sentence(),
        refuse_when,
        restart,
        restart_pairs,
        request,
    )


def ask_after(
    step: Step,
    action: Run,
    subject: str | None,
    timeline: RecipeTimeline | None,
    *,
    restart: str | None = None,
) -> Ask | None:
    """The question ``action`` ends with for ``subject``, or ``None`` (m5 §28.9 D17).

    ``None`` when the run asks nothing, waits for no well, or when the step's history already
    holds the operator's answer for that well: the answers stand (D6), so a run that fails again
    for a well answered fails on the plugin's own words, which say what to do first.

    ``restart`` (m5 §30.13.8 D94) is the subject from whose question the run's questions start
    again: when the step's events hold an ``asked`` of ``ask <key> <restart>``, only the
    answers after the latest of them stand, so that after a focus again every well is asked
    again once, and an answer the run refuses still ends the step on its words. A step with no
    such question reads as before.
    """
    if action.asks is None or subject is None:
        return None
    ask = asked_for(action.asks, subject)
    name = action_name(ask)
    events = _step_events(step, timeline)
    if restart is not None:
        again = f"ask {action.asks.key} {restart}"
        latest = max(
            (
                index
                for index, event in enumerate(events)
                if event.kind == "asked" and event.action == again
            ),
            default=None,
        )
        if latest is not None:
            events = events[latest + 1 :]
    if any(event.kind == "answered" and event.action == name for event in events):
        return None
    return ask


def pending_ask(recipe: Recipe, timeline: RecipeTimeline | None) -> Ask | None:
    """The ``Ask`` the next click answers: the one at ``next_position`` when the timeline's last event is its ``asked``; else ``None``.

    The action at ``next_position`` is an ``Ask``, or a ``Run`` with ``asks`` that ended
    waiting for a well (m5 §28.9.3): the ``Run`` ended ``failed``, so it is the action left, and
    the question is the one its ``asked`` names, ``ask <key> <well>``.
    """
    if timeline is None or not timeline.events:
        return None
    position = next_position(recipe, timeline)
    if position is None:
        return None
    step = recipe.steps[position.step]
    if position.action >= len(step.actions):
        return None
    action = step.actions[position.action]
    last = timeline.events[-1]
    if last.kind != "asked" or last.step != step.key or last.action is None:
        return None
    if isinstance(action, Ask):
        return action if last.action == action_name(action) else None
    if isinstance(action, Run) and action.asks is not None:
        prefix = f"ask {action.asks.key} "
        subject = last.action.removeprefix(prefix)
        if last.action.startswith(prefix) and subject:
            return asked_for(action.asks, subject)
    return None


def _minutes(start: datetime, end: datetime) -> float:
    return (end - start).total_seconds() / 60.0


def timeline_summary(timeline: RecipeTimeline) -> TimelineSummary:
    """The minutes of each step, the operator's minutes and the whole, from the stamps (m5 §28.3).

    Steps are in the order the timeline first names them. A step's minutes are its
    ``started``-to-``ended`` intervals summed (an ask's wait included), its operator minutes
    its ``asked``-to-``answered`` intervals summed; an interval with no end is not counted. The
    total runs from the first event to the ``ended``, ``done`` of the last step the timeline
    names, and is ``None`` while that step has not ended so.
    """
    order: list[str] = []
    minutes: dict[str, float] = {}
    operator: dict[str, float] = {}
    ends: dict[str, list[RecipeEnd]] = {}
    started: dict[str, datetime] = {}
    asked: dict[tuple[str, str | None], datetime] = {}
    answers = 0
    last_done: dict[str, datetime] = {}
    for event in timeline.events:
        key = event.step
        if key not in minutes:
            order.append(key)
            minutes[key] = 0.0
            operator[key] = 0.0
            ends[key] = []
        if event.kind == "answered":
            answers += 1
            begun = asked.pop((key, event.action), None)
            if begun is not None:
                operator[key] += _minutes(begun, event.utc)
        elif event.kind == "asked":
            asked[(key, event.action)] = event.utc
        elif event.action is None and event.kind == "started":
            started[key] = event.utc
        elif event.action is None and event.kind == "ended" and event.how is not None:
            ends[key].append(event.how)
            begun = started.pop(key, None)
            if begun is not None:
                minutes[key] += _minutes(begun, event.utc)
            if event.how == "done":
                last_done[key] = event.utc
    total: float | None = None
    if order and order[-1] in last_done:
        total = _minutes(timeline.events[0].utc, last_done[order[-1]])
    return TimelineSummary(
        steps=tuple(
            StepTime(key, minutes[key], operator[key], tuple(ends[key]))
            for key in order
        ),
        total_minutes=total,
        operator_actions=answers,
    )
