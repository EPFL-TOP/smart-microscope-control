# The plate page

A web page on the microscope PC: the plate drawn as you face the stand, wells you select with
a click or a typed range, a **Snap** and a **Live** view of the camera's frame, every registered
tool with a Run button and the result of its last run, and, once the workflow has
run, the density of each well and the route. It is **a view only**: every button is a
[plugin](../plugins/README.md) run with the parameters `smc run` takes, or a read of
a capability, so each has a command-line equivalent
([ADR-0006](../adr/0006-user-interface.md)). The design is
[`m3-plugins.md`](../design/m3-plugins.md) §15 and
[`m5-web-ui.md`](../design/m5-web-ui.md); this page is how to use it.

It needs the `ui` extra (Panel):

```text
pip install -e ".[ui]"
```

Without it `smc ui` exits 1 and says so; the rest of `smc` does not need it.

## Starting it

```text
smc ui -p <profile> --run-doc run.json [--port 5006] [--dry-run]
```

`smc ui plate ...` still works and serves the same page (it is the name this page
had before it grew). Any other word after `ui` exits 2 with `unknown page <word>:
smc ui serves one page`, before anything else is looked at.

`--run-doc` is the same run document `smc run` takes, and is required for the same
reason: a file is never created where you did not say. The command checks it and
serves the page **with the stand closed**: nothing is opened until you press
**Connect** on the page, so a page left running, or run as a service, never takes the
stand from NIS-Elements or ZEN. It prints

```text
serving the plate page on http://localhost:5006/bench and the operator's tool on http://localhost:5006/ — Ctrl-C stops it
```

This page is the **bench**, at `/bench`; the operator's tool, one button for the recipe from
the plate to the NIS list, is at `/` ([the operator's tool](tool.md)). Both are views of the
same page: one plate, one selection, one run document. The bench's own *Run document* line shows
the folder in use, as of its last read of the run document (*Refresh* reads it again): when the
operator chooses another folder for the plate on the tool's plate screen, or starts a new plate
there, the line is that plate's `run.json` (*Where the plate's files go* in
[the tool](tool.md)); the bench has no control that picks the folder. Open the address **as printed**
(`localhost`, not `127.0.0.1`: the page's websocket accepts the origin it was served from). The page listens on `localhost` only and
has no login: whoever reaches the port can move the stage, so it is not offered on
the network. To use it from another desk, use the PC's remote desktop (RDP). An SSH
tunnel is **untried**: it could work only with the same port number on both ends.

Unless it is a dry run, a stand whose profile declares that it refuses `stop()` gets
its `!` line first (`! the profile declares that this stand refuses stop() on ...`),
read from the profile, before anything is opened.

### Connect and Disconnect

The row above the strip holds **Connect** and **Disconnect**, and, **only while it has
something to say**, one line under the strip (the strip itself says `<stand> | not connected`
or the stand's state, and `DRY RUN`):

| The stand | The line says | Enabled |
|---|---|---|
| closed (the page as it opens) | nothing: the line takes no height | Connect |
| Connect is opening it | `connecting <stand>…` | neither |
| a Connect that failed | `<stand> is not connected, and the controls that need the stand are disabled until it is` (the failure is the outcome line's: `connect: <why>`, which says what to do; after a login that did not return, restart smc first) | Connect |
| held | nothing here: the Stand screen says `Disconnect releases <stand> for NIS-Elements or ZEN.` | Disconnect |
| Disconnect is releasing it | `disconnecting <stand>…` | neither |

`(dry run)` is added when it is one. The line goes with the next activity. (It used to say
`Disconnect releases ... for another program` on every screen, which took 27 px of a 623 px
page, m5 §17.12 D15.) Both buttons are disabled while anything goes
(a run, a snap, live, a drive action, a connect, a disconnect), and the capture
buttons with them. A slow stand takes seconds to open: `connecting…` is what says the
page is not stuck.

- **Connect** opens the profile the command names (one PC serves one stand; the demo
  is another `smc ui -p demo` on another port), on the page's worker. It says
  `connect: <stand> connected, <n> devices`, or why it could not, with the line breaks
  of the error (a Zeiss stand whose MTB is stuck ends on the PowerShell commands to
  paste, one a line): a stand that NIS-Elements holds is `connect: CoreError: ...`, and
  the page stays closed. STOP pressed while it opens halts the stand once it is open,
  and the line ends `, and halted: STOP was pressed while it connected`. A new stand is
  never halted: Connect clears the last STOP's note.
- **Disconnect** releases the stand for another program: `disconnect: <stand>
  released`. It waits, for up to 5 s, for a status read or a STOP that is inside the
  stand, then stops what still moves and unloads the devices, and **switches
  nothing off**: a light or an autofocus stays as the stand keeps it. It is refused
  while a run, a snap, live or a drive action goes (`<name> is running`), even if a
  browser sends the click. It says `released` only when it is true:
  - `disconnect: <stand> released, with <n> read(s) still in flight after 5 s`: a
    read did not end in time, and the devices were unloaded under it. The page showed
    a line, never a crash;
  - `disconnect: MicroscopeBusyError: <why>; the stand is still connected`: another
    call held the stand too long (a driver that does not answer), nothing was
    unloaded, and **the page is connected again**: press Disconnect to retry;
  - `disconnect: <stand> may still be held: its devices did not unload (<why>);
    restart smc ui before another program takes it`: the driver would not let go. The
    page is not connected, but the stand may be held until the process ends: do not
    start NIS-Elements or ZEN before restarting `smc ui`;
  - `disconnect: <Type>: <why>` for any other error: the page has let go of the
    stand, which may be half unloaded.
- **With the stand closed** every control that needs it is disabled, and the reason is
  said where it is needed: the strip says `<stand> | not connected` (and `DRY RUN`), the line
  under it says so after a Connect that failed, every
  tool's note and the Drive region say `the stand is not connected` once, the *Drive* toggle
  waits too, Snap,
  Live and the captures are greyed. Every tool needs the stand, as `smc run` opens it
  for every plugin. The map, the selection, the checklist and the result cards work
  all the same: they read the profile and the run document, not the stand. The last
  frame stays on the image after a Disconnect, with its time.
- The profile is read **once**, when the command starts: an edited profile takes
  effect when the command (or the [service](service.md)) restarts.

To run the page for weeks on a microscope PC, as a Windows service that starts at
boot, see [The plate page as a service](service.md).

| Refused | What it says |
|---|---|
| A word after `ui` other than `plate` | exit 2, `unknown page <word>: smc ui serves one page`; the stand is not opened |
| No `--run-doc` | exit 2, `a run needs --run-doc` |
| The `ui` extra is missing | exit 1, `install the ui extra: pip install -e ".[ui]"` and the import error |
| The port is taken (on `127.0.0.1` or on `::1`) | exit 2, `port N is in use; choose another with --port`; the stand is not opened |
| The run document cannot be read | exit 1, its reason; the file is left as it is |
| The server stops by itself | exit 1, `the plate page's server stopped on its own (is port N taken?)` |

**Ctrl-C** ends the server. If a run is going it is **told to stop first** (the same
stop as the STOP button, sent before the server is touched, because stopping the
server can wait for a slow read of the stand), the page waits up to 10 s for the run,
then stops the server (up to 10 s, and says so if it does not), and the stand, if
Connect opened it, is released after. What the command prints last depends on what happened:

| What happened | The last lines |
|---|---|
| The stand took the stop and the run ended stopped | `<plugin> was stopped`, exit 0 |
| The stand refused the stop (the Ti2-E's does) | `<title> told to stop; the stand is halted (Resume clears the halt) and the autofocus (PFS) is switched off. <devices> refuse a stop on this stand: …`, then how the run ended: a move under way runs to its target, so it is never "stopped" by default |
| The run failed while it was stopped | the stop's line, then `<title> failed: <message>` (the tool's plain title, and no exception type: that is in the log), exit 0 |
| The run did not end within the wait | the stop's line, then `✗ <plugin> did not end within 10 s`, **exit 1**; the stand is released under a run that is still alive |
| A Connect was still opening a slow stand | the command waits up to 8 s more, then `connect: <stand> was opened after the page closed, and released` (exit 0), or `✗ connect: <stand> is still opening after 18 s: the process ends now, and whether the stand is left connected is not known` (**exit 1**) |

A Ctrl-C with the page open in a browser prints **no traceback**: stopping Bokeh's server
logs an `AssertionError` (`Uncaught exception GET /ws`) for each open session, which is
how it closes them, and the command drops that one record while it stops the server and
counts it (`the server's stop closed 1 open sessions`, in the page's log, not on the
console). Any other error of the page is still logged. Not every Bokeh version raises
it: the command is silent on Bokeh 3.9 without the filter.

A second Ctrl-C during the wait still releases the stand, and the command exits 130;
the stop was already sent. The line it prints still names the motions the layer was
tracking when the stand was released. A closed or reloaded browser tab does **nothing** to a run:
the page belongs to the server, not to the tab. Only STOP, Ctrl-C of the command and
the plugin's own end stop a scan. Two tabs on one server share the selection, the plate
and the captures: a tab draws what another tab changed within a second.

## What is on the page

**The strip, at the top.** The stand's name (the profile's `microscope.name`), then
the stage `XY (x, y) µm`, `Z`, the objective, on a stand with a condenser its position
(`condenser 2-Ph1`, as the condenser names it, an empty label included; nothing at all on a
stand with none or when the read failed, which is a line of problems and never `condenser ?`,
m5 §31 D1), the autofocus
(`autofocus locked`, `autofocus on, not locked`, `autofocus off`, `autofocus ?` when a
read failed), the light, `DRY RUN` when it is one, and `HALTED` with **Resume** when the
stand is halted. `?` is an unknown, never a zero. With the stand closed it is
`<stand> | not connected` and nothing else. It is read once a second, and no
faster: a scan must not be slowed by a status poll. During a run or Live the strip
can be about a second old: the strip's read is not made on the loop that takes the click on
STOP (a read waits on the camera for as long as a snap, 133 ms median and 464 ms at
most at the Ti2-E), so a background read refreshes it and the strip shows its latest
answer ([m3 §15.4](../design/m3-plugins.md)). A stand that has not answered for 10 s is
said above the map: `the stand has not answered a read for <n> s; the strip shows its
last answer`; a read that failed is `stand read: <Type>: <message>`. **STOP is always
offered**, a run or not. Under it: the run's progress as `done/total message`, how the last run ended
(`<title> done in 12.3 s`, `<title> stopped`, `<title> stopped by STOP` when STOP landed in
a move the tool was making, or `<title> failed: <message>`) and
what the last STOP did. The **title** is the tool's plain name, never its plugin name: `Go to`,
`Registration`, `Camera calibration`, `Field layout`, `Scan`, `Count the cells`, `Density per
well`, `Route`, `Report`, `Export for NIS-Elements` (`TOOL_TITLES` in `smc/ui/guide.py`); a
third party's tool is named by its own plugin name, and the exception's type is in the log.
A run that ended `done` and **assumed** something says its first
assumption: `Scan done in 0.0 s; assumed: dry run: 36 fields walked, no frame taken`, cut
at 160 characters, then `(+2 more, on the card)` when there are others; the tool's card
holds them all. **Refresh** also forgets how the last run ended, so that a line like
`cells: ... run scan again` does not outlive the chain that was run elsewhere; the
redraw that a run's end makes keeps it.

**STOP says what it did.** `<title> told to stop; stopped: the stand is halted
(Resume clears the halt)`, or, on a stand that refuses a stop in part, `the stand is halted
(Resume clears the halt) and the autofocus (PFS) is switched off. PFSOffset, XYStage and
ZDrive refuse a stop on this stand: a move already sent finishes first; a long one ends at the
end of its current segment (at most 500 µm in XY, 100 µm in Z). Use the stand's own controls
to stop a move that must not finish.` (the devices are those that refused, the sizes the
profile's, and the autofocus clause only when the stand has one), or `the stop failed:
<why>`. The page names none of the **stop family's calls** (`stop()`, `resume()`, `wait()`) in
any text it shows: the layer's own advice to a program is said as the page's buttons, here
and in the server's console ([#544](https://github.com/EPFL-TOP/smart-microscope-control/issues/544),
[#592](https://github.com/EPFL-TOP/smart-microscope-control/issues/592); the command line keeps
the layer's text). `call resume()` is *press Resume*, and a motion the layer still tracks, which
the layer words "wait for it (`wait()`) or stop it (`stop()`), or, if it never settles, check the
stand and call `resume()`", reads `` `xy_stage XYStage` is still moving; wait for it or press
STOP; if it never settles, press STOP, check the stand, then press Resume ``: *STOP* is always on
the page and, pressed with nothing running, halts the stand, which is what offers *Resume*, so it
is a sequence the page can always follow (*Resume* alone is not offered while nothing is halted,
and it drops every tracked motion, so it is never advised first). A device's name in backticks
is a name, not a call. **The rule's boundary:** a test walks the layer's string literals
(`src/smc`, without `ui/` and the command line) and fails on one that still names `stop()`,
`resume()` or `wait()` after the page's words, so a new advice worded with a call is said before
it reaches the page. The autofocus's calls (`engage()`, `disengage()`, `focus_by_um()`,
`offset_by_native()`) and the DF2's (`learn_reference()`, `stabilize_now()`) are **not** said by
the page yet: each has a button or a plain name on it, and each text's words are a choice of
its own (a follow-up).

On a stand whose stages refuse a stop (the Ti2-E's, [#204](https://github.com/EPFL-TOP/smart-microscope-control/issues/204)) the strip also says so: `STOP is refused by xy_stage,
focus, autofocus_offset on this stand: a move under way runs to its target`, and, where the
profile cuts a refused role's moves into segments (`[safety] max_segment_um`,
`max_z_segment_um`), `…, or to the end of its segment if cut`. The strip says **that** a move is
cut and never by how much (it is always on screen, and the Ti2-E's three safety keys made the
longer note three lines and moved the page when *Drive* was armed,
[#529](https://github.com/EPFL-TOP/smart-microscope-control/issues/529)); the sizes are the
profile's and are said where they are acted on, by the note a STOP gives and by the Scan
lead below, from one function, so that **no text of the page types a size**. After STOP every
action is refused until **Resume**, which is refused while a run is going.

**The regions, from the top** ([m5 §17.3](../design/m5-web-ui.md), at 1280 px wide and
more):

```text
[Connect][Disconnect]  demo-sample | XY … | Z … | 10x | …                 [Resume] [STOP]   the strip
the outcome line (always its height); the connection, message and problems lines only with a text
[1. Stand ✓][2. Plate ✓][3. Wells][4. Scan][5. Results]                       [Expert view]   the step bar
 demo-sample   96-well, registered   next                                                    its summaries
┌ step panel (400 px) ┬ map ──────────────────────┬ image ─────────────────────────────┐
│ title: a question   │ [Refresh] (Density of ▾)  │ [Snap][Live][Smoothing ▾][Enlarge] │
│ a sentence          │ the map's title, wrapped  │ the frame                          │
│ the step's regions  │ the plate map             │ a note on the frame, if any        │
│ [Continue to …]     │                           │ the drive bar: two columns (the    │
│                     │                           │ pad and its step | Z, autofocus,   │
│                     │                           │ light), then objective, Drive to   │
│                     │                           │ and the Drive toggle, a row each   │
└─────────────────────┴───────────────────────────┴────────────────────────────────────┘
```

- **There are no tabs.** The map and the image are side by side and **both always on
  screen**, so that the operator who centres a well (Live, then the arrows) sees the map,
  and the one who clicks a well sees the image. A snap, a Live, a run's end or a tick
  changes **no screen**. Neither figure is ever removed and added again, so a map redrawn
  while you look elsewhere is framed as it was drawn, and **Reset** in the
  map's toolbar returns to that frame ([FM-174](../design/failure-modes.md)).
- **The header stays at the top of the window** when the page is scrolled: the strip, the
  outcome lines and the step bar with its summaries are one block, so that STOP is always
  in reach and the step bar does not scroll away. It holds **one outcome line that always
  takes its height**, empty or not (the page used to jump by a line each time an outcome came
  and went), and the connection, message and problems lines only while they have a text.
  The **drive bar** is two columns and two rows: the pad and *XY step* on the left; *Z +*,
  *Z −*, *Z step*, the autofocus pair and the light pair on the right; then *Objective* with
  *Change objective*, then on a stand with a condenser *Condenser* with *Set condenser*, and
  *Drive to* with the *Drive* toggle, each on one row; its notes are under them. At 1280 x 800 its controls, down to the *Drive* toggle, are in view
  (`ui-check`'s `wells-selected` says `drive bar: yes`); the notes may be a scroll down. The
  figures are **360 px** high, the floor the layout allows: at 400 the toggle was 20 px below
  the fold. The header is 154 px tall with its one outcome line and its drive line (it was
  180 on the owner's walk, and 137 before the drive line took its height, so that arming
  *Drive* does not move the map), and a long outcome makes it taller: one that wraps to two
  lines (`ui-check`'s `turned` state, 171 px) leaves the *Drive* toggle 6 px below a 800 px
  window.
- **The wheel over a figure zooms that figure** (Bokeh's `wheel_zoom`), as it always did; the
  page scrolls with the wheel anywhere else. To scroll the page with the pointer over the map or
  the image, move it off the figure. **Reset** in a figure's toolbar frames it again.
- **Double-click a well to zoom the map to it**: the scanned fields are drawn at the camera's real
  size and turn, the planned ones under them, the route in its order. The selection is left as it
  was (the double-click's first click is undone); with *Drive* armed, the first click drives once,
  as one click does, and the map frames the well. The well stays framed through a refresh and a
  change of screen; **Whole plate**, beside *Refresh*, frames the plate (or the plan's wells)
  again, and undoes a wheel zoom too.
- **A click on a scanned (green) field shows its frame** in the image view, read from the run
  folder with its cells' boxes, and selects nothing; *Live* or a *Snap* replaces it. A click
  elsewhere on a well selects it as before, and with *Drive* armed a click on a field drives.
- **The step panel (400 px) scrolls on its own** when a screen is taller than the window;
  the header and the figures do not scroll with it. **A screen opens at its top**: a click
  on a step (or *Continue*, or the expert switch) shows the new screen scrolled to its
  title, whatever the last one was scrolled to. The header is about 155 px tall, and a long
  outcome line makes it taller and pushes the panel down.

**The five steps.** A step opens at any time: none is ever disabled (an action that cannot
run is greyed with its reason beside it, as before). The button is `n. Title`, with a `✓`
when the step is done, and a line under it, **one line of at most 22 characters** (cut with
`…`, so that the step bar is one line tall): the stand's name (and the preset), `not
connected`, `<plate>, registered`, `<w> wells, <n> fields`, `scanned`, `<k> of 5 done`,
and `next` under the one the run document needs next. **The page opens on that step**
(the stand while it is not connected, Results when everything is done) and afterwards only
you change the screen: a click on a step, or the *Continue to …* button at the foot of a
screen. The ticks and lines follow the run document after a run, a Refresh and a change of
the connection, and nothing else moves with them. Each screen is a title (the question it
answers), a sentence, its own regions and *Continue*:

| Step | What its screen holds |
|---|---|
| *Stand* | [designed](#the-stand-and-plate-screens): the stand line, the preset, what is known, the numbers of the calibration in place, *Calibrate the camera* |
| *Plate* | [designed](#the-stand-and-plate-screens): the plate, three centres to capture, *Register the plate* |
| *Wells* | [designed](#the-wells-and-scan-screens): the wells, coverage and autofocus, *Lay out the fields*, what is known |
| *Scan* | [designed](#the-wells-and-scan-screens): *Start the scan*, a progress bar, what was scanned |
| *Results* | [designed](#the-results-screen): *Run all that are left*, a row for each of the five steps after the scan, where the files are |

### The Stand and Plate screens

These two screens hold **their own buttons and no next step**, and none of the tools'
forms: a tool's form and its *Run* stay in the expert view. Every action still runs the
tool it names with a command you can read: under each button a closed **Command**
disclosure shows the `smc run` line it makes.

**1. Stand: "Which stand, and which preset?"** From the top:

- the stand line, `<stand>: connected` or `<stand>: not connected` with a **Connect
  `<stand>`** button while it is closed (the strip's *Connect*, a second time);
- the **preset**: pick one and press **Load**; **Save as** and **Save** write the page's
  choices under a name (see *Presets*);
- **what the page knows**, three lines, each saying what it rests on or that it is not
  known: `Objective: <label>, in place` (or `not known`); `Camera: calibrated at <objective>
  on <date and time>`, in **the PC's own time to the minute** (the expert view's cards and the run
  document stay UTC), `... not at <the one in place>` when the camera was calibrated at
  another objective, `... objective not recorded`, or `not calibrated (the arrows cannot
  say which way the image moves)`; `Light: on`, `off` or `not known`; and, while the stand is
  connected, `Disconnect releases <stand> for NIS-Elements or ZEN.`;
- **the numbers of the calibration in place** (since #627), directly under that block and
  **outside** the box below, so that they stay when the box hides: after the click the pane is
  what says what it measured and where it put it, where the strip says only `Camera calibration
  done in 0.2 s` and goes at the next activity. Three lines and then the tool's own words:
  `Camera calibration at <objective>, measured <the PC's time to the minute>.`, `Pixel size
  0.2500 µm, rotation 30.0°, mirrored, residual 0.04 µm, probe step 32 µm.` (four, one, two
  decimals and the step as it is; `not mirrored` for a camera that is not; a rotation that
  rounds to nothing reads `0.0`) and `Written to <the file>.`, the file as the page was given
  it, never resolved; then one `assumed: ...` line for each line the calibration holds, as the
  cards print them (the tool says there when the residual is large against the step). **Which
  calibration** is the one of the objective in place that the page itself would use: with the
  stand closed or the objective not known, the run document's; with no registration from the
  plate's walls, or at the plate's own objective, the run document's **when it was made at that
  objective** (or records none), never another objective's under the wrong name; at another
  objective after a registration from the walls, the document held at that objective's turret
  position (`calibrations/position-<n>.json`), when it is usable and is that position's. When
  none holds the pane is empty and takes no height (at the 40X after a registration at the 10X,
  before the first click: the known block says `not at <the 40X>` and the pane says nothing).
  It is plain text, one line for each line above and none longer than 600 characters (a value
  nobody wrote, a long label or path is cut with `…`), drawn from the last view and the status at
  every tick and never from the stand. It does not judge the numbers: the `assumed` line
  does. The page does not show `response`, `return_error_um` or the frame; the document
  holds them (m5 §23). **Not looked at in a real browser** at 1280 x 620 with the stand PC's
  font size and a long Windows path;
- **Calibrate the camera**, shown only when there is no calibration or it was made at
  another objective. It runs `camera-calibration` with what the profile suggests, as the
  tool's own *Run* does, and **where the calibration goes depends on the plate**. **Into the run
  document** when the plate was not registered from its walls (the first calibration of a stand,
  a plate registered by eye) or when the objective in place is the plate's own: the run
  document's calibration is the one `plate-walls` reads. **Into the objective's own document**,
  `calibrations/position-<n>.json` beside the run document (the block's document, below), when
  the plate was registered from its walls under **another** objective: a calibration at the 40X
  written into the run document would replace the 10X's one the plate was registered with and
  put the plate out of date (FM-216; this button did that until #557). A note under the button
  says it before the click: `The plate was registered with <O>: a calibration at <X> here is
  kept in its own document, calibrations/position-<n>.json, and the plate's calibration stays
  as it is. Lay out the fields (Wells screen) and Measure the offsets between objectives (Plate
  screen) use it.`, and, when that
  position already holds a usable calibration of `<X>`, what a new one replaces. The *Command*
  disclosure shows the call the click makes (`smc run camera-calibration ... --run-doc
  <the position's file> ...`) and says that the page makes the folder and a terminal does not.
  **The click carries the objective the button showed**, and the page reads the turret again: it
  runs only if it still reads it, since the destination was chosen for that objective. The button
  waits, with the reason beside it, for the same things as the block's (a dry run, the light, a
  position the page cannot name); with a document as the destination it sends `step_um` and
  `settle_ms` only, and refuses a typed `from_run_doc` (that field reuses a calibration into the
  run document: it is the expert view's *Run camera-calibration*, which still writes the run
  document and is not routed). To register the plate afresh at another objective, reuse the
  position's document into the run document with that field in the expert view. **The Wells
  screen's *Lay out the fields* uses that document** (since #617): at an objective other than the
  plate's, `scan-plan` is given `calibration=<the position's document>` by the page, at the click,
  so the plan has the camera's measured turn and mirror and not the profile's size, rotation 0 and
  no mirror (the second half of FM-216); the Wells screen says so before the click (below). A plate
  registered from its walls **before the
  objective was recorded** has no block, so this button still writes the run document and puts that
  plate out of date.

  **A calibration the tool refused stays on the screen** (since #625). The strip says why once,
  as every tool's outcome, and the next activity or *Refresh* clears it; so the box also holds
  one line under the note, in the warning colour, taking no height while it has nothing to say:
  `The last calibration failed: <the tool's words>`, the same words the Plate screen's block gives
  a document whose record failed (`the last calibration failed: ...`), without the exception's type
  and the tool's name, on one line and cut at 600 characters, in the page's text pane (the same pane kind as every note: it escapes its text, so a `<` or an `&` in the tool's words shows as itself, FM-271). It reads the
  document the click writes to: **the run document's** latest `camera-calibration` record when the
  click goes into the run document, and **the position's own document** when it goes into
  `calibrations/position-<n>.json` (a problem of that document that is not a failure, no file or
  not JSON, is the block's and not this line's). It stays as long as the record: *Refresh*, the
  next activity, a closed stand and *Disconnect* leave it, and a calibration of that document
  that ends `done` replaces the record and takes the line away. A calibration stopped by STOP is
  a failed record and reads the same way. It is drawn from the last read of the run document at
  every tick and at the end of every redraw, and never from the stand; the strip, the expert
  view's card, the known block and the other screens are as they were. **Not looked at in a real
  browser** at 1280 x 620 and the stand PC's font size, with a refusal from a stand
  (`docs/design/m5-web-ui.md` §22).

**2. Plate: "Where is the plate?"** From the top:

- **Plate** and, under it, where the choice comes from: `the page's placeholder: choose the
  plate on the stage`, `from the preset <name>`, `from the profile's sample` or `chosen on
  this page`; then **Plate lies** (which way the plate lies in its holder) and, while the
  plate is only the placeholder, the question *The plate is a …* that confirms it;
- **three centres**, far apart (A1, the last column of row A and the last row of column 1,
  as the plate prints them: `A1, A12, H1` on a 96-well plate, one well on a coverslip;
  **on a stand whose soft limits cut the corners, the far corners of the wells it can
  reach**, see below), one row each, under **one note** that says what holds for every row, **once**: what runs
  (`goto-well is running: wait for it to end, or press STOP.`), or `End live to go to another
  well; Capture works during Live` during Live, and, while nothing is captured on a stand
  whose profile has a `[sample]` of this plate, that *Register the plate* uses the sample.
  A row says what to do, `go there, centre it, capture`, then `captured at
  (x, y) µm with <objective>` once it is (the objective in place when you captured, or
  `the objective not known`), and has two buttons:
  - **Go to `<well>`**: the same drive as a click on the map. Before the plate is registered
    it goes to the **estimate** from the stand's holder (`go there (estimated position),
    centre it by eye, capture`), and where the stand says nothing of its holder it
    refuses and the row says why. It is **disabled while anything runs, Live included**. What
    the drive came to is written **on the row of its well**, in its own words: `Going to A1…`,
    `At A1.`, `At A1, the holder's estimate: centre it by eye with Live and the arrows, then
    capture.` (`At A1, estimated from the well shown: ...` where the time-lapse recipe found the
    plate from a well), or the refusal's or the failure's one line (in the warning colour, without the
    tool's name). A second click while a drive goes is refused and does not overwrite the
    running drive's text. The answer is about the plate, the centres and the registration it
    was sent in, and goes when one changes (a registration clears it, so that `... not
    registered` never stays under `Registered:`);
  - **Capture the centre of `<well>`** (**Redo** once captured): records where the stage is
    as that well's centre. It **works during Live**: go to the well, start Live, centre
    it with the arrows, capture, end Live. A well captured by clicking the map is listed
    after the three, as text. **A capture far from its well is noted** under its row, in the
    warning colour: `H1 was captured 99.0 mm from where the map puts it: is the stage over H1?
    Redo it there.` (more than one pitch of the plate from where the map draws that well, in
    the pose drawn: registered, seed or estimated; on an *unplaced* map nothing is far from
    where it is not), and two captures at one place (closer than half a pitch) are noted on
    both rows: `A12 and A1 were captured at the same place: redo the one that is wrong.` It is
    a note, never a refusal: the registration's own residual bound refuses a bad fit.
- **Which three wells** (m5 §19, #512). The far corners, unless the stand's soft limits
  (`[safety] xy_soft_limits_um`) cut them as its `[holder]` places the plate: then the rows
  are the far corners of the wells the stage can reach, and **one line under the rows** says
  so (`Not the plate's far corners (A1, A6 and D1): the stage's soft limits cut them, as the
  holder places this plate.`). On the Ti2-E a Greiner 24-well in its holder has A6 and D1
  outside the travel, so the rows are **B2, B5 and C2**; a 96-well gets B2, B11 and G2. A
  well counts as reachable when its estimated centre is 1 000 µm or more inside the limits,
  the room you need after *Go to* to centre it by eye. The rows are the holder's estimate for
  the plate and the way it lies, never the registered plate's, so they do not move when a
  capture or a registration shifts the plate's A1 (a turn renames them in place and keeps the
  block); a profile whose `[sample]` is of this plate keeps the corners, since the sample's
  own centres are the corners. When no well of the plate is inside the limits the rows stay
  the corners and the line says `Go to will be refused`. It is a courtesy, built from the
  profile and never from the connected stand: the layer's refusal of a target outside the soft
  limits stays the guard, and no click forces it;
- **Register the plate**, one button: `plate-registration` with the centres as the screen
  drew them. While it waits it says for what (`centre a well under the objective ...`,
  or `choose the plate on the stage first`). On a stand whose profile has a `[sample]` of
  this plate the rows say `known from the profile's sample, not measured` and the button
  registers from them with no capture. **It is refused across a turn of the turret**
  (m5 §17.12 D13, #373): when the centres were captured with another objective than the one in
  place, or with two objectives, the button waits with `The centres were captured with the
  Nikon 10X; the Nikon 40X is in place: turn back to the Nikon 10X, or redo the centres with
  the Nikon 40X.` (or `... with different objectives (...): redo them with one objective.`),
  and the click that still arrives starts nothing and writes nothing. Only the objectives the
  page read are compared: a capture restored from a run document, or taken while the turret
  could not be read, refuses nothing. The captures stay across a turn. **At a stand whose XY
  restarts at each power-on** (the Zeiss, `[holder] xy_restarts_at_power_on`) it is also refused
  from centres or walls captured before the stand was connected, those a run document gave back
  included: `captured before the stand was connected again: the centre of A1, ...`. Capture them
  again, or turn on *Expert view* and press *Forget* there; `plate-walls` is refused in the same way.
  The profile's own sample is known, not measured, and is never refused for its age. With a plate already
  registered it says, **under the result line**, that **registering again replaces that plate**
  and that a failed run leaves none
  (the centres captured stay: *Redo* the wrong one and register again). On a Windows PC the
  *Command* under it says that its line is quoted for a POSIX shell and that the button is
  the way in. The walls and the automatic survey are named under **Other ways to register**
  and run from the expert view;
- the result, `Registered: residual 62.3 µm of the 300 µm allowed, turned 0.10°` (`residual not
  measured` for a seed): the bound is the one the tool refuses beyond; with what the registration
  assumed under it, and **Continue to Wells**.

Nothing on the Plate screen is in the warning colour before a capture: the rows say what to
do, and a refusal, a failure or a note on a far capture is the only orange text.

**At 1280 x 620** the title, the sentence, the fields and the first button of both screens
are in view under the header (`ui-check`'s `stand-620` and `plate-620`); on a stand whose
profile does not say its sides the Plate screen's first *Go to* sits at the foot of the
window, and the other two rows and *Register the plate* are a scroll of the panel down.

### Measure the offsets between objectives

A plate registered with one objective is scanned with another one, and the same feature is not
centred at the same stage position under both. The **offsets** are how far apart. They are
measured once per stand and written into the profile, so the block is **not a step of the
scan**: it is one card at the foot of the Plate screen (and in the expert view, after the next
step), and the scan's chain never stops on it. It is the page's part of the `objective-offsets`
tool ([objective-offsets](../plugins/objective-offsets.md)) and of
`smc objective offset --from-run-doc`, which print the same lines.

**When it appears.** Only when the plate was **registered from its walls** (*Registration from
the walls*) **with an objective the result records**: the tool compares the centres
`plate-walls` measured, and a difference of guesses would be a guess. A plate registered by eye
(*Register the plate*), found by `plate-finding`, or registered before the objective was
recorded has no block. A page served with `--dry-run` shows the block with the reason it
waits (`a dry run cannot turn the turret or image the walls; run it without --dry-run`).

**The documents.** The offsets are measured from the **camera calibration of each objective to
measure**, one run document each, and the page makes them. Turn the turret to an objective (Stand
screen, *Change objective*), bring a well's wall into the image (the arrows, *Live*) and press
**Calibrate the camera at `<objective>`**: it runs `camera-calibration` (the stage moves by about a
quarter of the field in X, then in Y, and comes back; nothing turns the turret, so nothing asks
to confirm) into `calibrations/position-<n>.json` **beside the run document**, `<n>` being the
objective's turret position (its label's index plus one: the demo's 40X is position 1, its 20X
position 4). The file's name is a number the page writes and never a label, which is free text; the
objective measured is the one inside it. **The run document is not touched**, so the plate stays
registered and the block stays offered (a calibration run into `run.json` replaces the one the plate
was registered with: the Stand screen's *Calibrate the camera* writes the same document for a plate
registered under another objective, above). The button names the
objective in place, and **the click carries that name**: the page reads the turret again and runs
only if it still reads it (another tab, or the operator at the turret, may have turned it since).
It waits with its reason beside it: the stand is not connected, an activity goes, a dry run (the
tool refuses it), the objective is not known, it is the plate's own (its calibration is the run
document's: Stand screen, *Calibrate the camera*), or **the light reads off**: the tool refuses a
dark frame, and its refusal would replace the position's usable document, so the line says
`the light reads off, so the camera's frame would be dark and the calibration would fail: switch
it on (Light on, in the drive bar), then press the button again`. The light is read again at the
click; a light whose state is not known (the demo's, a lamp with no switch smc knows) refuses
nothing, **and neither does one that reads off while the core's auto-shutter is on**: on the
Ti2-E the lamp is the core's shutter and auto-shutter is on, so it reads closed at rest and
Micro-Manager opens it around the camera's own snap (found by the review of #557 on that
stand's own layout). A frame that is dark with the light on (the light path on the eyepiece, the
step leaving the lit sample) is still the tool's refusal. The reason applies to a calibration
that goes into a document of the objective's own, from either button: the Stand screen's click
into the run document (a plate registered by eye, the plate's own objective) is not refused for it. A new calibration **replaces** the position's
document, and a failed or stopped one leaves it with none until one succeeds: when the position
holds a usable one of that objective, the button says `Calibrate the camera again at <objective>`
and the line beside it says `A new calibration replaces the one of <date>: if it fails or is
stopped, <objective> has none until one succeeds.` When the usable document at the position is
another objective's (the turret was relabelled since), the button does not say `again` and the
line names **that** objective as the one that loses its calibration. The button sends the camera
calibration's `step_um` and `settle_ms` as typed in its form, and not its advanced `from_run_doc`.

**After a run that ended `done`** the page reads the record it wrote: when it names **another
objective than the button's** (the operator turned the turret at the handset between the click's read
and the tool's own), the strip says `Camera calibration: it measured <other>, not <objective> as
the button said (the turret was turned during the run): position-<n>.json holds a calibration of
<other> and <objective> has none; put <objective> in place and press the button again`, and not
`done`. The run had replaced the previous document, and the page cannot undo it. It holds for the
Stand screen's button as for the block's.

Above the button, the block lists **the documents the page holds**, `Camera calibrations the page
holds, one document per objective, in <folder>:` and one line each: `<objective>: calibrated on
<date>`, with `; the plate's objective, not measured from itself` for a usable one that the empty
field leaves out; `position <n> (<label>): <problem>` for one that cannot be used, a calibration that
failed in the tool's own words (`the last calibration failed: the frame is dark or flat ...`: the
light path, a field with no texture, a step that wrapped); the calibration's own `assumed` lines
under it; and `<label>: no calibration yet` for each other objective of the turret that no usable
document names. **A document is its file's position's**: the file names a position and the document
an objective, and a turn during a run, or a turret relabelled since, leaves them different. A
document whose objective is **not the label of its own position** is not offered as that
position's calibration: its line is `position <n> (<label>): the document holds a calibration of
<objective>, not of the objective at this position now (the turret was turned during a run, or
relabelled since): calibrate <label> again, or type the documents to use`, it names no objective
(so the one the file should hold is listed `no calibration yet`, and its notes are not shown), and
the empty field leaves it out. Nothing is moved or deleted. **A folder the account cannot look into**
(a `PermissionError`) is **one line** under the heading, `<folder>: the page cannot look into this
folder (PermissionError: <reason>); which objectives have a calibration is not known`, and no
objective is listed `no calibration yet` while it is there (the page does not know); with no
document read, *Measure the offsets* waits with that line and not with the one that sends the
operator to the button. The grouping is POSIX's (a file's `stat` asks only to search its folder); on
Windows an account can be denied a single file, which the line then says of the folder (not verified
there, #557's review). Only the twelve names `position-1.json` to `position-12.json` are looked at.

**The field is optional.** *Other calibration documents (optional), one path per line, in the
order the turret turns*: **empty, *Measure the offsets* measures with the documents the page holds**
that are usable, not the plate's objective, and their own position's (the label of their file's
position now), in turret order, as if their
paths were typed (the page never writes into the field). A typed field is used instead, never
merged with them, as it always was: the objective to measure is the one **the document holds**,
so a document with no target and a target with no document cannot be typed. Under the field,
one line per **typed** path: `<path as typed>: calibrated at <objective> on <date>`, or the tool's
own reason (`<path>: does not exist`, not JSON, no calibration, another stand's). The page adds
three refusals of its own, the first that holds in line order: the plate's own objective (its
offset from itself is zero), an objective that is not on the turret, an objective in two documents;
and at most five objectives in one run (for the held documents too). With nothing held and nothing
typed the block says `Calibrate the camera at each objective to measure (the button above), or
give one run document per line.` A pasted path loses one pair of surrounding quotes (Windows'
*Copy as path* adds them) and a relative path is read from where `smc ui` was started. The held
documents are read at each redraw of the block (beside the run document) and at *Measure the
offsets*, the typed ones when the field changes and at *Measure the offsets*, never at each tick.

**Two clicks, and the turret turns only at the second.** *Measure the offsets* reads the
documents and asks: `Turn the turret to <a>, then <b>, with the plate on the stage? Check that
each objective clears the plate (its working distance, the plate's height) and that the stage
is clear. In place now: <label>. The turret is left at <b>, not turned back, and the autofocus
is switched off and not engaged again.` Nothing has turned. *Turn and measure* then runs the
tool, and the controller reads the documents **again** and turns nothing unless they still
name the objectives the question was about (a path edited, a file replaced and a second tab
all change what would turn). *Cancel*, an edit of the field, an activity that starts and a
*Disconnect* each drop the question. A turn can drive an objective into a loaded plate: the
check is the operator's.

**While it runs.** `Objective in place: <label>` follows the stand at every tick (`not known`
for a turret between two objectives, with `(the turret may be turning)` while the tool runs),
and under it the tool's last report with its count, `no report yet: the turn and the walk to
the first well come first` before the first (it came 5.9 s after the click on the demo stand;
the report names the target it measured and lags the turret by a walk). After the run the line
says `(the turret is not turned back)`: nothing in the page turns it back, and STOP leaves it
where it is.

**What it measured.** The card names each target, `<objective>: shift from <plate objective>
(<+x>, <+y>) µm, spread <s> µm over A1, H12, A12 (bound <b> µm)`, then `offsets to write:` and
`the turret is left at <label>`. A refusal is drawn in the tool's own words (a spread beyond its
bound names every well of every target). A result whose plate was registered again since says
`out of date: the plate was registered again since`.

**Writing the profile.** Under the card, an optional **Session** (it goes into each offset's
`measured` text) and the **preview**: the lines of the command, read from a **fresh load of the
profile's file** and not from the page's own copy, under `Writing these replaces what <path>
holds:`, with what each offset was (`was unknown`, `was xy (...) µm, measured ...`, a Z that is
dropped). *Write these offsets into `<file>`* writes only the lines that were shown: if the
profile, the result or the session changed since, nothing is written and the page says to look
again (*Refresh*). A profile built into smc has no file and no button. After a write the block
says `Written into <path>. The page keeps the offsets it was started with: restart it to use
these.`: a page that is already connected goes on with the offsets it opened with, and a second
write is refused by the reference check (the profile now holds a reference).

**Not here.** The block does not calibrate the plate's own objective (that calibration is the run
document's, made on the Stand screen before the registration), does not turn the turret, and does
not delete or move a document. A terminal still makes a document too (the closed *Or make a
document in a terminal* says how: *Change objective*, bring a wall into the image, *Disconnect*,
`smc run camera-calibration -p <stand> --run-doc cal-<objective>.json`, *Connect* again), and its
path goes in the field. A folder shared by two stands holds one position's document of whichever
ran last, and the other stand reads it as `camera-calibration was run on <stand>, this is <stand>`.
There is no Z offset, no turn back, no `wells`, `search_um`, `max_spread_um` or `settle_ms`
field (the tool's own section in the expert view has them, with its `confirm_turns` checkbox;
the calibration button sends the camera calibration's own `step_um` and `settle_ms` typed in its
form), and no preset for the block. That section's **Run objective-offsets** is not guarded against the
tool's refusals that depend on the documents, as `smc run` is not: a failed run replaces the
usable result there. The block is the protected way.

### The Wells and Scan screens

As the two before them, these hold **their own buttons and no next step**, and none of the
tools' forms; each button runs the tool it names, and its **Command** disclosure (closed)
shows the `smc run` line it makes (on a Windows PC, with the note that the line is quoted for
a POSIX shell and the button is the way in). Nothing is in the warning colour but a refusal.

**3. Wells: "Which wells?"** From the top:

- **Wells**, the box you click the map or type a range in (`A1:D6`, `C*`, `all`), and under it
  where the choice comes from: `no well chosen yet`, `from the preset <name>` or `chosen on
  this page`;
- **coverage** (`scan-plan`'s) and **autofocus** (`scan`'s), the tools' own fields, each with
  **what it is in plain words above it** (`How much of each well's width the fields span: 0.4 is
  40 %.`; `Autofocus: if-engaged uses it when it is on and locked; required refuses to start
  unless it is; off never uses it and refuses to start when it is on. The scan never switches
  it on.`): what you type here is what the tools' sections in the expert view hold, and the
  other way round.
  Under each, where its value comes from: `from the preset <name>`, `from the profile's
  suggestions`, `typed on this page`, or `the tool's default: 1.0` while it is empty. The
  light grey text in an empty field is that default, **without the quotes** a string carries
  in the tool's own words (`if-engaged`, not `'if-engaged'`, and a list's default as its items,
  `single`, not `('single',)`): it is not something to type;
- **Lay out the fields**: `scan-plan` with your wells and these two values, which is what the
  tool's own *Run* does. While it waits it says for what, the first that holds: the stand is
  closed, the plate is not chosen (`choose the plate on the stage first ...`), **register the
  plate first: step 2, Plate**, the tool's own reason, **select the wells to scan**; and while
  something runs, what runs and how to end it. With nothing in the way and a **stopped scan
  whose checkpoint stands**, it says what the click would do: `This puts the stopped scan out of
  date: Continue the scan will not be offered any more, and Start the scan takes it from the
  first field.` The button stays enabled: laying the fields out again is the way to change a
  plan after a STOP, and it is your choice (`Start again` would run the scan with the plan you
  want to change);
- **which camera calibration the plan will use**, a note under the button, **only when the plate
  was registered from its walls under another objective than the one in place** (the plate's own
  objective, and a plate registered by eye, have their calibration in the run document and the
  note is not drawn). The page gives `scan-plan` the calibration document of the objective in
  place, `calibrations/position-<n>.json` (the one the Stand screen's *Calibrate the camera*
  made), and says it before the click: `Lay out the fields uses the camera calibration of <O>
  made on <date> (calibrations/position-<n>.json): the camera's turn and mirror are measured,
  not assumed.` With **no document it can use** (none made, a failed one, one of another
  objective, a position the page cannot name, a folder it cannot look into) nothing is given, and
  the note says why and what the plan will assume: `No camera calibration of <O> can be used
  (<why>): Lay out the fields assumes the profile's pixel size, rotation 0 and no mirror, and the
  positions of cells in the fields will be wrong if the camera is turned or mirrored. To get one:
  Stand screen, Calibrate the camera, with <O> in place.` It is a note and never a wait: the
  button stays enabled, since you may want rotation 0, and the plan's card says what it assumed
  after the plan. **The click reads again**: the turret, the documents and the camera's frame
  now, not the note's copy (a turn at the handset since the last second is followed). A
  document **of another frame than the camera gives** (binning or the region changed) is refused
  with the two frames named, **before anything is written**, so the plan you had is not replaced
  by a failure; calibrate the camera again at that objective to replace it. A typed
  `calibration`, `pixel_size_um` or `objective` in the expert view's form wins (typed
  `calibration` or `pixel_size_um`: nothing is added and no note; typed `objective`: the
  plan's objective for this decision). The *Command* disclosure under the button shows the whole
  call, `--param calibration=<the document's absolute path>` included, so a terminal plans the
  same (a Windows page keeps its note that the line is quoted for a POSIX shell). The same holds
  for the expert view's *Run* of `scan-plan`, the next step's *Run* and the `scan-plan` of
  *Measure the time*, which all go through the one place that gives it;
- **what is known**, under the button: `Objective: <label>, in place`; `Fields: 72 in 2 wells`
  (or `Fields: not laid out yet`, or `Fields: out of date (<why>)` when the plate or the timings
  were produced again since, so the plan is stale); the `Time` line, which **says which
  autofocus mode its figure is for and follows the Scan screen's `autofocus` field** as you type
  it, with no new *Lay out the fields* (the plan holds the time with the autofocus used and
  with it not used, m3 §7.4): `Time: about 1 min 28 s, with the autofocus not used` for
  `off`, `Time: about 1 min 30 s, with the autofocus locked again in each well` for
  `required`, and for `if-engaged`, the default, which is what an empty or a mistyped field
  reads as, `Time: about 1 min 30 s, with the autofocus locked again in each well; about 1
  min 28 s if it is off at the start` (the second clause is left out when the two read the
  same). `Time: about 42 s` alone says nothing of the autofocus: the stand has none, the
  timings know no lock time, or the plan was written before this line existed and
  charged a refocus at every field (lay the fields out again). For a plan made with no
  timing measured it is `Time: not known (no timing measured yet)`: an unknown, never
  `0 s`. **The Scan screen's `cell_focus` field is read the same way**: when it is neither empty
  nor `off`, every form of the line above, `Time: not known` included, gains `; the focus on the
  cells (cell_focus=map) is not counted`: a sweep around each field, or the map's check of a well,
  costs time that no estimate holds yet, and no number is guessed for it (it is measured at the
  next visit to a stand). Then what the plan assumed (`assumed: no camera calibration for ...`, and the
  `estimate:` lines that say how many locks the figure counts and what it leaves out);
- **Measure the time**, under what is known, only while the plan says `Time: not known`: it
  runs `timing` and then lays the fields out again (`scan-plan`, which reads the timings), as
  one chain, each with what its own *Run* sends (the profile's suggestions are the fields'
  starting values). **`timing` moves the stage** 200 µm and 9 mm along X and back from where
  it stands, and switches the autofocus off and on again (it must be on and locked on the
  sample): the lock is timed first, then an engaged autofocus is switched off before the 9 mm
  probe and **left off**, so that no lock crosses a well's wall (m3 §12, #513): **engage it
  again before the scan**, and the plan's assumptions carry the line that says it was switched
  off (`timings: ...`). Every guard of the
  layer applies, as to the expert view's own tool. The strip names the chain by this button
  (`Measure the time: done in 8.0 s (Timing, Field layout)`, not *Run all that are left*), and
  the chain's line is drawn under it whichever tool comes first (`Running Timing (1 of 2).`,
  `Done: Timing, Field layout.`, or where it stopped); a chain that ended done adds the first
  thing its tools **assumed**: `Done: Timing, Field layout. Assumed: left the autofocus off.`
  (the strip ends `; assumed: left the autofocus off (+1 more, on the card)`), and the plan's
  time follows. On a page served with `--dry-run` it waits (`A dry run cannot time the stand:
  ...`): `timing` refuses a dry run, and the page refuses it before anything is written, for a
  click that arrives anyway too. It also waits while a stopped scan's checkpoint stands
  (`Continue the scan or Start again first: ...`): laying the fields out again would put that
  checkpoint out of `--resume`'s reach;
- **a note under the chain's line**, once *Measure the time* has ended with the autofocus **not
  locked** (`timing` left it off): `The autofocus is not locked: Autofocus on, under the image,
  locks it again at the offset now set if this page has read that offset locked since
  Connect. ...`. It follows the **read** of the autofocus, never the tool's words, and it is
  a note, not a wait: no button is disabled by it. It **leaves with the chain's line**, by
  decision: every other action (a jog, a light, a Snap) starts with no chain, so after a Snap
  the note is gone while the autofocus still reads off (the Scan screen says the same thing
  where it matters, before the scan, whatever was done since). It says **nothing while the
  stand is halted** either: a STOP switches the autofocus off first, and *Autofocus on* is
  refused until *Resume* (the strip says `HALTED`, *Resume* is on the page), so the advice
  would be wrong; after *Resume* the next tick draws it again from the same read
  ([#592](https://github.com/EPFL-TOP/smart-microscope-control/issues/592), [m5 §17.12.12
  D39, D40](../design/m5-web-ui.md));
- when the wells selected are **not** the plan's wells, a note says which wells the plan is for
  and to lay the fields out again to scan the others: the plan is what `scan` does, and a
  selection made since has not changed it.

**4. Scan: "Scan B2 and B11"** The title names the **plan's** wells in plate order (`Scan B2`,
`Scan B2 and B11`, `Scan A1, A2 and A3`, and from four wells `Scan 12 wells`; the wells selected
while there is no plan; `Scan the selected wells` while there is neither), and the sentence
under it says the plan's size and where STOP is: `72 fields at Nikon 10X S Fluor. STOP, at the
top right, stops the scan.` On a stand whose profile says a stop is refused, it adds that **a
move already sent finishes first**; where the profile also cuts that role's moves into segments
(`[safety] max_segment_um`, `max_z_segment_um`, the Ti2-E's), it adds that **a long one ends at
the end of its current segment**, with the sizes the profile gives: `A move already sent
finishes first on this stand; a long one ends at the end of its current segment (at most 5000
µm in XY, 100 µm in Z).` (`XY` for the stage, `Z` for the focus; only the axes the profile cuts
are named; a stand with no refusal says none of it). The strip says the same cut in the
engineer's words (see *STOP says what it did*). From the top:

- **How the scan focuses on the cells**, above the button: the words `How the scan focuses on
  the cells`, the `scan` tool's own `cell_focus` field (the one the expert view's section holds
  too; empty is the tool's default, `off`) and under it where its value comes from. Typed
  `map`, two lines more are drawn, from the page's own files and never from the tick:
  - the **focus map line**, which says where the map comes from, the first that holds: `Focus
    map: the scan of B2 at Nikon 10X S Fluor, 2026-11-26 09:05 UTC, kept by the page in
    run.focus-map.json.` (the wells and objective of the kept copy's plan, and when its scan
    ended, in UTC); `Focus map: <the text typed in focus_map>, typed on this page.` (a typed
    `focus_map` always wins, and `null` is none); `No focus map kept yet: scan the wells with
    the autofocus locked first; the page keeps that scan as the map.`; or `The kept focus map
    run.focus-map.json cannot be read (<why>).`;
  - the **anchor line**: `Before you start: with Live, focus by eye on the cells near the
    centre of B11. That focus is the scan's starting point; each well is then anchored near its
    centre.` The well is the **first the plan visits**, which is not always the first the title
    says (the title names the wells in plate order).

  The file is read when the screen is redrawn (after a run, a click, a *Refresh*), so a map kept
  by a scan that ended a second ago is there, and a tick reads nothing. *Start the scan* does not
  wait for a map: with none kept, the tool's own refusal is the answer to the click
  (`cell_focus=map takes each field's Z from a map: set focus_map to a run document whose scan
  was taken with the autofocus locked`). See *A 40× scan, end to end*, below;
- **Start the scan**: `scan`, with the autofocus field. It waits, the first that holds, for the
  stand, for a plan (`lay out the fields first: step 3, Wells`), for the tool's own reason, and
  says what runs while something does. Over a scan already done it says what a new one
  replaces: `Starting the scan again replaces this one (72 frames).` (not over a dry run's,
  which took none). On a page served with
  `--dry-run` a note says that **a dry run walks the fields and takes no frame**, so `cells`
  and what follows have nothing to read; the button still starts it;
- **a note about the autofocus before the click**, while the scan's `autofocus` field means
  `required` (`Autofocus is required and it is not locked, so the scan will refuse to start:
  press Autofocus on, under the image, first, ...`) or `if-engaged`, the default (`The
  autofocus is not locked, so the scan will not use it ...`), and the autofocus reads **off**.
  Not on a dry run, not for `off`, not for an autofocus that is on and still searching, and
  **not while the stand is halted**: after a STOP the autofocus reads off and *Autofocus on*
  is refused until *Resume*, so the advice would be wrong ([#592](https://github.com/EPFL-TOP/smart-microscope-control/issues/592)).
  It is a note and never a wait: the button stays enabled, the scan's own check is the one
  guard;
- **after a STOP or a failure**, what ended the scan: `Stopped by STOP at field 45 of 72.`
  (whatever the run document says: a STOP that lands in a move ends the record `failed`), or
  `Failed at field 45 of 72: <the error's line>`; a page opened after the stop, or that ran
  something else of its own since, did not see the count and says `Stopped by STOP.` or
  `Failed: <line>`. When the scan kept a checkpoint the page can continue (the scan saves one
  after **each well**: a STOP in the first well leaves none, and *Start the scan* then begins
  again), **Start the scan gives way to two buttons**:
  - **Continue the scan** takes the scan up where its checkpoint is, as `smc run scan
    --resume` does, with the same checks: a field typed differently since the stop is refused
    (`cannot resume scan: the parameters differ from the run being resumed: autofocus`), and
    nothing runs. The well that was under way when STOP landed is scanned again from its first
    field. Its **Command** disclosure says `--resume`;
  - **Start again** drops the checkpoint and starts afresh, and **asks a second click**: the
    first says `Start again drops the 45 fields already taken: press again to drop them.`
    A second click **within a second** of the first is ignored (a double-click delivers both,
    and the second would confirm what you had not read yet): nothing runs and the question
    stays. Changing screen, any other button, or a new end of the scan asks again; another tab
    does not inherit the question.

  For a scan that ran with **`cell_focus` `map`**, one line under the two buttons says which of
  them keeps your focus: `Continue the scan keeps the focus this scan started with: focusing
  again now changes nothing. Start again takes the focus as it is now.` A resume keeps the start
  anchor the stopped scan was given (the focus by eye at its start) and does not ask for another;
  to anchor the scan again, focus by eye on the cells and press *Start again*. A scan of another
  focus says nothing of it.

  What ended the scan is the page's own account of **that** record: a later run of the scan
  that this page did not start (`smc run scan --resume` in a terminal, which failed for another
  reason) says its own end, `Failed: <line>`, and not the stop the page remembered.

  Both wait with `Press Resume (top right) first: the stand is halted.` until you press
  *Resume*: a run on a halted stand fails at its first move, and one started afresh would
  already have dropped the checkpoint. A click that gets through anyway is refused;
- while it runs, and after it until another activity starts **or until its record is done**: a
  progress bar and three lines, `Field 17 of 72`, `Elapsed 41 s`, `Left about 12 s (estimated
  from the fields so far)`. *Left* is the pace **between the first field and the latest** times
  the fields that remain, never the pace from the click (a scan takes seconds to its first field
  on the demo and a fraction of a second for each next): it says `Left: not known yet (it needs
  two fields)` until there are two reports a clock tick apart, and is not drawn once the last
  field is done or the run has ended. Across a change of well *Left* does not know the stage's
  long travel between the two wells, and says less than it takes (the Ti2-E rehearsal read
  `Left about 1 s` for the 8 s it took): so while the plan has **no timing** (the Wells screen
  says `Time: not known`) *Left* says `Left: not known (no timing measured yet)` and gives no
  number. With a timing the pace stays as it is. Once the scan is done the result line below
  says it, and the bar goes.
  Live never draws this bar: its frames have no total;
- **what was scanned**, the result line from the run document, so it is there after a
  restart: `Scanned: 72 frames, 0 failed`, or `Scanned in a dry run: no frame was taken`, with
  the card's `assumed:` lines and the `folder:` where the frames are. It is not drawn while a
  new scan runs. A scan that was stopped or failed, or is of an earlier plan, has **no** result
  line: its record is not a result.

**On the map**, the plan's fields stay orange and the ones a scan has a frame for turn **green**
over them: the first fields **as the scan reports them** while it runs (the scan visits the plan's
fields in the plan's order), and, once it is done, the fields the run document's scan holds a
frame for (a field that failed is not green; a dry run takes no frame, so none is). A scan that
ended `stopped` leaves the map without green fields: its frames are on disk and *Continue the
scan* takes it up, but the page claims only what a usable result holds. A field is 512 µm on
a plate of 127 mm, and the map is **framed on the plan's wells** from the Wells screen on (a pitch
of margin around them), so the fields are specks only on a plan that spans the plate; zoom the map
to see them.

**At 1280 x 800** the Wells screen's title, the box, the two fields and *Lay out the fields* are
in view under the header, and what is known may be a scroll of the panel down (`ui-check`'s
`wells-laid-out` says it). The Scan screen's title, the `cell_focus` field with its lines, the
button and the bar are in view (`ui-check`'s `scan-focus-map` says it: the button sits at about
470 px with `map` typed).

#### Cells as the scan goes

Under *Start the scan* (and its wait and lock lines) is a check, **Count the cells as the scan
goes**, on when the page opens, with one line under it: `With the cells settings of the Results
screen: detector=blobs.` (the pairs the *Count the cells* row would run with now, or `the tool's
defaults`). While it is on, every way the page starts the scan (*Start the scan*, *Continue the
scan*, *Start again*, the expert view's *Run scan*) runs one activity of three parts:

1. **The scan, as without the check**, and beside it a worker that detects each frame once it is
   written (`LiveCells`, [docs/plugins/cells.md](../plugins/cells.md#detection-while-the-scan-goes)).
   The scan never waits for it: a frame the worker cannot hold (its memory holds 64 Prime 95B
   frames) is left to the cells tool.
2. **The finish**: once the scan's stage has ended, the frames still waiting are detected, for at
   most 120 s (`LIVE_FINISH_TIMEOUT_S`, chosen). The strip then names *Count the cells*, and a STOP
   here stops the counting, never the scan.
3. **`cells`**, with the same settings, only when the scan ended done and STOP was not pressed: it
   uses what the worker found and detects the rest. Its line is added to the scan's in the strip
   (`Scan done in 58.7 s; Count the cells done in 12.0 s`).

Under the progress lines the Scan screen says what the worker has done, plain text, each tick:

- `Cells as the scan goes: getting the model ready; 12 frames wait in memory.` while the model
  loads (a trained model loads torch and its weights: seconds; the scan does not wait);
- `Cells as the scan goes: 40 of 52 frames detected, 211 cells so far (cell-classes-v2 on
  local:cpu, 0.84 s a frame).`, and `12 frames waiting: the detector is behind the scan.` when it
  is;
- after the scan: `The scan has ended: the 12 frames waiting are detected now (at most 120 s); the
  cells tool detects any left after that.`, then `Cells as the scan goes: 52 of 52 frames
  detected, 263 cells; none is left for the cells tool.` (or `the cells tool detects the other 9`);
- the frames it missed, by kind, most first, and the first one: `Missed 9 frames: 9 the detector
  was behind the scan; the cells tool detects them after the scan. The first: B2_0041, the backlog
  held 64 frames (255.4 MiB) waiting for the detector.`;
- a detection that stopped says so and why: after three failed calls in a row (a model server that
  does not answer) the worker stops calling, the scan goes on, and the line under the counts is
  the reason (`the detection stopped after 3 failures in a row, the last on B2_0002: ...`).

**At the 40× on the stand's CPU** the model takes 0.84 s a frame against 0.35 s a field (session
7), so the worker falls behind: worked from those numbers (not measured together), its memory is
full after about 110 fields and from then on about half the frames are missed `the detector was
behind the scan`. That is expected, not a fault: those frames are what `cells` detects after the
scan, and the counts arrive for the first wells while the scan goes on. A worker that keeps up
needs a GPU ([#686](https://github.com/EPFL-TOP/smart-microscope-control/issues/686)).

**On the map**, the cells found are pink dots over the green fields: during the scan the worker's
cells, as found (a cell two fields saw is two dots until `cells` merges it), up to the first
20000 (`The map shows the first 20000 cells found.`); once `cells` is done, its merged cells,
read once from its file. Over 20000 the map draws one in every few, and its title says so
(`, 1 in 3 of the 45000 cells drawn`).

**STOP.** During the scan: the scan's record is what STOP leaves without the check (*Continue the
scan* and *Start again* are offered as usual), the frames waiting are named missed, and no `cells`
runs. During the finish: the scan is done, the strip ends `; the cells were not counted to the end
(STOP): run Count the cells on the Results screen`, and that row's *Run* (or *Run all that are
left*) detects what the worker did not.

The counts stay under the scan after it; the next scan replaces them, and *Refresh* clears them,
as does anything that leaves the scan they counted out of date (the fields laid out again, a scan
from a terminal).
In a **dry run** the check is off and disabled, and the line says `In a dry run the scan takes no
frame: no cells are counted.` Cells settings that do not parse never stop the scan: it runs
without counting and the screen says `Cells are not counted as the scan goes: the cells settings
do not parse (...)`. No command of `smc` counts while it scans: `smc run scan` then `smc run cells`
is the terminal's way. Design: `docs/design/m5-web-ui.md` §27.

#### A 40× scan, end to end

What the owner did from the console at the Ti2-E in session 6, a button at a time and with no
console: a whole well at the 40× with the autofocus off, the focus taken from a 10× scan, the
cells found, the positions chosen and exported. The page keeps the 10× scan as the **focus map**
by itself, so no copy is made by hand. Each step names the screen it is on, so that a
`/hardware-session` checklist can take it as it stands.

1. **At the 10×, with the autofocus locked.** *Connect*. On the sample, with Live, focus, then
   *Autofocus on* (under the image) and read the strip (`autofocus locked`). *1. Stand*:
   *Calibrate the camera* with the 10× in place. *2. Plate*: register the plate, as that screen
   says (by the centres of three wells, or from their walls).
2. **Scan the wells at the 10×, locked.** *3. Wells*: the wells you will scan at the 40×,
   *Lay out the fields*; *4. Scan*: *Start the scan* with `autofocus` empty or `required`. Every
   frame is taken `locked`, and when the scan ends `done` **the page copies the run document
   to `run.focus-map.json`** beside it (`<the run document's stem>.focus-map.json`), before
   anything else can run: the 40× plan of the next step replaces the 10× one in the run
   document, and a copy taken after it would be refused by the tool. If the strip ends
   `; the focus map was not kept: <why>`, the scan is done and the copy is not: fix what it says
   (a read-only folder; a file another program holds open: then the strip says where the whole
   copy is, a `.run.focus-map.json.<hex>.smc-tmp` beside the run document, and you rename it to
   `run.focus-map.json` once nothing holds the file) and scan again. A scan with no `locked` frame
   (the autofocus off, a stand with none, the 40× scan itself), one whose `locked` frames took a
   focus step of their own (`cell_focus` `per-field` or `per-well`: their Z is the plane a sweep
   chose, not the plate's bottom), and a dry run, leave the kept file as it is. It is **one file**: a 10× scan of other wells replaces
   the map of the first, and the 40× scan's own checks say a well is not in it.
3. **Turn to the 40×.** *Autofocus off* (under the image: a scan with the map refuses a locked
   autofocus). Check that the stage is clear, choose the 40× in the drive bar's *Objective*,
   *Change objective* and *Turn the turret*. *1. Stand*: *Calibrate the camera* with the 40× in
   place (a plate registered from its walls keeps the 10×'s calibration and the page writes the
   40×'s into `calibrations/position-<n>.json`; one registered by eye has it replaced).
4. **Lay out the 40× fields.** *3. Wells*: the wells, `coverage` as the plan needs (`1.0` is the
   whole well, thousands of fields: the demo's B2 is 2544), *Lay out the fields*. The `Time` line
   says `Time: not known` until a timing is measured, and with `cell_focus` set it adds that the
   focus on the cells is not counted.
5. **Say how the scan focuses.** *4. Scan*: type `map` in `cell_focus` and `off` in `autofocus`.
   The page names the kept map (`Focus map: the scan of B2 at Nikon 10X S Fluor, <when> UTC,
   kept by the page in run.focus-map.json.`) and gives it to the scan: *Start the scan* adds
   `focus_map=<the kept file>` to what it sends, and the *Command* disclosure under the button
   shows the same, so a terminal makes the same call. A `focus_map` typed in the expert view
   wins over it. `map_check_every` keeps the tool's default (none).
6. **Focus by eye.** The anchor line names the well (`B2`). Go to it (*2. Plate*'s *Go to*, or
   the drive bar's *Drive to*), start *Live*, focus by eye on the cells near the **centre** of
   that well, and end *Live*. That focus is the scan's starting point; every other well is
   anchored near its centre from the map. A resume keeps it (see *After a STOP*, above).
7. **Start the scan.** *Start the scan*. Under the result line, the card's `assumed:` lines say
   that the focus came from the map and how far each well's anchor sits from it.
8. **Results and the export.** *5. Results*: choose the selector by name on the *Route* row (and
   its parameters), *Run all that are left*, and open the export from *Where the files are*;
   load it in NIS-Elements and check that the stage lands on the cells.

**The files the page keeps beside the run document** (`run.json` here): `calibrations/position-<n>.json`
(the Stand screen's calibration of an objective, above), **`run.focus-map.json`** (the 10× scan
kept as the focus map, one file, replaced by each later scan that was taken locked), and the
folders and files the steps name in *Where the files are* (the scan's frames, the report, the
export). The kept copy holds the 10× scan's **records**: the frames' files stay in the run
folder, which the map does not read (it reads each record's Z and XY).

**Not verified yet**: the walk at the Ti2-E (PFS locked at the 10×, the page's kept map, the 40×
with PFS off, a whole well, the list loaded in NIS-Elements), and the Scan screen at the 40× in a
browser ([#667](https://github.com/EPFL-TOP/smart-microscope-control/issues/667)), a counting scan
at the Ti2-E (the trained model on the stand's CPU, then served; the misses at the 40×; the dots
over RDP: [#716](https://github.com/EPFL-TOP/smart-microscope-control/issues/716)), and laying the
40× out from a selection on the Wells screen
[#699](https://github.com/EPFL-TOP/smart-microscope-control/issues/699).

### The Results screen

Like the screens before it, this one holds **its own buttons and no next step**, and none of the
tools' forms: the next step, the tools' sections and the run document's checklist are in the
[expert view](#the-expert-view-and-the-map), which keeps every tool's own *Run*. Nothing is in
the warning colour but a refusal.

**5. Results: "Results"**, with the sentence `Each step reads the one before. Run the next one, or
all that are left.` From the top:

- **Run all that are left**: runs the steps that are **not done**, in the order of the rows
  below, as **one run**: the strip names the step that goes, and a second run, a Snap or a
  Disconnect is refused until the chain ends. It goes on while a step ends well and stops at
  the first that does not, **and at STOP** (a STOP that lands between two steps stops the chain
  before the next one starts). A step that is **done is never run by it, unless a step left before
  it feeds it** (m5 §17.12 D14): running that step would make it out of date, so it runs again
  after it, and the chain never ends with a step it made out of date and did not run (a report
  that read the route as absent is run again after the route; the chain counts them from the
  start, `Running Report (3 of 4)`). Any other done step is not run: press its *Again* for that. It uses the choices of
  the rows (below) and the page's, as each step's own *Run* does. Under it, while it cannot
  start, the reason: `Nothing is left: every step is done.`, the state of the first step left
  when that is an input still missing (`scan first: step 4, Scan`, `after Count the cells`),
  or that step's own reason; while a step runs, which one and how to end it;
- **one line** once a chain has run, which says what it did: `Running Density per well (2 of
  5).`; `Done: Count the cells, Density per well, ... .` (when a tool of the chain **assumed**
  something, the first such line follows: `Done: ... Assumed: <the line>.`, the strip ending
  `; assumed: <the line> (+1 more, on the card)`); `Stopped at Route through the densest
  fields, which failed: <the tool's words>. Done: ... Not run: ... .`; `... which cannot run:
  <why>` when the step was refused before it started (a value it does not accept, a stage
  stopped with a checkpoint: the page never starts one afresh, so the row says the command that
  continues it); `Stopped at <step> by STOP.`; `Stopped before <step> by STOP.`. The strip says
  the same in the tools' own words (`Run all that are left: Route failed: ...`), and stays until
  another run starts;
- **a row for each step**, in this order: *Count the cells*, *Density per well*, *Route through
  the densest fields*, *Report*, *Export for NIS-Elements*. A row is:
  - the **name**, in bold, and a **state line**: `Done 2026-11-12 10:30` in the PC's own time to
    the minute (with `(dry run)` when it was one), `Ready`, `Running now` (with `: 3 of 12` when the tool reports its
    count), `Not usable: <why>` when its result is out of date (a step before it was run
    again, the stand is another one), or what it waits for when an input is missing: `after
    Count the cells`, `lay out the fields first: step 3, Wells`, `scan first: step 4, Scan`;
  - **Run**, or **Again** when the step is done: the same call as the tool's own *Run* in the
    expert view, with the choices below. It is disabled, with its reason under it, while
    something runs, when the stand is closed, when a stage of its own is stopped with a checkpoint, and when an input is
    missing (the state line says which);
  - under **Again**, what it **replaces**, on one line of short names: `Again makes Density,
    Route, Report, Export out of date; Run all that are left runs them again.` It names the
    steps after it that read it, directly or through another (the
    report reads the route when there is one, so it is named after *Again* on the route),
    and says nothing for a step no other reads (*Report*, *Export for NIS-Elements*);
  - a closed **Choices and command**: the choices a profile or a preset fills, each with the
    line that says where its value comes from (`from the profile's suggestions`, `from the
    preset <name>`, `typed on this page`, or `the tool's default: ...`), and the `smc run` line
    the row makes, with the note that the line is quoted for a POSIX shell on a Windows PC. The
    choices are `detector` for *Count the cells* and `labels`, `fields_per_well` and the two
    algorithms (next) for *Route*; a step with none holds the command only. They are **the
    tools' own fields**: what you type here is what the expert view's section holds, and the
    other way round;
  - on *Route*'s card, **the two algorithms** (m5 §21): *Select the fields with* and *Visit the
    fields in this order* are lists of the selectors and the orderers **installed on this PC**,
    each entry `<name> — <summary>` (the summary cut at 80 characters), the tool's default
    first and marked `(default)`: a choice of the default sends nothing, and any other sends
    `selector=<name>` (`orderer=<name>`), which the line under the list and the command show.
    Under the list, the chosen algorithm's **summary, whole**. Under that, its **parameters as
    fields**, one per parameter, an empty field meaning the algorithm's own default (the
    placeholder): `most-cells` shows `min_cells` and `candidate_step_fraction`, which are the
    tool's own fields of those names, and another selector shows one field for each parameter
    it declares, with its type and bounds in the field's description. A selector's fields write
    **one** JSON text, `selector_params` (`orderer_params`), which the expert view shows and
    edits and a preset keeps as the one pair `selector_params={...}`: a value the algorithm
    accepts is written typed (`20` as `20.0`, `true`, `["a", "b"]`), a value it refuses is
    written **as typed** and named under the fields (`keep: Input should be a valid integer ...`),
    so that Run's refusal names the same key. A text typed in the expert view fills the fields;
    a key the algorithm does not take, or a text that is not a JSON object, is named under the
    fields and **left in the text**, and the next edit of a field writes the text again from the
    fields. **Choosing another algorithm empties** the old text and, for the selector,
    `min_cells` and `candidate_step_fraction` (the tool refuses them beside another selector);
    **loading a preset is not a choice**: every field takes the preset's value. A name that a
    preset or the profile gives and this PC lacks is **shown** (`<name> (not installed)`), its
    summary says the installed ones, and Run is refused by the tool with the same names (the
    default named explicitly, `selector=most-cells`, is installed and reads `most-cells (default,
    named)`). The
    algorithms are read **once, when the page starts**: one installed afterwards (`pip install
    -e .`) is there after the page is restarted, and one that does not import is no entry and
    a line of the problems under the header; with no selector at all the field stays the
    generic text field and the problems line says to run `pip install -e .`;
  - **a selector that reads the objects of a detector** (`low-mag-survey` reads the dark
    objects that `detector=dark-objects` writes, `SELECTOR_OBJECTS` in `smc/ui/guide.py`, #931)
    has two things said on the page, because the two choices are on two rows. **Choosing it
    fills the route's `labels`** with the class the objects have, `["dark-object"]` (the
    JSON `route` parses; the line under the field reads `typed on this page`): only when the
    field is empty or holds a selector's own text, so a value you typed is kept, and
    choosing another selector takes back exactly what the choice filled. A selector that
    the profile suggests, and a preset that holds it, fill nothing (**loading a preset is not a
    choice**); `route` is then refused with the record's class named. And **under the *Count
    the cells* row's button**, outside the closed card, one line shows while the route's
    selector reads a detector that is not the one typed in that row's `detector` field (empty
    is the default `model`): `The route selects with low-mag-survey, which reads the objects
    that the detector dark-objects finds: set detector to dark-objects here before counting
    the cells.` It is gone once `dark-objects` is typed, and for the default selector, which
    reads no detector's objects. The line takes no height while it says nothing;
- **Where the files are**: one line for each file a step wrote, `<the step's name>: <path>`
  (`Scan frames`, *Count the cells*, *Report*, *Export for NIS-Elements*), `No step has written a
  file yet.` before any; a stopped or failed step names none. **A file inside the run document's
  folder is a link that opens it in a new tab** (the report opens as a page, the export as XML), through
  the page's own route, `/run-files/<path in the run folder>`, which serves **only the files the
  run document's records name** (read at each request) and answers 404 to anything else: a
  sibling, a parent (`..`), an absolute path, a folder. The scan's frames folder and a file outside
  the run folder (`nis-export --param out=/elsewhere/x.xml`) stay a path. The run document's path
  closes the screen.

**On a page served with `--dry-run`**, over a scan that was a dry run (it took no frame),
*Count the cells* and the steps that read the scan wait with `this page is a dry run: scan walks
the fields and takes no frame ...`: the way on is a stand whose stage is simulated
(`demo-sample`, served without `--dry-run`). The expert view's own *Run cells* is not held back.

**On the map**, the colour bar says which class its colours count, `single cells per mm²`, along
the bar: the class the *Density of* select names, and the title follows the select. The select
shows only once a density exists.

**At 1280 x 800** the title, *Run all that are left* and the first row are in view under the
header (`ui-check`'s `results-all`); the five rows are taller than the page, so the others, the
files and the run document's path are a scroll of the panel down.

### Run the recipe

**The recipe from the plate to the NIS list** (ADR-0012, m5 §28): session 7's chain at the Ti2-E,
in seventeen steps (version 9, m5 §28.8, §28.10, §28.12, §30.12, §30.14 and §34, m3 §34), with today's tools. It runs from
**the operator's tool** at `/` ([the operator's tool](tool.md)), whose one button is its *Run*:
the bench no longer has a button for it (m5 §30 D7). **The bench keeps the line**: under the
strip, above the step bar, it says where the recipe is (`Step 4 of 17, The focus at 2-Plan Fluor
10x: ...`), on every screen and in every tab, whichever page pressed. In what follows, **the
button** is the tool's: *Connect the stand* at first, then *The plate is on: go on*, *In focus:
go on* (twice) and *Save the list for NIS-Elements* at the four stops, and *Try again* after a
step that did not finish.

**Three objectives** (version 5, m5 §28.12): the **map objective** (`[recipe] map_objective`, the
10× on the Ti2-E), where you focus and lock and where the focus map is scanned; the **registration
objective**, where the walls are imaged; the **scan objective** (`[recipe] scan_objective`, the
40×). The registration objective is **the turret's lowest magnification that has a pixel size in
the profile's `[camera.pixel_size_um]` and a usable kept camera calibration** (young enough, of the
camera's frame, and a field that does not hold a whole well of the chosen plate), whatever its
name: no label names a magnification. With nothing lower, it is the map objective, and the recipe
runs the tools, turns and stops of version 4. An expert may name it with `[recipe]
register_objective` (the override; naming the map objective there keeps version 4's
registration). The turn's line says why: `objective set: 1-Plan Fluor 4x already in place; the
lowest magnification with a usable kept camera calibration (2.739 µm per pixel)`, `...; the map's
objective: 1-Plan Fluor 4x: no camera calibration is kept there`, or `...; the profile's [recipe]
register_objective`.

**What it runs**: Connect; the plate and the wells; the turn to the map objective; a drive to the
first well clicked and your focus and lock there; the map objective's camera calibration, **the
stand's kept one** (`from_kept=true`, checked on the plate), into its own
`calibrations/position-<n>.json` (`not needed` when the plate is registered at the map objective:
the next calibration is that objective's); the turn to the registration objective; its camera
calibration, the kept one, into the run document; the registration from the walls of wells **smc
chooses** from the holder's estimate (far apart, within the stage's travel, `plate-walls` with no
`refs`: [`plate-walls`](../plugins/plate-walls.md#letting-smc-choose-the-wells); the wells
clicked are not its references), at the registration objective, its record naming that objective
and its measured pixel size; **the focus map** (*The focus map at <the 10x>*: the turn back to the
map objective, a drive back to the first well clicked and **the autofocus locked again** there,
since `plate-walls` and the turn switched it off and the recipe engages it at the offset your lock
at the 10× made seen; then the wells clicked scanned at the 10× under the lock, its fields placed
by the 10×'s own calibration, which the page keeps as the map, as it keeps any such scan, with no
cells counted); the turn to the scan objective and **your focus there** (a drive to the first
well clicked, then the question of the stop below: the turn lands the Z up to some 80 µm from the
scan objective's plane of cells, and the check and the shift that follow read the field in the
plane you chose); the scan objective's kept calibration, into its own
`calibrations/position-<n>.json`; **the plate's shift between the map and the scan
objectives** (*The shift between <the 10x> and <the 40x>*, below); **the objects** on the focus
map's own frames (`cells` with the detector `dark-objects`); **the scan objective's fields and
their route** (`route` with the selector `low-mag-survey` at the scan objective, its wall margin
800 µm, the objects' classes as its labels); **the check of the fields** (the tool's *Choice*
screen, [the operator's tool](tool.md#the-choice-of-the-fields): the fields drawn over each well,
and the band along the wall that may be changed and the choice made again); **one list** for
NIS-Elements over every well, from the latest choice, each position moved by the shift. Nothing
is scanned at the scan objective: that is NIS-Elements'
acquisition (m5 §30.12). The steps before the objects give each tool the profile's suggested
values, then the loaded preset's, then the recipe's own, the later winning; the objects and the
fields run with the recipe's pairs only (`own_pairs_only`), so neither a `[suggest]` line nor a
preset changes the detector, the selector or their parameters there. The bench keeps the scan
at the scan objective, with its own buttons, for an expert.

**Its four stops**, each one line on the strip and under it; the activity ends at each, so that
Live, the Z buttons and the map are yours (the fourth is the choice of the fields, below):

1. *Choose the plate, put it on the stage with A1 at the back left and click the wells to scan*:
   the tool's *Plate* screen's plate, the plate on the stage, the wells tapped on the map (all are
   scanned; in a real run they are **not** the registration's wells, which smc chooses). Pressing
   *The plate is on: go on* is also your confirmation of every turn it names: `the recipe then
   turns to <the 10x> and later to <the 40x>, turning between <the 10x> and <the 40x> to measure
   the shift between them`, or, with a lower registration objective, `the recipe then turns to
   <the 10x>, to <the 4x> to register the plate, back to <the 10x> and later to <the 40x>,
   turning between ...` (without the last clause when the profile skips the shift). The choice depends on the plate (a field that holds a whole well is passed
   over): when the plate you choose after this ask would make it an objective the ask did not
   name, the recipe registers at the map objective instead and the turn's line says so (`… is not
   among the turns the first ask named; a new run document asks again`). The turret never turns
   to an objective you did not read.
2. *Focus on the cells in B2 at the 10× with Live and the Z buttons, lock the autofocus there,
   then go on*: **lock it** with the focus screen's *Lock the autofocus* (the drive bar's
   *Autofocus on*, or the stand's own button) once the cells are sharp. The layer engages again
   only at an offset it has seen locked at that objective, so this lock is what the recipe relocks
   at after the registration, and what the focus map is taken under. Live may be going when you
   press *In focus: go on*: the tool ends it and goes on, once a lock you have just asked for
   has come. **Going on without that lock is refused** (m5 §28.13, #1045), before anything is
   written or moved, on the focus screen and on
   the bench's strip: `the autofocus does not read locked: lock the autofocus on the cells in B2
   at <the 10x>, then go on; smc locks it again only where you locked it`, with `the turret
   reads <label>, not <the 10x>` in place of the first clause when the turret is elsewhere, and
   `the stand is not connected` when it is closed, and `the autofocus's lock could not be read
   (the log says why)` when the read fails, which is not a lock that is off. **A lock at the
   lowest offset is refused too** (#1090): *Lock the autofocus* from there switches the
   autofocus on well under the cells, and only the focus knob brings the lock up to them. The
   line says so: `the autofocus is locked at its lowest offset, where smc never locks again:
   turn the focus knob until the cells in B2 are sharp at <the 10x>, then go on`. The question
   stays asked: lock, or turn the knob, then press again. A dry run, and a stand whose
   autofocus holds focus one shot at a time, are not refused here. On 2026-12-09 at the
   Ti2-E an answer with no lock let the map lock from the offset's floor 1.2 mm under the
   cells; the map now only repeats your lock (below).
3. *At <the 40x>, focus up from below to the first sharp plane of cells in B2 with Live and the Z
   buttons, then go on* (version 9, m5 §30.14 D71): the recipe has turned to the scan objective
   and driven to the first well clicked. Focus **from below**: the one wrong plane seen lay above
   the right one. There is **no lock** at the scan objective. The check of its kept camera
   calibration and the shift then run in the plane you chose.

After the third it runs to the fields and stops at the fourth: *Check the 40x fields on each well,
change the band along the wall if needed, then save the list* (the tool's *Choice* screen; *Choose
again* runs the route step alone with the band typed, and a click on *Save the list for
NIS-Elements* answers). Then it writes the list: the strip ends `Run the recipe: done in <m> min,
<n> operator actions: <the list's file>` and the tool's *Done* screen says the same minutes and
actions, then what the list does not carry, with the list as a link: the wells left out of it
and why, the shift when it was not measured, and that it carries no Z (focus at the 40× and
switch the Perfect Focus on in NIS-Elements; [the tool](tool.md#what-the-done-screen-says)).

**The shift between <the 10x> and <the 40x>** (versions 6 and 7, m3 §34): after the focus map and
the 40×'s calibration, `objective-shift` images two wall edges (`+Y` and `-X`) of the first two wells clicked
(one when you clicked one) at both objectives, the turret turning once per edge, and reads each
edge's shift on the texture inside the well that both frames show (the wall's edge looks
different at the two objectives, the texture does not); the walls' two-circle fit is kept
as a record only. The shift is kept in the run document with each well's value and the
frames. Then the step drives back to
the first well clicked, where you focused, with the 40× in place. Wells that disagree by more
than 5 µm, or an edge not found, give **no shift**: the step still ends done, and the list says
it is not corrected (`nis-export`'s `assumed`). The list's positions are found at the 10×
and imaged at the 40×, so each is moved by the shift. A profile with `[recipe]
measure_objective_shift = false` skips it: the step says `not needed: the profile's [recipe]
measure_objective_shift is false, so the list is not corrected for the shift between <the
10x> and <the 40x>`. STOP during it ends the step `stopped`, no object is found, and *Try
again* (after *Resume*) measures afresh.

**A well is left out of the list, never asked of you** (version 7, m5 §30.12 D57, §30.14 D75): a
well the map took no frame in, whose map frames were all taken with the autofocus not locked, where
no object was found, or where the selector kept no field among its objects. When only some of its
frames were taken unlocked, the line adds how many were not read (`; 3 of its 4 <the 10x> frames
were not read: the autofocus was not locked on them`, or `; 1 of its 4 <the 10x> frames was not
read: the autofocus was not locked on it`). The other wells' list is written, the
strip's last line ends `; left out of the list: B3: no object was found on its <the 10x> frames,
so it is not in the list; check on the bench ...`, and the tool's done screen says the same, one
line per well. *The fields* with no usable record of the objects is refused (`the objects found
on this plate cannot be read: start a new plate, and an expert looks at the cells record on the
bench`), and so is a profile with no `scan_objective`. A plate on which the cells stage found **no
object** is refused before `route` runs (`no object was found on the <the 10x> frames of B2 and B3,
so no <the 40x> field can be chosen: start a new plate, after checking on the bench that the wells
hold cells and that the map is in focus`, then `; 3 of the plate's 8 <the 10x> frames were not
read: the autofocus was not locked on them` when some were taken unlocked), and one where objects
were found and the selector kept no field in any well ends with `no <the 40x> field was chosen on
this plate (7 objects on the ... frames of B2 and B3): start a new plate, and an expert chooses the
fields from this plate's run document on the bench; route said: ...` (version 9, D74): *Try
again* would read the same records, so none of these says to press it. The wells they name are the
ones the cells stage counted. A `route` that failed for any other reason (not "no field") keeps
the plate and its map: its words, then `the map is kept: on this tool, ask an expert to look at
this on the bench, then press Try again` (m5 §30.14.7).

**When *The focus map at <the 10x>* fails at its lock** (`autofocus engage: lock the autofocus on
the cells in B2 at <the 10x> by hand, then press Try again; the stand said: the autofocus
engages only at an offset seen locked ...`, or `... the stand said: autofocus did not lock`): the
thing to do comes first and the stand's words after it, so that the run document, which cuts a
long text at its end, keeps it. You did not lock at the second stop, the stand was connected again
since, the offset is at its floor, or the lock did not come. The map's lock **only repeats yours**
(m2 §12.15): it never takes a first lock, so an offset at its floor (`at the offset's floor (0
PFSOffset units), and this engage only repeats a lock ...`) or one never read locked at the 10× is
refused with nothing sent, and Z stays where it is. Focus on the cells in the first well at the 10× (the bench's
*Live*, the tool's *Open the bench*), lock the autofocus by hand, end Live, and press *Try
again*: it drives back to the well and engages again.

**Every click that restarts *The focus map at <the 10x>* turns back and locks again first**
(versions 4 and 5, m5 §28.10, §28.12): the step turns to the map objective (nothing when it is in
place), drives to the first well clicked and engages there before its scan, so nothing
of the lock is left to you after the second stop. After **STOP in the map's scan** (the autofocus
is then off), a click before *Resume* stops at the drive with `Go to failed: the microscope was
stopped; press Resume to continue`; press *Resume* (the tool shows it beside STOP), then *Try
again*: it locks again in the first well and continues the scan where it stopped. When the turret
no longer reads the 10× (you turned it to look), the lock is refused before anything drives Z
(`autofocus engage: the turret reads <the 40x>, not <the 10x>: turn it back to <the 10x>, then
press Try again`). After **a map that was not kept**, the step
says why and what the next click does: `the scan at <the 10x> took no frame with the autofocus
locked, so it is no focus map; press Try again to lock the autofocus in B2 and scan the wells
again`, or `the scan at <the 10x> could not be kept as run.focus-map.json: close any program that
holds that file open; press Try again ...`. Do that and press: the wells are scanned again (a
new scan, not the one that was not kept). When the scan's line said that the whole copy is in a
temporary file and you renamed it to `run.focus-map.json`, the next click takes that copy and
scans nothing.

**A failure names its next action** in the tool's own words (`Run the recipe stopped at The
camera at <the 40x>: ... an expert runs camera-calibration there, on a field with cells; on this
tool, ask an expert to do that on the bench, then press Try again`, the step's words for the three
checks of a kept calibration when the check itself refused, m5 §30.14 D72, D112; the action's own
line in the timeline keeps the plugin's words alone; a halted stand, which says press *Resume*, a
folder that cannot be made, a camera's fault or a record of another objective keep their own words
in both lines): do what it says, then press *Try again*. It goes on **from that step**, never asks again
what was answered, never runs again a tool the step already ran to a usable result (but the map's
scan and the registration objective's calibration, when the step's own check refused what they
made, run again), and
continues a stopped scan rather than starting it afresh. STOP stops it before its next action (`Run the
recipe stopped before <action>: STOP was pressed`); *Resume*, then *Try again*, goes on.
Another activity refuses the click (`snap is running`): end it first; Live is the exception at a
focus question, where the tool ends it for you. A plate needs a new run document: on
one whose recipe is done, the click says so (`start a new plate on the operator's tool`) and
writes nothing, and the tool's **done screen** has the button that makes it, *Start a new plate*
(the bench has none): it makes `plate-<date>-<n>/run.json` beside the last plate's, with the stand
held, and this page draws the new document's header and checklist at its next tick, with no
reload; on one that holds a stopped scan
the recipe would put out of date before it reaches it (a scan of the bench), the click says so as
*Run all that are left* does, and runs nothing: continue it or start it again on the Scan screen,
or start the recipe on a new run document. A run document another program holds for a moment
ends the click with its words (`Run the recipe: run document: ...`); press again.

**What it needs**: the profile's `[recipe]` with `map_objective` and `scan_objective` (the
turret's labels; the Ti2-E's are its 10× and 40×; a profile written before version 5 names
`register_objective` and `scan_objective`, and its map objective is then its `register_objective`),
the profile's `[holder] plate_centre_xy_um`, and **a kept camera calibration at the map and the
scan objectives**, made by an expert on the bench (*Calibrate the camera* on a field with cells,
at each objective: a measurement that succeeds is kept on the stand's PC). A missing, too old or
failed one stops the recipe at that step and says so.

**Before a lower objective registers a plate** (m5 §28.12 D35), a stand needs: (1) **a kept camera
calibration there** (`smc run camera-calibration` at that objective, on a field with cells or
texture an expert chooses): the recipe waits for this one, and without it registers at the map
objective; (2) **its pixel size** in `[camera.pixel_size_um]` (the Ti2-E has its 4×'s, 2.739 µm);
(3) **its condenser position** in `[condenser] for_objective`, read at the stand (the Ti2-E names
none for the 4×, so a turn there leaves the condenser at the 10×'s); (4) **its offsets to the map
and the scan objectives** (`objective-offsets`): without them the map's and the scan's positions
are the registration's, said in `assumed`; (5) the autofocus is not used there: the walls are
imaged at the plane the turn carries from your focus at the map objective, and whether they are
found there is measured at the stand.

**In a dry run** it does what a dry run can: it turns no turret, so it registers at the map
objective (`a dry run registers at the map's objective: it turns no turret`), the calibrations are
the kept ones, unchecked, the registration is computed from the wells clicked at the holder's estimates (`plate-registration`: a
dry run measures no wall, so it chooses nothing), the lock is the commanded one, and the focus
map's scan walks the fields and takes no frame, so no map is kept. It ends there: `Run the recipe:
a dry run ends after the focus map: it takes no frame, so the map, the shift to <the 40x>, the
objects, the <the 40x> fields and the list need the stand`.

**A run document of an older version** (a recipe started before version 9) is refused: `this run
document holds the timeline of plate-to-nis v8`. Finish it on the bench, or start the recipe on a
new run document.

**Its timeline** is in the run document (`recipe`: each step's and action's start and end, each
ask and answer, stamped in UTC). What a hardware session reports against the budget (20 min from
the plate on the stage to the list in NIS, 15 the aim) is printed by:

```text
python scripts/dev/recipe_times.py <run.json>
```

one row per step (its minutes, its recovery, the operator's minutes in it, how each pass ended),
then the total with the count of asks answered, then a `wall:` line. The recovery is the time
from a pass that ended `failed`, `stopped` or `refused` to the next start of a step (the same
step's, in every timeline the recipe writes): the wait for the click that runs it again, an
ask and its answer included. The `wall:`
line is the run from its first stamp to its last and adds up: the steps' minutes, the
recoveries, and what is in neither (the seconds between two steps, a pass that never ended).
The count is of the asks answered, the only operator action the run document holds: the page's
own jogs, Live starts and *Autofocus on* are in its console log, which has no time on any
line, and the line says so. Under the row of the focus map (`map`, the 10×
scan), and of the scan (the 40×) in a document of version 6 or older, it also prints where that
scan's time went, one line: the
time of a field and its four parts ([`scan`](../plugins/scan.md#where-each-fields-time-goes)),
read from the run document and from the focus map the page kept beside it. A scan that recorded
no timing (a dry run, an older run document) has no line, and what cannot be read is said on
stderr.

**Not verified yet**: the recipe at the Ti2-E, the baseline (one whole well at the 40×, from the
plate on the stage to the list loaded in NIS, `recipe_times.py` on its run document), and the
button and its line in a browser over RDP; for version 2, the lock at the 10× stop and its
`Engage` after `plate-walls`, the map's minutes per well, the anchors' spread with the default
`focus_range_um` of 10 µm, and the second well's frames in focus; for version 3, at a sparse well
at the 40×, the question, the drive to the well, your focus there and the well's frames in focus.

### The expert view and the map

**The expert view.** The *Expert view* switch replaces the step panel's contents with
everything the page had before the steps: the preset, the next step, *Plate*, *Plate lies*,
*Wells*, and an accordion of **every** tool, the ones no step holds included (`goto-well`,
`plate-walls`, `plate-finding`, `plate-orientation`), then the run document and its
checklist. The strip, the step bar, the map, the image and the drive bar stay. A click on
a step turns the switch off and shows that step; turning it off shows the step you left. A
value widget (the *Wells* box, a tool's field) is **one** widget listed on every screen that
shows it, so what you typed on one is there on the other.

**Per browser tab.** The step shown and the switch belong to the tab: two tabs may show two
screens, and what each draws (the ticks, the lines, the map) is the server's.

**The map**. The plate as you face it, wells as circles (96-well and below) or squares
(384 and 1536), turned by the plate's rotation. **When the stand's profile says which side is
its back and which your right** (`[holder] back` and `right`), the top of the map is the back
of the stand and its right is your right: a plate that lies with A1 at the back left has A1 at
the top left of the map, on every stand (m5 §26 D1). The map's data stay in stage µm and only
its two axes are drawn backwards where the stand needs it (on the Ti2-E both, so the stage's
numbers on the axes run right to left and top to bottom), so a click on the map is a click at
that stage position. Without the sides, or with the back on the stage's X axis and the right
on Y, the map keeps the stage's axes (X right, Y up) and a note under *Plate lies* says so.
**It is framed on what the
screen is about** (m5 §17.12 D16): on the Stand and Plate screens and in the expert view, the
plate with a pitch of margin all round; on the Wells, Scan and Results screens, **the plan's
wells** with a pitch of margin (the plate when there is no plan, or none of its wells is on
this plate). One invisible layer, the frame, is the only thing the map's ranges follow, so a
change of screen reframes the map and keeps its aspect; a zoom or a pan of your own stops it
following until the toolbar's **Reset**. The *Density of* select is above the map only when a
density exists. **Its title says how the
plate was placed**, in one of four ways, because a well name read off the map is trusted:

- `96-well: the registered plate, A1 at the back left`: A1 and the rotation come from a
  registration that measured them (`plate-registration`, `plate-walls`, a lattice fit), and
  the title names the corner A1 is at in the stand's words (in stage terms, `A1 at stage -X
  +Y`, on a stand whose profile does not say its sides). The corner depends on the stand and
  on *Plate lies*: `A1 at the back left` here is the choice of that name, on every stand.
- `96-well: placed from one well (B3), not registered: the rotation is taken from the
  declared orientation, A1 at the back left, not measured`: a registration from one well only
  (a *seed*): A1 is where that well says, the plate lies the way *Plate lies* said, and
  nothing checked it.
- `24-well: estimated from the stand's holder, not registered: centred at stage (400, -325)
  µm, declared A1 at the back left`: no plate is registered (or the
  registered one is not the plate you chose), and the stand's profile says where its holder
  puts a plate ([`[holder]`](../../profiles/README.md#holder-where-the-holder-puts-a-plate)).
  The plate is drawn there, **an estimate good to a few hundred µm**: a plate put back moved
  by 285 µm on the Ti2-E. Which way round it lies is what *Plate lies* says, and the title
  says the corner you declared (`declared`: nothing measured it): compare the A1 of the map
  with the A1 printed on the plate (see *Which way the plate lies*, below). On a stand whose
  sides the profile does not name the map is the stage's drawing, and the title says its own
  corner instead: `declared not turned, A1 at the top left of this map`.
- `96-well: not registered, and this stand does not say where its plate lies: A1 is drawn at
  stage (0, 0), so the cross shows the stage and not a well`: the stand's profile has no
  `[holder]`, so the wells are drawn from the origin and name nothing about the stage.

**At a stand whose XY restarts at each power-on** (the Zeiss, `[holder] xy_restarts_at_power_on`) three
titles differ, and two of these maps draw **no cross** and name no well under the stage:

- `24-well: estimated from the well shown, not registered: ...` where the time-lapse recipe found the
  plate from a well on this connection: the drive, its row and the records say `the well shown` too;
- `24-well: not registered, and this stand's XY restarts at each power-on: nothing says where the plate
  is, so the stage is not shown on it`;
- `24-well: registered before the stand was connected again, A1 at the back left: it may have been
  switched off since, so the stage is not shown on it`: *Go to* is refused on it until the plate is
  registered again.

**The estimate is drawn, and only a drive acts on it.** It fills no slot of the run document,
no tool reads it, and a capture never takes its well from the cross (*Capture centre of B3*
records the well you clicked). A **drive click on an estimated map** runs `goto-well` to the
well's **centre** where the holder puts the page's plate, turned as *Plate lies* says; beside
the *Drive* toggle the page says `going to B3: the holder's estimate, not registered; centre
it by eye` (`going to B3: estimated from the well shown, ...` where the recipe found the plate), then
the run's end, whose first `assumed` line is `target estimated from the stand's holder, not
registered: ...` (or `from the well shown`). Centre the well by eye before you capture it. What the
page refuses before anything moves, beside the toggle too:

- on an *unplaced* map (no `[holder]`): `the plate is not registered, and this stand's
  profile does not say where its holder puts a plate ([holder] plate_centre_xy_um): register
  the plate, or drive with the arrows`;
- on the 96-well placeholder nothing named: `choose the plate on the stage first: ...`;
- a wall (*Drive to* other than `centre`): `a wall is reached through a registered plate: go
  to the centre, and register the plate`.

The line beside the toggle is the same in every tab, and *Refresh* clears it.

**The stand's sides and A1.** When the profile says which stage direction is the back of
the stand and which the operator's right (`[holder] back`, `right`:
[profiles](../../profiles/README.md#back-right-the-sides-of-the-stand)), the map labels
its four sides around the wells: *back of the stand*, *front of the stand*, *operator's
left*, *operator's right*, half a well's pitch outside them, inside the frame, the left and
the right one **turned 90° along the plate's sides** (the left one reads upwards, the right
one downwards). The map is drawn as you face the stand, so the back is at the top and the
operator's left on the left, on the Ti2-E as on a stand whose back is +Y; on a stand whose
back is on the stage's X axis the map keeps the stage's axes, and each label is at the side
it names. Without the sides there are no side labels. **A1 is always labelled, bold**,
on every plate: it is the one name you check against the plate.

Names are drawn up to 96 wells. The selection has a thick blue
outline; the cells' **density** colours the wells (grey where unknown, a well with no
frame is unknown, not zero), for the label chosen under *Density of*. The **route** is
a red line with its stops.

**The marks.** The objects marked on the operator's tool (*The marks* of
[the tool's page](tool.md#the-marks), a recipe that asks for marks) are **dark blue dots ringed
in white**, every well's at once, at their stage positions: the map's flips turn them with the
wells. They are the run document's `marks`, so the bench draws the ones any tab placed, at its
next tick. The bench places, removes and drives to none: that is the tool's marks screen.

**The cross.** The stage is a black cross, with the well it is over written beside it, on a
white ground, and **on the side away from the frame's nearer edge** (left of the cross beside the
right edge, below it beside the top), so that `over A12` is not cut:
`over B3` on a registered map, `over B3 (estimated)` on an estimated one, `over B3
(rotation assumed)` on a seed's, and nothing between wells, on a map the stand does not place,
or with the stand closed. **While Live runs the cross follows the frames**, ten times a
second: each frame carries the stage's position, read right after its snap, so the cross
costs no read of the stage. **Otherwise it follows the page's tick, once a second** (after a
drive, at rest): a snap never moves it, since its frame is old by the time it is drawn. When
Live ends the cross is drawn from the stage again within a second.

**Which way the plate lies.** A plate goes into its holder one of two ways round, and the
page cannot see which. **Say it in *Plate lies***, next to *Plate*: `A1 at the back left` or
`A1 at the front right` (the corner A1 is at, on every stand whose profile says its sides;
the usual pose, with A1 at the back left, is first, and **the page starts on it**: on the
Ti2-E it is the plate turned 180° in the stage's terms, which the page no longer says). On a
stand whose profile does not say them the choices are in stage terms, `Not turned: A1 at
stage -X +Y` and `Turned 180°: A1 at stage +X -Y`, with a note under the menu that the
map is then the stage's drawing. Every plate tool is given the choice (`orientation=` of
`plate-registration`, `plate-walls`, `plate-finding` and `plate-orientation`); no tool's form
offers it a second time. The next plate chosen keeps it: it is likely put down the same way.

**Check it with the cross.** Look at where the objective really is on the plate (the well
under it, or A1 printed at a corner) and compare it with the cross on the map and its label.
If they disagree, the plate lies the other way: switch *Plate lies*.

- **On a registered plate the switch renames the wells, and measures nothing.** It runs
  `plate-orientation` (its outcome is on the strip, as any tool's; `smc run
  plate-orientation --param orientation=turned-180` is the same from a terminal): within a
  second the cross stays where it is and its label changes, `over B3` to `over C4` on a
  24-well, because a plate turned 180° lands on itself and only its names move. No stage
  moves and no fit is run again. The tools after it (`scan-plan` and on) read the plate
  again: their results are stale, since their wells changed names.
- **The captures follow; the selection keeps its names.** The centres and walls you captured
  are positions, so they are renamed (B3's centre becomes C4's), and the well the capture
  buttons named is cleared. A selection is the printed wells you chose (B3 is the B3 written
  on the plate), so it keeps its names, which now lie elsewhere; the strip says so once.
- **On an estimate** the switch turns the drawn plate about the holder's centre, at once;
  nothing is run or written.
- **It never** moves the stage, turns the plate by 90°, or warns that the cross and the
  plate disagree: only you see the plate. A switch while a tool runs, or with the stand
  closed, is refused and says why.

**The scan plan on the map.** Once `scan-plan` has run and its result is usable, the map
draws **one orange rectangle for each field of the plan**: the field of view wide and
high (the footprint's bounding box in stage axes, so a camera turned by another angle
than 0° or 90° shows a box larger than its frame), centred on the field. They are the
plan's own wells, whatever the *Wells* box says now: the plan is what `scan` will do, and
a selection changed since has not changed it. The title ends with the count, `; scan plan:
72 fields in 2 wells`. The route is drawn over the fields; no field of the plan is hoverable,
labelled or joined to the next (the plan's order is on the card, in the order of its wells).
**The route's stops are hoverable** (m5 §21): the hover on a stop's circle says its name and
its visit number, `A1_r002 (visit 3)`, then `, score 0.823` when the selector gave one and
`; density_per_mm2 41.2, nn_median_um 35` for its measures (at most six, then `, +N more`). The
default selector gives neither, so its stops say the name and the visit.
**A plan that is not usable draws nothing**, as the density does not: stale (the plate or
the timings were produced again since: the checklist says so and the card is marked),
made on another stand, or a dry run's on a page that is not one. **A plan of more than
5000 fields draws nothing**, not a first part of it (a first part would pass for all of
it), and the title says so: `; scan plan: 20000 fields in 1536 wells, too many to draw
(over 5000)`. The bound keeps what the page sends the browser at about 165 kB at each
redraw; the card still says the count. The fields a scan has a frame for are drawn **green
over the orange** ones, within the same bound (see *The Wells and Scan screens*).

**Which plate.** The page starts on the plate the run document names: the plate of the
latest `plate-registration` or `plate-walls` record, whatever its status (the one you
were working on). Without one, the profile's `[sample]` names it (the stand's camera
images that plate). With neither, the *Plate* select shows `96-well` as a
**placeholder**: nothing said it is on the stage, and a registration run on a 96-well
map of a 24-well plate puts A1 two pitches wrong, with no residual to say so. So the
page says it, under the select:

```text
Which plate is on the stage? 96-well is only a placeholder: choose the plate, or press the button if it is a 96-well.
```

and offers a button, `The plate is a 96-well`, that confirms it (it clears nothing: the
captures you made are kept). Choosing a plate in the select confirms it too. Until then
**a tool that takes the plate does not run**: `plate-registration` is disabled with
`choose the plate on the stage first: the page shows a 96-well placeholder` beside its
button, the next step says the same, and the controller refuses the run with that
sentence if a click gets through. Captures stay allowed: a capture is a stage read.

**Choosing wells.** Click a well to select it, and again to unselect it. Or type a
range in *Wells*: `A1:D6`, `B2-B5`, `C*` (a row), `*3` (a column), `all`. The selection
becomes `scan-plan`'s `wells`, in the order you chose them. A click moves nothing.

**The well the captures act on** is the one you last **selected** by a click, or drove
to. Unselecting it (a click on it again) drops it, so do a typed range or a preset's
wells that do not hold it; unselecting some other well leaves it alone. The capture
buttons name it (see *Calibrating the plate*), so the map and the buttons never disagree
about which well a capture is for.

The *Wells* box **follows the selection**: a click on a well writes the selected wells in
it (`B2,B3`), and so does a plate chosen, a selection another tab made, or a run
document read at the start. A range you typed **stays as you typed it** (`A1:D6` stays
`A1:D6`) until something else changes the selection. **Emptying the box clears the
selection** (no wells), and the next click is written in it again; a text that names
no well (`Z99`) is refused with the reason, and the old selection stays.

**Driving to a well.** Switch **Drive** on (the header's drive line then says `DRIVE: the next
click on a well moves the stage there`; the line is always there, empty while Drive is off,
so that arming it does not move the map under your pointer) and click a well: `goto-well` runs for it, at
its centre or at the wall chosen under **Drive to (wall as on the image)**: the wall is
named as the image shows it (`left`, `right`, `top`, `bottom`), the page maps it to the
stage's direction with the latest usable `camera-calibration`, and `goto-well` runs with
that (`side=+X` for the image's left on the Ti2-E at 10x). With no calibration it
refuses a wall and says to run it (`walls are named on the image, and no camera
calibration says which stage side that is: run camera-calibration (Set up), then try
again`); the centre needs none. Drive is **one click**: the toggle
goes back to select after it, even if the click found no well or was refused; a click on no
well says so on the drive line (`No well was under that click, so nothing moved. Drive is off
again.`). The page
**refuses** to drive on a map of another plate than the registered one (it would send
the stage to the same-named well of the other plate): choose the registered plate, or
calibrate the one you chose.

**Snap and the image.** **Snap** takes one frame from the camera and draws it, beside the
map, within a second. The title is the frame's
own summary, as `smc snap` prints it (`512x512 uint16, exposure 10 ms, min 706, max
5846`); before the first frame it says `no frame yet`. The frame is kept as the camera
gave it, **never rescaled**, and a snap writes nothing: not a file, not the run
document (`smc snap --out` writes a TIFF). What is drawn is a copy for the screen: 8-bit
grey, stretched between the 0.5 and 99.5 percentiles of the frame, so a hot pixel does
not decide the contrast; a **flat** frame is shown against the camera's range instead, so
a saturated frame is white and a dark one black and not a stretched grey. The image has
**no axes**: it takes the whole of its box, with the toolbar's pan, wheel zoom, box zoom, reset
and save, and **a scale bar** at the bottom right that follows the zoom, in a box that is
translucent (60 % opaque), so that a cell behind it shows through. The view is drawn in
**micrometres** when the camera knows its pixel size, so the bar reads a length; when it does
not (the demo's camera, a plugin's frame) the view is in the camera's pixels, there is **no
scale bar**, and the title ends with `; no scale bar: pixel size unknown`. A frame of **Live**
larger than 1024 px on a side is shown at every n-th pixel (n = 2 for a 1412 px camera); a
**snap** is shown up to 2048 px, so a zoom into it shows the camera's own pixels. The extent
drawn is the camera's in both. **Enlarge**, on the image's bar, puts the image and the drive bar
over the whole window, so the arrows, Z and the light work while you look; the strip is under
it, so the bar has a **STOP of its own**, the same as the strip's. **Reduce** (the same button)
gives the page back as it was; the choice is the tab's, and a snap or a tick never changes it.
No key closes it. The image view is a component of its own, which a notebook shows too
([views in a notebook](views-in-a-notebook.md)). The frame is the same for every tab of the server: a
frame snapped in one tab is drawn by the others the next time they look for a new
frame, every 0.1 s. Snap is disabled with
`this stand has no Camera` when the stand has none, and, as every Run button, while
something else is going: a snap is one activity like a run, so only one runs at a time
(`snap is running`, `<plugin> is running`), and STOP during a snap says `snap told to
stop; ...` and halts the stand. A frame the page cannot show (not 2-D `uint8` or
`uint16`) is an outcome under the strip and is not kept.

**Smoothing** (the select after *Live* on the image's bar, and on the enlarged bar too; m5 §24.4,
issue #679). Live's frames differ by the camera's noise, and a screen that shows them as they come
shows pixels changing for ever. **Smoothing: 2 frames**, **4 frames** or **8 frames** shows the **mean of
the last 2, 4 or 8 frames of the same Live** instead, and the title says it: `<the frame's summary>;
mean of 4 frames` (fewer while the mean fills up: a mean of one frame is the frame, and says
nothing). It is **off** by default, **each tab's own** (another tab's choice changes nothing here),
and the mean is of the frames this tab drew, so a tab on a slow link averages fewer and says how
many. It **starts again** at each *Live* and **after every move you make from the page while Live
runs** (an arrow, Z, the objective, the light, the autofocus), so that a move is shown sharp at
once and never as a blur of where the stage was; it starts again after an action that failed too.
A **snap**, and a frame a **scan** or another tool hands the page, are shown **alone**. **It
changes what the screen shows, never what a snap, a scan or a tool reads or saves**: the frame the
page keeps, which every tool reads, is the camera's own, and the mean is made for the screen
and thrown away. Two things to know. A **focus you turn by hand at the stand is not seen by the
page**, so the mean keeps showing the frames from before the turn for up to its length: **turn
smoothing off to focus by hand**. And after an objective change or an autofocus lock the stage may
still be settling when the first frames of the new series come, so the mean blends them for up to
its length: at about 6 frames a second on the Ti2-E, 8 frames are about a second and a half of the
past, and *off* is the remedy. The mean is 5 ms at 1200 x 1200 and 14 ms at 2048 x 2048 (measured on
a laptop), once for each frame a tab draws.

**A frame that carries no light says so**, **under the image** and above the drive bar (m5 §17.12
D22, #457; the line moved there in m5 §24.4: it takes no height while it is empty and wraps at the
image's width): `The frame is dark: is the light on, and the light path on the camera?` when the
frame's 1st to 99th
percentile spans fewer counts than the camera's dark floor (`smc.plugins.frame_signal`, the
calibration's own measure: 50 counts at 16 bits, scaled with the depth, and a sparse field of a few
beads still counts as light), and `The frame is saturated: lower the exposure.` when at least **one
percent of the pixels sit at the camera's full scale**. That fraction is **an assumption**, not
measured on a stand (`SATURATED_FRACTION`), and a stand's own frames will decide it. Saturated is
asked first: a frame at full scale everywhere spans no counts, and the light path is not its
remedy. The test runs **once for each new frame** (4.5 ms at 512 x 512, 16.5 ms at the Prime
95B's 1200 x 1200, on every other row and column past 1600 x 1600), never at a tick. A frame a
plugin handed the page (a scan's) has no bit depth, and is not judged.

**Live** (beside Snap). **Live** takes frames from the camera one after the
other, **at most 10 a second**, and the page draws each new frame: the frame number is
what it compares, every 0.1 s, so it draws nothing when there is nothing new. The
button then says **End live**. While live goes the line under the strip reads
`live: <n> frames`. A camera slower than 10 frames a second runs at its own rate. Live
is **one activity**, like a run: **Snap and every Run button are disabled** and say `live is
running`; **a click on the map in drive mode is refused** too, with the text that says what to
press (since #627): `live is running, so the stage did not move: press End live, switch Drive
on and click the well again. The arrows work during Live.` The click spends Drive, as every
click does, which is why the text says to switch it on again; the arrows (the Drive pad) do
work during Live, and the Plate screen's *Go to* is disabled during Live and says so above
its rows. The page does not drive to a well under Live: that would run `goto-well` between
two frames, and a decision of its own (m5 §23 D7). Live is never ended
for them: end it with **End live**, which ends only the live view and **does not halt
the stand** (it says `live ended: <n> frames in <s> s`). A click does what the button
says, so a button that is a second out of date does not do the opposite: a stale
*Live* in a second tab says `live is running` and leaves the first tab's live going, and
a stale *End live* after a camera fault, with no live running, ends nothing and starts no
new live (if another tab has started a live since, it ends that one: live belongs to the
page, not to a tab). **STOP**
ends it **and halts the stand**, as it halts a run (`live told to stop; stopped: the
stand is halted (Resume clears the halt)`). A frame that is not 2-D `uint8` or `uint16`, or that fails
because the stand refuses (halted, a stage still moving, the camera held by a call that hangs), ends
live with `live ended after <n> frames: <why>`, and the last good frame stays. **A snap that fails
because the camera's device faults** (the Ti2-E's lamp error -9, five times in two minutes in session 8)
is tried again, up to three times in a row and half a second apart (both figures are assumed, not
measured): the line under the strip reads `live: <n> frames; the camera failed, trying again (1 of 3)`,
the log has one WARNING per failed snap with the fault's text, and live goes on at the next good
frame. The fourth failure in a row ends it with `live ended after <n> frames: <why> (the snap failed 4
times in a row)`. STOP and *End live* end the wait at once. Live is
disabled with `this stand has no Camera` when the stand has none, and while another
activity goes. **A closed or reloaded tab does not end live**: the page belongs to the
server, so a live view with no tab open keeps the camera taking frames until STOP,
*End live* from a tab, or Ctrl-C of the command. A live view writes nothing to disk and
nothing to the run document. Every frame is sent to every open tab, up to 10 a second.
The **Drive** controls stay usable while live goes (below).

**Next step** (the right-hand column, under the [Preset](#presets) region and above
Drive). The tool the run document needs next, and the values to run it with, so that a
newcomer needs no manual.
It is the first slot of the checklist that is not optional and not usable
(`camera-calibration` and `timings` are never a next step), and its tool is the first
registered one that fills the slot. The region says:

- the tool's name, and why it is next: `the run document has no scan-plan yet`, or the
  checklist's own reason when the slot is there and not usable (`... ended failed; run it
  again`, `... read its inputs from an earlier run; ...`);
- where each value comes from, a line each: the wells **selected on the map**; the
  centres and walls **captured on this page**; the centres of the profile's `[sample]`
  (see below); or what the profile **suggests** for the tool (`coverage=0.4: suggested by
  the profile demo-sample: ...`, from its [`[suggest]`](../../profiles/README.md#suggest-what-the-stand-suggests-for-a-run) table);
- `or <name>: ...` for each other registered tool that fills the same slot (on the plate,
  `plate-registration` and `plate-finding`, or `plate-walls` and `plate-finding`);
- on the plate, **`plate-walls` is the step when you took its path**, and
  `plate-registration` otherwise. All of these hold: the plate is chosen, the page is
  not a dry run, the plate's wells are round (`plate-walls` fits circles and refuses the
  square wells of a 384- or 1536-well plate), the stand can image (an `XYStage` and a
  `Camera`; a closed stand is drawn for the stand you are about to open), **no wall is
  captured** (touching walls is `plate-registration`'s own path) and **2 to 6 centres**
  are captured. Its line says
  `plate, refs: the 2 centres of B3, D5 captured on this page; plate-walls images each
  well's four walls around its centre and moves the stage in X and Y only`. Until
  `camera-calibration` has been run, its button is disabled and says why (see
  *Registering the plate from images*). Both tools keep their sections and their Run
  buttons;
- `command: smc run ...`, the command that makes the same call, with the profile, the
  run document's absolute path and `--dry-run` when it is one. It is quoted for a POSIX
  shell, and a page served on Windows says so under it (`that line is quoted for a POSIX
  shell (bash, zsh); PowerShell and cmd.exe read quotes differently: press the button,
  which makes the same call`); what the two Windows shells do with it is **not
  verified**. The run document's record of the run is the reference, whichever shell
  reads the line;
- a button, **Run \<tool\>**, which runs **exactly the values the step shows** (never the
  tool's form, and never a step computed at the click), and a line in the warning colour
  when it cannot: `the stand is not connected`, a checkpoint to continue, the wells to
  choose (`select the wells to scan: click them on the map, or type a range in Wells`), or
  how to capture the plate (`centre a well under the objective ...`) on a stand with no
  sample. Nothing moves without that click, and the page never runs a tool by itself or
  chains two;
- on a page served with **`--dry-run`**, the step **stops at `scan`** (and at a tool that
  reads a `scan` that was a dry run) and says why: a dry run walks the fields and takes
  no frame, so `cells` and what follows have nothing to read, and a run that is not a
  dry run refuses what a dry run made. The tools' own Run buttons stay, and so does a
  dry-run `scan` to see the walk; a `scan` made in a terminal without `--dry-run` is
  read as it is.

**The plate from the profile.** On a stand whose profile has a `[sample]` (`demo-sample`),
with nothing captured on the page, the plate step registers the plate in one click from
the sample's own geometry: `plate-registration` with the centres of three wells (A1, A12
and H1 on 96 wells). The step says `... this stand's plate is synthetic, so they are known,
not measured`: the same fit as a real one, from positions nobody measured, and the
registration's card ends with the same line once it has run (it reads `method:
references`, `residual_um: 0`, and the plugin cannot tell). A capture made on the page
wins over it, and its card says nothing of the kind: it is measured. When the workflow is done the step lists what it wrote: every
file and folder a result names, by absolute path.

**Drive** (the right-hand column, below the next step). Each control is the call of a
command, so each has its command-line twin:

| Control | Command |
| --- | --- |
| the pad `↑` `←` `→` `↓` | `smc stage jog DX DY` |
| `Z +`, `Z −` | `smc z jog DZ` |
| **Autofocus on**, **Autofocus off** | `smc autofocus engage`, `smc autofocus disengage` |
| **Change objective**, then **Turn the turret** | `smc objective set LABEL --confirm` |
| **Set condenser** (a stand with a condenser) | `smc condenser set LABEL` |
| **Light on**, **Light off** | `smc light on`, `smc light off` |

**On a stand whose autofocus holds focus one shot at a time** (Definite Focus 2 on the Zeiss
Observer 7: `Autofocus.can_engage()` is `False`), there is nothing to switch on: **Autofocus
on** is disabled, and the note under the controls says `autofocus: the autofocus holds focus
one shot at a time, so there is nothing to switch on`. A click that reaches the page all the
same is refused with that text and starts nothing (`smc autofocus engage` exits 1 and adds
what to use instead: `smc z move`, or by hand). The page holds the stand, so a refusal it
shows names its own controls instead of a command: `focus with the Z buttons, or by hand`;
for a scan refused by that periodic mode, `press Autofocus off on the bench`; and for an
absolute Z refused while the frame of Z is in doubt, `Jogs with the Z buttons stay
allowed`. **Autofocus off** stays available: it
switches off a periodic mode that another program switched on. The strip's `autofocus` field
may then read `autofocus locked` (that mode is on), which is no lock to keep: the notes that
advise locking the autofocus again (after *Measure the time*, and before a scan that wants a
lock) are not drawn.

The pad is in the **stage's axes**, not the map's (m5 §26 D7): `→` jogs `+step` in
X, `↑` `+step` in Y. On a stand whose map is drawn as you face it (the Ti2-E: back -Y,
operator's right -X) `↑` is `+Y`, towards the front, so the **cross goes down the map** while
the 10x image moves up: the cross goes against the arrow because the stage moves and the
field goes the other way, the microscope standard, and the map now agrees with the image and
the plate. The arrows stay so (it is the stage that moves, so the image is
normally inverted, and microscopy's standards are kept). **Which way the *image* moves**
depends on how the camera is turned on the stand, and the note under the pad says it from
the latest usable `camera-calibration`: `On the image, ↑ moves it up, → moves it right; ↓
and ← the opposite.` (the Ti2-E at 10x; an upright camera reads `↑ moves it down, →
moves it left`). With no calibration it says `Which way the image moves for an arrow is
not known: run camera-calibration (Set up).`, and for a camera more than 5° from a quarter
turn it gives the reason. The note disables nothing. The step is chosen under **XY step** (1, 10,
100 or 1000 µm; 100 at the start) and **Z step** (0.5, 1, 5, 10 or 50 µm; 1 at the
start); only the steps up to the profile's jog limits (`[safety] max_jog_um` and
`max_z_jog_um`) are offered. **A jog is one click**: there is no repeat while a button is
held, and no typed distance. With the autofocus locked, `Z +` and `Z −` suspend it and
lock it again after the move (the layer's interlock); on a stand whose autofocus drives Z
to its offset when it engages (the Ti2-E's PFS), that relock may bring Z back to the
offset's plane, so **focus by hand with the autofocus off** there.

**A jog that may leave a well switches the autofocus off first** (m5 §6.6). PFS locked
in one well follows its reference over the wall into the next, whose plane lay at least
104 µm away at the 40x (Ti2-E session 3). So with the autofocus on (locked or searching), the page reads
where the stage is just before the jog: when the map places the plate and both the
start and the end of the jog lie 500 µm or more inside the same well, PFS **stays on**,
so you can look around one well under lock. Any other jog switches it off first, and
the outcome says why, before the jog's own text: `stage jog: the autofocus was switched
off before the move (it leaves C4), so that no lock crosses a well's wall: engage it
again here; XY (…) µm`. The reasons are `it leaves <well>`, `it does not start 500 µm
inside a well` (on the plastic, or near a wall) and `the map does not place the plate`
(no `[holder]` and no registration, the placeholder plate, or a run document that
cannot be read). Engage it again in the new well with **Autofocus on**. A switch-off or
a read that fails, or an autofocus that still reads on after it, **moves nothing**, and
the outcome says to switch it off at the stand. With the autofocus off, and in a dry
run, a jog is made as before. A drive click on the map is a `goto-well`, which switches
an engaged autofocus off before every move ([`goto-well`](../plugins/plate-registration.md#the-autofocus-is-switched-off-before-the-move)).

**The objective needs a confirmation.** Choose it, press **Change objective**: the page
asks `Turn the turret to '<label>'? A turn can drive an objective into a loaded plate:
check that the stage is clear. The autofocus is switched off and not engaged again.`
Only **Turn the turret** turns it; **Cancel**, another choice, or a run starting in
any tab takes the question back. An empty turret position is offered as `(no label)`.
The choice **follows the turret until the page has read the objective in place once**
(a first read that fails is tried again on the next tick), and is yours after that: the
page never changes it again, and the strip says which objective is in place. A turret
whose positions could not be read at first (`objective: its positions could not be
read`) is read again on every tick until they are offered, and the failure is logged
once, not once a tick.

**On a stand whose profile names a condenser position for the objective** (`[condenser]
for_objective`), the confirmation adds a sentence after a space, `The condenser is then set to
'<position>'.`, because the turn also turns the condenser, after the turret (m2 §14.2 D3, m5
§31 D9). A stand with no condenser, a profile that names no position for that objective and a
stand that is closed give today's text, unchanged.

**The condenser has a row of its own** in the drive bar, under the objective's question: a
select of the condenser's positions (`Condenser`; an empty position is `(no label)`) and
**Set condenser** (m5 §31 D2, D8). **Pick, then press**: the select sets nothing by itself, and
there is no confirmation, since a condenser turn drives nothing towards the sample. The select
shows where the condenser is and **follows it only when the reading changes** (an objective turn
that set it, a hand turn, another tab's press); your pick stays until then, and a pick the stand
did not honour stays while the strip says where the condenser is and the outcome says why. The
outcome is the strip's, `condenser set: condenser '7-N2'` (in a dry run `condenser set:
[dry-run] would set the condenser to '7-N2'; it is at '1-OPEN'`, and the strip keeps its
reading). A stand with no condenser has no row and no note about it. Both controls are disabled
while the stand is closed or a run goes, and stay enabled while Live goes: the press runs
between two frames and Live goes on. A press that reaches the page all the same is refused with
the run's name.

**Z goes down before the turret turns** where the profile sets `[safety]
turret_turn_z_um` (the Ti2-E: 3700 µm, chosen, m2 §15) and Z stands nearer the sample
than it: the turret turns at that height, and Z then comes back to where it was plus
the stand's own step on that turn, so the new objective lands where the stand alone
would have put it, never nearer the sample. No console `z move` is needed first. With a
plate registered under another objective, and `[focus_plane]` putting the new
objective's glass plane under that objective's focus (the 40× under the 10×), Z is then
moved down to the registration's focus if it stands above it, so that `scan` will not
refuse the plane. The outcome says each step: `objective set: objective '<40x>'; Z went
down to 3700.00 µm for the turn and came back by the stand's own step: from 4297.50 to
4250.00 µm (-47.50 µm); then down to 4195.02 µm, the registration's focus under
'<10x>': ...`. When Z could not be brought back (not read after the turn, a step over
500 µm, a move refused), Z stays low, away from the sample, and the outcome says where
it is: focus up from there. In a dry run the outcome says what the turn would do and
nothing moves.

On a command line the empty position is `smc objective set "" --confirm`. **In Windows
PowerShell 5.1** an empty argument is dropped on its way to a program, so there it is
`smc objective set '""' --confirm` (`cmd.exe` takes `""`). That is PowerShell's
documented behaviour; it has not been run on a stand. Two turret positions that share a
label, or two empty ones, are **one choice** in the select, and the layer addresses a
position by its label too, so that limit is the layer's: whether Micro-Manager allows
such labels on a real stand is not known yet.

Each action is **one activity**, like a snap: it is disabled, and refused, while a run
or a snap goes, and its result is the line under the strip (`stage jog: XY (100.00,
0.00) µm`, `objective set: objective 'Nikon 20X Plan Fluor ELWD'`, `autofocus engage:
autofocus did not lock; it is off`, or the layer's refusal, such as the jog limit).
**While live goes, the drive controls work**: the live view runs the action between two
frames, and the next frame shows where the stage went. One action waits at most: a
second click while one waits is refused (`stage jog is waiting`), never queued. STOP,
*End live*, Ctrl-C or a frame that fails **drop** a move, a turn or an engage that still
waits: it is never sent, and live's last line says `; <action> was not run`. **A waiting
*Light off* or *Autofocus off* is run at the end instead**, after STOP too: switching off
is the call the layer never refuses, halted or not, and it sends no move, so the light is
not left on behind a STOP. Live's last line then says what it did:
`live ended: 3 frames in 0.4 s; light off: light off`. **Live's last line keeps the last
drive action's outcome** (`live ended: 2 frames in 0.1 s; stage jog: XY (100.00, -50.00)
µm`): the earlier ones were under the strip while live went, and the log has every one.
After STOP, a move, a
turn, an engage and *Light on* are refused (`MicroscopeHaltedError: ...`); *Autofocus
off* and *Light off* still run. A control is **disabled with the reason** when the stand
lacks it, one line each under the region: `pad: this stand has no XYStage`, `objective:
its positions could not be read`, `light: the light source LED has no on/off that smc
knows` (the demo stands' light, a `State` device: switch the light with its shutter).

**The tools.** One section per stage of the workflow (*Set up*, *Choose*, *Acquire*,
*Find*, *Report*), and a last one, **More**, for every other registered plugin by name
(`goto-well`, a third party's): every registered plugin is a tool. One block per tool:
its key parameters as fields, the rest under *Advanced*, a **Run** button and the
progress. A **required** parameter with no default is never folded under *Advanced*:
it is a field of its own. An empty field is not sent, so the plugin's default holds; the
placeholder is that default. What the page fills itself is not offered: the wells of
`scan-plan`, and the plate and the captures of `plate-registration` and `plate-walls`
(the second takes the centres only). A parameter the
profile suggests for a tool (`[suggest]`) is always a field of its own, never under
*Advanced*, and **starts with the suggested value** (its tooltip says why), so the tool's
own Run sends what the next step shows. A tool that cannot
run now is disabled with the reason beside it (`the run document has no plate; ...`,
`this stand has no XYStage`), and so is every tool while an activity goes, **with the
reason beside the button** and not only in the strip: during Live, `Live is running:
press End live, then run the tool.`; during any other activity, `<activity> is running:
wait for it to end, or press STOP.` A tool's own reason (the stand closed, a missing
input, the plate not chosen) wins over it, because it holds longer than the activity.
A tool does not run during Live: one activity at a time is the page's rule, and
`plate-registration` is no exception even though it reads nothing from the stand.
A tool that provides the plate (`plate-registration`, `plate-walls`) says, under its
note, what a Run would replace once a plate is usable:

```text
Run replaces the plate registered 2026-11-03 14:20 UTC (seed, 1 well). A failed run leaves no plate; the captures stay, so Forget the wrong one and Run again to get a plate back.
```

The time is the record's start in UTC, as the card beside it says its time (the guided
screens say local time, the expert view UTC). The page does not refuse: a
registration is a pure function of its captures, which the page keeps. Under
`plate-finding`, which runs from no capture, the note ends after `A failed run leaves no
plate.` No other tool has this note. A plugin that failed to load, or whose parameters cannot be described, is not
a tool: a line above the map says `plugin <name>: <why>`.

**A tool's result**, under its Run button, as plain text (a result's words are never
read as markup): `<status> <time> UTC`, then ` on <profile>` when the record was made
on another stand, ` (dry run)` when it was one and ` (stale)` when the tool read an
input that has been produced again since (the checklist says `<plugin> read its
inputs from an earlier run; run it again`; the values are kept, and marked), then the
result's values, two spaces in, a line each (a text cut at 80 characters, a list or an
object only counted, at most eight, then `… n more`), then **where the result is**, then
what the result **assumed**
(at most **twelve**, then `… n more`, each cut at 600 characters: one above the eleven lines
`scan-plan` writes at most, so that its two `estimate:` lines, which come last, are never the
ones behind the count, [#592](https://github.com/EPFL-TOP/smart-microscope-control/issues/592))
and the error (cut at 600 characters too). Where the result is: each `file` and `folder` the result names, as an
indented `file: <absolute path>` line (a relative one is under the run document's folder;
an absolute one is shown as written, in whichever OS's style the run document holds it;
each is cut at 600 characters), or an indented `in the run document` when it names none:
**every result card says where its result is**. The card of a plate registered from
images (`plate-walls`) is the exception to the result's values: it shows **one line per
well measured**, then one for the plate (`B3: centre (10182.0, -10087.9) µm, 15298 µm
across, 14 frames`, `plate 24-well: residual 3.2 µm, rotation 0.12°`; `residual unknown`
when nothing measured it), and the folder of the frames it saved as its file. **The card
of a scan plan** is the same kind of exception: its first eight keys cut `estimate_s`
away, the figure the operator wants before pressing `scan`, so it shows four lines,
`wells: 2 (B11, B2)` (the plan's visiting order, at most six names, then `, … n more`),
`fields: 72, a grid of 6 × 6 in each well` (or `fields: 344 of 392, a grid of 14 × 14 in
each well, the fields that miss the well left out` when clipping to the well removed
some), `field: 512 × 512 µm at <objective>, overlap 0.1` and `estimate: about 14 s (the moves,
the autofocus locked again in each well, and the snaps of the timings)`. **The estimate
sums only that**: each move, one lock of the autofocus in each well when the stand has an
autofocus and the timings know its cost, and each snap; it leaves out a channel change, the
cells, the report and the export. The words in the parentheses say which: `the moves, the
autofocus locked again in each well, and the snaps of the timings` when a lock is counted,
`the moves and snaps of the timings` when none is (no autofocus, or no lock time known),
and `the moves, refocus and snaps of the timings` for a plan written before #549, which
charged a refocus at every field. These four lines are
cut at 600 characters, as an assumption is, and not at a value's 80: the clipped `fields:`
line is 90 long. With no usable
`timing` it says `estimate: unknown, no usable timing: run timing, then scan-plan again`
(an unknown is not a zero, and `timing` is not a step of the page: it is optional). A
second `timing` makes the plan stale: run `scan-plan` again to see the new estimate. The page shows the path and never opens it: open it
from the PC. A card is a summary, bounded whatever the record holds: the run
document and the log hold the rest. Cards, the next step and the run document's path
**wrap** at the column, so a long path is read whole. A tool whose last run was stopped or failed shows
its status and its error and **no values**: they are not a result. The card follows the run document, so it is drawn, in every
tab, when a run, a snap or a live view ends (a tool that takes less than a second included) and when
you press **Refresh**, not every second.

**Run never drops a checkpoint that `--resume` can continue, and never continues one.** The
scan is the one stage the page continues: its Scan screen offers *Continue the scan* and *Start
again* (above), and its Run button in the expert view says ``stopped with a checkpoint: Continue
the scan, on the Scan screen, takes it up; Start again there drops it``. For every other stage:
After STOP (or a failure) a stage's record is `stopped` or `failed`, and the checklist
says `run it again`. When that record holds a checkpoint that `smc run NAME --resume`
could still continue (made on this stand, not a dry run's checkpoint for a real run, and
nothing the stage read produced again since), its Run button is **disabled** with
``stopped with a checkpoint: continue it with `smc run NAME --resume` (close this page
first); `smc run NAME` without --resume starts afresh and drops it`` beside it. A click
that gets through anyway (a tab that was not redrawn) is refused with the same words, and
nothing is written. **To continue it, stop `smc ui` (Ctrl-C in its console) and run `smc
run NAME --run-doc ... --profile <this stand> --param KEY=VALUE ... --resume`.** The
page's "close this page first" means that: the stand is held by the command, and a closed
tab releases nothing. `smc run` takes the demo profile unless `--profile` (or
`SMC_PROFILE`) says otherwise, and `--resume` refuses parameters that differ from the
stopped run's, so give again every field you typed on the page as `--param KEY=VALUE`.
To give the checkpoint up, `smc run NAME --run-doc ...` without `--resume` starts afresh
(and logs that it does); the page does not offer that, and it is also the way out when
`--resume` itself is refused by the plugin (a scan whose frames were moved out of its run
folder: the page cannot know it and stays disabled). The fields are not compared: typing
another value does not lift the refusal. A stage with no checkpoint, or whose checkpoint
`--resume` would refuse for what the document tells (another stand, a dry run's, a stale
one), is started from the beginning by the button, as it always was. What the first
attempt wrote to disk (a scan's frames) is kept either way.

**A tool that feeds a stopped stage says so before you click it.** Running a tool that the
stage reads, directly or through the tools that provide what it reads (the scan reads the
plan, the plan reads the timings, the camera calibration and the plate), makes the stage's
record out of date, and its checkpoint is lost to `--resume` in one click. A **single run** of
such a tool is your deliberate choice and is **not refused**, but the page says what it
does before the click: under *Lay out the fields* on the Wells screen, and under the *Run*
of each such tool in the expert view, `This puts the stopped scan out of date: Continue the
scan will not be offered any more, and Start the scan takes it from the first field.` (for
another stage: `This puts the stopped plate-finding out of date: smc run plate-finding
--resume cannot continue it afterwards.`). The word for the scan is the one the Scan screen
says: a STOP that landed in a move leaves a `failed` record, and both say `stopped`. A tool
that cannot run (the stand closed, a dry-run page's `timing`) says its own reason and no
note. *Calibrate the camera* and *Register the plate* keep their own words. A **chain** (*Run all that are left*, *Measure the time*) is one click
that runs tools you did not each name, so it **refuses** instead, by the same rule: a chain of
`timing` alone over a stopped scan says `Timing would put the checkpoint of the stopped Scan
out of date: Continue the scan or Start again, on the Scan screen, first`, and nothing runs.

**Calibrating the plate.** Under `plate-registration`: centre a well under the objective
by hand, click it on the map, press **Capture centre**; for a wall, put the objective on
it, choose its side **as you see it on the image** under **Wall, as on the image**, press
**Capture wall**. A note under the buttons says what each side is on the stage, from the
latest usable `camera-calibration` (`On the image: left is the stage's +X, right -X, top
-Y, bottom +Y (from the camera calibration).` for the Ti2-E at 10x), and the capture is
**recorded in the stage's words**: the list shows `B3 +X wall (17967.9, -10237.1)`. With no
calibration the note says to run it, and **Capture wall** refuses (`walls are named on
the image, and no camera calibration says which stage side that is: run
camera-calibration (Set up), then try again`) and records nothing; a camera more than 5°
from a quarter turn is refused with the reason. Centres need no calibration. Prefer an
opposite pair per axis: only a pair measures the well. **The buttons name what they
record**: `Capture centre of B3`, `Capture B3 wall at image left` (the side is the *Wall*
select's value, and the label follows it at once), `Forget B3`. With no well selected they read `Capture
centre`, `Capture wall`, `Forget`, are disabled, and a note says `click a well on the map
first: a capture records the well you clicked last`. **A press records the well on the
button, or nothing**: if the well changed since the button was drawn (another tab, or a
click between two redraws), it records nothing and says `the well to record changed
from B3 to B4: check the button, then press it again` (`none` when the well was
unselected); the button then shows the new well. A capture records where the stage is, so it
is **refused while the stage is about to move or moves**: while a drive action waits
behind a frame or runs during live (`stage jog is waiting`, `stage jog is running`), and
while a run, a snap or a connect goes (`<name> is running`; `goto-well` is a run). The
buttons are greyed while an activity other than live goes; during live they stay usable
and the refusal is the message. A live with no drive action handed to it does not refuse:
a frame moves nothing. A second capture of the same well and **stage** side
replaces the first; **Forget** drops the captures of the well on its label. **Run
plate-registration** then fits the plate from what was captured, as `smc run
plate-registration --param refs=... --param walls=...` would. Choosing another plate
clears the selection and the captures.

**Three wells far apart are enough.** A plate seated in its holder hardly moves, so one
centre in each of three wells (B3, B5 and C3 of a 24-well plate: far apart, not in a line)
fits the plate and checks itself, two ways:

- **By eye**, with *Capture centre* and **Run plate-registration**. Three centres each off by
  at most 130 µm fit with a residual of 121.6 µm, a rotation of 0.10° the plate does not have
  and A1 within 55 µm; **one centre 900 µm off is refused and named** (`B3 is 573 µm from where
  the others put it: centre it again`). The limit is a worst residual of 300 µm, and **by
  eye is only as good as the eye**: in the middle of a 15.6 mm well, at the 10x whose field is
  about 1.4 mm, one cannot judge a few hundred µm. Numbers and limits:
  [How good the centres must be](../plugins/plate-registration.md#how-good-the-centres-must-be).
- **From a rough position**, with `plate-walls`: it takes a position up to 3 900 µm from the
  centre of a 24-well and measures the centre from the well's walls, which is why the page
  offers it first once two or more centres are captured. It takes longer. Whether it registers
  the Greiner plate from one rough position in each of three wells is **to be verified at
  the stand** (Ti2-E session 4).

The map's *estimated* plate does not shorten either: it is drawn to find the way, and
nothing registers from it.

**Registering the plate from images.** Under `plate-walls` (*Set up*, right after
`plate-registration`): the tool images each well's four walls itself and fits the plate
from them, so you centre two or three wells by eye and press a button.

1. **Connect**, and choose the plate on the stage.
2. **Run `camera-calibration`** (the first tool of *Set up*) with the objective you register
   with in place, on a field with texture (a well's wall will do): `plate-walls` reads it,
   and the page does not run it for you, because it moves the stage and measures at a
   place you chose.
3. Centre a well under the objective (Live and the **Drive** pad), **click it on the map**,
   and press **Capture centre of B3** in `plate-walls`' section: the buttons name the
   well they record and follow the same rules as the registration's (a press records
   the well on its label, or nothing). Then a second well, far from the first, and a third.
   The centres are listed under the buttons (`centres captured (2):`, a line each, in
   capture order). **Forget B3** drops that well's centre and its wall touches.
4. Press the next step's button, or **Run plate-walls**. The strip counts `plate-walls:
   3/8 B3 -X` while the stage moves in X and Y only; the plate is then registered, and the
   card says how well.

Those are the buttons of `plate-walls` only: **the wall captures stay
`plate-registration`'s**, and `plate-walls` ignores them (a line under the centres says so
once: `1 wall capture is for plate-registration; plate-walls images the walls itself and
ignores them`). **Why its Run is disabled**, in this order, beside the button: the stand is
closed; the plate is the placeholder; the page is a **dry run** (`plate-walls images the
walls, which a dry run does not do: serve the page without --dry-run (demo-sample's stage
is simulated), or register with plate-registration`: the page refuses the run itself,
since the plugin's own refusal would be a failed record that replaces a usable plate);
the plate's wells are **square** (384- and 1536-well plates: `plate-walls fits round wells,
and the 384-well plate's are square: register it with plate-registration`; the page refuses
that run too, and a registered plate stays the plate of the run document);
there is **no calibration** in the run document (`plate-walls reads the camera's
calibration: run camera-calibration first ...`; one that exists and is unusable keeps the
run document's own words); the stand has no `XYStage` or `Camera`; and the **centres**
(fewer than two, or more than six: `... Forget some`). The count is the page's check and
the plugin's own: a call the page did not make is refused by the plugin before anything moves.

**The run document**, as a checklist under a bold line with its path, `Run document
<absolute path>` (the file as the command was given it, made absolute where the server
runs; the same file the next step's command names): `✓ plate` (usable), `· cells` (not run),
`✗ scan: the last run of scan ended failed; run it again` (there, and not usable, with
why). The slots of the plate-scan workflow come first, in its order; any other slot the
document holds (a third-party plugin's stage) follows by name. A line above the
map, in the warning colour, says what the page could not read and did not hide: an
unreadable run document (the page then shows every stage as not run and the map as the
profile places it, estimated or unplaced, and never writes the file), or a result that no
longer matches its model.

## Presets

An assay repeated every week is the same choices every time: the plate, the wells, a
coverage, a detector. A **preset** keeps them under a name, in a file, so that the
page asks for them once. It is a convenience and never the truth: the run document
keeps the values each run used. A preset holds **no position** (the centres and walls
you captured), and no exposure or channel, which no tool takes as a parameter.

**The region** is at the head of the right-hand column, above the next step:
*Preset* (a select of the presets found, and **Load**), *Save as* (a name, and
**Save**), and a note.

**Load.** Choose a preset and press **Load**. The page sets:

- the **plate**, and the **wells** (they appear in *Wells* and on the map);
- **every field of every tool**: the preset's value, else the profile's suggestion,
  else empty. A field you typed before is replaced: loading is choosing the preset's
  values. Fields the preset does not name go back to the suggestion or to empty.

Choosing `(none)` and pressing **Load** forgets the preset: the fields stay as they
are, and the page stops naming it. Loading needs no stand and is allowed while a tool
runs: a run already started has read its values.

**The note** under the region says what was loaded and how the page stands against it:

```text
loaded: weekly  (/home/lab/smc/profiles/presets/weekly.toml)
  preset weekly was saved on nikon-ti2; this stand is demo-sample
changed since loading:
  scan-plan coverage: 0.5 (the preset: 0.4)
  wells: 1 selected (the preset: B2,B11)
```

Each indented line under `loaded:` is something of the preset that did not apply, and
every one is a **note, never a refusal**: the rest still applies. They are:

- another stand than the one it was saved on (everything still applies);
- a **plugin** or a **parameter** that no longer exists, or one that the preset may not
  hold (`wells`, `plate`, `refs` and `walls` are kept as the preset's own fields): that
  pair is left out and the others are kept;
- a **plate** that this run document registered otherwise, or that this page has
  captures on (a load never drops the captures: they were measured), and then its wells
  are not applied either;
- **wells** that do not read on the plate (the selection stays as it was).

Under it, `the page holds the preset's values`, or `changed since loading:` and one
line for each field, the plate or the wells that now differ (`(default)` stands for an
empty field, which sends the plugin's own default). The note follows every edit. Each
list is cut at eight lines.

**Save.** Type a name in *Save as* and press **Save**. The preset holds the plate, the
*Wells* box (as you typed it when it names exactly the selection, `A1:D6` staying
`A1:D6`; otherwise the selected wells, joined) and each tool's **non-empty** fields. A
value its tool refuses (`coverage=lots`) is the message under the strip, and nothing is
written: a preset that its next run would refuse is never saved. The saved preset
becomes the loaded one. **While the page shows the 96-well placeholder** (nothing named
the plate, see *Which plate*) the preset holds **no plate**: the placeholder is not a
plate anyone chose, and a preset that named it would choose it, with nobody having said
so, whenever it was loaded. A preset that does name a plate (saved after you chose
one, or written by hand) is your choice: loading it chooses that plate.

A name is 1 to 64 lower-case letters, digits, `-` and `_`, starting with a letter or a
digit, and not a name Windows keeps for a device (`nul`, `com1`...). The page never
changes the case of a name: `Weekly` is refused.

**Where it is written.** In the first of the folders presets are searched in: the
profile's own `presets/` (beside the profile file), or `./profiles/presets` for the
built-in `demo` profile. See [profiles/README.md](../../profiles/README.md#presets-the-assays-choices).

**Overwrite.** A name that exists asks first: `preset mine exists: <path>: overwrite it?`
with **Overwrite** and **Cancel**. **Overwrite** saves what the fields show **at that
click**. Typing another name, or **Cancel**, drops the question and writes nothing. A
name found in a later folder than the one a save writes is shadowed by the new file; the
question names the file that exists. **A preset checked in with the repository
(`profiles/presets/weekly.toml`) is overwritten by that name**, and git then shows it.

**The run document names the preset.** A tool run while a preset is loaded writes
`"preset": "weekly"` into its record, with the values it used in `params`, whatever was
edited after the load. A run with no preset loaded writes no such key.

**The next step.** With a preset loaded the step's values are the page's own, then the
profile's suggestion for the keys the preset does not give, then the preset's: the
preset wins over the profile key by key, and says so (`coverage=0.7: from the preset
weekly`). The `command:` line carries `--preset <path>`, so the same run from a
terminal applies the preset and its record names it.

**Tabs.** The loaded preset is the page's, like the plate and the selection: every tab
sees it. The fields are each tab's own, so another tab's note lists how its own fields
differ.

**From a terminal**, `smc run NAME --preset NAME|PATH` applies a preset, `smc presets
list` and `smc presets show` look at them, and `smc presets save NAME --run-doc PATH`
writes one from a run document's finished stages, as the page's *Save* does from its
fields (see
[plugins/README.md](../plugins/README.md#presets-smc-run---preset-and-smc-presets)).
There is no *Delete* button and no `smc ui --preset`: a preset is deleted as a file, and
the page starts with none loaded.

A preset file is plain TOML, and can be written by hand. The checked-in example for
`demo-sample` is [profiles/presets/weekly.toml](../../profiles/presets/weekly.toml):

```toml
# A preset of smc: the choices an assay repeats. See docs/ui/plate-page.md, Presets.
stand = "demo-sample"
plate = "96-well"
wells = "B2,B11"

[params]
scan-plan = ["coverage=0.4"]
cells = ["detector=blobs"]
```

Walk it on `demo-sample`: **Connect**, choose `weekly`, **Load**, then press **Run** on
each next step. No field is typed, and the page never asks which wells to scan
(`tests/test_plate_page_presets_demo.py`).

## Trying the workflow without a microscope

```text
smc ui plate -p demo-sample --run-doc run.json
```

`demo-sample` is the demo stand whose camera images a synthetic 96-well plate
(`profiles/demo-sample.toml`), so every tool of the page can be pressed on a PC with
no microscope, and the frames each one takes follow the stage the page moves. The
stage and the other devices are the demo's; only the pixels are drawn, at the stage's
position. Serve it **without** `--dry-run`, as above: the stage is simulated, so there is
nothing to protect, and in a dry run `scan` takes no frame, so the next step stops there
and says so. **Press Connect, then follow the Next step** at the head of the right-hand
column, one click for each tool, until it says `every stage of the workflow is done`:

1. **Connect.** The next step is `plate-registration`, with the centres of A1, A12 and H1
   from the profile's `[sample]` (known, not measured: the plate is synthetic). **Run**
   it: no terminal, and no 7 minutes of `plate-finding`. The page opens on the sample's
   plate, so there is no placeholder to answer; on the plain `demo` stand, which has no
   `[sample]`, the page asks which plate is on the stage first (see *Which plate*).
2. **Choose the wells** on the map when the step asks (`select the wells to scan`): click
   one or two wells, and they appear in *Wells*. This is the only choice the page leaves to
   you. The next step is `scan-plan` with those wells and the profile's `coverage=0.4`
   (a scan then takes seconds on the demo stage).
3. **Run** each step as it comes: `scan`, then `cells` with `detector=blobs` (the profile
   suggests it: the trained model does not see the synthetic cells, and `blobs` counts
   bright round spots, which on a real sample are not cells), `density`, `route`, `report`
   and `nis-export`. Each step says why it is next and where each value comes from.
4. **Read where the files are**: the checklist's heading names the run document, each
   result card names the files it wrote (the scan's folder, the cells' file, the report and
   the NIS-Elements position list), and the last step lists them all.

On the guided screens the same path is buttons, with no next step in the way (the next step
is in the expert view only): *2. Plate* and **Register the plate** (from the sample's centres),
*3. Wells* with `B2,B11` typed in the box and **Lay out the fields** (the profile's
`coverage=0.4` is already in the field, and says where it comes from), then *4. Scan* and
**Start the scan**, then *5. Results* and **one click on Run all that are left**: `cells` (with
the profile's `detector=blobs`), `density`, `route`, `report` and `nis-export` run one after
the other, the strip says `Run all that are left: done in ... s (Count the cells, Density per well, Route,
Report, Export for NIS-Elements)`,
and *Where the files are* names the report and the export.
`tests/unit/test_plate_page_wells_scan_view.py` walks the path to the scan on `demo-sample`,
without `--dry-run`: `Scanned: 72 frames, 0 failed`, 72 green fields, `Field 72 of 72`; and
`tests/unit/test_plate_page_results_view.py` the click, to the export.

To practise the plate step as at a stand, **capture centres yourself**: start **Live**,
centre a well with the **Drive** pad (the frames follow the stage), click it on the map,
**Capture centre**, and again for two more wells far apart (three fit the plate and check
each other); the next step then uses your captures, not the sample's. The plate is centred on the stage origin, so A1 is at
(−49 500, 31 500) µm and H12 at (49 500, −31 500) µm: drive there in 1000 µm steps, then
finish with smaller ones. Or run **plate-finding**, which surveys the plate by itself and
takes about 7 minutes on the demo stage. Each step's `command:` line is the same call from a
terminal.

Or the owner's path, **registering from images**: **Run** `camera-calibration` (the first
tool of *Set up*), drive to D6 and D7 with the pad's X and Y steps, **Capture centre of
D6** and **Capture centre of D7** in `plate-walls`' section, then press the next step's
button, which is now `plate-walls`. A run on the demo stage took 16.5 s for two wells; it
needs a page served without `--dry-run`.

**What is synthetic, and the limits**, as `smc doctor -p demo-sample` prints them
after the roles:

```text
Sample: a synthetic 96-well plate, A1 at (-49500.0, 31500.0) µm, turned 0°; 40 cells per well on average, 30 % of them doublets (seed 0)
  frames are rendered where the stage is, not imaged: one flat plane at z = 0 (Z only blurs), no optics
  pixel sizes up to 4 µm (the texture aliases above); the cells are bright round spots: run cells with detector=blobs
```

The same commands, from a terminal, are in
[Trying the workflow without a microscope](../plugins/README.md#trying-the-workflow-without-a-microscope).
The page on this stand has been walked by a test, from Connect to the exported position
list (`tests/test_plate_page_first_run_demo.py`), and **not yet by a newcomer in a
browser** (see below).

## What it does not do

No light intensity or channel, no focusing through the autofocus offset, no
press-and-hold jog, no drive click on the map while live goes (it is a `goto-well`
run, which writes a record), no camera settings (exposure, ROI, binning) and no time
limit on live,
no choice of the stand or of the run document from the page (one of each per
command), nothing switched off at Disconnect,
no `--resume` (continue a stopped stage with `smc run --resume`: the Run button of such a
stage is disabled and says so), no `--host`, no login. The report and the NIS-Elements
export appear as tools when their plugins are registered; they have no page of their
own.

## Not verified yet

A real browser's tap and click, **the frame's
orientation** (Bokeh draws an image's first row at the bottom, so the page flips the
rows to put the camera's top row on top: that is its documented convention, checked
here on the data and not by eye), **a snap on a stand's camera**, the page's look, the periodic callback of a real
session, Windows (Ctrl-C of the command, the 0.1 s wait), RDP, a PC with no internet
(the served page of a few widgets has no external address; the figure's was not
checked offline), Panel's resolution on Windows with Python 3.14, the **cost of
reading the stand once a second during a scan** (it runs on the loop that handles a
click on STOP: a device read that hangs in a vendor driver would delay STOP; it is to
be timed on the Ti2-E) and what STOP's note says there. These are for the first session
at the stand ([#198](https://github.com/EPFL-TOP/smart-microscope-control/issues/198)).

**The Results screen** adds: a real `cells` over real frames (the demo's takes 0.2 to 2 s, so the
row's `Running now: <done> of <total>` and the chain's line have only been seen on a chain too
fast to photograph), a STOP on a stand that refuses it while a chain runs (the chain ends
`stopped` at the step that went, and the stand's own note says what the stop did), the Ti2-E,
the screen on the stand PC and over RDP, and a newcomer reading the five rows and the chain's
line without this page.

**The cross and the estimate** add: the estimate against the plate on the Ti2-E (the Greiner
plate in its holder, either way round, and the cross over a well it is physically over: the
`[holder]` value is the mean of two sessions 285 µm apart); the label's names against the
printed plate (turned 180° and not declared so, the page says `over B3` where the plate says
C4); the cross's lag at
the stand (a second outside Live, a tenth of a second in Live, and `state()` was seen to take up
to 0.5 s there during Live); the cross and its label at the PC's screen and zoom; and
`plate-walls` from one rough position in each of three wells, with the time it takes.

**Which way the plate lies** adds, for the owner at the Ti2-E: the profile's `back = "-Y"`
and `right = "-X"` were seen in session 5 (#540), so the map is drawn as the operator faces
the plate (m5 §26) and a plate with A1 at the back left is the page's starting pose, and
**one line of the checklist checks it: a drive to B2 lands on B2**; the map read against the
plate on the stage (A1 at the top left of the map when A1 is at the back left, the cross over
a well you can see); a first drive on an estimate from the page's starting pose; the pad
against the map (`↑` takes the cross down the Ti2-E's map, D7); the *Plate lies* switch read by an
operator who has not read this page; Firefox and the stand PC's screen; and whether a
selection that keeps its names after a turn is what the operator expects.

**Live** adds: the rate a real browser shows, locally and over RDP (the demo camera
gives 10 frames a second on the server; ADR-0006's revisit criterion for Panel is what a
browser shows); the Ti2-E's camera at full frame (Prime 95B, 1412×1412, a stride of 2);
the cost of `Microscope.state()`, which is read for every frame, on a real stand;
a mechanical shutter under auto-shutter, which opens and closes for every frame (up to
10 times a second); and the frame's orientation in a browser.

**Drive** adds: the drive at a stand; which way the image moves for `↑` and `→` (the
note under the pad, against NIS-Elements' own XY control and the stand's joystick); a
jog, a focus step and an engage on the Ti2-E while live goes, and how long a click
waits for the frame in flight on a real exposure; a turret turn under a plate; *Light
on* and *Light off* on the Ti2-E's `DiaLamp`, and **a *Light off* clicked behind a frame,
then STOP, on that lamp** (the layer runs the switch-off after the halt; the PFS's
`disengage()` after a stop is not seen either); `smc objective set '""' --confirm` in
Windows PowerShell 5.1; a turret with shared or empty labels in Micro-Manager; what the
stand keeps on after the page
or a command ends (the light, the autofocus: closing the stand switches nothing off);
`Z +` and `Z −` with the autofocus locked on the Ti2-E (the relock may bring Z back to
the offset's plane); and **a newcomer registering a plate on the `demo-sample` stand
from the page without a manual**, with a lab member.

**The first run** adds: a newcomer following the **Next step** on `demo-sample` in a real
browser, with the owner (the walk of the [issue](https://github.com/EPFL-TOP/smart-microscope-control/issues/293)'s
live session); the `command:` line pasted into PowerShell and into `cmd.exe` (it is
quoted for a POSIX shell, and a Windows page says so; what the two shells do with it is
not known); the page on a Windows PC at all (the POSIX line); a real browser's emptied
*Wells* box; the strip's `assumed:` tail and **Refresh** with a Run pressed on the page;
the *Wells* box changed by a click while someone types in it (it is changed only when the
page redraws, never by the periodic callback); and the page over RDP.

**Presets** add: the region in a real browser, with the owner, on the assay they repeat;
a preset saved by the service ([service.md](service.md)) into the profile's folder, where
the service's account may not be allowed to write; a preset edited in Notepad (a
byte-order mark, CRLF line ends) and read back on Windows; and the width of the region's
select and buttons in the 400 px step panel.

**The steps and the regions** add, for the owner: the page on the stand PC's screen and
over RDP (`/ui-check` read it in headless Chromium at 1280 x 800 on macOS, on the two demo
stands, and at no other size); a 1280 px window with the browser's own zoom; whether a
newcomer reads the step bar as the path (the numbers, the ticks, `next`) and finds the
expert switch; how much of the drive bar a stand's window shows (at 1280 x 800 it is
partly under the fold, so the scroll that reaches it must leave STOP in view: the strip is
sticky, seen working in headless Chromium, not on the stand); and the *Continue to …*
button at the foot of a long screen, which is a scroll down in the step panel.

**Registering from images** adds, for the owner at the Ti2-E: the walk of the section above
(steps 3 to 6) with the joystick, Live and the page open; the time of a `plate-walls` run on
a real stand at 10× (16.5 s is the demo stage's, two wells); whether two captured centres
should make `plate-walls` the next step, instead of `plate-registration` (the page offers
the measured path first because it is the one the owner asked for; both stay on the page);
and `plate-walls` on a 4× frame.

**The scan plan on the map** adds, for the owner: the map at the stand's screen and zoom
(72 fields of 512 µm at the full plate's extent are a few pixels each, and 5000 are more
than the eye separates); the estimate against the time of a real scan on the Ti2-E (it
was measured on the demo's simulated stage); and the plan of a real 384 or 1536-well
plate in a browser.

**The Wells and Scan screens** add, for the owner: a newcomer reading the two screens on
`demo-sample` without a manual (the walks of
[#431](https://github.com/EPFL-TOP/smart-microscope-control/issues/431)); *Left* against the
real time of a scan on the Ti2-E (the pace was measured on the demo's simulated stage, 0.19 s
a field); **STOP during a scan on a stand whose profile says `stop_refused_by`** and what the
Scan screen's sentence says there (a move already sent finishes first; a long one ends at the
end of its current segment, with the profile's sizes, [#509](https://github.com/EPFL-TOP/smart-microscope-control/issues/509)); the green fields at
the stand's screen and zoom, and over RDP; and the layout of both screens at the stand PC's
window (the Wells screen's known block may be a scroll of the panel down at 1280 x 800).

**The second round** (the owner's walk of 2026-11-13, m5 §17.12) adds, for the owner: the page
read by a newcomer once more (#475's last criterion); the layout at the stand PC's screen and over
RDP (the drive bar's toggle is in view at 1280 x 800 with the figures at 360 px, measured in headless
Chromium on macOS only); the **saturated fraction** of the frame hint (one percent of the pixels at full
scale, assumed, not measured on a stand) and the dark floor on the Ti2-E's camera in its other modes;
the report and the export opened from *Where the files are* in the stand PC's browser (the route and the
map's reframing were checked on Panel 1.10.0 and 1.9.4, headless Chromium, macOS); *Register the plate*
refused across a turn of the Ti2-E's real turret, and the capture notes against a real registration;
the local time on a PC whose zone is not the lab's; a STOP in a move on a stand whose profile says
`stop_refused_by` (the words say `stopped by STOP` only when the stand raised the stop's own error).

**The session-5 leftovers** ([#592](https://github.com/EPFL-TOP/smart-microscope-control/issues/592))
add, for the owner at the Ti2-E: a STOP and a refused action, read at the stand (the strip's
shorter note, and `press STOP, check the stand, then press Resume` after a refusal for a motion
that still moves); the strip's two lines on the Ti2-E's own values (measured in headless Chromium
on macOS with the Ti2-E's three safety keys on a copy of `demo-sample.toml`: two lines, 241
characters, nothing moves when *Drive* is armed, the toggle's bottom at 792 of 800); and the two
lock notes after a STOP.

**Connect and Disconnect** add: Connect, Disconnect, NIS-Elements taking the stand,
then Connect again, at a real stand; **a stand opened on the page's worker thread**,
which then ends, where the command used to open it on its main thread (a vendor
adapter that cares which thread loaded it is the finding); and the service of
[service.md](service.md), on a microscope PC.
