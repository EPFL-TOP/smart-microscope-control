# The operator's tool

The page an operator uses at the microscope: **one button**, five screens, and the recipe from
the plate on the stage to the list in NIS-Elements behind it
([ADR-0012](../adr/0012-the-operators-tool.md), [`m5-web-ui.md`](../design/m5-web-ui.md) §30).
It is the same server as [the bench](plate-page.md), at the address `smc ui` prints:

```text
serving the plate page on http://localhost:5006/bench and the operator's tool on http://localhost:5006/ — Ctrl-C stops it
```

| Address | What it is |
|---|---|
| `http://localhost:5006/` | the operator's tool, this page |
| `http://localhost:5006/bench` | the bench, the expert's page: every tool, every screen |

Both are views of **one** page: the same plate, wells, stand and run document. A well clicked
on the tool is chosen on the bench, and an expert who opens the bench after a failure finds the
operator's plate and wells there, so nothing is clicked again. *Bench (experts)*, at the top
right of the tool, opens the bench in a new tab.

## The five screens

The screen is chosen from where the recipe stands in the run document, so a second tab, a
reload and a restart of the service all draw the same one. The button always does the recipe's
own next *Run*; the tool adds no step.

| Screen | When | You see | The button |
|---|---|---|---|
| **Plate** | the stand is closed, or the recipe asks for the plate | the plate (a *Plate* select), the large map: **tap the wells to scan**, *Clear the wells* | *Connect the stand*, then *The plate is on: go on* (waits for the plate and a well) |
| **Focus** | the recipe asks for a focus | the question, the live frame with *Live*, *End Live* and *Z +10 +1 -1 -10*, the small map; at the first focus also *Lock the autofocus* | *In focus: go on* |
| **Going** | the recipe runs | the step it is on (`Step 8 of 14, ...`), the small map | none |
| **Ended** | a step stopped, failed or was refused | the step's title and the words it ended with, *Open the bench* | *Try again* |
| **Done** | the recipe has no step left | how long it took and how many actions were yours, the list for NIS-Elements as a link | none |

**STOP** is always in the top row. It halts the stand; *Resume* appears beside it while the
stand is halted, and the one button is refused (`Press Resume (top right) first: the stand is
halted.`) until it is pressed. A press that was waiting for Live to end is dropped by a STOP.

## What a session looks like

1. **Connect the stand.** The recipe's first step opens it. The page then asks you to put the
   plate on the stage with A1 at the back left, to **name the plate in the list** and to tap the
   wells to scan. The list starts on *Choose the plate* unless the profile names the plate: a
   96-well plate nothing named is only the page's placeholder, and a 24-well plate registered
   as a 96-well one would be wrong everywhere after it, so the button waits for the plate to be
   named (to name the plate that is shown, choose it in the list).
2. **The plate is on: go on.** The recipe turns to the registration objective, registers
   the plate and drives to the first well. It stops and asks you to **focus on the cells** with
   Live and the Z buttons and to **lock the autofocus** there (*Lock the autofocus*).
3. **In focus: go on.** If Live is going it is ended for you and the recipe goes on at once. The
   focus map is scanned, the recipe turns to the scan objective and asks for the focus there:
   focus **up from below** to the first sharp plane of cells in the first well.
4. **In focus: go on.** The scan, the cells, the route and the list follow. The tool then shows
   **Done**, with the list as a link.

An ask the scan raises in the middle (*smc did not find the cells in B3 ...*) is a focus screen
like the others: focus there and go on.

## When a step does not finish

The **Ended** screen names the step and says what it ended with, in the recipe's own words (the
one thing to do first, then what the stand said). Do what it says, then press **Try again**: the
recipe goes on from that step, never asks again what you answered, and never runs again a tool
whose result it already holds. If the words name a bench tool (a calibration, a lock by hand),
*Open the bench* is the way: the plate and the wells are the ones you chose.

A press that the recipe **refuses before it writes anything** (a run document that another
program holds open, a run folder kept from another version of the recipe, a halted stand) draws
no new screen, so the reason is said in red above the button, in the recipe's own words, until
the next press that works. A run document that cannot be read for a moment is said under the
button, and the screen already drawn stays until it can be read again.

A stand that was closed in the middle of the recipe (the service restarted) shows the screen the
recipe is at with the button *Connect the stand*: the press opens it and answers nothing, so no
answer is written without your focus behind it. The **wells and the plate you chose are kept in
the running service, not in the run document**: after a restart in the middle of the recipe they
are gone, the tool has no map outside its first screen, and the step that needs them says so
(`click the wells to scan on the map`); *Open the bench* and choose them there, then press
*Try again*.

While another activity of the bench goes (a snap, a scan of the bench, a calibration), the button
is disabled and its hint names it (`snap is running`).

A tab that fell behind (a second tab went on, or the browser slept) is not allowed to answer a
question it never drew: its press says `The question changed while this page was open: read the
screen again.`, draws the question that waits, and writes nothing.

## What it needs

The same as the recipe: the profile's `[recipe]` with `register_objective` and `scan_objective`,
the holder's `plate_centre_xy_um`, and a kept camera calibration at each objective, made on the
bench. [The plate page's recipe section](plate-page.md#run-the-recipe) says what each step does
and what to do when it stops. In a **dry run** the tool ends on **Done** after the focus map
(`a dry run ends after the focus map ...`).

## For the next developer

- `smc.ui.tool` is the pure part (no Panel): `tool_state(recipe, timeline, connected=, dry_run=,
  running=)` returns the screen, the step, the pending ask, the button's label and why it waits.
  Tested with hand-written timelines (`tests/unit/test_tool_state.py`).
- `smc.ui.tool_page` is the Panel view, `ToolView`, built once per browser session by `build(page)`
  over the server's one `PlatePage`. It keeps view state only and re-reads the server's state at
  each press, since a button Panel draws disabled still calls its handler (FM-169).
  `tests/unit/test_tool_page.py` draws each screen without a browser;
  `tests/test_tool_demo.py` walks the whole recipe on the demo-sample stand.
- **Why `going` is read from the timeline**: while the recipe runs, the page's activity is named
  for the action in hand (`goto-well`, `scan-plan`, `turn scan`), not `Run the recipe`
  (measured on the demo stand, #782). The tool treats an activity as the recipe's when the
  timeline's last stamp says the worker is mid-recipe, and as the operator's (Live at a focus,
  a bench tool after a failure) otherwise.
- Every line is the bench's escaping `TextPane`: the stand's and the tools' words are shown as the
  characters they hold (FM-139, FM-271). The three links are the only HTML.
- Not in this version: *Back*, *Start a new plate*, stitched wells and a `/ui-check` walk of the
  tool (m5 §30; [#858](https://github.com/EPFL-TOP/smart-microscope-control/issues/858),
  [#859](https://github.com/EPFL-TOP/smart-microscope-control/issues/859)).
