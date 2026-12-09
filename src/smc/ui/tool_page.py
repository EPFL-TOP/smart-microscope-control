"""The operator's tool at ``/``: the recipe from the plate to the NIS list, five screens and one button (m5 §30, ADR-0012).

A view of the server's one ``PlatePage``, as the bench at ``/bench`` is another (D2): the plate,
the wells, the stand and the run document are the page's, so a tab of the tool and a tab of the
bench draw the same and a well clicked on one is chosen on the other. This module holds view
state only (the screen drawn, the frame last drawn, a press waiting for Live to end); the
decision of which screen and what the button says is the pure ``smc.ui.tool.tool_state``, read
again from the server's own state at every press, because a button Panel drew disabled still
calls its handler (FM-169).

Three rules the view keeps, each measured or decided:

* **Every press is the recipe's own *Run*.** The tool adds no turn, no plugin call and no
  recipe action: ``page.run_recipe()`` answers the question that waits, stamped at the press
  (m5 §28 D7). One press is not the recipe's: a closed stand reopened in the middle of the
  recipe (a restart of the service) is the page's *Connect*, since an answer to a question
  that the stand cannot be asked would be written without an operator's focus behind it.
  Before the first question is answered the operator names the plate in the list: a 96-well
  plate that was never chosen is the page's placeholder, the list starts on *Choose the
  plate* until it is named, and a press that finds it unnamed is refused with that line
  (unknown beats guessed: a 24-well plate registered as a 96-well one is wrong everywhere
  after it).
* **A press that writes nothing says why.** The recipe's worker refuses some clicks before it
  writes a stamp (a run document held open, a timeline of another recipe version, a halted
  stand), and the screen is drawn from the stamps: the tool keeps the stamps' count and the
  count of ended activities at each press, and when the activity has ended with the count
  unchanged it puts the recipe's line on the warning line (FM-98: a failure is a finding).
* **Text is words, never markup** (FM-139, FM-271). Every line, the strip included, is the
  bench's escaping ``TextPane`` (the lines in the page's font, not the ``<pre>``'s monospace);
  the three links are the only HTML, built here from constants and from ``files_html``, which
  escapes what it quotes.
* **Bokeh models are written from the callbacks and the guarded handlers** (FM-171), and the
  view is rebuilt when a shared state changed, never at each tick (FM-145, FM-151).

Where the stand moves or the operator focuses (the ``focus`` and ``going`` screens) the page
is two halves (m5 §30.8): on the left the words, the button, then under one *Whole plate* the
whole plate and a zoom on the well being imaged side by side, the fields marked as the scan
images them; on the right the image, as high as the window allows, with *Enlarge* for a focus
by eye (#885). The two maps are side by side and share one button so that both, the button
and every other control are above the fold of the stand's 620 px window (§30.9, #911).
"""

from __future__ import annotations

import dataclasses
import functools
import html
import logging
from collections.abc import Callable
from typing import Any

import panel as pn
import useq

from smc.recipes import PLATE_TO_NIS, timeline_summary
from smc.run.document import RecipeEvent, RecipeTimeline
from smc.ui.controller import PageStatus, PlatePage, PlateView, RecipeLine
from smc.ui.frames import Frame
from smc.ui.guide import SCAN_HALTED, files_html, well_label, well_under
from smc.ui.image_view import LIVE_MAX_SIDE_PX, STILL_MAX_SIDE_PX, ImageView
from smc.ui.plate_drawing import MapField
from smc.ui.plate_map import WHOLE_PLATE_LABEL, PlateMap
from smc.ui.plate_page import (
    FRAME_TICK_MS,
    TICK_MS,
    TextPane,
    plate_drawing,
    progress_field,
    progress_imaged,
    run_text,
    status_line,
)
from smc.ui.tool import (
    BENCH_LINK,
    CONNECT_FIRST,
    ENDING_LIVE,
    LABEL_BEGIN,
    LABEL_CONNECT,
    LABEL_NEW_PLATE,
    LABEL_PLATE_ON,
    LIVE_ACTIVITY,
    OPEN_THE_BENCH,
    STAND_STEP,
    ToolScreen,
    ToolState,
    tool_state,
)

__all__ = [
    "BENCH_URL",
    "ToolView",
    "build",
]

log = logging.getLogger(__name__)

#: Where the expert's bench is served (D3), opened in a new tab so that the tool's page is kept.
BENCH_URL = "/bench"

#: The sizes of m5 §30.8 D14 as §30.9 D24 and D28 amend them: the large map of the plate
#: screen; on the focus and going screens the whole plate and the zoom on one well side by
#: side in the left half, each half of it wide and ``PLATE_MAP_PX`` and ``WELL_MAP_PX`` high
#: (one above the other, 240 and 300 px, they ended 15 px under an 800 px window and 195 under the
#: stand's 620 px one: ``/ui-check``, #859); the image's box in the right half,
#: ``calc(100vh - FRAME_BELOW_PX)`` high and never below ``FRAME_MIN_PX``. ``FRAME_BELOW_PX``
#: is the one constant to change when the header grows: it is what the header row and the
#: image's bar (82 px at the top) and the Z row (46 px) take of the window, measured on the page
#: at 1280 x 800 and 1280 x 620 (#911), and one more line of the strip.
BIG_MAP_PX = 440
PLATE_MAP_PX = 270
WELL_MAP_PX = 270
FRAME_BELOW_PX = 150
FRAME_MIN_PX = 360
#: What the left column holds above the maps on the focus screen, the tallest, at the stand's
#: window width (measured, #911): the header row 46, a two-line question 39 + 10, the button
#: 48 + 10, a two-line focus line 34 + 10 and the *Whole plate* row 31 + 10 make 238; room for
#: one more line of the question. With the maps it must fit the stand's window, which a test
#: pins; ``/ui-check`` reads the real boxes.
LEFT_ABOVE_MAPS_PX = 245
#: The window of the stand PC: a 1280 x 800 window gave a page 620 high (m5 §17.2 D12).
SHORT_WINDOW_PX = 620

#: The maps' figure names, by which ``/ui-check`` finds the one it taps (D22).
BIG_MAP_NAME = "smc-tool-big-map"
PLATE_MAP_NAME = "smc-tool-plate"
WELL_MAP_NAME = "smc-tool-well"

#: The Z buttons, in µm: the operator focuses by eye with them (the drive bar's steps).
JOG_STEPS_UM = (10, 1, -1, -10)

#: What the lines say where the recipe's own words do not reach.
CHOOSE_AND_CLICK = "Choose the plate and click the wells to scan."
NO_WELLS_YET = "Click the wells to scan on the map, then go on."
#: The lead of a held stand with nothing stamped (m5 §30.10 D29): *Begin* only posts the
#: plate's question, which names every turn the recipe makes, and the next press answers it.
BEGIN_FIRST = (
    "Press Begin: the recipe asks for the plate and the wells first, and names every "
    "turn it will make."
)
#: The ended screen of a stand whose profile names no ``[recipe]`` objectives (D32): the
#: recipe's own words say what is missing, and no press of this tool can supply it.
PROFILE_INCOMPLETE = (
    "This stand's profile does not name the recipe's objectives, so the tool cannot run "
    "its recipe here."
)
#: The list's first entry while nothing named the plate, and the line of a press that finds it so.
CHOOSE_THE_PLATE = "Choose the plate"
PLATE_NOT_NAMED = "Choose the plate in the list first: nothing has named it yet."
#: A press or a lock drawn for a question that is no longer the one that waits (FM-169).
QUESTION_CHANGED = (
    "The question changed while this page was open: read the screen again."
)
NO_FRAME_YET = "Press Live to see the cells"
#: The image's title on the going screen until the stand takes a frame (D15).
GOING_NO_FRAME = "The frames appear here as the stand takes them"
#: How to judge a focus on the frame (#885, D20): under the button on the focus screen only.
FOCUS_HINT = (
    "Enlarge fills the window: turn the mouse wheel over the cells until single pixels "
    "show, focus with the Z buttons under the frame, then Reduce and go on."
)
DONE_FALLBACK = "The recipe is done."
DONE_DRY_RUN = "A dry run ends after the focus map: it takes no frame, so the rest needs the stand."

#: A line wraps at the window's width, with an unbroken path folded too (the bench's rule).
_WRAP_STYLES = {"white-space": "pre-wrap", "overflow-wrap": "anywhere"}
_WRAP_SHEET = "pre { white-space: pre-wrap; overflow-wrap: anywhere; }"
#: The same, in the page's own font and with no margin of a ``<pre>`` (a line is prose here).
_PROSE_SHEET = (
    "pre { white-space: pre-wrap; overflow-wrap: anywhere; font-family: inherit; "
    "font-size: inherit; margin: 0; }"
)
_WARNING = "#b71c1c"

#: A failure of a handler that is not an operator's mistake, cut so that it stays a line.
_FAILURE_TEXT_CHARS = 300

_ASK_KEY_LOCK = "focus-map"


def _link(text: str) -> str:
    """The link to the bench, in a new tab: a constant and the text it says, escaped."""
    return (
        f'<a href="{BENCH_URL}" target="_blank" rel="noopener">{html.escape(text)}</a>'
    )


def _prose(text: str = "", **kwargs: Any) -> TextPane:
    """A line in the page's font, as words: the bench's escaping ``TextPane`` with the ``<pre>``'s monospace taken off (FM-139, FM-271).

    A line the stand or a tool wrote may hold ``<``, ``&`` or a TeX delimiter: a ``TextPane``
    sends it as the characters it holds on every Panel, and no Markdown is read in it (a
    ``1.`` or a ``#`` at its start stays itself). Only the family is the page's own: the
    ``<pre>`` of Panel's ``Str`` is monospace by the browser's default.
    """
    styles = {**_WRAP_STYLES, **kwargs.pop("styles", {})}
    return TextPane(
        text,
        sizing_mode="stretch_width",
        styles=styles,
        stylesheets=[_PROSE_SHEET],
        **kwargs,
    )


def _say(pane: TextPane, text: str) -> None:
    """Put ``text`` on a line made by ``_prose``, as words, and take no height while it is empty."""
    pane.object = text
    pane.visible = bool(text)


def _unreadable_line(reason: str) -> str:
    """Why the run document could not be read, on one line: the words of the note under the button and of a press that is refused for it."""
    return " ".join(f"run document: {reason}".split())


def _sentence(recipe: RecipeLine | None, fallback: str) -> str:
    """The recipe's last line as a sentence: its ``Step n of m, title:`` prefix taken off (it means nothing at the end), the first letter capital.

    ``fallback`` is said when the page holds no line, or the line has nothing but the prefix.
    """
    if recipe is None:
        return fallback
    text = recipe.text.removeprefix(
        f"Step {recipe.step} of {recipe.steps}, {recipe.title}: "
    )
    if not text:
        return fallback
    sentence = text[:1].upper() + text[1:]
    # The recipe's lines have no final stop: this is a finished screen's sentence (§30.9 D26).
    return sentence if sentence.endswith((".", "!", "?")) else sentence + "."


def _last_event(timeline: RecipeTimeline | None) -> RecipeEvent | None:
    """The timeline's latest stamp, or ``None``."""
    return None if timeline is None or not timeline.events else timeline.events[-1]


def _last_own_event(
    timeline: RecipeTimeline | None, step: str | None
) -> RecipeEvent | None:
    """The latest stamp of the step itself (no action): how it began or ended."""
    if timeline is None or step is None:
        return None
    for event in reversed(timeline.events):
        if event.step == step and event.action is None:
            return event
    return None


class ToolView:
    """One browser session's view of the operator's tool over the server's one page (D2).

    It holds view state only: the page is the server's and a tab that closes ends nothing
    (FM-146), a second view draws what the first changed (FM-151), and every handler reads the
    state again on the server before it acts (FM-169).
    """

    layout: Any

    def __init__(self, page: PlatePage) -> None:
        self.page = page
        #: Whether the profile names the recipe's objectives (D32): the profile does not change
        #: while the service runs, so this is read once.
        self._recipe_named = page.session.profile.recipe.map_label is not None
        #: The run document this view's state is of: a new plate (any tab's) changes the page's,
        #: and the view forgets what it kept of the last one (``_forget_the_document``, #858).
        self._run_doc = page.run_doc
        #: What the last refresh read; the tick draws from them and re-reads them on an event.
        self.state: ToolState | None = None
        self._status: PageStatus | None = None
        self._timeline: RecipeTimeline | None = None
        self._view: PlateView | None = None
        self._seen: tuple[Any, ...] | None = None
        self._seen_frame: int | None = None
        self._shown: ToolScreen | None = None
        #: A press on the focus screen that found Live going: Live is told to end, and the
        #: recipe runs at the first tick that finds nothing going (D6). Never a wait in a handler.
        self._go_on_after_live = False
        self._syncing_plate = False
        #: The question the last tick drew, as ``(step, ask)``: a press or a lock is refused
        #: when the question that waits now is another (a tab that fell behind, FM-169).
        self._drawn: tuple[str | None, str | None] | None = None
        #: The focus question whose picture the image view holds, as ``(step, ask)``. It is not
        #: ``_drawn``: a tick of the going screen between two draws of the same question (a
        #: press the worker refused) overwrites that one, and the picture is still the question's.
        self._focus_question: tuple[str | None, str | None] | None = None
        #: The stamps' count and the ended activities' count at the last press that ran the
        #: recipe: when the activity has ended with the stamps unchanged, the worker refused.
        self._press: tuple[int, int] | None = None
        #: Whether the handler that runs wrote the warning line itself (``_warn``).
        self._warned = False
        #: Why the run document could not be read at the last refresh, or nothing.
        self._unreadable = ""
        #: The marks of a running scan (D17): the count drawn, ``None`` while no scan runs
        #: (the next refresh draws the record), and the fields, which a redraw keeps.
        self._imaged_drawn: int | None = None
        self._imaged_fields: tuple[MapField, ...] = ()
        #: The well the stage was last over (D18), kept off the wells, and the well the zoom
        #: frames now: the zoom is framed again (a reset) only when the two differ.
        self._zoom_well: str | None = None
        self._zoom_framed: str | None = None
        #: The focus question's last frame, and whether the going screen drew one since: a
        #: press the worker refused shows the going screen for a tick, and the question
        #: coming back keeps the picture the operator focused on.
        self._focus_frame: Frame | None = None
        self._going_drew = False

        self.strip = TextPane("", styles=_WRAP_STYLES, stylesheets=[_WRAP_SHEET])
        self.strip.sizing_mode = "stretch_width"
        self.stop_button = pn.widgets.Button(label="STOP", color="danger")
        self.resume_button = pn.widgets.Button(label="Resume", visible=False)
        self.bench_link = pn.pane.HTML(_link(BENCH_LINK), margin=(10, 10))
        self.message = _prose(styles={"color": _WARNING})
        self.message.visible = False
        self.lead = _prose(styles={"font-size": "1.15em"})
        self.button = pn.widgets.Button(
            label=LABEL_CONNECT,
            color="primary",
            sizing_mode="stretch_width",
            height=48,
        )
        self.note = _prose()
        self.note.visible = False
        self.focus_line = _prose()
        self.focus_line.visible = False

        # The page's plate is a placeholder until something names it: the list says so, and
        # choosing the plate it already shows is a change from the placeholder entry.
        self.plate_select = pn.widgets.Select(
            label="Plate",
            options={
                CHOOSE_THE_PLATE: "",
                **{key: key for key in sorted(useq.registered_well_plate_keys())},
            },
            value=page.plate if page.plate_chosen else "",
            width=200,
        )
        self.clear_button = pn.widgets.Button(
            label="Clear the wells", align="end", width=140
        )
        self.wells_line = _prose()
        # No toolbar, no colour bar and no axes on the tool's maps (D9, D19): the operator taps
        # wells and follows the stage, in the wells' names, not in stage micrometres.
        self.big_map = PlateMap(
            height_px=BIG_MAP_PX,
            tools_visible=False,
            axes_visible=False,
            name=BIG_MAP_NAME,
        )
        # The whole plate and the zoom share the left half with the words: their titles (the
        # plate's long words) are the large map's to say.
        # Side by side under one *Whole plate* of the tool's own, so the two maps draw none.
        self.plate_map = PlateMap(
            height_px=PLATE_MAP_PX,
            tools_visible=False,
            title_visible=False,
            axes_visible=False,
            name=PLATE_MAP_NAME,
            whole_plate=False,
        )
        self.well_map = PlateMap(
            height_px=WELL_MAP_PX,
            tools_visible=False,
            title_visible=False,
            axes_visible=False,
            name=WELL_MAP_NAME,
            whole_plate=False,
        )
        self.whole_plate_button = pn.widgets.Button(label=WHOLE_PLATE_LABEL)
        self.image_view = ImageView(
            height_px=FRAME_MIN_PX,
            enlargeable=True,
            fit_window_below_px=FRAME_BELOW_PX,
        )
        self.image_view.clear(NO_FRAME_YET)
        # The strip is under the enlarged image, so the enlarged bar has a STOP of its own
        # (ADR-0006 principle 4, the bench's m5 §24.2 D3), shown only while enlarged.
        self.image_stop_button = pn.widgets.Button(
            label="STOP", color="danger", visible=False
        )
        self.live_button = pn.widgets.Button(label="Live")
        self.end_live_button = pn.widgets.Button(label="End Live")
        self.z_buttons = {
            step: pn.widgets.Button(label=f"Z {step:+d}") for step in JOG_STEPS_UM
        }
        self.lock_button = pn.widgets.Button(label="Lock the autofocus", visible=False)
        self.ended_title = _prose(styles={"font-weight": "bold"})
        self.ended_outcome = _prose()
        self.ended_link = pn.pane.HTML(_link(OPEN_THE_BENCH), margin=(10, 10))
        self.done_line = _prose()
        self.done_link = pn.pane.HTML("", margin=(5, 10))
        #: The done screen's own button (D7, #858): not the one button, which stays hidden on
        #: ``done``, and not in ``ToolState``; its state is drawn from ``status.running``.
        self.new_plate_button = pn.widgets.Button(
            label=LABEL_NEW_PLATE,
            color="primary",
            sizing_mode="stretch_width",
            height=48,
        )

        for step in JOG_STEPS_UM:
            self.z_buttons[step].on_click(
                self._guarded(lambda event, dz=step: self.page.jog_z(float(dz)))
            )
        self.big_map.on_tap(self._guarded(self.on_tap))
        self.whole_plate_button.on_click(
            self._guarded(lambda event: self.on_whole_plate())
        )
        self.stop_button.on_click(self._guarded(lambda event: self.page.stop()))
        self.image_stop_button.on_click(self._guarded(lambda event: self.page.stop()))
        self.image_view.on_enlarge(self._on_image_enlarged)
        self.resume_button.on_click(self._guarded(lambda event: self.on_resume()))
        self.button.on_click(self._guarded(lambda event: self.on_button()))
        self.new_plate_button.on_click(self._guarded(lambda event: self.on_new_plate()))
        self.live_button.on_click(self._guarded(lambda event: self.page.live(True)))
        self.end_live_button.on_click(
            self._guarded(lambda event: self.page.live(False))
        )
        self.lock_button.on_click(self._guarded(lambda event: self.on_lock()))
        self.clear_button.on_click(self._guarded(lambda event: self.on_clear()))
        self.plate_select.param.watch(
            self._guarded(lambda event: self.on_choose_plate(event.new)), "value"
        )

        self.plate_screen = pn.Column(
            pn.Row(self.plate_select, self.clear_button),
            self.big_map.panel(),
            self.wells_line,
            sizing_mode="stretch_width",
        )
        # The Z row is the image view's ``below``: it stays under the frame when the view is
        # enlarged, where the operator focuses (D20). Nothing else goes there (D14).
        self.controls = pn.Row(
            self.live_button,
            self.end_live_button,
            *self.z_buttons.values(),
            self.lock_button,
            visible=False,
        )
        self.ended_screen = pn.Column(
            self.ended_title,
            self.ended_outcome,
            self.ended_link,
            sizing_mode="stretch_width",
            visible=False,
        )
        self.done_screen = pn.Column(
            self.done_line,
            self.done_link,
            self.new_plate_button,
            sizing_mode="stretch_width",
            visible=False,
        )
        # Two halves (D13): each Panel object in one place only (FM-174). The left column
        # holds the words and the button on every screen, then the screen's own rows; the
        # right one the image, shown on the focus and going screens only, and hidden it gives
        # the left the page's width. The two maps are side by side under the one *Whole
        # plate* (D24) and hidden with it.
        self.maps = pn.Column(
            self.whole_plate_button,
            pn.Row(
                self.plate_map.panel(),
                self.well_map.panel(),
                sizing_mode="stretch_width",
            ),
            sizing_mode="stretch_width",
            visible=False,
        )
        self.left = pn.Column(
            self.lead,
            self.button,
            self.focus_line,
            self.note,
            self.plate_screen,
            self.ended_screen,
            self.done_screen,
            self.maps,
            sizing_mode="stretch_width",
        )
        self.right = pn.Column(
            self.image_view.panel(
                toolbar=[self.image_stop_button], below=[self.controls]
            ),
            sizing_mode="stretch_width",
            visible=False,
        )
        self.layout = pn.Column(
            pn.Row(
                self.strip,
                self.resume_button,
                self.stop_button,
                self.bench_link,
                sizing_mode="stretch_width",
            ),
            self.message,
            pn.Row(self.left, self.right, sizing_mode="stretch_width"),
            sizing_mode="stretch_width",
        )

    # --- handlers -----------------------------------------------------------------------

    def _guarded(self, fn: Callable[..., object]) -> Callable[..., None]:
        """``fn`` as Panel and Bokeh should call it: under the document lock, and never raising (FM-98, FM-171).

        A refusal of the page (``RuntimeError``: another activity goes, the page is closed;
        ``ValueError``: a well that is not on the plate) is the line, as text. Anything else is
        a defect: logged with its traceback, and the line keeps its type and a cut of its words
        only, so that no exception outlives the handler (FM-98). ``Exception`` only, so that
        Ctrl-C passes.
        """

        @functools.wraps(fn)
        def run(*args: Any, **kwargs: Any) -> None:
            self._warned = False
            try:
                with pn.io.unlocked():
                    fn(*args, **kwargs)
            except (RuntimeError, ValueError) as exc:
                _say(self.message, str(exc))
            except Exception as exc:
                log.exception("a handler of the operator's tool failed")
                text = str(exc)
                if len(text) > _FAILURE_TEXT_CHARS:
                    text = text[:_FAILURE_TEXT_CHARS] + "\N{HORIZONTAL ELLIPSIS}"
                _say(
                    self.message,
                    f"that action failed on the page: {type(exc).__name__}: {text}"
                    " (see the server's log)",
                )
            else:
                # The next press that works takes the line away, unless the handler that
                # just ran wrote one itself and returned (a refusal is a line, not a raise).
                if not self._warned:
                    _say(self.message, "")

        return run

    def _warn(self, text: str) -> None:
        """Say ``text`` on the warning line from a handler that then returns: ``_guarded`` keeps it."""
        self._warned = True
        _say(self.message, text)

    def _on_image_enlarged(self, enlarged: bool) -> None:
        """Show the image's STOP while the view covers the window, where the header's is not in view (D20).

        Not through ``_guarded``: a change of screen reduces the view (D21), and the guard
        would take away the warning line the same tick wrote. It writes one widget, under the
        lock (FM-171), and raises nothing.
        """
        with pn.io.unlocked():
            self.image_stop_button.visible = enlarged

    def _read(self) -> tuple[PageStatus, RecipeTimeline | None, ToolState]:
        """The status, the run document's timeline and the state they make, read now: what a press acts on (FM-169)."""
        status = self.page.status()
        doc, _unreadable = self.page.session.document()
        return status, doc.recipe, self._state_of(status, doc.recipe)

    def _state_of(
        self, status: PageStatus, timeline: RecipeTimeline | None
    ) -> ToolState:
        """The state the status and the timeline make, with the two facts only the view holds: whether this process ran the recipe and whether the profile names it (D30, D32)."""
        return tool_state(
            PLATE_TO_NIS,
            timeline,
            connected=status.connected,
            dry_run=status.dry_run,
            running=status.running,
            recipe_pressed=status.recipe is not None,
            recipe_named=self._recipe_named,
        )

    def on_button(self) -> None:
        """The one button: the recipe's own *Run*, after the things a press may need first.

        The state is read again here, on the server: the button the browser draws disabled still
        calls this (FM-169), and another tab may have moved the recipe since the last tick.
        What a press is, in the order the cases are told apart:

        * nothing to press (a stale tab on a screen with no button): nothing happens;
        * a halted stand, or another activity going: the line says so and nothing is written (a
          halted stand would otherwise be answered for, and the answer would stand);
        * a question that is no longer the one this tab drew: the line says so, and the tab
          draws the one that waits (an answer is for the question the operator read);
        * a closed stand in the middle of the recipe: the page's *Connect*. The recipe's own
          ``Connect`` is its first step, done long ago, and *Run* would answer the question that
          waits with no focus behind it before failing on the closed stand;
        * Live going at the focus question: Live is told to end and the recipe goes on at the
          first tick that finds nothing going (``tick``), never by a wait here (D6);
        * *Begin*, a held stand and a document with no stamp: the plate's question is posted
          and nothing is answered (``_post_the_question``, D29);
        * the plate screen: the plate must have been named in the list, and wells chosen.
        """
        status, timeline, state = self._read()
        if state.label is None:
            return
        if status.halted:
            self._warn(SCAN_HALTED)
            return
        if state.blocked:
            self._warn(state.blocked)
            return
        if self._drawn is not None and self._drawn != (state.step, state.ask):
            self._warn(QUESTION_CHANGED)
            self.refresh()
            self.tick()
            return
        if state.label == LABEL_CONNECT and state.step != PLATE_TO_NIS.steps[0].key:
            self.page.connect()
        elif state.label == LABEL_BEGIN:
            # A held stand and a document with no stamp: only the question is posted, and
            # nothing is answered; the helper holds its own guards (D29, #858).
            self._post_the_question()
        elif state.screen == "focus" and self.page.is_live:
            self.page.live(False)
            self._go_on_after_live = True
        else:
            if state.screen == "plate" and state.label == LABEL_PLATE_ON:
                if not self.page.plate_chosen:
                    self._warn(PLATE_NOT_NAMED)
                    return
                if not self.page.selection:
                    self._warn(NO_WELLS_YET)
                    return
            self._run_recipe(timeline)
        self.tick()

    def _run_recipe(self, timeline: RecipeTimeline | None) -> None:
        """The recipe's own *Run*, and the counts that tell a press that wrote nothing (``_report_a_refusal``).

        The ended activities are counted before the click: a refusal can end the worker before
        this method returns, and a count read after it would never see the end.
        """
        stamps = 0 if timeline is None else len(timeline.events)
        ended = self.page.activities_ended
        self.page.run_recipe()
        self._press = (stamps, ended)

    def on_new_plate(self) -> None:
        """*Start a new plate*: the next run document in a dated folder, the stand held, and the plate's question on the screen (#858).

        The state is read again here, on the server (FM-169): a press that finds another screen
        (a double press, a second tab behind the one that pressed, a button drawn before the
        recipe moved) does nothing but draw where the page is, with no line and no second plate.
        The page's own refusal (an activity goes, the folder could not be made) is the line.
        The view reads the new document before it asks the question, because forgetting the last
        document also forgets the count a press keeps (``_press``).
        """
        _status, _timeline, state = self._read()
        if state.screen != "done":
            self.refresh()
            self.tick()
            return
        self.page.new_plate()
        self.refresh()
        self._post_the_question()
        self.tick()

    def _post_the_question(self) -> None:
        """Run the recipe's own *Run* once on the fresh document: its first question is then on the screen, as after *Connect the stand* (D6).

        Without it the plate button takes two presses on every plate after the first: the stand
        is held, so the recipe's ``Connect`` is a no-op and the first press only *posts* the
        plate's question, which the second would answer unread. The question carries the turns
        it names (FM-14), so it is posted and never answered: the run stops at the ask. It is the
        one place that posts a question on a fresh document, called by *Start a new plate* and
        by the *Begin* press of a held stand that was not posted to (D29; never by a tick, which
        would stamp a document with no press behind it), and only for a stand that is held,
        not halted, with nothing running and a document that holds no stamp: any other state is
        the operator's to choose from the screen (the closed stand's first press is *Connect
        the stand*, which posts it with the connect).
        """
        status = self.page.status()
        if not status.connected or status.halted or status.running is not None:
            return
        doc, unreadable = self.page.session.document()
        if unreadable is not None:
            # A held or unparsable document reads as an empty one, whose first screen says
            # *Begin*: the press posts nothing, and says why where a refusal is said (FM-311,
            # FM-229; before *Begin* this press ran the recipe, whose refusal said it).
            self._warn(_unreadable_line(unreadable))
            return
        timeline = doc.recipe
        if timeline is not None and timeline.events:
            return
        self._run_recipe(timeline)

    def on_lock(self) -> None:
        """*Lock the autofocus*: engage it, at the question that offers it only (FM-169).

        The button is drawn at the first focus question; a tab that fell behind still draws it
        at the next question, where the autofocus is not the operator's to lock.
        """
        _status, _timeline, state = self._read()
        if state.ask != _ASK_KEY_LOCK:
            self._warn(QUESTION_CHANGED)
            self.refresh()
            self.tick()
            return
        self.page.autofocus(True)

    def on_tap(self, event: Any) -> None:
        """A tap on the large map: the well under it is chosen, or not, while the plate screen is drawn.

        The state is read again (FM-169): a tab whose map is hidden, or one drawn before the
        recipe went on, must not change the wells the worker reads at each step.
        """
        _status, _timeline, state = self._read()
        if state.screen != "plate":
            return
        well = self.big_map.well_at(float(event.x), float(event.y))
        if well is not None:
            self.page.toggle(well.name)
        self.refresh()
        self.tick()

    def on_resume(self) -> None:
        """*Resume*, in the header while the stand is halted: a STOP halts it, and *Try again* is refused until the halt is cleared.

        The page's own refusal (an activity goes) is the line. The button is the bench's, kept
        in the tool so that a STOP does not send the operator to the bench to clear it.
        """
        self.page.resume()
        self.tick()

    def on_whole_plate(self) -> None:
        """*Whole plate*: the zoom and the whole plate's map both framed on the whole plate (m5 §30.9 D24).

        The zoom shows the whole plate until the stage or the scan changes wells (it is framed
        again only on a change, ``_draw_cross``); the small map's wheel zoom is undone. Read
        again on the server, like every handler (FM-169): a tab whose maps are hidden does
        nothing.
        """
        _status, _timeline, state = self._read()
        if state.screen not in ("focus", "going"):
            return
        self.plate_map.frame_well(None)
        self.well_map.frame_well(None)

    def on_clear(self) -> None:
        """*Clear the wells*: the page's own way to empty the selection (the bench's *Wells* box emptied)."""
        _status, _timeline, state = self._read()
        if state.screen != "plate":
            return
        self.page.select_text("")
        self.refresh()
        self.tick()

    def on_choose_plate(self, name: str) -> None:
        """The plate chosen on the Select: the page's plate, which clears the wells of the old one.

        Choosing the entry that says *Choose the plate* names nothing, and the list goes back to
        what the page holds.
        """
        if self._syncing_plate:
            return
        _status, _timeline, state = self._read()
        if state.screen != "plate" or not name:
            # A stale tab, or a Select moved by hand mid-recipe: the plate is not changed
            # under a recipe that has registered it. The Select goes back to the page's.
            self._sync_plate()
            return
        self.page.choose_plate(name)
        self.refresh()
        self.tick()

    def _sync_plate(self) -> None:
        """Show the page's plate on the Select, or the entry that asks for one while nothing named it, without choosing it again."""
        shown = self.page.plate if self.page.plate_chosen else ""
        if self.plate_select.value == shown:
            return
        self._syncing_plate = True
        try:
            self.plate_select.value = shown
        finally:
            self._syncing_plate = False

    # --- drawing ------------------------------------------------------------------------

    def _shared(self, status: PageStatus) -> tuple[Any, ...]:
        """What the page holds that every tab draws: compared at each tick, read again only when it changed (FM-151)."""
        page = self.page
        return (
            page.plate,
            page.plate_chosen,
            page.orientation,
            page.selection,
            page.refs,
            page.capture_objectives,
            page.walls,
            page.current,
            page.activities_ended,
            page.preset,
            # A new stamp of the timeline moves the recipe's line with it.
            status.recipe,
            status.connected,
            # Any tab's new plate (#858): every tab draws the new document and forgets the last.
            page.run_doc,
        )

    def _forget_the_document(self) -> None:
        """Forget what this view kept of the last run document: a press, the questions and frames drawn, the marks and the zoom (#858).

        Each is state *of a document*: a press count that compared the new timeline's stamps with
        the old one's, the question a picture was of, the scan's marks and the well the zoom
        followed would all draw the last plate on the next one. The view's own widgets and the
        screen it shows are redrawn from the new document by the refresh that follows, and
        every tab does it at its own tick (FM-151). ``_unreadable`` is not here: that refresh
        writes it, from the new document, whichever way it reads.
        """
        self._run_doc = self.page.run_doc
        self._press = None
        self._drawn = None
        self._focus_question = None
        self._focus_frame = None
        self._going_drew = False
        self._go_on_after_live = False
        self._imaged_drawn = None
        self._imaged_fields = ()
        self._zoom_well = None
        self._zoom_framed = None

    def refresh(self) -> None:
        """Read the run document again: the timeline, and the view the maps are drawn from."""
        if self.page.run_doc != self._run_doc:
            self._forget_the_document()
        status = self.page.status()
        doc, unreadable = self.page.session.document()
        if unreadable is None:
            self._seen = self._shared(status)
            self._timeline = doc.recipe
            self._unreadable = ""
        else:
            # A document a sync client or a virus scanner holds reads as an empty one, whose
            # timeline is the first screen: the screen already drawn stays, the words say why,
            # and the next tick reads again, since nothing was recorded as seen (FM-24).
            self._seen = None
            self._unreadable = _unreadable_line(unreadable)
        self._view = self.page.view()
        self._sync_plate()
        if self._shown is not None:
            self._draw_map(self._shown, reset_frame=False)

    def tick(self) -> None:
        """The periodic callback's body: the strip, the screen, the button, the lines and the cross.

        It reads ``status()`` and, when a shared state changed, the document once (``refresh``);
        never the view at each tick (FM-145). A press that waits for Live to end is carried out
        here, once.
        """
        status = self.page.status()
        self._status = status
        if self._view is None or self._shared(status) != self._seen:
            self.refresh()
        state = self._state_of(status, self._timeline)
        self.state = state
        self.strip.object = status_line(status)
        self.resume_button.visible = status.halted
        ran = self._follow_live(status, state)
        self._draw(status, state)
        self._draw_marks(status)
        self._draw_cross(status)
        if not ran:
            # The status above is from before the recipe this tick ran: its line would be an
            # earlier press's, said as this one's, and the press forgotten. The next tick reads
            # a fresh status and says the recipe's own line, once (D31).
            self._report_a_refusal(status)

    def _follow_live(self, status: PageStatus, state: ToolState) -> bool:
        """Carry out a press that found Live going, at the first tick that finds nothing going (D6); whether it ran the recipe.

        The flag is dropped when the screen is no longer the focus one, when another activity
        than Live goes (another tab pressed first and the recipe runs already, and a second
        *Run* at its next question would answer it for an operator who never saw it), and when
        the stand is halted (a STOP pressed while Live ended is the operator's last word).
        """
        if not self._go_on_after_live:
            return False
        if (
            status.halted
            or state.screen != "focus"
            or status.running not in (None, LIVE_ACTIVITY)
        ):
            self._go_on_after_live = False
            return False
        if status.running is not None:
            return False
        self._go_on_after_live = False
        _status, timeline, fresh = self._read()
        if fresh.screen == "focus" and fresh.label is not None and not fresh.blocked:
            self._guarded(lambda: self._run_recipe(timeline))()
            return True
        return False

    def _report_a_refusal(self, status: PageStatus) -> None:
        """Say the recipe's line when the last press ended with no stamp written: the worker refused it.

        The worker refuses a click before it writes a stamp for a run document it cannot read,
        a timeline of another recipe version, a checkpoint the recipe would put out of date and
        a halted stand. The screen is drawn from the stamps, so it would not change, and the
        press would look dead. The line is the recipe's own words; it stays until the next
        press that works takes it away.

        The line is said through ``_warn``: a worker that ends before the click's own tick
        reads the status (a loaded machine) has its refusal said by that tick, inside the
        handler, whose guard clears the line of a press that worked: the press would look
        dead, and ``_press`` is forgotten here, so no later tick would say it (#941).
        """
        press = self._press
        if press is None or status.running is not None:
            return
        stamps, ended = press
        if self.page.activities_ended == ended:
            return
        self._press = None
        written = 0 if self._timeline is None else len(self._timeline.events)
        if written == stamps and status.recipe is not None:
            self._warn(status.recipe.text)

    def _draw(self, status: PageStatus, state: ToolState) -> None:
        screen = state.screen
        changed = screen != self._shown
        # A focus question the operator has not seen yet: another than the one the picture is
        # of, whether the screens between were drawn (the 40x one, after the map) or not (a slow
        # tick). The same question coming back (a refused press) keeps its picture.
        asked_anew = screen == "focus" and (
            self._focus_question != (state.step, state.ask)
        )
        previous = self._shown
        self._shown = screen
        if changed:
            # A new screen is never drawn under the enlarged frame (D21): an ended screen
            # after a STOP, or one another tab moved to, is drawn in the page.
            self.image_view.enlarge_toggle.value = False
        halves = screen in ("focus", "going")
        self.plate_screen.visible = screen == "plate"
        self.ended_screen.visible = screen == "ended"
        self.done_screen.visible = screen == "done"
        self.right.visible = halves
        self.controls.visible = screen == "focus"
        self.maps.visible = halves
        _say(self.focus_line, FOCUS_HINT if screen == "focus" else "")
        if asked_anew:
            # The frame the page holds when the question appears is the last field's, or the
            # last question's (the 10x Live frame at the 40x question), not the cells: it is not
            # drawn, the picture the view still holds from the last question is taken off, and
            # only a frame taken after it is drawn (``frame_tick``).
            self._skip_latest_frame()
            self.image_view.clear(NO_FRAME_YET)
            self._focus_question = (state.step, state.ask)
            self._focus_frame = None
        elif changed and screen == "going":
            # The same rule on the going screen (D15): the latest frame is the operator's last
            # Live frame or the last step's last field; the first one the stand hands after it
            # is drawn, and each new one.
            self._skip_latest_frame()
            self.image_view.clear(GOING_NO_FRAME)
            self._going_drew = False
        elif (
            changed
            and screen == "focus"
            and previous == "going"
            and not self._going_drew
        ):
            # The same question back after a tick of the going screen that drew nothing (a
            # press the worker refused): the picture is still the question's, or its words
            # when it had none, never the going screen's.
            if self._focus_frame is not None:
                self._show_frame(self._focus_frame)
            else:
                self.image_view.clear(NO_FRAME_YET)
        if changed:
            self._draw_map(screen, reset_frame=True)
        selected = self.page.selection
        self.wells_line.object = (
            "Wells chosen: " + ", ".join(selected)
            if selected
            else "No well chosen yet."
        )
        self._draw_lead(status, state)
        self._draw_button(status, state)
        self._draw_controls(status, state)
        if screen == "ended":
            self._draw_ended(status, state)
        elif screen == "done":
            self._draw_done(status)
        # The note under the button: the run's progress while it goes, the stop's words after,
        # and why the run document could not be read while it cannot.
        note = run_text(status) if screen == "going" else (status.stop_note or "")
        _say(self.note, note or self._unreadable)
        self._drawn = (state.step, state.ask)

    def _asked_text(self) -> str:
        """The question that waits, in the words the recipe wrote into the timeline when it asked."""
        last = _last_event(self._timeline)
        return last.text if last is not None and last.kind == "asked" else ""

    def _draw_lead(self, status: PageStatus, state: ToolState) -> None:
        """The line above the button: what the operator does, or what is going on."""
        if self._go_on_after_live and state.screen == "focus":
            text = ENDING_LIVE
        elif state.screen in ("plate", "focus"):
            if not status.connected:
                text = CONNECT_FIRST
            elif state.label == LABEL_BEGIN:
                text = BEGIN_FIRST
            else:
                text = self._asked_text() or CHOOSE_AND_CLICK
        elif state.screen == "going":
            text = (
                status.recipe.text
                if status.recipe is not None
                else "Going on\N{HORIZONTAL ELLIPSIS}"
            )
        elif state.screen == "ended":
            # The profile's words only for a stand that is held, as the button's (D32): a
            # stand that did not connect offers *Connect the stand* again, a retry that may work.
            text = (
                PROFILE_INCOMPLETE
                if status.connected
                and not self._recipe_named
                and state.step == STAND_STEP
                else "This step did not finish."
            )
        else:
            text = ""
        _say(self.lead, text)

    def _draw_button(self, status: PageStatus, state: ToolState) -> None:
        """The one button, from the state: its label, whether it is there, and why it waits."""
        self.button.visible = state.label is not None
        if state.label is not None:
            self.button.label = state.label
        waiting = ""
        if state.screen == "plate" and state.label == LABEL_PLATE_ON:
            if not self.page.plate_chosen:
                waiting = PLATE_NOT_NAMED
            elif not self.page.selection:
                waiting = NO_WELLS_YET
        # The words a press would be refused with, as the button's own (FM-169: it still calls).
        why = state.blocked or (SCAN_HALTED if status.halted else "") or waiting
        self.button.disabled = bool(why)
        self.button.description = why or None

    def _draw_controls(self, status: PageStatus, state: ToolState) -> None:
        """The focus screen's buttons: each as the stand lets it be pressed now, the lock at its question only."""
        connected = status.connected
        live = status.running == LIVE_ACTIVITY
        idle = status.running is None
        self.live_button.disabled = not connected or not idle
        self.end_live_button.disabled = not live
        for button in self.z_buttons.values():
            button.disabled = not connected or not (idle or live)
        self.lock_button.visible = state.ask == _ASK_KEY_LOCK
        self.lock_button.disabled = not connected or not (idle or live)
        self.clear_button.disabled = state.screen != "plate"

    def _draw_ended(self, status: PageStatus, state: ToolState) -> None:
        """The step that did not finish: its title, the words it ended with and the way to the bench."""
        recipe = status.recipe
        title = (
            recipe.title
            if recipe is not None and recipe.title
            else (state.step or "").replace("-", " ")
        )
        own = _last_own_event(self._timeline, state.step)
        ended = own.text if own is not None and own.kind == "ended" else ""
        outcome = ended or (status.outcome or "")
        _say(self.ended_title, title)
        _say(self.ended_outcome, outcome)

    def _draw_done(self, status: PageStatus) -> None:
        """The recipe's closing line, and the NIS list as a link when it is a file of the run folder.

        The line is the minutes and the operator's actions the timeline's stamps add up to
        (``timeline_summary``), not the recipe's own last line, which carries the step's
        prefix and the list's absolute path: the path is the link's. A dry run ends before the
        last step, with no total: its line is the recipe's, which says why the run ended there.
        """
        total = None if self._timeline is None else timeline_summary(self._timeline)
        recipe = status.recipe
        if status.dry_run:
            # The timeline of a dry run ends at the focus map, which is not the recipe's end.
            text = _sentence(recipe, DONE_DRY_RUN)
        elif total is not None and total.total_minutes is not None:
            actions = total.operator_actions
            text = (
                f"Done in {total.total_minutes:.1f} min, {actions} operator "
                f"action{'' if actions == 1 else 's'}."
            )
        else:
            text = _sentence(recipe, DONE_FALLBACK)
        _say(self.done_line, text)
        self.done_link.object = self._nis_link()
        # The words a press would be refused with, as the button's own (FM-169: it still calls).
        running = status.running
        self.new_plate_button.disabled = running is not None
        self.new_plate_button.description = (
            None if running is None else f"{running} is running"
        )

    def _nis_link(self) -> str:
        """The list for NIS as a link to ``/run-files/`` when its file lies in the run folder, else nothing.

        ``files_html`` makes the link as the bench's *Where the files are* does and escapes every
        text in it; a file outside the folder it prints as text, which the tool does not echo:
        the route serves the run folder's files only, so a path outside is no link to offer.
        """
        view = self._view
        card = None if view is None else view.cards.get("nis-export")
        if card is None:
            return ""
        links = files_html({"nis-export": card}, self.page.run_doc.parent)
        return links if "<a href=" in links else ""

    def _map_of(self, screen: ToolScreen | None) -> tuple[PlateMap, ...]:
        """The maps a screen shows: the large one on the plate screen, the whole plate and the zoom on the focus and going screens."""
        if screen == "plate":
            return (self.big_map,)
        if screen in ("focus", "going"):
            return (self.plate_map, self.well_map)
        return ()

    def _zoom_target(self) -> str | None:
        """The well the zoom frames (D18): the stage's last well, else the page's first chosen one, else none (the whole plate)."""
        if self._zoom_well is not None:
            return self._zoom_well
        selected = self.page.selection
        return selected[0] if selected else None

    def _draw_map(self, screen: ToolScreen, *, reset_frame: bool) -> None:
        """Draw the maps the screen shows from the last view; ``reset_frame`` frames them, as the bench does on a change of screen.

        While a scan runs the marks are the ones drawn from its progress (D17), never the
        record's, which is an older scan's: a redraw (another tab's click, a new stamp)
        keeps them, as the bench's ``_draw_wells`` does.
        """
        shown = self._map_of(screen)
        view = self._view
        if not shown or view is None:
            return
        drawing = plate_drawing(view, label=None, frame_wells=())
        status = self._status
        if status is not None and status.running == "scan":
            drawing = dataclasses.replace(drawing, imaged=self._imaged_fields)
        for plate_map in shown:
            plate_map.draw(drawing)
        if reset_frame:
            # A map drawn while its screen was hidden is never framed (Bokeh: "could not set
            # initial ranges"), so the frame is asked for once the screen is the one shown.
            if screen == "plate":
                self.big_map.frame_well(None)
            else:
                self.plate_map.frame_well(None)
                self._zoom_framed = self._zoom_target()
                self.well_map.frame_well(self._zoom_framed)

    def _draw_marks(self, status: PageStatus) -> None:
        """The fields a running scan has imaged, on the whole plate and the zoom, only when the count changed (D17, FM-145).

        The rule is the bench's (``progress_imaged``). With no scan running nothing is drawn
        here and the count is forgotten: the next refresh draws the record's frames, and the
        next scan's first report is drawn from its own count, never over an older scan's.
        """
        view = self._view
        fields = progress_imaged(None if view is None else view.plan, status)
        if fields is None:
            self._imaged_drawn = None
            self._imaged_fields = ()
            return
        if len(fields) == self._imaged_drawn:
            return
        self._imaged_drawn = len(fields)
        self._imaged_fields = fields
        self.plate_map.draw_imaged(fields)
        self.well_map.draw_imaged(fields)

    def _draw_cross(self, status: PageStatus) -> None:
        """The stage's cross on the maps that are shown, labelled with the well it is over, and the zoom on the well being imaged (D18, D25).

        The cross and its label are the stage's own read. The zoom follows the stage's well
        too, except during a scan that has reported a field: then it is the well of the last
        field reported (``progress_field``), because the stage's read is one or two ticks old
        and the zoom was still on a well the stage crossed on its way, at the scan's first
        fields (measured, #911). Each is found once a tick (FM-145). Off every well the zoom
        keeps its well; it is framed again, which resets an operator's wheel zoom, only when
        the well changed, and only while it is shown (a map framed while hidden is never
        framed: the change of screen frames it).
        """
        view = self._view
        stage_well = (
            None if view is None else well_under(view.wells, view.pose, status.xy_um)
        )
        label = "" if view is None else well_label(stage_well, view.pose)
        field = progress_field(None if view is None else view.plan, status)
        scan_well = (
            None
            if view is None or field is None
            else well_under(view.wells, view.pose, field)
        )
        well = scan_well if scan_well is not None else stage_well
        shown = self._map_of(self._shown)
        for plate_map in shown:
            plate_map.draw_cross(status.xy_um, label)
        if well is not None:
            self._zoom_well = well
        if self.well_map in shown:
            target = self._zoom_target()
            if target != self._zoom_framed:
                self._zoom_framed = target
                self.well_map.frame_well(target)

    def _skip_latest_frame(self) -> None:
        """Count the page's latest frame as seen: only a frame taken after now is drawn."""
        latest = self.page.frame()
        self._seen_frame = None if latest is None else latest.number

    def _show_frame(self, frame: Frame) -> None:
        """Draw ``frame``, strided as the screen and the view want it (D15, D20).

        On the going screen the operator follows the scan: Live's stride. On the focus screen
        a frame is sent whole while the view is enlarged or Live is not going, so that a wheel
        zoom reaches one camera pixel a screen pixel; Live in the reduced view keeps its stride.
        """
        if self._shown == "focus":
            whole = bool(self.image_view.enlarge_toggle.value) or not self.page.is_live
            max_side_px = STILL_MAX_SIDE_PX if whole else LIVE_MAX_SIDE_PX
            self._focus_frame = frame
        else:
            max_side_px = LIVE_MAX_SIDE_PX
            self._going_drew = True
        self.image_view.show(
            frame.image,
            bit_depth=frame.bit_depth,
            pixel_size_um=frame.pixel_size_um,
            title=frame.summary,
            max_side_px=max_side_px,
        )

    def frame_tick(self) -> None:
        """The frame callback's body: the page's frame in the image view when it is new, on the focus and going screens only.

        It reads no status and no document (FM-145): ten times a second it asks the page for
        the latest frame and draws it when its number is not the one drawn. A frame that was
        the latest when the screen appeared is not drawn: it is the last field's or the last
        Live frame, not the cells or the scan. On the other screens no frame is read: the
        image is hidden, and a frame sent to it would cost the loop for nothing.
        """
        if self._shown not in ("focus", "going"):
            return
        frame = self.page.frame()
        if frame is None or frame.number == self._seen_frame:
            return
        self._seen_frame = frame.number
        self._show_frame(frame)


def build(page: PlatePage) -> Any:
    """One session's layout over the server's page, with its own periodic callbacks.

    The callbacks (the tick and the frame tick) belong to the session and Panel stops them with
    it; the page does not, so a closed or reloaded tab leaves a run, or a live view, going
    (FM-146), as the bench's does.
    """
    view = ToolView(page)
    view.tick()
    pn.state.add_periodic_callback(view.tick, period=TICK_MS)
    pn.state.add_periodic_callback(view.frame_tick, period=FRAME_TICK_MS)
    return view.layout
