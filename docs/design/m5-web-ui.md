# M5 design — the web UI's shell

- **Status**: design for issue #28 (§1 to §4, 2026-10-29), as built by #270 and
  settled by #272 (§2.1, §2.4, §3: the stale card, the card's bounds,
  `card_text`'s signature); live fixed by #262's plan (§5, 2026-10-29); drive
  fixed by #263's plan (§6, 2026-10-30); the stand's lifetime and the service
  fixed by #264's plan with the owner (§7, 2026-10-30); the first run fixed by
  #293's plan with the owner (§8, 2026-11-02); the drive's follow-ups fixed by
  #295's plan (§6.1 to §6.4, 2026-11-02: a switch-off at the end of live, the
  outcome live keeps, the captures' refusal, the readbacks from the state, the
  objective select's sync); presets fixed by #319's plan (§10, 2026-11-03);
  the plate page at the stand fixed by #332's plan (§11, 2026-11-05: the captures'
  target, why a Run is disabled, the plate the page starts with, what a Run
  replaces, a Ctrl-C that prints one line); the image's sides and what a move does
  to the image fixed by #327's plan (§13, 2026-11-09: the captures and the drive
  take image sides, the notes say what each is on the stage); the map's place of
  the stage fixed by #410's plan (§15, 2026-11-10: a cross that follows the frames
  in Live, a plate estimated from the stand's holder, the pose the title names);
  which way the plate lies fixed by #422's plan (§16, 2026-11-11: the choice next
  to the plate menu, the stand's sides and A1 on the map, the switch that renames a
  registered plate); the page as one guided scan fixed by #431's plan with the owner
  (§17, 2026-11-11: five screens, one decision each, the map and the image side by
  side, the expert view behind a switch; built by #443 to #446; B4's interface, §17.11,
  by #446's plan, 2026-11-12); the Results screen's choice of the selector and the
  orderer of `route`, and a stop's score on the map and in the report, fixed by #569's
  plan (§21, 2026-11-23); the leftovers of the session-5 fixes (a stop's call names on
  the page, the strip's STOP line, the lock notes while the stand is halted, the card's
  cap on assumed lines, a `/ui-check` state for the time line) fixed by #592's plan
  (§17.12.12, 2026-11-23); the image and the plate at working size (the image view as a
  component, enlarged over the page, smoothing in Live, the plate map as a component that
  zooms to a well) fixed by #631's plan with the owner (§24, 2026-11-25); a 40× scan from the
  page, end to end (the focus map the page keeps, the Scan screen's focus on the cells) fixed by
  #634's plan (§25, 2026-11-26); the map drawn as the operator faces the plate (the ranges flipped
  from the profile's sides, the choice named by A1's corner, the page starting on the usual pose)
  fixed by #547's plan (§26, 2026-12-02); the cells counted as the scan goes (a check on the Scan
  screen, the worker beside the scan, its counts, `cells` after it, the cells on the map) fixed by
  #716's plan (§27, 2026-12-02); the stand session out of the page's controller (the session in
  `smc/ui/session.py`, what it holds and what the page keeps, the hooks a page lends a run, what a test
  may change) fixed by #780's plan (§29, 2026-12-04); the condenser on the page (the strip names it, a select and
  a button set it on the bench and on the tool's focus screen, the turn's confirmation names the position that
  follows) fixed by #745's plan (§31, 2026-12-10); the tool started by a double-click on the stand's PC (the stand
  file, `smc tool`, one `.bat` that a desktop shortcut points to, the page's identity route) fixed by #949's plan
  (§32, 2026-12-10); where a plate is written, chosen from the tool (a row on the plate screen, one check before
  anything moves, the paths shown and the list's copyable) fixed by #950's plan (§33, 2026-12-11); the survey's
  choice shown on the well, large (a question before the list, the band along the wall and *Choose again*, the
  mosaic's layers of objects, 40x fields, route and band) fixed by #947's plan (§34, 2026-12-11); an answer the
  next step relies on, refused without the operator's lock, and the map's relock that takes no first lock fixed by
  #1045's plan (§28.13, 2026-12-16).
- **Owner**: the design session. **Executors**: `/develop` sessions, one per issue.
- **Rule**: as in M1 to M3, this document is the contract between issues.
  Names, module paths and signatures below are fixed; an executor who needs to
  change one stops and comments on its issue instead. M3 §15 (the plate page)
  holds everywhere this document does not say otherwise.

Read first: [ADR-0006](../adr/0006-user-interface.md) (the five principles and
the shell), M3 §15 (the plate page, which this milestone grows into the shell),
M1 §13 (the emergency stop).

## 0. Scope

ADR-0006 was accepted with Panel and without its spike (#35 not run). The UI
started in M3 as the plate page (#197): a status strip with STOP, the tools in
workflow order with forms generated from `Params`, the run document as a
checklist, and a plate map in stage µm. That page **is** the shell's first
version: M5 grows it, region by region, and never builds a second page.

What the shell lacks, against ADR-0006's picture, and where it is built:

| Region of ADR-0006 | Today (M3 §15) | Built in |
|---|---|---|
| Connect | the command's `--profile` | the stand named on the strip: #28; Connect / Disconnect on the page: #264 |
| Status strip, STOP | done | the stand's name: #28 |
| Live view | none | a **Snap** and its frame: #28; live: #262 |
| Drive | none (a drive click on a well) | #263, with a command for each action (§6) |
| Tools rail, tool panel | the tools `STAGES` names | **every** registered plugin, a result card: #28 |
| Run document | a checklist of M3's slots | every slot the document holds: #28 |
| Deployable as a service | no | #264: NSSM, `localhost` only (§7) |

The page keeps its module names (`smc/ui/controller.py`, `smc/ui/plate_page.py`)
and its class names (`PlatePage`, `PlatePageView`) through M5: a rename is churn
while #251 and #252 edit the same code, and is done once, when the shell is
complete. Its texts keep "the plate page".

## 1. The command `smc ui` (#28)

```
smc ui [plate] [-p PROFILE] --run-doc PATH [--port 5006] [--dry-run]
```

One command, `ui_command` in `smc/cli.py`, replaces the `ui` group and its
`plate` command: `smc ui` and `smc ui plate` serve the same page with the same
options, so M3's notes and `docs/ui/plate-page.md` stay true. `plate` is an
optional hidden argument (`typer.Argument(hidden=True)`); any other word exits 2
with `unknown page <word>: smc ui serves one page`. Everything after the
argument is M3 §15.3's command, in its order and with its texts and exit codes.
`smc ui` with no option exits 2 for the missing `--run-doc`, as `smc ui plate`
does today (the group's `no_args_is_help` goes).

Measured 2026-10-29 with Typer 0.27.2 (`CliRunner`): `ui -p x --run-doc r.json`,
`ui plate -p x --run-doc r.json --port 5007` and `ui -p x plate` parse to the
same options; `ui other` reaches the function, which refuses it.

## 2. The controller (#28, `smc/ui/controller.py` and `smc/ui/frames.py`)

### 2.1 One activity at a time

The controller already runs one plugin at a time on one daemon worker, under
`_current_run` (M3 §15.3). In M5 every action that **reaches the stand through
a device call that may last** — a plugin run, a snap (#28), live (#262), a drive
action (#263) — is such an activity: it starts on the worker, holds
`_current_run` under its name, and a second one is refused with the existing
`RuntimeError("<name> is running")`. `stop()`, `resume()`, `close()` and
`join()` treat every activity as they treat a run. The activity names are
`snap`, `live` and the drive actions' (#263); they are texts on the strip, not
plugin names, and a plugin of the same name changes nothing.

`run()` and `snap()` share one private helper that holds the lock discipline of
M3 §15.3 (`_lock` guards `_current_run`, `_progress`, `_outcome` and the frame;
never held across a device call; `stop()` takes none, FM-70).

`PlatePage.activities_ended` counts the **activities** that have ended (a run,
a snap, a live session, a drive action), once each, after what the activity
wrote is on disk. It is part of the shared state, and a tab that sees it change
calls `refresh()` (FM-151): it reads the run document and redraws the plate, the
route and the checklist. Measured here on `FakeCore`, 2026-10-29, on a 1536-well
plate: the first `view()` takes 591 ms (the plate's geometry, FM-145's 339 ms,
which `view()` then keeps), a later `view()` 1 ms and a `refresh()` 1 to 2 ms;
what each one then costs is the redraw, which assigns the wells' column data
again, 11 columns of 1536 rows (122 kB as JSON) that the server sends to every
browser (not measured: no browser). That is right for the end of a run and a
small cost to a snap, and it is wrong for anything that happens *inside* an
activity: **what an activity does while it goes is never an activity**, so a
live frame (§5) never counts.

### 2.2 A snap and its frame

```python
@dataclass(frozen=True, slots=True)
class Frame:
    number: int
    image: npt.NDArray[np.uint8] | npt.NDArray[np.uint16]
    bit_depth: int
    exposure_ms: float
    pixel_size_um: float
    xy_um: tuple[float, float] | None
    taken_utc: datetime
    summary: str
```

In `smc/ui/frames.py` (numpy only, no Panel, no device): the frame as the
camera gave it, never rescaled, made read-only (`image.flags.writeable =
False`), so that no session changes what the others draw. `number` counts the
controller's frames from 1; a view redraws when it changes, never on the tick
alone (FM-145, FM-151). `pixel_size_um` is `state().pixel_size_um` (`0.0` is
unknown, as `smc snap` writes it). `summary` is `smc snap`'s text:
`<h>x<w> <dtype>, exposure <e:g> ms, min <min>, max <max>`.

```python
def display_image(
    image: npt.NDArray[np.uint8] | npt.NDArray[np.uint16],
    *,
    bit_depth: int,
    max_side_px: int = 1024,
) -> npt.NDArray[np.uint8]: ...
```

The frame as 8-bit grey for the screen, in the camera's orientation (row 0 is the
top row): every `stride`-th pixel, `stride = max(1, ceil(max(h, w) /
max_side_px))`; then `lo, hi = np.percentile(that, (0.5, 99.5))` and `(v - lo) *
255 / (hi - lo)` clipped to 0..255. A **flat** frame (`hi <= lo`) is shown
against the camera's range, `v * 255 / (2**bit_depth - 1)`, so a saturated frame
is white and a dark one black, never a stretched black (`bit_depth` outside 1 to
the dtype's bits: the dtype's maximum). A frame that is not 2-D `uint8` or
`uint16` raises `ValueError` (`a <dtype> frame of shape <shape> is not shown`).

Measured 2026-10-29 (Python 3.13.0, numpy of the main venv; and numpy 1.26 on
Python 3.10.10): the demo camera gives 512×512 `uint16` frames of `bit_depth`
16, values 706 to 5846, a snap takes 10.8 ms at its default 10 ms exposure;
`display_image` takes 0.8 ms on it; 1200×1200 gives 600×600 and 2048×512 gives
1024×256; a frame of 65535 everywhere gives 255, of 0 gives 0. `mypy --strict`
types `np.clip(...).astype(np.uint8)` as `Any`: the result is wrapped in
`np.asarray(..., dtype=np.uint8)`.

**`PlatePage` gains** (additive):

```python
class PlatePage:
    def lacks(self, capability: type) -> str | None: ...
    def snap(self) -> None: ...
    def frame(self) -> Frame | None: ...
```

- **`lacks(capability)`** is `this stand has no <Capability.__name__>` when
  `microscope.has` refuses it, else `None`: the one text for a control that the
  stand cannot offer (principle 1). `_blocked` uses it for a tool's `requires`.
- **`snap()`** refuses as `run` does (`RuntimeError`: `<name> is running`, `the
  page is closed`). A stand without a `Camera` is an `outcome`, `snap: this
  stand has no Camera`, and no thread starts. Otherwise the worker reads the
  exposure, snaps, checks the frame as `smc snap` does (2-D `uint8` or `uint16`,
  else the outcome `snap: the camera returned a <dtype> frame of shape <shape>;
  the page shows 2-D uint8 or uint16 frames`), reads `microscope.state()` for
  the position and the pixel size, keeps the `Frame` and sets the outcome
  `snap: <summary>`. Any exception is the outcome `snap: <Type>: <message on one
  line>`, kept as text (FM-98); a snap while halted is `MicroscopeHaltedError`'s
  text. A snap writes nothing: `smc snap --out` is the command that writes a
  frame, and the page's equivalent of its acquisition.
- **`frame()`** is the latest `Frame`, `None` before the first.

### 2.3 Every plugin on the page

`tools()` shows **every** plugin the registry holds: those `STAGES` names in its
order, then the others under a last stage, `More`, by name. A tool's `key` rows
are `KEY_PARAMS[name]` in that order, then the **required** fields (default
`(required)` in `describe_params`) that `KEY_PARAMS` does not name, in
declaration order; `advanced` is the rest. A required field is never folded:
the twentieth plugin is usable without a line in `KEY_PARAMS`. `_blocked` covers
every registered plugin. A plugin that failed to load (`Registry.failures`) is a
`problems` line of `view()`, `plugin <name>: <reason>`, one per failure.

### 2.4 The result card

```python
@dataclass(frozen=True, slots=True)
class ResultCard:
    plugin: str
    status: str
    when_utc: str
    profile: str
    dry_run: bool
    lines: tuple[str, ...]
    assumed: tuple[str, ...]
    error: str | None
    stale: bool = False
```

`PlateView` gains `cards: dict[str, ResultCard]` (last field): one card per tool
that has a record in the run document (`doc.stages[name]`), none otherwise.
`status` is the record's `StageStatus` value; `when_utc` is `finished_utc`, else
`started_utc`, as `YYYY-MM-DD HH:MM:SS`; `profile` and `error` are the record's,
each on one line and cut as below. **`lines` come from the result only when the
status is `done`** (a stopped or failed record's values are not a result,
FM-154): one line per top-level key of `record.result` in its order, `assumed`
excepted — `<key>: <value>` for a string (newlines as spaces, cut to 80
characters and `…`), a bool, an int or `None`, `<key>: <value:g>` for a float,
`<key>: <n> items` for a list and `<key>: <n> entries` for an object; at most 8
lines, then `… <n> more`. `assumed` is the result's `assumed` list as strings (a
bare value is one entry; `()` when it has none), under the same rule as `lines`.
The card is built by `view()`, so it follows the run document, not the tick.

**A stale card says so** (#272). `stale` is `True` when the record's status is
`done` and `RunDocument.is_stale(plugin)`: the tool read an input that has been
produced again since, and the checklist beside it says `<plugin> read its inputs
from an earlier run; run it again`. The card **keeps** its `lines` and
`assumed`, and its header ends with `(stale)` (§3). `view()` passes
`doc.is_stale(name)` to the card's builder, `_card(record, *, stale=False)`,
which applies the status rule, so the rule is in one pure function.

- *A mark, not a card without values.* A stale `done` record's values are a
  result, of inputs that are no longer the document's: they are shown and
  marked. FM-154 hides the values of a record that never was a result (stopped,
  failed). The header already says every other reason the checklist gives for an
  unusable slot (a status that is not `done`, another profile, a dry run); stale
  is the one it did not.
- *Only a `done` record is marked.* `is_stale` ignores the status (measured, on
  `FakeCore`: a `failed` record that read an earlier input is stale), and a card
  that is not `done` has no values to mislead: its status already says `run it
  again`.
- `is_stale` is a pure read of the document that no cycle can make raise (the
  walk keeps its visited names), measured at 0.004 ms: `view()` calls it for
  each card.

**A card is bounded whatever its record holds** (#272). Measured on `FakeCore`,
2026-10-29, as the card is built by #270: 2000 assumptions of 300 characters
give a card of 620,035 characters, an `error` of 100 kB one of 100,038, and an
`assumed` that is one string of 1 MB one of 1,000,038. The bounds:

| What | Bound | When it is cut |
|---|---|---|
| `lines` | at most 8, `_CARD_LINES` | then `… <n> more` as the last line (as today) |
| `assumed` | at most 12, `_CARD_ASSUMED_LINES` (§17.12.12 D41: it was 8, the constant of `lines`) | then `… <n> more` as its **last entry**, so `card_text` shows `assumed: … 3 more` and needs no new code |
| a key, a string value, `profile` | 80 characters, `_CARD_CHARS` | the text and `…` (as today; `profile` is new) |
| an assumption, `error` | 600 characters, `_CARD_TEXT_CHARS` (new) | the text and `…` |

Each text is made one line first (`_flat`), then cut: `_cut(text, limit=_CARD_CHARS)`
takes the limit as a parameter, and a non-string item of `assumed` is `str()`-ed
before it, since it can print as long as it likes. 600 characters is more than
twice the longest assumption of a built-in plugin (236, the route's unlocked-frame
line for 1536 stops; measured), so no assumption a plugin writes today is cut,
and an error is a diagnosis whose end often says what to do, so it is cut late.
The worst card is about 7,000 characters (a prototype of the format, not the
code: a header with an 80-character profile, 8 lines of 166, 8 assumptions of
610, an error of 607), two orders of magnitude under the cases above; with the
12 assumptions of §17.12.12 D41 it is about 9,400. The run
document and the log hold the rest; a card never changes a record.
`profile` is cut so that the bound is the card's, not only two of its fields: a
profile longer than 80 characters then differs from `stand` and is named on
every card, which errs towards naming it.

**The code of this section's stale mark and bounds** (the `stale` field,
`_card`'s parameter, `_CARD_TEXT_CHARS`, the cut of `assumed`, `error` and
`profile`, and the line of `docs/ui/plate-page.md` that says what a card
shows) goes to the next issue that edits `controller.py`: **#262** (§9). Its
plan lists it as steps with the tests of #272's plan.

### 2.5 The strip and the checklist

`PageStatus` gains `stand: str`, its **first** field: the profile's
`microscope.name`, where ADR-0006 puts the stand's name. The checklist keeps
M3's slots in their order and appends every other slot that has a provider in
the document, by name, with `optional=True`: a third-party plugin's stage shows
without a line in `_CHECKLIST`.

## 3. The page (#28, `smc/ui/plate_page.py`)

- **The strip** starts with the stand: `status_line` gives `<stand> | XY ... |
  ...` (the rest as in M3).
- **The centre** is `pn.Tabs(("Plate", <the map's column>), ("Image", <the
  image's column>), dynamic=False)`: the plate map as today, and the image. The
  tabs are **not dynamic** (#297): a dynamic tab destroys the figure's view when
  another tab is shown, and bokehjs's `DataRange1d` keeps one bounds entry per
  view and never drops a dead one, so a map redrawn while *Image* was shown came
  back framed on the union of every plate it had drawn, and Reset and Refresh
  recomputed from the same entries. Bokeh keeps the view of a hidden tab and its
  size, so no figure is laid out at zero size. The checklist stays under the
  tabs, on both.
- **The image** is a `figure(match_aspect=True)` with one `image` glyph from an
  `image_source` (`ColumnDataSource` with the columns `image`, `dw`, `dh`),
  coloured by `LinearColorMapper(palette=Greys256, low=0, high=255)`. The data
  is `display_image(frame.image, bit_depth=frame.bit_depth)[::-1]`: Bokeh draws
  an image's first row at the bottom (its documented convention, not measured in
  a browser), so the flip puts the camera's top row on top. `dw` and `dh` are
  the **frame's** width and height in pixels, not the strided image's (FM-136),
  so the axes are camera pixels at any stride. The figure's title is
  `frame.summary`; before a frame, `no frame yet`.
- **Snap** is a button above the image, with a note beside it: `lacks(Camera)`
  when the stand has none (the button disabled), else empty. It is disabled,
  as every Run button, while an activity is going. A click calls `snap()` (an
  exception's message is the page's message, FM-98) and makes *Image* the active
  tab. The frame is drawn by the **tick** that first sees a new `frame().number`
  (within a second); a tick that sees the same number draws nothing.
- **The result card** of a tool is a `pn.pane.Str` under its Run button, never
  Markdown (a result's text is not markup, FM-139), built by a pure
  `card_text(card: ResultCard | None, *, stand: str | None = None) -> str`:
  `""` without a card, else the header `<status> <when_utc> UTC`, then
  ` on <profile>` when it is not `stand`, then ` (dry run)` when it was one,
  then ` (stale)` when `card.stale` (§2.4); then the `lines`, each indented by
  two spaces; then `assumed: <text>` per assumption; then `error: <error>`.
  `stand` is `PageStatus.stand`, keyword-only (the signature #270 applied, see
  its `## Plan deviation` on #28: the card alone cannot say what "this stand's"
  is). With `stand=None` (the view has not yet read the stand: its first
  `refresh()` draws before its first tick, which then draws the cards again) the
  profile is always told: a card never claims to be this stand's.
- **Tools under `More`** are sections like the others, in a last `Accordion`
  card.
- **Every handler is registered through `PlatePageView._handler`** (#277): it
  runs inside `pn.io.unlocked()`, and what it raises is the page's message
  (`that action failed on the page: <Exc>: <text> (see the server's log)`, the
  text cut to 300 characters), never only a traceback on the console. Panel runs
  a handler without the session's document lock when an event flushes a change
  it had queued (the Enter of a text field; a Run click right after a typed
  field), and the page's own Bokeh models are then written outside the lock
  (FM-171). The periodic `tick` and `frame_tick` are Bokeh callbacks, run
  locked, and are not wrapped; a method called directly, as the tests do,
  still raises.

Measured 2026-10-29 on a throwaway prototype (not committed), Panel 1.10.0 /
Bokeh 3.10.1 / Python 3.13.0 and Panel 1.9.4 / Bokeh 3.9.2 / Python 3.10.10,
under `warnings.simplefilter("error")`: `pn.Tabs(..., dynamic=True)` of a
`pane.Bokeh` and a `Column`, `Tabs.active = 1`, a `figure.image(image=, x=, y=,
dw=, dh=, source=, color_mapper=LinearColorMapper(palette=Greys256, low=0,
high=255))` with `uint8` data, a new `source.data` and `figure.title.text` all
build with `get_root()` and warn nothing; `button.clicks += 1` calls the
handler. Not measured then: a real browser (the tab switch, the image's
orientation and look).

Measured 2026-11-02 in headless Chromium 1248 (Playwright), Panel 1.10.0 / Bokeh
3.10.1 and Panel 1.9.4 / Bokeh 3.9.2, reading `Bokeh.documents[0]` (#297): with
`dynamic=True` the map's `DataRange1d._plot_bounds` held the bounds of the
nominal map's dead view and of the registered plate's, after a registration, a
snap on *Image* and the return to *Plate*, and the frame was their union (x
−80996 to 130496 µm for a plate of ±52800); with `dynamic=False` it held one
entry and the frame was the plate's alone (x ±78521, the canvas's aspect, 2.057
at 1008 x 490 px), after the same steps, after Reset and after Refresh. A
resize made while a tab is hidden was matched when it was shown (1.037 at 508 x
490, 2.057 back at 1008 x 490), and an image drawn while *Plate* was shown was
framed on the first show of *Image*. Not measured: Windows, and a live view
drawn by another session into the figure of a tab nobody looks at (ten frames a
second, localhost only).

## 4. Tests and failure modes (#28)

Tests named in the plan of #28. **Failure modes**: FM-98, FM-70, FM-117,
FM-125, FM-139, FM-145, FM-146, FM-147, FM-151, FM-154, FM-136, FM-73 (a
non-square frame in every image test), FM-44, FM-43, FM-36, FM-37, FM-113 (a
third-party plugin's `Params` read by `describe_params`).

## 5. Live view (#262)

- `live` is an activity (§2.1): `PlatePage.live(on: bool) -> None` starts a
  worker that snaps until its event is set and keeps each `Frame` (§2.2), as
  fast as the camera allows and at most 10 frames a second. STOP ends it as it
  ends a run (the event, then `microscope.stop()`).
- The page redraws the image on a second periodic callback of its own, faster
  than the 1 s tick, that does nothing but compare `frame().number` (FM-145);
  the status tick stays at 1 s.

### 5.1 The controller

```python
#: smc/ui/controller.py
LIVE_PERIOD_S = 0.1


class PlatePage:
    def live(self, on: bool) -> None: ...
    @property
    def is_live(self) -> bool: ...
```

- **`live(True)`** refuses as `snap` does (`RuntimeError`: `<name> is running`,
  `the page is closed`; `live is running` when live already goes). A stand
  without a `Camera` is the outcome `live: this stand has no Camera`, and no
  thread starts. Otherwise one `_start_activity("live", self._live)`, whose
  event the page keeps (`_start_activity` returns it).
- **`live(False)`** sets the event of the live it started, and only that one
  (compared by identity, never by the name `live`, so a plugin named `live`
  is not stopped), and returns at once: it never joins and never calls
  `microscope.stop()` (ending a live view is not an emergency; STOP is). It
  does nothing when no live goes, after `close()` included, and never raises.
- **`is_live`** is `True` while the activity going is the live that `live(True)`
  started: what the page's button reads.
- **The worker** takes frames through `_take_frame()`, the step `_snap` uses:
  `_take_frame() -> Frame | str` keeps and returns the `Frame`, or returns
  the failure as text without a prefix (`the camera returned a ... frame of
  shape ...; the page shows 2-D uint8 or uint16 frames`, `<Type>: <message on
  one line>`), so that no exception is kept (FM-98). `_snap` is
  `snap: <summary>` or `snap: <text>`, as in #28. After each frame the worker
  puts `Progress(plugin="live", done=<frames>, total=None, message="frames")`
  on the progress queue, so the run line reads `live: <n> frames` while it goes,
  and waits on its event for what is left of `LIVE_PERIOD_S` since the frame
  began (`max(0.0, ...)`): the cap is a period, so a camera slower than 10
  frames a second runs at its own rate.
- **Its outcome** (§6.3 adds what the last drive action and a switch-off at the
  end say after it): ended by its event (`live(False)`, STOP, `close()`): `live
  ended: <n> frames in <s:.1f> s` (the rate the owner reads at a stand); a
  frame that fails ends it: `live ended after <n> frames: <text>` (after the
  tries below for a device fault); the last good frame stays `frame()`. A live
  while the stand is halted ends at its first frame with the facade's refusal,
  as a snap does.
- **A snap that fails with a device fault is tried again** (#843). At the Ti2-E
  (session 8) the lamp's error -9 (`HardwareError: camera: snapImage() failed
  (Error in device "DiaLamp": ... (-9))`) ended live five times in about two
  minutes, and the next snap worked; a scan already tolerates failed fields
  (`max_failed_in_row`). `_take_frame` returns the text of a **bare**
  `HardwareError` (what the fault translator raises for a core's `RuntimeError`)
  as a private `str` subclass, `_DeviceFault`, so that its answer is still `Frame
  | str`; the loop tries that failure again up to `LIVE_SNAP_RETRIES = 3` times
  in a row, `LIVE_RETRY_WAIT_S = 0.5` apart, **both assumed** (nothing says how
  long a fault lasts; the log of the next live at the stand does). Each failed
  snap is one WARNING on `smc.ui.session` (`live: the snap failed after <n>
  frames (try <k> of 3): <text>`: a frame never logs, FM-148, and a failure is at
  most four lines in a row) and the run line reads `live: <n> frames; the camera
  failed, trying again (<k> of 3)` until a good frame, which also starts the
  count again. The wait is on live's event, so STOP and End live end it at once
  (FM-83), and the next turn of the loop takes a waiting drive action as between
  two frames: live goes on, and an action is dropped, or a switch-off run, only
  when live ends (FM-88, FM-180). No new series (§24.4): nothing moved. The
  fourth failure in a row ends live with `live ended after <n> frames: <text>
  (the snap failed 4 times in a row)`. **Every other failure ends live at the
  first one, as before**: a halt, a lock held by a hung driver (FM-15, a second
  snap would wait as long again), a stage still moving, a missing camera, a
  frame of the wrong shape; and a snap that fails after live was ended (End live
  while it was in flight) ends it with that error and no count, since a retry
  would be logged and never made. The strip is kept before the line is logged
  (FM-62). A camera that fails every other frame is not ended by the count (a
  good frame resets it); its log has one line per failure. **Known limits**: the
  class is the whole test, so a configuration error that the camera role raises
  as a bare `HardwareError` (the core's current camera is not the profile's) is
  tried again for its 1.5 s and says `the camera failed`; and a fault that
  outlasts 1.5 s ends live as before. The log lines are what the next session at
  the stand reads to set the two figures.

### 5.2 How live gives way

**A tool's Run and a Snap are refused while live goes** (`live is running`),
as every activity refuses another (§2.1), and their buttons are disabled; the
operator ends live with one click. Live is not ended for them:

- an action that silently ends what the operator is watching changes the
  screen with no word;
- ending live first means waiting for its worker (up to one exposure, seconds on
  a dim sample) either in a server callback, on the loop that handles STOP
  (FM-62, FM-148), or in a chained start with failure cases of its own;
- the rule costs no code: every button is already disabled while an activity
  goes (#28).

**A drive action is #263's** (§6): moving the stage and Z while watching is what
live is for (focusing, finding a field), so #263 decides how a drive action
reaches the stand while live goes without two threads on the devices (for
example, the live worker runs a queued drive action between two frames).
A drive click on the map (`goto`) stays refused: it is a
run of the `goto-well` plugin, which writes a record (§6.3). The refusal says why and what to press
(`GOTO_REFUSED_DURING_LIVE`, §23 D6; the other activities keep `live is running`).

### 5.3 The page

```python
#: smc/ui/plate_page.py
FRAME_TICK_MS = 100


class PlatePageView:
    live_button: pn.widgets.Button

    def on_live(self) -> None: ...
    def frame_tick(self) -> None: ...
```

- **Live** is a button beside Snap. Its label is `Live`, and `End live` while
  `page.is_live`; it is disabled with `lacks(Camera)`'s note on a stand without
  a camera, and while an activity other than this live goes. **A click does
  what the label it shows says** (#287), not what the controller's state is at
  the click: the label is what the last tick drew, up to a second ago, and the
  click reads it, `starting = self.live_button.label != "End live"`, then calls
  `page.live(starting)` (an exception's message is the page's message, FM-98);
  starting it makes *Image* the active tab; then `tick()`, which draws the label
  again. The two labels are constants of the module, the one `_draw_buttons`
  draws and the one the click reads. So a **stale *Live*** (another tab started
  live less than a tick ago) is refused by the controller, `live is running`, and
  does not end that tab's live; and a **stale *End live*** (live ended in the
  last second: a frame that failed, another tab's *End live*) ends nothing and
  starts nothing, in particular no live on the camera that just failed: the
  outcome under the strip already says why it ended, and the redrawn label is
  the answer to the click. Both were the opposite of the label while the click
  read `page.is_live` (a `live ended after 0 frames: …` on a camera that had just
  failed; the first tab's live ended by the second's click). Residual: the label
  is the server's copy of what the browser draws, so a click made while a new
  label is on its way acts on the newer one; not removable without a token in
  the click.
- **`frame_tick()`** calls `_draw_frame()` and nothing else: no `status()`, no
  `view()`. `build` registers it with `FRAME_TICK_MS` beside the tick
  (`TICK_MS`, unchanged), so a session has two periodic callbacks, both its
  own (FM-146). The tick keeps its `_draw_frame()`, which draws nothing when
  `frame_tick` already drew that number.
- `FRAME_TICK_MS` matches `LIVE_PERIOD_S`: a faster callback would find no new
  frame, a slower one would drop frames the camera took.
- **A live frame is not an ended activity** (#272). `live` is **one** activity
  (§2.1): one `_start_activity("live", …)` and one worker whose loop keeps each
  `Frame` through the step `_snap` uses, and which never calls `snap()` or
  `_start_activity` again. A frame raises `frame().number` and nothing else; the
  activity's end (STOP, `live(False)` or an exception) raises `activities_ended`
  once, as any activity's does. Measured on `FakeCore`, 2026-10-29: five
  successive `snap()` calls raise the count from 0 to 5, so a live built as a
  loop of snaps would refresh every open tab at the frame rate: on a 1536-well
  plate, 122 kB of wells re-sent to each browser up to 10 times a second (§2.1).
  The plan names the test: the count is the same after several frames of a live
  that goes, and one higher after it ends
  (`test_live_frames_do_not_count_as_ended_activities`).
- How live gives way, and the redraw period, are §5.2 and §5.3.
- Measured here: the demo camera snaps in 10.8 ms (92 frames a second), a frame's
  conversion takes 0.8 ms and a new `source.data` 0.02 ms: nothing on the server
  limits 5 frames a second on the demo. The demo test measures the frame step
  with the cap's wait taken out, and the cap is proved on an owned clock,
  because a timed wait returned late on the macOS runner (inferred from CI logs,
  not probed on it, #311). What a browser
  shows, locally and over RDP, is the owner's to measure, and is ADR-0006's
  revisit criterion for Panel.
- Measured while planning #262 (2026-10-29, Python 3.13.0, the demo stand, a
  throwaway subclass of `PlatePage` with §5.1's loop): `_snap`'s step takes
  10.9 ms, of which `microscope.state()` 0.14 ms; over 2 s, 20 frames at the
  cap; `activities_ended` unchanged while live goes and one higher after
  `live(False)`; a snap while live goes refused with `live is running`; STOP and
  `close()` end it within one period (`close_lines`: the stop note, then `live
  ended: 3 frames in 0.2 s`). Not measured: `state()` on a real stand, read once
  per frame, which lowers the rate by what it costs.

## 6. Drive (#263)

Fixed by #263's plan (2026-10-30). The drive actions are written **once**, in a
module that both the command line and the page call (principle 5: the page's
control *is* the command's call, not a copy of it); the page runs them on its
worker (§2.1) and, while live goes, on the live worker between two frames.

Measured 2026-10-30 (Python 3.13.0, `FakeCore.demo_like()` and Micro-Manager's
demo devices, a throwaway script): the turret's labels are `Nikon 40X Plan Fluor
ELWD`, `Nikon 10X S Fluor`, `Objective-2`, `Nikon 20X Plan Fluor ELWD`,
`Objective-4`, `Objective-5`, at `Nikon 10X S Fluor` after an open; `select`
without `confirm` raises `SafetyRefusedError` whose `how_to_force` is `pass
confirm=True once the stage is clear`, and with it turns and switches an engaged
autofocus off (it stays off); `engage()` returns `True` and locks; a Z jog of 5
µm with the autofocus engaged returns 5.0 and leaves it engaged (the interlock);
an XY jog of (100, −10) lands at (100.005, −10.005) on the demo (12.5 ms) and
exactly on the fake. In dry run `select` returns the label and the turret stays,
and `engage()` returns `True` with the autofocus still off, while **switching
off is sent in dry run**: an engaged autofocus reads off after `disengage()`, and
a light that reads on reads off after `set_on(False)` (`set_on(True)` returns
`True` and the light stays off). **The demo's
`light_source` is `LED`, a `State` device**: `is_on()` is `None` and `set_on`
raises `HardwareError` (`light_source 'LED' (a State device) has no on/off that
smc knows; switch the light with its shutter (Shutter)`); a profile that assigns
`light_source = "White Light Shutter"` gives a light that switches and reads back,
on the fake and on the demo. On the Ti2-E the role is `DiaLamp`, a `Shutter`
(m2 §8). `Microscope.close()` stops what moves and unloads; it switches nothing
off, so a light or an autofocus that a command left on stays as the stand keeps
it.

### 6.1 The actions (`smc/drive.py`, new)

```python
@dataclass(frozen=True, slots=True)
class DriveResult:
    text: str
    reached: bool = True
```

```python
def jog_xy(
    microscope: Microscope, dx_um: float, dy_um: float, *, force: bool = False
) -> DriveResult: ...
def jog_z(
    microscope: Microscope, dz_um: float, *, force: bool = False
) -> DriveResult: ...
def set_objective(
    microscope: Microscope, label: str, *, confirm: bool
) -> DriveResult: ...
def engage_autofocus(microscope: Microscope) -> DriveResult: ...
def disengage_autofocus(microscope: Microscope) -> DriveResult: ...
def switch_light(microscope: Microscope, on: bool) -> DriveResult: ...
def move_xy(microscope: Microscope, x_um: float, y_um: float) -> DriveResult: ...
def move_z(microscope: Microscope, z_um: float) -> DriveResult: ...
def read_autofocus(microscope: Microscope) -> AutofocusReading: ...
def um_text(value: float) -> str: ...
def xy_text(position: XY) -> str: ...
def z_text(z_um: float) -> str: ...
```

```python
@dataclass(frozen=True, slots=True)
class AutofocusReading:
    text: str
    engaged: bool | None
    known: bool
```

- Each one is `microscope.require(<capability>)` and **one** capability call, the
  one its command made or makes: `XYStage.move_by_um(dx, dy, force=force)`,
  `ZStage.move_by_um(dz, force=force)` (the interlock's default,
  `keep_autofocus=True`), `ObjectiveTurret.select(label, confirm=confirm)`,
  `Autofocus.engage()` (the profile's lock timeout; no `timeout_s`),
  `Autofocus.disengage()`, `LightSource.set_on(on)`. They raise what the
  capability raises (`CapabilityMissingError`, `SafetyRefusedError`,
  `MicroscopeHaltedError`, the facade's `ValueError` for an unknown label, …):
  the command maps it to its exit code, the page to its outcome text. No module
  but `smc.hardware` is reached; no guard is added or skipped here.
- `reached` is `False` when the call returned but the stand is not where it was
  asked to be: the command prints the text as an error and exits 1, the page
  shows it as the outcome. A dry-run text is always `reached=True`: nothing was
  asked of the stand but what dry run sends.
- **The texts** (`text`), each read back from the stand after the call, never
  from what was asked (FM-155, FM-167):

  | Action | Done | Dry run |
  |---|---|---|
  | `jog_xy` | `XY (x, y) µm`, the returned position | `[dry-run] would move to XY (x, y) µm; the stage is at XY (x, y) µm` |
  | `jog_z` | `Z z µm`, the returned position | `[dry-run] would move to Z z µm; the drive is at Z z µm` |
  | `set_objective` | `objective '<current()>'`; when `current()` is not `label`: `objective '<current()>', although '<label>' was asked`, `reached=False` | `[dry-run] would turn to '<label>'; the turret is at '<current()>'` |
  | `engage_autofocus` | `True`: `autofocus locked`; `False`: `autofocus did not lock; it is off`, `reached=False` | `[dry-run] would engage the autofocus; <describe_autofocus>` |
  | `disengage_autofocus` | `read_autofocus(...).text`; `reached=False` unless `engaged is False` | the same, then ` (dry run: switching off is sent all the same)` |
  | `switch_light(on=True)` | the readback: `light on`; `light off, although on was sent` with `reached=False` | `[dry-run] would switch the light on; it is <on, off or ?>` |
  | `switch_light(on=False)` | `light off`; `light on, although off was sent` with `reached=False` | `light off (dry run: switching off is sent all the same)` |

  Positions are `smc stage jog`'s: two decimals, `-0.00` shown as `0.00`
  (`um_text`, `xy_text` and `z_text`, which are `cli.py`'s `_um`, `_xy` and `_z`
  moved here; `cli.py` imports them). Labels are `repr`-quoted, so an empty
  position reads `''` (FM-125). `describe_autofocus(state: MicroscopeState) ->
  str` is `smc.hardware.microscope`'s `_describe_autofocus`, made public under
  that name (in the module's `__all__`; `Microscope.describe` calls it as
  before). The dry-run texts of `jog_xy` and `jog_z` are the ones `smc stage
  jog --dry-run` and `smc z jog --dry-run` print today, read again from the
  stage after the call.
- **`move_xy` and `move_z`** (#295) are `smc stage move` and `smc z move`:
  `require` and **one** call, `XYStage.move_to_um(x, y)` or
  `ZStage.move_to_um(z)`, and the texts of the two jogs, which one private helper
  builds for all four (the dry-run tail "would move to ...; the stage is at ..."
  is written once; before #295 `cli.py`'s `_move_xy` and `_move_z` held a second
  copy, which go). The page has no absolute move: its own is `goto-well`.
- **A decision is read from a field, never from a text** (#295, FM-155).
  `read_autofocus` reads `state()` **once** and gives: `engaged`, the state's
  `autofocus_engaged`; `known`, `autofocus_known(state)`, a public function of
  `smc.hardware.microscope` that `describe_autofocus` itself calls (`False` exactly
  when the words are `autofocus ?`: a read that the answer needs failed); and
  `text`, `describe_autofocus(state)`, to which an unknown state adds its causes,
  once each, in brackets, **each on one line** (`" ".join(cause.split())`: a driver's
  multi-line message must not reach a one-line outcome). `disengage_autofocus` is
  `reached` when `engaged is False`; `engage_autofocus`, after a `False`, says `it is
  off` when `engaged is False` and `<text>` otherwise; `smc autofocus get` exits 1
  when `not known`. No decision compares a string, so rewording `describe_autofocus`
  cannot flip a `reached`. `autofocus_text` (a string) goes: it was `read_autofocus(...).text`.
  The controller's `status()` calls `describe_autofocus(state)` and no longer keeps
  its copy `_autofocus_words`.

### 6.2 The commands (`smc/cli.py`)

```
smc objective get  [-p PROFILE]
smc objective list [-p PROFILE]
smc objective set LABEL [--confirm] [--dry-run] [-p PROFILE]
smc autofocus get  [-p PROFILE]
smc autofocus engage    [--timeout-s S] [--dry-run] [-p PROFILE]
smc autofocus disengage [--dry-run] [-p PROFILE]
smc light get [-p PROFILE]
smc light on  [--dry-run] [-p PROFILE]
smc light off [--dry-run] [-p PROFILE]
```

- Three groups beside `stage` and `z`: `objective_app` (help `The objective
  turret; a turn needs --confirm.`), `autofocus_app` (`The autofocus (Nikon
  PFS, Zeiss Definite Focus): engage, disengage, read.`) and `light_app` (`The
  light source: on, off, read.`), registered as `objective`, `autofocus` and
  `light`, each `no_args_is_help=True, rich_markup_mode="rich"` as `stage_app`.
- Each command goes through `_drive_command` (`_Reported`,
  `Microscope.open(profile, dry_run=dry_run)`), calls its action of §6.1 and
  prints `result.text` with `_say`, or with `_fail` and exit 1 when `not
  result.reached`. None of the three groups below prints `_say_stop_refused`'s
  line: none sends a move to `xy_stage`, `focus` or `autofocus_offset` that a
  refused stop leaves running (a turret cannot be stopped at all, and an
  engage's Z move is stopped by switching the autofocus off, which the stop does
  first, FM-117; `_drive_command`'s docstring says so). A stand without the
  capability exits 1 with `CapabilityMissingError`'s text, as `smc stage get`
  does.
- `smc stage jog` and `smc z jog` call `jog_xy` and `jog_z`, and (#295) `smc
  stage move` and `smc z move` call `move_xy` and `move_z`, all four through
  `_drive_command` with the line `_say_stop_refused` prints for `xy_stage` or
  `focus`; their options, texts and exit codes do not change (their tests pin
  them).
- **An empty turret position** (#295) is named by an empty `LABEL`: `smc objective
  set "" --confirm`. Windows PowerShell 5.1 drops an empty argument on its way to
  a program, so there it is `smc objective set '""' --confirm`; `cmd.exe` and the
  page take `""` and the choice `(no label)`. This is PowerShell's documented
  behaviour, not measured here (§9.1); `docs/ui/plate-page.md` says it.
- **`objective set`**: `--confirm` (help: `The stage is clear: turning the turret
  can drive an objective into a loaded plate.`) is passed as `confirm=`. A refusal
  for the missing confirmation exits 2 with the facade's reason and the hint
  `re-run with --confirm once the stage is clear` (`_CONFIRM_HINT`, passed as
  `force_hint=` to `_Reported`, as `_JOG_FORCE_HINT` is for a jog). A label that
  the turret does not have is the facade's `ValueError`, caught by the command
  and printed with `_fail`, exit 2: nothing was sent (the facade checks the
  confirmation first, then the label). `LABEL` is matched exactly as the turret
  names it (`smc objective list` prints them).
- **`objective get`** prints `objective '<label>'`; **`objective list`** one line
  per label in the turret's order, `'<label>'`, and `  (current)` after the
  current one. **`autofocus get`** prints `describe_autofocus(state)`, then
  `; ` and `read_in_range`'s clause when it is not empty (m2 §12.13 D17, #574):
  `in range: yes|no`, or `in range: ? (<cause>)`; its exit code follows the state
  alone. **`light
  get`** prints `light on`, `light off`, or, when `is_on()` is `None`, `light
  <device()>: no on/off that smc knows` (exit 0: a reading, not a failure).
- No option takes a free number here (FM-32) but `autofocus engage --timeout-s`
  (m2 §12.13 D17, #574): it is passed to `engage(timeout_s=…)`, whose own check
  (finite, in (0, 600] s, above `settle_s`) refuses it before anything is sent,
  exit 2 with that text. None forces a guard: the confirmation is the turret's
  only guard that the operator answers.

### 6.3 The controller (`smc/ui/controller.py`)

```python
class PlatePage:
    def jog_xy(self, dx_um: float, dy_um: float) -> None: ...
    def jog_z(self, dz_um: float) -> None: ...
    def objective(self, label: str, *, confirm: bool) -> None: ...
    def autofocus(self, on: bool) -> None: ...
    def light(self, on: bool) -> None: ...
    def objective_labels(self) -> tuple[str, ...]: ...
    def light_lacks(self) -> str | None: ...
    def jog_limits_um(self) -> tuple[float, float]: ...
```

- **Names.** Each action is a drive action named as its command: `stage jog`,
  `z jog`, `objective set`, `autofocus engage`, `autofocus disengage`, `light
  on`, `light off`. The name is the activity's (§2.1: `stage jog is running`)
  and its outcome's prefix: `<name>: <result.text>`, or `<name>: <Type>:
  <message on one line>` for an exception, kept as text (FM-98), as a snap's.
  The page never passes `force=True`; `objective` passes the `confirm` it is
  given (the page's confirm button gives `True`, §6.4).
- **One private helper**, `_drive(name, capability, action)`, with `action:
  Callable[[], DriveResult]`, does what every action does, in this order:
  1. the page is closed: `RuntimeError("the page is closed")`;
  2. an activity goes that is not the live this page started (compared by
     identity, as `is_live`): `RuntimeError("<its name> is running")`, as
     `_refuse_if_busy`;
  3. `lacks(capability)` (and, for `light(True)`, `light_lacks()`): the outcome
     `<name>: <reason>`, and nothing starts or waits, as a snap without a camera;
  4. **live goes**: the action is handed to the live worker (below), and
     `_drive` returns;
  5. otherwise `_start_activity(name, body)`, whose body runs the action and
     returns its outcome text. The activity ends as every activity does, and
     raises `activities_ended` (§2.1's rule holds: every open tab refreshes).

  `light(False)` is never held back by `light_lacks()`: a light whose on/off smc
  does not know gets the facade's own error as its outcome, which says to use
  the shutter.
- **A drive action while live goes** runs on the live worker, **between two
  frames**: there is one thread on the devices, live goes on, and a frame
  taken after the action shows where it went (focusing and finding a field).
  The page keeps **one** waiting action, `_drive_waiting: _Handed | None`, under
  `_lock`, where `_Handed` is a `NamedTuple` of `name: str`, `run: Callable[[],
  str]` and `switch_off: bool` (#295: `True` for `light off` and `autofocus
  disengage`, the two switch-offs; `_drive` takes it as a keyword, default
  `False`). While an action runs on the live worker, `_drive_running: str | None`
  holds its name, under `_lock` (#295: what a capture reads, below):
  - `_drive` takes `_lock`; if `_current_run` is no longer that live, or the
    live's event is set, it raises `RuntimeError("live is ending")`; if an
    action already waits,
    `RuntimeError("<its name> is waiting")` (a second click is refused, never
    queued: a queue would move the stage after the operator stopped clicking);
    otherwise it keeps the action and returns.
  - `_live`'s loop, at the top of each turn, before the frame: under `_lock`,
    takes the waiting action unless the event is set and sets `_drive_running`
    to its name; outside the lock runs it, then, under `_lock`, puts its outcome
    text in `_outcome`, clears `_drive_running`, and logs it at INFO (a drive
    action is logged; a frame never is, FM-148). A drive action that fails is its
    outcome and **live goes on**; only a frame that fails ends live (§5.1). The
    loop keeps the outcome text of the **last** action it ran (#295: below).
  - Whatever ends the loop (the event, a failed frame), a `finally` **sets the
    live's event**, then takes the action still waiting, under `_lock`:
    - **any action but a switch-off is dropped**: it is **never sent**, and the
      live's outcome ends with `; <name> was not run`. STOP, End live, `close()`
      and a failed frame therefore never leave a move, a turn or an engage to be
      sent after them (FM-88's shape);
    - **a switch-off is run** (#295), once, on the live worker, after the loop and
      outside the lock, as any drive action runs (`_drive_running` holds its name,
      its outcome is `<name>: <text>`, a failure is that text and never raised,
      FM-98), and its outcome ends the live's. Dropping it left the light on
      after a STOP (measured on `FakeCore.demo_like()` with the White Light
      Shutter: `light off` clicked behind a frame, then STOP: `live ended: 1
      frames in 0.0 s; light off was not run`, and the light still read on). It
      is the safe call the facade never refuses, also while halted (measured: on a
      halted facade `switch_light(off)` and `disengage_autofocus` run and read back
      `light off` and `autofocus off`, a jog is refused), and it sends **no move**,
      so FM-88's reason for dropping a restore step does not apply to it: a
      switch-off is not a restore and moves nothing. STOP does not wait for it
      (`stop()` takes no lock and joins nothing, FM-70); `close()` waits for it
      within `_CLOSE_WAIT_S`, as for a frame.

    The event is set first because a failed frame ends the loop without it: a
    `_drive` that took the lock after the drop would otherwise keep an action
    that no loop takes. Since the event is only ever set and `_drive` reads it
    under the lock, an action is either taken by the loop, run at the end or
    dropped, or refused, never lost.
  - **What live's outcome says** (#295). Before, `_start_activity` replaced the
    outcome of the last drive action with live's own at the end, and only the log
    kept it. Now live's outcome is `live ended: <n> frames in <s:.1f> s` (or `live
    ended after <n> frames: <text>`, §5.1), then, each only when it exists: `;
    <outcome of the last action the loop ran>` (it begins with `<name>: `), then
    `; <outcome of the switch-off run at the end>` or `; <name> was not run`.
    Example: `live ended: 2 frames in 0.1 s; stage jog: XY (100.00, -50.00) µm;
    light off: light off`. Only the last action's outcome is kept: the earlier
    ones were on the strip while live went, and the log has every one.
  - The action waits for at most what is left of the frame in flight and of
    `LIVE_PERIOD_S`.
  - Measured on a throwaway subclass of `PlatePage` with this loop
    (2026-10-30, `FakeCore.demo_like()`, a 10 ms camera): a jog during live was
    taken 86 to 93 ms after the click, the next frames carried the new position,
    `is_live` stayed `True` and `activities_ended` did not change; a second jog
    while one waited was refused with `stage jog is waiting`; a jog left waiting
    at STOP was dropped and the stage did not move; after a frame that failed,
    a jog ran as its own activity and raised `activities_ended` by one.
  - It is **not** an activity: it does not raise `activities_ended` (§2.1, what
    an activity does while it goes is never an activity), so no tab redraws the
    plate's wells for it; the strip and the stage's marker follow on the next
    tick from `status()`.
- **A jog is one activity per click.** The page has no repeat while a button is
  held: Panel's button sends a click, not a press and a release, and a repeat
  that waits for a release the browser may never send (a lost focus, RDP) keeps
  moving. The step is the operator's choice (§6.4).
- **Halted**: a move, a turn, an engage and a light on are refused by the
  facade (`MicroscopeHaltedError`'s text is the outcome); `autofocus(False)` and
  `light(False)` run, since the facade never refuses switching off. The
  controls are not disabled while halted: the refusal says why.
- **A capture reads the stage, so it is refused while the stage is about to move
  or moves** (#295). `capture_centre` and `capture_wall`, after their argument
  checks (a bad `side`, a well that is not on the plate: `ValueError`, as before)
  and before they read the stage, raise `RuntimeError("<name> is running")` when
  an activity other than this page's live goes (a run, a snap, a drive action of
  its own, `connect`, `disconnect`: `goto-well` and every plugin that moves the
  stage are runs), and, while live goes, `RuntimeError("<name> is waiting")` when
  an action waits and `RuntimeError("<name> is running")` when one runs on the
  live worker (`_drive_running`). Before, a capture clicked behind a jog recorded
  the stage *before* the jog (measured: a jog of 500 µm waiting behind a frame,
  `capture_centre` returned (0, 0), and the stage then went to (500, 0); the same
  with a jog that ran on the live worker, whose `_drive_waiting` was already
  empty), and the capture takes no busy check at all, so a `goto-well` run's
  stage is read mid-route by the same code. A live with no action waiting or
  running does not refuse: a frame moves nothing.
  The check takes `_lock` briefly and is not atomic with the read: the window is
  one `position_um()` call, for an operator clicking in two tabs. The view's
  capture buttons are disabled for the same states as a courtesy (§6.4); the
  controller is the guard (FM-169).
- `objective_labels()` is `ObjectiveTurret.labels()` as a tuple, `()` when the
  stand lacks a turret or the read fails. **A failure is logged at WARNING once**
  (#295) and not again until a read succeeds or the connection changes: the tick
  reads it again while the choices are empty (§6.4), and a line a second would
  fill the log and block the loop that handles STOP (FM-62, FM-148; measured: five
  failing reads logged five lines).
- `light_lacks()` is `lacks(LightSource)`, else, when `LightSource.is_on()`
  reads `None`, `the light source <device()> has no on/off that smc knows`,
  else `None`. A read that raises is `None` (the click then says what fails).
  The answer is kept after the first read that does not raise: a device's type
  does not change while the stand is held. **One read a tick** (#295): `status()`
  reads `is_on()` on every tick, so it hands its result to `light_lacks()` for the
  stand it read: a read that did not raise gives the answer (and keeps it), and
  one that raised gives `None` without a second read (measured: a failing
  `is_on()` was called twice a tick, by `status()` and by `light_lacks()`).
  `light_lacks()` called before any `status()` reads for itself.
- `jog_limits_um()` is `(guard.max_jog_um, guard.max_z_jog_um)` of a
  `smc.hardware.safety.Safety(max_jog_um=profile.safety.max_jog_um,
  max_z_jog_um=profile.safety.max_z_jog_um)` (#295): `Safety` is the class the
  facade enforces the jog with and the one that owns "no `max_z_jog_um` means
  `DEFAULT_MAX_Z_JOG_UM`", so the controller no longer repeats that rule and
  imports `DEFAULT_MAX_Z_JOG_UM` no more. It reads the profile and not the facade,
  because the page builds its steps while the stand may be closed (§7.3). What the
  page's step choices are bounded by (§6.4).
- `goto` (a click on the map in drive mode) is a run of the `goto-well` plugin,
  which writes a record: it stays refused while live goes, with `GOTO_REFUSED_DURING_LIVE` (§23 D6).

### 6.4 The page (`smc/ui/plate_page.py`)

```python
#: smc/ui/plate_page.py
XY_STEPS_UM = (1.0, 10.0, 100.0, 1000.0)
Z_STEPS_UM = (0.5, 1.0, 5.0, 10.0, 50.0)
```

```python
class PlatePageView:
    xy_step_select: pn.widgets.Select
    z_step_select: pn.widgets.Select
    jog_buttons: dict[str, pn.widgets.Button]
    z_buttons: dict[str, pn.widgets.Button]
    autofocus_on_button: pn.widgets.Button
    autofocus_off_button: pn.widgets.Button
    objective_select: pn.widgets.Select
    objective_button: pn.widgets.Button
    objective_confirm: pn.Row
    objective_confirm_text: pn.pane.Str
    objective_confirm_button: pn.widgets.Button
    objective_cancel_button: pn.widgets.Button
    light_on_button: pn.widgets.Button
    light_off_button: pn.widgets.Button
    drive_note: pn.pane.Str

    def on_jog(self, direction: str) -> None: ...
    def on_z(self, direction: str) -> None: ...
    def on_autofocus(self, on: bool) -> None: ...
    def on_objective(self) -> None: ...
    def on_objective_confirm(self) -> None: ...
    def on_objective_cancel(self) -> None: ...
    def on_light(self, on: bool) -> None: ...
```

- **The region** is ADR-0006's *Drive*: at the top of the right-hand column,
  above the tools, under a bold `Drive` (as `Run document`). Top to bottom: the
  XY pad (`jog_buttons` keyed `up`, `left`, `right`, `down`, labelled `↑`, `←`,
  `→`, `↓`, with `xy_step_select`, `XY step`), the focus (`z_buttons` keyed
  `up`, `down`, labelled `Z +`, `Z −`, with `z_step_select`, `Z step`), the
  autofocus (`Autofocus on`, `Autofocus off`), the objective (`objective_select`,
  `Change objective`, and the confirmation row, hidden), the light (`Light on`,
  `Light off`), then `drive_note`.
- **Axes**: the pad is in the stage's axes, as `smc stage` (`X right, Y up`) and
  the plate map: `→` is `jog_xy(+step, 0)`, `↑` is `jog_xy(0, +step)`. `Z +` is
  `jog_z(+step)`. How the camera's image is turned against the stage is not
  known here: a stand where `↑` moves the image down is the owner's finding (§13
  says it, from the camera calibration).
- **Steps**: the selects' options are `{f"{step:g} µm": step}` for the steps of
  `XY_STEPS_UM` and `Z_STEPS_UM` that do not exceed `jog_limits_um()`; defaults
  `100 µm` and `1 µm` (the largest offered step when the default is not
  offered). A profile whose limit is under every step offers the smallest one,
  and the facade's refusal says why.
- **The objective's confirmation** (FM-14). `objective_select` offers
  `objective_labels()`, an empty label shown as `(no label)` (`{label or "(no
  label)": label}`), and starts at the current objective. **The select follows
  the turret until it has, once** (#295): each tick, while the select has not been
  set, sets it to `status.objective` when that is one of its options, and only
  then is it set; a read that failed gives `None`, and the next tick tries again
  (before #295 the first tick counted, and a first `current()` that raised left
  the select on its first option: *Change objective* then turned to that option
  and not to the objective in place; measured with a fake whose first `current()`
  raised: the select stayed on `Nikon 40X Plan Fluor ELWD` while `Nikon 10X S
  Fluor` was in place). After that the tick never changes it (the strip says which
  objective is in place); a change of connection starts it again (§7.3). Setting
  it disarms a confirmation armed meanwhile (the select's own watcher), so the
  turn that follows is always to a label the operator chose after the sync.
  **The choices are read again while there are none** (#295): a tick that finds
  `objective_select.options` empty on a connected stand calls
  `page.objective_labels()`; when it returns labels, the options are set and the
  sync above starts again. Before, one failed `labels()` at the build disabled
  the control for the life of the tab (measured: still `{}` and disabled after
  later ticks that would have read). The failing read is logged once (§6.3).
  `Change objective`
  **arms**: it keeps the chosen label, shows `objective_confirm` with the text
  `Turn the turret to '<label>'? A turn can drive an objective into a loaded
  plate: check that the stage is clear. The autofocus is switched off and not
  engaged again.` and its `Turn the turret` (`color="danger"`) and `Cancel`
  buttons. `Turn the turret` calls `page.objective(<the armed label>,
  confirm=True)` and disarms; `Cancel` disarms; a change of `objective_select`
  disarms; so does a tick that finds the drive controls disabled. A `Turn the
  turret` click with nothing armed (a stale browser) turns nothing and says
  `choose the objective again`.
- **Disabled**: every drive control is disabled while an activity other than
  this page's live goes (`status.running is not None and not page.is_live`),
  and **enabled while live goes**. A control is also disabled when its stand
  lacks its capability, and `drive_note` says why, one line per reason:
  `<control>: <lacks(...)>` for `XYStage` (the pad), `ZStage` (focus),
  `Autofocus`, `ObjectiveTurret` (or, with a turret, `objective: its positions
  could not be read` when `objective_labels()` is `()`), and `light:
  <light_lacks()>`. Measured on Panel 1.10.0 and 1.9.4: `clicks += 1` on a
  disabled button **still calls its handler** on the server (a browser holds a
  click on a button it shows disabled; one that has not yet drawn the change
  sends it), so the controller's refusals are the guard and the button's state
  only a courtesy; every handler goes through `_try` as the others do. **The
  capture buttons** (*Capture centre*, *Capture wall*, #295) are disabled with the
  stand closed, as before, and now also while an activity other than this page's
  live goes (`running is not None and not page.is_live`): the controller refuses a
  capture then (§6.3), and the button says so before the click. While live goes
  they stay enabled: only the controller knows whether an action waits or runs,
  and its refusal is the message.
- **The labels are the options' keys, so equal labels collapse** (#295, noted and
  not coded around): `{label or "(no label)": label}` has one option for two
  positions that share a label, or for two empty ones, and the layer addresses a
  turret position by its label too (`select(label)`), so the limit is the layer's
  and not the page's. Whether Micro-Manager allows such labels on a real stand is
  not known (§9.1).
- **Each handler** calls its controller action through `_try` (a refusal is the
  page's message, FM-98) and then `tick()`, as `on_snap`.
- Widget spellings that do not warn on the lab's Panel (FM-147, measured on
  1.10.0 and 1.9.4 under `warnings.simplefilter("error")`): `label=`, not
  `name=`; `color="danger"`, not `button_type=`.

### 6.5 Tests and failure modes

Tests are named in #263's plan, and in #295's for the follow-ups above.
**Failure modes**: FM-14, FM-12, FM-88, FM-89,
FM-118, FM-117, FM-64, FM-98, FM-70, FM-44, FM-96, FM-73, FM-125, FM-147,
FM-151, FM-155, FM-167, FM-36, FM-37, FM-32, FM-43, FM-45, FM-47, FM-161. #295
adds FM-180 (a drop at STOP that also drops the safe call) and FM-181 (a position
recorded while a move waits or runs).

### 6.6 A jog that leaves a well with the autofocus on (#454)

**Merging this section decides it** (with m3 §5.6). The page's XY moves are
two: a drive click (or *Go to*) runs `goto-well`, which switches an engaged
autofocus off before its move (m3 §5.6); and the pad's jog (`jog_xy`, steps up
to 1000 µm, §6.4), which sent `drive.jog_xy` with PFS left as it was. A jog is
the way to look around one well under lock at the 40× (Z varied by 1.7 µm over
1.4 mm inside C4, PFS locked, m2 §12.11.1), so PFS stays on for a jog that
stays inside one well, and is switched off before one that may leave it.
Which jogs stay inside a well is m3's notion, read on the page's map, not the
layer's (m2 §12.11 D9, *Not chosen*: no radius). Measured on the demo
96-well estimate (`main` 26d912b): A1's disc has a radius of 3200 µm, so a
point 2600 µm from its centre lies 500 µm inside the wall and one 2800 µm
from it does not.

**D1. The rule.** A jog **stays inside one well** when the map places the
plate and both its start (the stage's position, read just before the move)
and its target (start + step) lie `JOG_WALL_MARGIN_UM = 500.0` µm or more
inside the same well (`WellGeometry.contains(..., margin_um=...)`). Any other
jog **may cross a wall**. The map places the plate when its pose is
*registered* or *seed*, or *estimated* with a plate the operator chose; not
when it is *unplaced*, *estimated* with the placeholder plate, or when the run
document cannot be read (unknown counts as crossing, FM-19).
- **The margin, chosen**: the holder's estimate can be a few hundred µm off
  (m3 §5.5), and the map draws a registered plate at its registration's
  positions, not shifted to the objective in use (m3 §18.3), whose offset on
  the Ti2-E is not measured. A jog that ends within 500 µm of a wall switches
  PFS off one step early. A well shrunk by the margin is convex (a disc or a
  rectangle) and the pad jogs along one axis at a time, so a jog that keeps
  PFS on never leaves the well on its way.
- **A sequence of jogs** over the plastic between two wells is caught at the
  first one whose target is not 500 µm inside the start's well.

**D2. What `jog_xy` does.** The geometries and whether the map places the
plate are read in `jog_xy`, in the caller's thread, as `goto` reads them
(`_document()`, `_geometries()`, `_plate_chosen`), with no lock held across a
device call (FM-70). The action handed to `_drive("stage jog", XYStage, …)`
(an activity, or between two frames of live) is then, on the worker:
1. the stand is in dry run, or has no autofocus (`get(Autofocus)` is
   `None`): `drive.jog_xy`, as today;
2. `is_engaged()`; off: `drive.jog_xy`, as today;
3. on (searching counts as on): the stage's position (`XYStage.position_um()`),
   then `jog_crossing(geometries, placed, start, target)`; `None` (it stays
   inside one well): `drive.jog_xy`, as today;
4. otherwise `disengage()` and `is_engaged()` again, then `drive.jog_xy`, and
   the outcome says it first.

`jog_crossing(geometries: Sequence[WellGeometry], placed: bool, start_um:
tuple[float, float], target_um: tuple[float, float]) -> str | None` is a pure
function in `smc/ui/controller.py`: `None` when the jog stays inside one well,
else the reason, one of `the map does not place the plate`, `it does not
start 500 µm inside a well`, `it leaves <well>`.

**D3. Texts** (the outcome, `stage jog: …`, as every drive action's, §6.3):
- switched off: `stage jog: the autofocus was switched off before the move
  (<reason>), so that no lock crosses a well's wall: engage it again here;
  <drive.jog_xy's text>`, `reached` as the jog's;
- switched off, then the jog raised (a halt, a soft limit): `stage jog: the
  autofocus was switched off before the move (<reason>), so that no lock
  crosses a well's wall; then the jog failed: <Type>: <message>`. The
  switch-off is said whatever the jog does;
- a read or the switch-off raised (`is_engaged()`, `position_um()`,
  `disengage()` or the read after it): `stage jog: the autofocus could not be
  switched off before the move (<Type>: <message>): the stage did not move,
  and PFS may still be on: switch it off, then jog again`. A failed position
  read with the autofocus on gives the same text: the jog cannot be judged, and
  nothing moves;
- still on after the switch-off: `stage jog: the autofocus still reads on
  after it was switched off before the move: the stage did not move: switch it
  off at the stand, then jog again`.
The texts are built from the error's text in the handler and returned after
it (FM-98); the action never raises for these cases.

- **Not chosen**:
  - *Switching off before every jog with PFS on*: the operator could no longer
    look around a well under lock at the 40×, which is what PFS is for.
  - *Refusing a jog that may cross with PFS on*: one more click (*Autofocus
    off*) for the same end state.
  - *The same in `smc stage jog`* (ADR-0006 principle 5): the command has no
    plate and no map; the layer does not know wells (m2 §12.11 D9). Its
    procedure stays m2 §12.11.3 step 3.
  - *Engaging it again after the jog*: m3 §5.6 D1's *Not chosen*.
- **Not here**: the Z jog (`jog_z`), which the layer's interlock suspends and
  relocks (FM-12); the tools run from the page (m3 §5.6, *Not here*).

**Tests of #454**: the pure rule on a 96-well estimate (inside, one step past
the margin, the plastic, another well, an unplaced map, the placeholder
plate); the controller on `fake_microscope` with the recording `_Autofocus`
fake: a jog inside one well with PFS on keeps it on, one that leaves switches
it off first and says so, an autofocus that is off is never switched, nothing
in a dry run, the three failures each moving nothing, and the jog handed to
live. **Failure modes**: FM-19, FM-45, FM-70, FM-98, FM-223.

## 7. The stand's lifetime and the service (#264)

Fixed by #264's plan (2026-10-30). Until #264, the command opens the stand when it
starts and holds it until Ctrl-C. A service runs for weeks, and a stand that smc
holds cannot be taken by NIS-Elements or ZEN. So the stand's lifetime becomes the
operator's: **Connect** opens it and **Disconnect** releases it, on the page. The
server's lifetime stays the command's.

**Decided with the owner (2026-10-30)**:

- **The page listens on `localhost` only**, as a service too, and the command
  has no option to change it. The page has no login (M3 §15.3), so whoever
  reaches the port can move the stage. From a desk, the route is the PC's remote
  desktop. ADR-0006's "served from a lab server" needs an ADR first, which
  decides authentication (who may drive which stand, over TLS). Until then it is
  not allowed.
- **The page always starts with the stand closed**, from a console as in a
  service. There is no `--connect`: the page behaves one way, and a service that
  starts at boot, or restarts after a crash, never takes the stand from the
  vendor's software.

**Also decided here**:

- The page connects to **the profile the command names**. ADR-0006's row of
  stands under *Connect* is not built: one PC serves one stand, and the demo is
  another `smc ui -p demo` on another port.
- The profile is read **once**, when the command starts, as today: the strip, the
  jog limits and the run document's checks use it while the stand is closed.
  A profile edited on disk takes effect when the command, or the service,
  restarts.

**Decided in #305's plan (2026-11-03)**, after the review of #264's PR:

- **A Disconnect whose `close()` raised `MicroscopeBusyError` keeps the facade**,
  so that the page tells the truth (the stand is still held) and Disconnect can
  retry. Any other error from `close()` lets the facade go, as before.
- **The facade reports a failed unload** (`Microscope.unload_error`, m1 §7), and
  `close()` still does not raise for it: a command that did its work must not exit
  1 because a driver would not let go, and its ERROR line is already printed.
  Disconnect says `may still be held`, never `released`.
- **The page counts its own lock-free reads** and Disconnect waits for them,
  bounded (§7.2, *Reads in flight*). The facade is not changed for it.
- **`release()` waits for a connect that is still opening**, bounded, inside the
  service's stop budget, and the closing lines say what became of it.
- **The log**: `smc ui` puts `smc.ui` at INFO (§7.1), so the page's outcomes and
  STOP's note are in the service's log without `-v`. The console holds one line
  per record: the CLI gives a root that has no handler its own for the command's
  life, so that a library's module-level `logging` call cannot configure it
  (m1 §9, FM-266).

### 7.1 The command (`smc/cli.py`)

The options are §1's, unchanged. What changes is the order:

1. The checks are as they are today, and so are their texts and exit codes:
   - the page word;
   - `--run-doc`;
   - the `ui` extra;
   - the port;
   - `Profile.load` (a profile that does not load exits as today);
   - `RunDocument.load_or_new`.
2. Unless `--dry-run`, `_say_stop_refused(loaded.safety)` prints the line, when
   the profile declares one. Since #305 the helper takes the profile's safety
   section (`SafetySection`) and not the facade, so that the decision lives in one
   place: the three commands that hold a stand pass `microscope.profile.safety`,
   and this one passes the profile it has loaded, before any stand is open.
3. `controller = PlatePage.closed(loaded, path, dry_run=dry_run)`, then
   `plate_page.serve(controller, port=port)`. From the command's start to its end,
   the `smc.ui` logger is at INFO if it was above (`-v` and `--debug` keep their
   lower levels), and put back after, so the log holds what the page did (§7.4).
4. Whatever ends `serve`, a `finally` calls `controller.close()`. An inner
   `finally` then calls `controller.release(sys.exc_info()[1])`, which is the
   exception the command is unwinding with, or `None`. The stand is released
   whatever ends this, a second Ctrl-C during the wait included (FM-71), as the
   `with Microscope.open(...)` block did, and the release ends the facade as that
   block's exit did: a Ctrl-C leaving it is noted with the motions still tracked
   (m2 §11.11 E6). An error that `release()` raises is reported by `_Reported` as
   the `with` block's was.
5. `close_lines` and `close_ended` are read **after** the release, because
   `release()` may add to them (a Connect that was still opening, §7.2). The exit
   code is as today (§1, M3 §15.3).

The help says:

> Serve the plate page (needs the ui extra): connect the stand, click wells, run
> the tools, snap a frame.
>
> The page starts with the stand closed: Connect opens the profile's stand and
> Disconnect releases it, for NIS-Elements or ZEN. Every tool button is a plugin
> run with the parameters smc run takes, so each has a command-line equivalent,
> and each tool shows its last result. Ctrl-C sends a stop to any move under way
> and tells what is going to stop, then ends the server, then releases the
> stand. A stand that refuses stop() lets a sent move run to its target, and
> the line printed says what each stop did.

### 7.2 The controller (`smc/ui/controller.py`)

```python
#: smc/ui/controller.py
NOT_CONNECTED = "the stand is not connected"


class PageStatus:
    ...
    connected: bool = True  # the last field


class PlatePage:
    def __init__(
        self,
        microscope: Microscope,
        run_doc: Path,
        *,
        opener: Callable[[], Microscope] | None = None,
        entry_points: Iterable[EntryPoint] | None = None,
    ) -> None: ...
    @classmethod
    def closed(
        cls,
        profile: Profile,
        run_doc: Path,
        *,
        dry_run: bool = False,
        opener: Callable[[], Microscope] | None = None,
        entry_points: Iterable[EntryPoint] | None = None,
    ) -> PlatePage: ...
    @property
    def connected(self) -> bool: ...
    def connect(self) -> None: ...
    def disconnect(self) -> None: ...
    def release(self, unwinding: BaseException | None = None) -> None: ...
```

**Building the page**

- `PlatePage(microscope, run_doc)` starts **connected** to that facade, as every
  test and notebook builds it today.
- `PlatePage.closed(profile, run_doc, dry_run=...)` starts **closed**. It is
  what `smc ui` builds.
- The page keeps the profile (`_profile`) and the dry run (`_dry_run`), and takes
  them from the facade when it is given one. Every read that does not need the
  stand uses them instead of `self._microscope.profile` and `.dry_run`:
  - `status().stand`, `status().dry_run` and `status().stop_refused`;
  - the profile and dry run that `run()` hands `check_ready`;
  - `_unusable`;
  - `jog_limits_um()`.

  The checklist, the plate map, the selection and the result cards therefore
  work with the stand closed.
- `opener` is the connection: a call that returns an open facade. It defaults to
  `Microscope.open(profile, dry_run=dry_run)`, which is looked up **when Connect
  calls it**, so that a test's `monkeypatch.setattr(Microscope, "open", ...)` is
  the one used. The import of `Microscope` stays out of the module's top: it is
  inside the private function `_open_stand(profile, dry_run)`.
- `closed` builds the instance with `cls.__new__(cls)` and a private
  `_setup(...)`, which `__init__` also calls, so `__init__`'s signature does not
  change for its 79 callers.
- `connected` is `self._microscope is not None`.

**Connect and Disconnect are activities** (§2.1). Each one starts on the worker
under its name, `connect` or `disconnect`, raises `activities_ended` when it ends
(every open tab then calls `refresh()`), and is refused while another activity
goes with `<name> is running`. So **Disconnect is refused while a run, a snap,
live or a drive action goes**, and no activity can find the facade changed under
it.

- **`connect()`** checks, in this order:
  1. The page is closed: `RuntimeError("the page is closed")`.
  2. Another activity goes: `RuntimeError("<name> is running")`.
  3. The page is already connected: the outcome `connect: <stand> is already
     connected`, and no thread starts.
  4. Otherwise it starts the `connect` activity, whose body:
     - calls `opener()`. An exception becomes the outcome `connect: <Type>:
       <message on one line>`, kept as text (FM-98). That covers a
       `CoreError` from a stand that NIS-Elements holds, and a `ProfileError`
       for a `[sample]` stand.
     - then takes `_lock`. **When the page was closed meanwhile** (`close()`
       gave up waiting for a slow open), it does not keep the facade: it releases
       it outside the lock, and the outcome is `connect: <stand> was opened after
       the page closed, and released`. A stand is never left open with no owner.
     - otherwise keeps the facade, clears `_stop_note` (a new facade is not
       halted) and clears `_light_lacks_found`.
     - **when the activity's event is set** (STOP was pressed while the stand
       connected), it calls `self.stop()` on the new facade, so the stand is
       halted as the operator asked. The outcome then ends with `, and halted:
       STOP was pressed while it connected`.
     - The outcome is `connect: <stand> connected, <n> devices`, where `<n>` is
       `len(microscope.devices)`, then ` (dry run)` when it is a dry run.
- **`disconnect()`** checks, in this order:
  1. The page is closed: `RuntimeError("the page is closed")`.
  2. Another activity goes: `RuntimeError("<name> is running")`.
  3. The page is not connected: the outcome `disconnect: the stand is not
     connected`, and no thread starts.
  4. Otherwise it starts the `disconnect` activity, whose body:
     - under `_lock`, drops the facade (`_microscope = None`) and clears
       `_light_lacks_found`;
     - **outside** the lock, waits for the reads that started on that facade
       (*Reads in flight*, below), for at most `_READS_WAIT_S` (5 s);
     - **outside** the lock, calls `Microscope.close()`. That stops what still
       moves, then unloads every device, and it switches nothing off: a light
       or an autofocus stays as the stand keeps it (§6);
     - has one of these outcomes, in this order of precedence:
       - `close()` raised `MicroscopeBusyError`: `disconnect: MicroscopeBusyError:
         <message on one line>; the stand is still connected`. Nothing was
         unloaded and `close()` may be called again (m1 §7), so **the page keeps
         the facade**: it puts it back under `_lock`, unless the page is closed,
         and is then connected again, with Disconnect a click away. A page that
         shows `not connected` for a stand this process still holds would be a
         lie, and a stand held until the process ends, with no way to retry, was
         the first version's gap (#305);
       - `close()` raised anything else: `disconnect: <Type>: <message on one
         line>`, and the page has let go of the facade for good (it may be half
         unloaded);
       - `close()` returned and `microscope.unload_error` is not `None`:
         `disconnect: <stand> may still be held: its devices did not unload
         (<unload_error on one line>); restart smc ui before another program
         takes it`. The page is not connected, and a later Connect says what
         happened;
       - otherwise `disconnect: <stand> released`, then `, with <n> read(s) still
         in flight after 5 s` when the wait for the reads gave up.
  - The facade is dropped **before** it is closed, so no read that starts after
    the drop reaches a closed facade.
  - Measured (§7.5): a closed facade's `state()` reads `HardwareError ...
    another program holding it` for XY and Z, which would mislead, and its
    `has(XYStage)` still answers `True`.
- **`release(unwinding=None)`** releases the facade the page holds, if any:
  - It is for the command, after `close()`. Before it, it raises
    `RuntimeError("release() comes after close()")`, because the facade could
    otherwise be pulled from under an activity.
  - **A `connect` that `close()` gave up on is waited for**, for at most
    `_RELEASE_WAIT_S` (8 s), with `join()`'s slices (FM-83): `close()` waited its
    own 10 s, and the worker's late release (above) can only run while the process
    lives. `close()` keeps the name of the activity it gave up on, so that the wait
    is the same whether the connect ended before `release()` began or after.
    10 + 10 (the server's stop) + 8 is 28 s, inside `AppStopMethodConsole 30000`
    (§7.4). Only a `connect` is waited for: a run stuck in a vendor call is not
    made to wait longer, and `Microscope.close()` below meets it as before. What
    became of the connect is a closing line, added to `close_lines`:
    - it ended: its own outcome (`connect: <stand> was opened after the page
      closed, and released`, or what the opener raised), and `close_ended` is
      `True`: the stand is not held;
    - it did not: `connect: <stand> is still opening after <n> s: the process
      ends now, and whether the stand is left connected is not known`, with
      `<n>` the two waits' sum, and `close_ended` stays `False` (exit 1).
  - It drops the facade under `_lock`, waits for the reads in flight (below),
    then ends the facade as the `with Microscope.open(...)` block did, outside
    the lock: `microscope.__exit__(...)` with `unwinding`, so that a Ctrl-C the
    command is unwinding with is noted with the motions still tracked, as
    `Microscope.__exit__` does (m2 §11.11 E6). That is what a second Ctrl-C during
    `close()` lost when `release()` called `close()` directly. It raises what
    `close()` raises. A failed unload is not raised: `close()` logs it as an ERROR,
    which the command prints at any level, as it does for every other command.
  - It is idempotent, and it does nothing on a page that holds no facade.
  - It releases a facade handed to the constructor too. The tests that build a
    page over a fixture's facade never call it.
- **`close()`** keeps its contract: it stops the activity, waits up to
  `_CLOSE_WAIT_S`, never releases the stand, and never raises for a refused
  stop. Once it has run, `connect` and `disconnect` refuse with `the page is
  closed`. A `connect` still opening when the wait ends releases what it opens
  (above).

**What needs the stand, when the stand is closed** (principle 1: disabled with the
reason, never failing when pressed):

| Call | With the stand closed |
|---|---|
| `lacks(capability)` | `NOT_CONNECTED`, checked first. So a snap, live and every drive action have the outcome `<name>: the stand is not connected`, through the paths they already have (§2.2, §5.1, §6.3), and start nothing. `light_lacks()` gives the same. |
| `run(plugin, ...)` | after `_refuse_if_busy`, the outcome `<plugin>: the stand is not connected`, and no thread starts. `smc run` opens the stand for every plugin, so the page's Run needs it too. `goto` is a run of `goto-well`. |
| `_blocked(doc)` | every tool, `NOT_CONNECTED`, ahead of any other reason: what the tool's note says. |
| `capture_centre`, `capture_wall` | `RuntimeError(NOT_CONNECTED)`, through a private `_stand() -> Microscope` that raises it. |
| `objective_labels()` | `()` |
| `stop()` | sets the activity's event as before. The note is `<prefix>the stand is not connected: nothing to stop`, with the usual `<name> told to stop; ` prefix. It never raises. |
| `resume()` | `RuntimeError(NOT_CONNECTED)` |
| `status()` | `PageStatus(connected=False, ...)`: `stand`, `dry_run`, `running`, `progress`, `outcome`, `stop_note` and `stop_refused` as when connected; `xy_um`, `z_um`, `objective` and `light_on` are `None`; `autofocus` is `"?"`; `moving` and `problems` are `()`; `halted` is `False`. |
| `frame()` | the last frame, kept: it is a picture taken, with its time. |

- **`status()` and the facade.** `status()` reads the facade once, into a
  local, and reads the stand from that. If the page no longer holds that facade
  after the read, because a `disconnect` dropped it meanwhile, the status is the
  closed stand's. The stand's read is never reported as a fault of a stand that
  was released.
- **Every other method** that reads the facade on the server's loop
  (`lacks`, `objective_labels`, `light_lacks`, the captures) also takes it into
  a local first, never `self._microscope` twice.
- **A halt does not outlive the facade.** The note of a STOP stays after a
  Disconnect. A Connect clears it, because the new facade is not halted.
  `smc` commands each open a fresh facade too.

**Reads in flight (#305).** The facade's reads take no lock, by design (FM-70): a
status tick, the light's and the turret's reads, a capture's position and STOP
all reach the devices while an activity holds the microscope lock. So
`unloadAllDevices` could run while one of them was inside the core, which was
reproduced on `FakeCore` (§7.5). `Microscope.close()` cannot see them: the page
holds the reads, and Disconnect is what makes the race a normal path. So the
page counts its own, with no lock.

- A private class `_Reading(readers, page)` is the registration. Its `__enter__`
  adds a token to the page's set `_readers` **first**, then returns the facade
  the page holds (or `None`); its `__exit__` discards the token. A class, not a
  `@contextmanager` (FM-98, FM-92), and `set.add` and `set.discard` take no lock
  and are atomic, so STOP can use it (FM-70).
- The order is the whole point. A reader that gets the facade registered before
  it took it; Disconnect drops the facade, then looks at the set. A reader that
  took the facade before the drop is therefore in the set when Disconnect looks,
  and one that comes after the drop gets `None`.
- **Which methods are reads**: `status`, `light_lacks`, `objective_labels`,
  `capture_centre`, `capture_wall` and `stop`. `lacks`, `_blocked` and `run` only
  look at which capabilities the roles give, which is no device read.
- **`_wait_for_reads()`** polls the set every 10 ms for at most `_READS_WAIT_S`
  (5 s, as long as a slow device read, and a hung one is not waited on for ever,
  FM-15) and says how many were left. `disconnect` and `release` call it after the
  drop and before `close()`. When it gives up, `close()` unloads under the read,
  which fails with a line on the page and never a crash (`_handler`), and the
  outcome says so.
- **STOP is a read that never waits.** It registers, sends the stop to the facade
  it took and unregisters: a Disconnect that began meanwhile waits for it, so the
  stop reaches loaded devices. A STOP that finds the facade dropped says `not
  connected: nothing to stop`, and `Microscope.close()` stops what still moves
  before it unloads.
- A token leaked by a Ctrl-C between `add` and the `with` body (FM-65) costs one
  `_READS_WAIT_S`, never a hang. Only the main thread gets a Ctrl-C, and it
  reads only in `stop()`, so a second Ctrl-C inside it is the one case.

### 7.3 The page (`smc/ui/plate_page.py`)

```python
class PlatePageView:
    connect_button: pn.widgets.Button
    disconnect_button: pn.widgets.Button
    connection_text: pn.pane.Str

    def on_connect(self) -> None: ...
    def on_disconnect(self) -> None: ...
```

- **The region** is ADR-0006's *Connect*: a row **above** the strip, made of
  `Connect`, `Disconnect` and `connection_text`.
- `connection_text` depends on the state:
  - closed: `<stand> is not connected: Connect opens it, and the controls that
    need the stand are disabled until then`;
  - connected: `Disconnect releases <stand> for another program (NIS-Elements,
    ZEN)`;
  - while the `connect` activity goes (`status.running == "connect"`):
    `connecting <stand>…`, and while `disconnect` goes: `disconnecting
    <stand>…`. On a slow stand the row would otherwise say `Connect opens it`
    beside a greyed-out button, and the page would look stuck (#305);
  - in every case, then ` (dry run)` when it is a dry run.

  This one line is the reason for every control that needs the stand.
- **Disabled**:
  - `Connect` while connected, or while an activity goes;
  - `Disconnect` while closed, or while an activity goes (live included);
  - the capture buttons while closed, and while an activity other than this page's
    live goes (#295; the controller refuses a capture then, `_refuse_if_moving`,
    `connect` and `disconnect` included).

  Each controller method refuses on its own, so a click on a disabled button is
  refused all the same (FM-169).
- **The handlers** call `page.connect` and `page.disconnect` through `_try` (a
  refusal is the page's message, FM-98), then `tick()`, as `on_snap` does.
- **Closed, the regions say it**:
  - the strip: `status_line` gives `<stand> | not connected`, then `| DRY RUN`
    when it is a dry run, and nothing else;
  - the tools' notes: `_blocked`;
  - `snap_note`: `lacks(Camera)`;
  - `drive_note`: the one line `the stand is not connected`, not five.
- **The objective's choices follow the connection.** The tick keeps the
  `connected` it last saw. When `status.connected` changes, it reads
  `page.objective_labels()` again, sets `objective_select.options` (as
  `_build_drive` does), lets the next tick set the select to the objective in
  place, and disarms the confirmation. The drive region is built once per
  session, while the stand may be closed. `jog_limits_um()` comes from the
  profile and does not change.

### 7.4 The service (`docs/ui/service.md`, new)

NSSM, as the lab runs `nikon-control`'s dashboard
(`nikon-control/docs/windows-deploy.md`). The document gives the commands to
install, start, stop, restart and remove the service, named `smc-ui`, and says
what it changes for whoever uses the PC. It fixes the following:

- **What the service runs**: the venv's `python.exe -m smc.cli ui -p <profile>
  --run-doc <absolute path> --port 5006`. It is **two processes** on Windows
  (corrected by #305; #264's plan said one): a venv's `Scripts\python.exe` is
  itself a launcher (a copy of `venvlauncher.exe`) that runs the base interpreter
  as a child, as the `smc.exe` console script does, and the interpreter that holds
  the stand is that child. It shares NSSM's console, so the Ctrl-C reaches it;
  that is to be checked at a stand (§9.1).
- **The account**: the Windows account for which Micro-Manager, the vendor
  drivers and the venv were set up on that PC, given as `ObjectName .\<account>
  <password>`. It is not `LocalSystem`, which has none of that account's
  environment.
- **The working directory and the environment**:
  - `AppDirectory` is the checkout, whose `profiles\` is on the search path;
  - `AppEnvironmentExtra` is `SMC_PROFILES=<site profiles>` and `PYTHONUTF8=1`.
    The log is a file, which Windows would otherwise write in cp1252 (FM-20).
- **The log**:
  - `AppStdout` and `AppStderr` are both `C:\smc\logs\smc-ui.log`;
  - rotation is on (`AppRotateFiles 1`, `AppRotateOnline 1`, `AppRotateBytes
    10485760`).
- **The stop**: NSSM's first stop method is a Ctrl-C to the console it creates.
  That is the command's own Ctrl-C (§7.1, FM-143): the activity is told to
  stop, then the server stops, then the stand is released. NSSM waits only 1.5 s
  by default before its next method, and ends with `TerminateProcess`. So
  `AppStopMethodConsole 30000` covers `close()`'s 10 s, the server's 10 s and
  `release()`'s 8 s wait for a connect still opening (§7.2). A `Microscope.close()`
  that waits for a hung driver is bounded by `device_timeout_ms` (60 s by
  default) and cannot be fitted in: NSSM then ends the process, as it always did.
  `AppNoConsole` stays `0`: without a console, there is no Ctrl-C.
- **The start**: `Start SERVICE_AUTO_START`. `AppExit` stays at its default,
  `Restart`, with NSSM's throttle. A restart never takes the stand, since the
  page starts closed.
- **What it changes for whoever uses the PC**:
  - **The port is always held**. A `smc ui` started by hand on 5006 is refused
    with `port 5006 is in use`: use `http://localhost:5006/`, or give another
    `--port`.
  - **The stand is held only between Connect and Disconnect.** While it is
    held, NIS-Elements, ZEN and the `smc` commands cannot open it: Disconnect
    first. Disconnect switches nothing off.
  - **Anyone logged on to the PC** (any account, at the PC or over RDP) reaches
    `localhost:5006` and can drive the stand. There is no login.
  - **The service survives a logoff and a reboot**, and starts with the stand
    closed.
  - **Files**: the run document and what the tools write belong to the service's
    account, so their folder must be writable by it. A service does not see
    mapped drive letters (`Z:`): give local or UNC paths.
  - **Restarts**: a changed profile, or another run document, needs `nssm set
    smc-ui AppParameters ...` or `nssm restart smc-ui`. A restart ends a run
    that is going, as Ctrl-C does.
  - **What the page says** goes to the log file, not to a console. Since #305
    the command puts the `smc.ui` logger at INFO (§7.1), so the file holds each
    activity's outcome (`connect: ... connected`, a failed Connect, `disconnect:
    ... released`) and STOP's note, as well as every warning and error. The
    format has no time (`%(levelname)s %(message)s`): a timestamp is the
    owner's to ask for, as it changes every `smc` log line.
- **Stopping the PC**: Disconnect first. How long Windows lets a service stop at
  shutdown is not known here.

### 7.5 Tests and failure modes

The tests are named in #264's plan.

**Failure modes**: FM-98, FM-70, FM-71, FM-92, FM-143, FM-146, FM-149, FM-151,
FM-169, FM-161, FM-117, FM-125, FM-44, FM-96, FM-43, FM-45, FM-36, FM-37, FM-20,
FM-24, FM-69. #305 adds FM-15, FM-49, FM-62, FM-65, FM-83 and three new
entries, named by what they say, whose ids the develop session takes when it
writes them: an unload during an unlocked read; a documented log content that the
default level drops; a venv's `python.exe` that is a launcher with a child
process (Windows).

**Measured 2026-11-03** (#305; Python 3.13.0, `FakeCore.demo_like()` and
`Profile.demo()`; throwaway scripts):

- **An unload during a lock-free read.** A `state()` replaced by a wrapper that
  holds inside the read (an `Event`): `close()` from another thread returned, and
  the core listed only `Core`, while the read was still inside it.
- **`close()` that raises.** With the microscope lock held by another thread and
  `_lock_timeout_s = 0.2`, `close()` raised `MicroscopeBusyError` after 0.20 s, with
  `_closed` still `False` and 14 devices loaded; once the lock was free, a second
  `close()` unloaded them. After an `unloadAllDevices` that raises,
  `close()` returned normally with `_closed` `True` (so a retry is a no-op),
  which `Microscope.unload_error` reports (m1 §7).
- **`sys.exc_info()` in a `finally`**: in the inner `finally` of a `try/finally`
  that an exception unwinds, `sys.exc_info()[1]` is that exception, and `None` on
  the normal path. It is what the command passes to `release()` (§7.1).
- **The three mechanisms of §7.2**, on a throwaway subclass of `PlatePage`
  (`mypy --strict` clean): a `status()` held inside its read kept Disconnect from
  unloading (14 devices while it held, `Core` alone after it ended, and its
  status read `connected=False`); with the wait shortened to 0.2 s, Disconnect
  unloaded under the read and said so; a Disconnect whose `close()` raised
  `MicroscopeBusyError` left the page connected, and a second one released; a
  connect still opening when `close()` gave up (wait 0.2 s), with `release()`
  waiting, returned after 0.60 s, with the outcome `connect: demo was opened
  after the page closed, and released` and the core listing only `Core`.

**Measured 2026-10-30** (Python 3.13.0, on the demo, `demo-sample` and
`FakeCore.demo_like()`; throwaway scripts):

- **Opening and closing the demo stand**:
  - `Microscope.open("demo")` on a worker thread takes 6 ms, then 2 ms to open
    again after a close; `demo-sample` takes 17 ms, then 8 ms;
  - the facade is then used from the main thread (a snap, a jog), and closed
    from a third thread;
  - a closed facade's `state()` has `xy=None` and the errors `xy:
    HardwareError: ... No device with label "XY"; check the device: power,
    cable, another program holding it` (and Z's), and `has(XYStage)` is still
    `True`;
  - a `FakeCore` facade, once closed, lists only `Core` among its loaded
    devices, which is what a test checks to see a release. Two `close()` calls
    are harmless.
- **The activities**, on a throwaway subclass of `PlatePage` with
  `disconnect`/`connect` built on `_start_activity`:
  - a disconnect then a connect each raise `activities_ended` by one;
  - a connect whose opener was still waiting when `close()` gave up (wait
    shortened to 0.2 s) released, once the open ended, the facade it opened,
    with the outcome above;
  - with the facade dropped, today's `status()` and `stop()` raise
    `AttributeError`, which §7.2 replaces.

**Not measured (#305)**: an unload during a read on a real core (whether MMCore
survives it is not known here: the page treats it as a failure to avoid);
`device_timeout_ms` at its default in a Disconnect
that waits for a hung driver; the log's growth at INFO.

**Not measured**: a stand opened on a worker thread. Until #264, the command
opened the stand on the main thread. A vendor adapter that cares which thread
loaded it is the owner's finding (§9.1).

## 8. The first run (#293)

Fixed by #293's plan (2026-11-02). The owner followed the plate-scan workflow on
`demo-sample` from `docs/ui/plate-page.md` and found it hard. **Decided with the
owner (2026-11-02)**, the four points that cost the most, which are #293's
acceptance criteria:

- **registering the plate** needed a terminal command with a JSON `refs`, or the
  7 minutes of `plate-finding`;
- **which tool comes next, with which values** (`coverage` 0.4, `detector` =
  `blobs`) had to be known and typed;
- **where the files are** (the run document, the report, the export) was known
  only from the terminal;
- **choosing the wells**: a click selects a well, and the *Wells* box does not
  show it.

Also decided with the owner: **on a stand whose profile has a `[sample]`, the page
registers the plate in one click from the sample's known geometry**, and says
that those positions come from the profile and are not measured. Captures, when
the operator made any, win.

The page gains a **next step**: the tool the run document needs next, the values
this stand suggests, why each one, its command, and one Run button. Nothing moves
without that click, and the button is `run(plugin, pairs)` with the pairs the
step shows, the call its command makes (principle 5). The guide is computed from
the run document's checklist, the page's selection and captures, and the
profile; it holds no state of its own and adds no region of its own to
ADR-0006's picture (principle 3): it is the head of the tool panel.

### 8.1 What the profile suggests (`[suggest]`, `smc/hardware/profile.py`)

Stand-specific knowledge goes into the profile. A new optional table, one entry
per plugin:

```toml
[suggest.scan-plan]
params = ["coverage=0.4"]
why = "a scan covers 40 % of each well, so that a few wells take seconds on the demo stage"

[suggest.cells]
params = ["detector=blobs"]
why = "the synthetic cells are bright round spots that the trained model does not see; on a real sample blobs are not cells"
```

```python
class SuggestSection(_Section):
    params: tuple[str, ...]
    why: str


class Profile(_Section):
    ...
    suggest: dict[str, SuggestSection] = Field(default_factory=dict)
```

- `params` are `smc run --param` pairs, as written on the command line: the
  suggestion **is** the command's call. The model checks their shape only, since
  `smc.hardware` imports no plugin. Each item has an `=` and a key with no
  surrounding space, else `each item of params is key=value, as smc run --param
  takes it; got '<item>'`. A key is given at most once, else `'<key>' given
  twice`. At least one item is required.
- `why` is one non-empty line (the page shows it on one line), else `why is one
  line that the page shows; give a non-empty text without a newline`.
- The table's keys are plugin names. Whether such a plugin exists and takes those
  keys is checked by the page (§8.3), not by the profile.
- `_allowed_keys` names `SuggestSection`'s keys for an unknown key in any
  `[suggest.<name>]`, so the refusal lists `params, why`.
- `[suggest]` is allowed on every stand, unlike `[sample]`. In this issue,
  `profiles/demo-sample.toml` gains the two entries above, with these texts.
  `demo.toml`, `Profile.demo()` and the Nikon profiles gain none: what a real
  stand suggests is the owner's call after a session there.

### 8.2 The sample's references (`smc/testing/sample_stand.py`)

```python
def sample_refs(section: SampleSection) -> tuple[WellRef, ...]: ...
```

These are the wells of `suggested_refs(section.plate)` (A1 and the two far
corners, the plugin's own choice: A1, A12 and H1 on 96 wells), in that order.
Each centre comes from the `useq.WellPlatePlan(plate, a1_center_xy=_a1_of(section),
rotation=section.rotation_deg)` that `scatter_cells` draws the cells in, so the
references and the pixels share one source of truth.

The function lives beside the sample, not in the page: it is the sample's truth,
and the controller imports it inside the step's code, only when the profile
has a `[sample]`. `smc.cli` already imports this module for `smc doctor`.

Measured 2026-11-02 (Python 3.13.0, a throwaway script): `calibrate` fitted back
the sample's A1 and rotation exactly, residual 0 to 1.5e-11 µm, nothing
assumed, for four cases:

- the default 96-well plate, centred;
- A1 at (−40 000, 25 000) µm, turned 3°;
- a 384-well plate turned −2.5° (A1, A24, P1);
- a 6-well plate (A1, A3, B1).

### 8.3 The next step (`smc/ui/guide.py`, new; `smc/ui/controller.py`)

```python
#: smc/ui/guide.py: no Panel, no device
SELECT_WELLS = (
    "select the wells to scan: click them on the map, or type a range in Wells "
    "(A1:D6, C*, all)"
)
CAPTURE_WELLS = (
    "centre a well under the objective (Live and the Drive pad), click it on the "
    "map and press Capture centre; a second well, far from the first, fits the "
    "rotation too"
)


@dataclass(frozen=True, slots=True)
class NextStep:
    plugin: str | None
    params: tuple[str, ...]
    why: tuple[str, ...]
    command: str
    blocked: str | None


def next_slot(checklist: Sequence[CheckItem]) -> CheckItem | None: ...
def command_line(
    plugin: str,
    params: Sequence[str],
    *,
    profile: str,
    run_doc: Path,
    dry_run: bool,
) -> str: ...
```

```python
#: smc/ui/controller.py
class PlateView:
    ...
    next_step: NextStep | None = None  # the last field


class ToolView:
    ...
    suggested: tuple[tuple[str, str], ...] = ()  # (key, value)
    suggested_why: str | None = None


class PlatePage:
    @property
    def run_doc(self) -> Path: ...
```

`guide.py` imports `CheckItem` from the controller only for typing (`if
TYPE_CHECKING`), and the controller imports `guide.py`.

**`next_slot`** is the first item of the checklist that is not `optional` and
whose `state` is not `ok`, else `None`. The optional slots (`camera-calibration`,
`timings`, a third party's) are never a next step: the workflow runs without
them.

**`view()` builds `next_step`** from the document it has just read, in
`PlatePage._next_step(checklist, blocked, cards)`:

1. **No slot left**: `NextStep(plugin=None, params=(), command="", blocked=None,
   why=("every stage of the workflow is done; what it wrote:", *files))`.
   `files` are the `files` lines (§8.4) of every card, in tool order.
2. **The tool**: the first tool of `tools()` (the stage order, then `More`)
   whose plugin `provides` the slot. None is registered: `plugin=None`,
   `why=("no registered plugin provides <slot>; smc run --list shows the
   plugins",)`, and the walk stops there.
3. **Why this tool**: the first `why` line is the item's `reason` when the slot
   is `unusable` (the run document's own words: `run it again`, another
   profile, stale, a dry run), else `the run document has no <slot> yet`.
4. **The pairs and the lines that say where each value comes from**, in this
   order:
   - **`plate-registration`**:
     - the page has captures (`refs` or `walls` not empty): the pairs are
       `page_params("plate-registration")`, and the line is `plate, refs, walls:
       the <n> centres and <m> walls captured on this page`;
     - no capture, and the profile has a `[sample]` whose `plate` is `self.plate`:
       the pairs are `plate=<plate>`, `refs=<json of sample_refs(...)>` and
       `walls=[]`, dumped as `page_params` dumps them. The line is `refs: the
       centres of <A1, A12, H1> where the profile's [sample] puts the plate; this
       stand's plate is synthetic, so they are known, not measured`;
     - a `[sample]` of another plate: `blocked` is `the profile's sample is a <p>
       plate: choose <p> under plate-registration`;
     - otherwise `blocked` is `CAPTURE_WELLS`.
   - **`scan-plan`**: `page_params("scan-plan")`, and the line is `wells: the <n>
     wells selected on the map`. With no selection, `blocked` is
     `SELECT_WELLS`. Any other `ValueError` of `page_params` (a map of another
     plate than the registered one) is `blocked`, with its message.
   - **A dry-run page** (§8.8.1): `blocked` is `DRY_RUN_NO_FRAME` for `scan`, and
     for a tool that reads a `scan` that was a dry run.
   - **The profile's suggestion** for the tool, when it is valid (below): its
     pairs follow, and its line is `<pairs joined by a space>: suggested by the
     profile <stand>: <why>`.
5. **Blocked by the run document or the stand**: `blocked[tool]` from the view
   (a read slot unusable, `this stand has no <Capability>`, the checkpoint
   refusal of #252, `the stand is not connected` of #264) wins over step 4's
   `blocked`: it is the reason that holds first.
6. **Another way**: for every other registered tool that provides the same
   slot, a last line `or <name>: <its summary>`. On the plate this is
   `plate-finding`.
7. **`command`** is `command_line(tool, pairs, profile=<profile>, run_doc=self.run_doc,
   dry_run=<dry run>)`. `<profile>` is `str(profile.source)` when the profile
   was loaded from a file, else `profile.microscope.name`.

**`command_line`** gives `smc run <plugin> -p <profile> --run-doc <run_doc>`,
then `--dry-run` when it is one, then `--param <pair>` for each pair. It is
quoted for a POSIX shell by `shlex.join`, so a JSON value is one
single-quoted word. How it pastes into PowerShell or `cmd.exe` is not verified
(§9.1), and a page served on Windows says so under the line (§8.8.6). The run
document's record of the run is the reference, whatever shell reads the line.

**`run_doc`** is `self._run_doc.absolute()`, which is the path as the command
was given it, made absolute against the server's working directory. Symbolic
links are not resolved.

**The suggestions are checked when the page is built**, against the registry,
and kept as `(key, value)` pairs and `why`. For each `[suggest.<name>]`:

| What is wrong | The `problems` line of `view()`, and the entry is ignored |
|---|---|
| No registered plugin is called `<name>` | `profile [suggest.<name>]: no plugin named <name>` |
| A key is not a field of its `Params` | `profile [suggest.<name>]: <key> is not a parameter of <name> (keys: <the fields>)` |
| A key that the page fills itself (`PAGE_PARAMS`) | `profile [suggest.<name>]: <key> is filled by the page` |

A value is not checked there: a value that its plugin refuses is `run()`'s
outcome, `<plugin>: ParamsError: ...`, which names the profile's mistake when
the step is run.

**The tool's form agrees with the step.** In `tools()`, a suggested key is a
`key` row, after `KEY_PARAMS` and before the required fields, even when
`KEY_PARAMS` does not name it: what the stand suggests is never folded under
*Advanced*. `ToolView.suggested` carries the pairs and `suggested_why` carries
`why`. On the page, the field of a suggested key **starts with the suggested
value**, so a click on the tool's own Run sends it, as the step does. The step
never reads the form. It runs its own pairs, so what the operator reads is what
runs (#287's lesson). The two differ only after the operator edits the form.

The profile, the stand's name and the dry run are the page's `_profile` and
`_dry_run` (§7.2): the step works with the stand closed, and says so through
`blocked`.

### 8.4 Where the files are (the result card, the run document)

```python
class ResultCard:
    ...
    stale: bool = False
    files: tuple[str, ...] = ()  # the last field
```

```python
#: smc/ui/controller.py
_FILE_KEYS = ("file", "folder")


def _card(
    record: StageRecord, *, stale: bool = False, run_dir: Path | None = None
) -> ResultCard: ...
```

- **Which keys are files.** A top-level key of a `done` result that `_FILE_KEYS`
  names, with a string value, is a file. The built-in plugins call them so:
  - `scan`'s `folder`;
  - the `file` of `cells`, `report` and `nis-export`.

  A third party that follows the convention is shown the same way. Such a key
  is not one of the card's `lines`; it is a `files` entry, `<key>: <path>`.
- **The path.**
  - An absolute value is kept as it is: `nis-export --param out=...` writes one.
  - A relative value is relative to the run folder (`ctx.run_dir`, the run
    document's folder), so it is shown as `str(run_dir / value)`, with
    `run_dir = self.run_doc.parent`.
  - With `run_dir=None` it is shown as it is written. That is for the tests that
    build `_card` alone.

  The path is shown, not opened or checked: a card reads the document only.
  Each entry is cut at `_CARD_TEXT_CHARS`, like an assumption. Only a `done`
  record has `files` (FM-154, as its `lines`).
- **`card_text`** shows the `files`, each indented by two spaces, after the
  `lines` and before `assumed`. A `done` card with none says `  in the run
  document` there, so **every result card says where its result is**.
- **The run document's path** heads the checklist: the bold `Run document` pane
  says `Run document  <page.run_doc>`.
- **A card wraps.** Every card pane, and the step's text, are `pn.pane.Str(...,
  styles={"white-space": "pre-wrap", "overflow-wrap": "anywhere"})`. A path or
  an assumption longer than the column now wraps, where #293's ui-check found
  `assumed: no camera calibration for Nikon 10X S Fluor: ro...` cut at the
  column's edge. It is still text, never markup (FM-139): the pane is `TextPane`, a `Str`
  that escapes its text where Panel builds the `<pre>`, so the browser shows a `<`, a `>` and
  an `&` as themselves (FM-271).

### 8.5 The page (`smc/ui/plate_page.py`)

```python
class PlatePageView:
    next_text: pn.pane.Str
    next_note: pn.pane.Str
    next_button: pn.widgets.Button

    def on_next(self) -> None: ...


def next_step_text(step: NextStep | None) -> str: ...
```

- **The region** is the head of the right-hand column, **above** *Drive*: a
  bold `Next step`, then `next_text`, `next_button` and `next_note` (in the
  warning colour). It is the first thing the column shows, and it is above the
  fold at any height where the column starts on screen.
- **`next_step_text`** is pure:
  - `""` for `None`;
  - with a tool: its name, then each `why` line indented by two spaces, then
    `  command: <command>` (and on Windows one more line, §8.8.6);
  - without a tool: the `why` lines, unindented.
- **`next_button`**:
  - its label is `Run <plugin>` (`label=`, `color="primary"`, FM-147);
  - `visible=False` when the step has no tool;
  - disabled when `blocked` is not `None`, or while an activity goes, as every
    Run button is (`_draw_buttons`);
  - `next_note` says `blocked`.
- **`on_next`** runs **the step drawn**: the page keeps the `NextStep` that its
  last redraw drew (`_next_drawn`), and the click calls
  `page.run(drawn.plugin, list(drawn.params))` through `_try`, then `tick()`. It
  never computes the step again at the click: the operator runs the pairs they
  read (#287). With nothing drawn, or a drawn step that has no tool, it says
  `nothing to run: press Refresh` and runs nothing. A click on the disabled
  button still reaches the server (FM-169), and `run()`'s own refusals are the
  guard.
- **The tool's stage opens.** When the drawn step's tool changes, the stage's
  `Accordion` card that holds the tool is added to the open cards (`active =
  sorted({*active, index})`). It never closes a card the operator opened.
- **Registered through `_handler`** (§3, FM-171), as every handler.

**The *Wells* box follows the selection** (the owner's fourth point).

- The view keeps `_wells_shown`, the selection that the box stands for.
- After a typed range is applied, `_wells_shown` is `page.selection`, and the box
  **keeps what was typed** (`A1:D6` stays `A1:D6`).
- At every redraw, when `page.selection` differs from `_wells_shown` (a click,
  another tab, a plate chosen, a run document read), the box is set to
  `",".join(page.selection)` (`""` for none), and `_wells_shown` follows.
- The box is set under a guard, `_echoing = True` around the assignment, and
  `on_select_text` returns at once while it is set. A box the operator empties
  clears the selection (§8.8.5).
- Measured on Panel 1.10.0 / Bokeh 3.10.1 / Python 3.13.0 and Panel 1.9.4 /
  Bokeh 3.9.2 / Python 3.10.10 (2026-11-02, a throwaway script under
  `warnings.simplefilter("error")`):
  - a `param.watch` on `value` is called **synchronously** by the assignment, so
    the guard skips it;
  - the same value typed twice calls the watcher once;
  - `pn.pane.Str(..., styles={...})`, `Button(label=, color="primary")` with
    `label` and `disabled` changed later, and `Accordion.active` set to a
    larger list all build with `get_root()` and warn nothing.

  What a browser does with a box changed while the operator types in it is not
  measured. The box is changed only by a redraw, which a click or the end of an
  activity starts, never by the tick.

### 8.6 What this does not do

- The next step does not run a tool by itself, chain tools, or choose the wells.
- It does not suggest a value from an earlier result. The route's `labels` keep
  their default (`single`): the cells' classes are the route's to choose, and
  `single` is what the plugin defaults to.
- #293 does not move the map (#297), the *Density of* menu or the wheel over the
  map, and it does not tell the page that a run from a terminal has ended (#251's
  refresh).
- The page does not open a file. It names the file, and the operator opens it
  from the PC.

### 8.7 Tests and failure modes

The tests are named in #293's plan. **Failure modes**: FM-98, FM-125 (a
profile's suggestion and a result's `file` taken as they come), FM-139, FM-145
and FM-151 (the step is built by `view()`, never by the tick), FM-147, FM-153
(the region looked at with `/ui-check`), FM-154, FM-161 (the Wells echo through
a session's watcher, not only a direct call), FM-169, FM-171, FM-43, FM-44,
FM-45, FM-36, FM-37.

**Measured 2026-11-02** (Python 3.13.0, `profiles/demo-sample.toml`, Micro-Manager's
demo devices, `smc run` from a terminal; nis-export through `run_plugin`
because the main checkout's venv had stale entry points), the whole chain with
the sample's three references:

| Step | Time |
|---|---|
| `plate-registration` | 0.5 s |
| `scan-plan` (`wells=B2,B11`, `coverage=0.4`) | 0.4 s |
| `scan` | 18.1 s |
| `cells` (`detector=blobs`) | 1.0 s |
| `density` | 0.3 s |
| `route` | 0.3 s |
| `report` | 0.3 s |
| `nis-export` (10 positions) | under 0.1 s |

Every step was `done`. The report is `report/<token>.html` and the export is
`nis-export/<token>.xml`, both under the run document's folder.

### 8.8 The first run's follow-ups (#310)

Fixed by #310's plan (2026-11-03). The owner's live walk of the first run
(`demo-sample`, Claude in Chrome, `main` at 9b9cc75, a newcomer's Connect and then the
next step each time) found what the first run still costs; its findings are
on #310. What it decides, in the order of their cost:

**8.8.1 A dry-run page does not lead to a dead end.** The documented newcomer
command has no `--dry-run` (`docs/ui/plate-page.md`); the page of the walk had it
(the guard of `/ui-check` and of a live walk), and there the step path ended in a
loop. Reproduced headlessly on `PlatePage.closed(demo-sample, run_doc,
dry_run=True)` on 2026-11-03 (Python 3.13.0): `plate-registration`, `scan-plan` and
`scan` are `done`; the scan's card says `(dry run)` and `assumed: dry run: 36
fields walked, no frame taken`; the step is then `cells`, not blocked, and `cells`
ends `PluginRunError: cells: the scan has no frame (it was a dry run, or every
field failed); run scan again without --dry-run`, after which the step is `cells`
again. That advice cannot be followed from the page, and in a terminal a run that
is not a dry run refuses what a dry run made (`scan reads scan-plan, but
scan-plan was a dry run`), so the whole chain starts again at `plate-registration`.

```python
#: smc/ui/guide.py
DRY_RUN_NO_FRAME = (
    "this page is a dry run: scan walks the fields and takes no frame, so cells and "
    "the tools after it have nothing to read. Serve the page without --dry-run on a "
    "stand whose stage is simulated (demo-sample), or run the chain with smc run "
    "from plate-registration, without --dry-run: a run that is not a dry run "
    "refuses what a dry run made"
)
```

- In `PlatePage._next_step`, step 4 gains one row, after the `scan-plan` one and
  before the profile's suggestion: when the page is a dry run, `stuck` is
  `DRY_RUN_NO_FRAME` for the tool `scan`, and for any tool whose plugin `reads`
  `scan` while `cards["scan"]` exists and is a dry run (`ResultCard.dry_run`). A
  page that reads a `scan` of a terminal run without `--dry-run` is not stuck: a
  dry run may read a real result. Step 5 is unchanged: `blocked[tool]` wins.
- The step stops advising; nothing is taken away. The tool's own *Run* button, and
  so a dry-run `scan` to see the walk, stay as they are. `command:` keeps
  `--dry-run`, as it is the page's call.
- **By the plugin's name, not by a capability.** Measured 2026-11-03: `scan` and
  `scan-plan` both `require` `Camera` (the second for the pixel size) and
  `scan-plan` computes the same in a dry run, so "requires a camera" does not mean
  "takes no frame". That `scan` takes none in a dry run is the plugin's own fact
  (`scan/plugin.py`: `frames=() if ctx.dry_run`), and `_next_step` already names
  `plate-registration` and `scan-plan` where the page's values differ.
- The next step of a dry-run page that read a real chain (the walk's Refresh after
  the terminal chain) is the ordinary one: `route`, then `report`, `nis-export`.

**8.8.2 The strip says what a run assumed.** A dry-run `scan` ended `scan done in
0.0 s`, and the run document held `assumed: dry run: 36 fields walked, no frame
taken`, which only its card showed. In `PlatePage._run_plugin`, a record that ended
`done` gives the outcome `<plugin> done in <s> s` followed by
`; assumed: <first>` and, with more than one, a space and `(+<n> more, on the card)`.
The lines are `_card(record).assumed` (flat, bounded, never markup: FM-125, FM-139), the
first one cut at `_STRIP_ASSUMED_CHARS = 160`. A record with none has the outcome
it has today. A stopped or failed one never has them (FM-154). Measured on the same
chain: `scan-plan` has `assumed: no camera calibration for Nikon 10X S Fluor:
rotation 0 and no mirror assumed`, so the strip says that too.

**8.8.3 The strip no longer keeps an old error after a Refresh.** The outcome of
the last activity stays on the strip until the next activity replaces it, so that
`cells: PluginRunError: ... run scan again without --dry-run` was still there after
the chain had been run from a terminal and the page refreshed. `PlatePage.clear_outcome()`
sets `_outcome` to `None` under `_lock` when no activity goes (`_current_run is
None`), and does nothing otherwise. **Only the *Refresh* button** calls it, then
`refresh()` and `tick()`: `refresh()` itself is called by every other handler and by
the tick when a run ends, and must not drop the outcome it is about to show. The
stop note and the drive's kept outcome are not touched.

**8.8.4 The plate card says where its references came from.** The step says `known,
not measured` before the click; afterwards the card read `method: references`,
`residual_um: 0` and no `assumed:` line, because the plugin was given three
references and cannot tell a synthetic plate's from a measured one. In `view()`,
after the cards are built, the card of `plate-registration` gets one more
`assumed` line, last, when **all** of these hold: the profile has a `[sample]`; the
record is `done`, was made on this stand (`record.profile` is the stand's name) and
its `params["refs"]` are the sample's own: the same wells as `sample_refs(sample)`,
each centre within 0.01 µm (the record is read as it comes, FM-125: anything that is
not a list of objects with a text `well` and numbers `x_um` and `y_um` is not the
sample's). The line is the step's own, so that one text says it twice:

```text
refs: the centres of A1, A12, H1 where the profile's [sample] puts the plate; this stand's plate is synthetic, so they are known, not measured
```

The text is built by one function that `_registration_step` and the card share.
`smc.testing.sample_stand` is imported inside the function and only when
`profile.sample` is not `None`, as in §8.2: a real stand never loads it. Captures
the operator made are measured and read differently from the sample's, so they
never match.

**8.8.5 The Wells box emptied clears the selection.** A box the operator empties
changed nothing (`on_select_text` returned at once on an empty text, because
`select_text("")` raises `no wells selected`, measured 2026-11-03), and the box then
stood for a selection it no longer showed until the selection changed. Now
`PlatePage.select_text` takes a blank text (empty or only white space) as "no
wells": `selection` becomes `()` and nothing is raised. `on_select_text` no longer
returns on a blank text; the `_echoing` guard alone stops the echo of the box's own
assignment. After a blank text `_wells_shown` is `()`, so the next click echoes
again. A text that does not parse (`Z99`) keeps its refusal and the old selection.

**8.8.6 The command on Windows.** FM-175: `shlex.join` is POSIX quoting; no
Windows shell was at hand (this session was on macOS), and `cmd.exe` and
PowerShell 5.1 read quotes differently from each other, so no one quoting is right for
both. The page does not guess one; it says so. `next_step_text` gains a keyword:

```python
def next_step_text(step: NextStep | None, *, windows: bool | None = None) -> str: ...
```

`windows=None` is `sys.platform == "win32"`; a test passes it. With a tool and
`windows` true, one more line follows the `command:` line, indented like it:

```text
  that line is quoted for a POSIX shell (bash, zsh); PowerShell and cmd.exe read quotes differently: press the button, which makes the same call
```

`command_line` and `NextStep` do not change here (§10.5 gives `command_line` a
`preset` keyword, a separate change). A paste that fails fails loudly; the
line says why before it does. What the PC's shells do with it stays in §9.1.

**8.8.7 What this does not do.** The map does not draw the scan plan's fields
(finding 4, #320); a file's path is still text, not a link (§8.6 decided it); the
`dry_run: true` that `route`, `report` and `nis-export` record while writing complete
files is harmless today and is not changed; Bokeh's `AssertionError` in
`on_close` seen once at a closing tab is not reproduced and not handled here.

**8.8.8 Tests and failure modes.** The tests are named in #310's plan.
**Failure modes**: FM-98, FM-125, FM-139, FM-145 and FM-151 (the step and the cards
are built by `view()`, never by the tick), FM-154, FM-161 (the blank box and the
Refresh button reach their handler through a session), FM-169, FM-171, FM-175,
FM-176, FM-43.

## 9. Sequencing

1. **#28** first and alone: it fixes the one-activity rule, `Frame` and the
   regions the others fill.
2. Then **#262** and **#263**, one after the other (both edit `controller.py`
   and `plate_page.py`), and **#264** after them. **#262 carries the code of
   §2.4's stale mark and bounds** (#272), being the first of the two to edit
   `controller.py`.
3. **#251** and **#252** edit the same modules: never at the same time as one of
   the above.
4. **#264** after #277, which edits `plate_page.py`. It touches the
   controller's every read of the facade, so no other issue that edits
   `controller.py`, `plate_page.py` or `smc ui` in `cli.py` runs at the same time:
   #251, #287, #293, #295 and #297 come before it or after it.
5. **#293** after #264 and #252 (PR #301): it reads #264's `_profile` and
   `_dry_run`, and its step carries #252's checkpoint refusal. It edits
   `controller.py`, `plate_page.py`, `profile.py` and `sample_stand.py`, so
   #251, #287, #295 and #297 run before it or after it, never alongside.
6. **#310** after #293 (PR #309) and #317: it edits `controller.py`, `plate_page.py`
   and `guide.py` (§8.8), so no other issue that edits them runs at the same time;
   #320 (the scan plan on the map) comes after it.
7. **#319** (presets, §10) edits `controller.py`, `plate_page.py`, `guide.py`,
   `cli.py`, `profile.py`, `document.py` and `runner.py`: no other issue that
   edits one of them runs at the same time, #310 included (one before the other,
   never alongside).
8. **#324** (`smc presets save`, §10.9) edits `presets.py`, `params.py` and `cli.py`,
   and the tests of the presets: not at the same time as #338 (the review's
   leftovers of #337, which edit `presets.py`, `cli.py` and the page).
9. **#346** (the page for `plate-walls`, §12) comes after #332 (PR #362) and edits
   `controller.py`, `plate_page.py` and `guide.py`: no other issue that edits them
   runs at the same time. #367 (the leftovers of #332: `serve()`'s filter, the stale
   label's plate check) and #327 (the *Wall* select) edit the same captures' region.
10. **#320** (the scan plan on the map and its estimate, §14) edits `controller.py`,
    `plate_page.py` and `guide.py`: no other issue that edits them runs at the same
    time. It comes after #327 (§13, the captures' region of `plate_page.py`).

### 9.1 Not verified (for the owner)

- The page in a real browser: the *Image* tab, the frame's orientation, a snap
  on a stand's camera (Ti2-E: Prime 95B, 1412×1412 `uint16`, a stride of 2
  on the screen).
- Everything of M3 §16.1 about the page (RDP, Windows, a PC with no internet).
- Drive at a stand (§6): which way the image moves for `↑` and `→`; a jog, a
  focus step and an engage on the Ti2-E while live goes, and how long a click
  waits for the frame in flight on a real exposure; a turret turn under a
  plate; `smc light on` and `off` on `DiaLamp`; what the stand keeps on after
  a command ends (the light, the autofocus). With the autofocus locked on a
  stand that declares `engage_drives_z_to_offset`, `Z +` and `Z −` re-engage
  after the move (the interlock), which may drive Z back to the offset's plane
  (FM-118): the jog would not stay, and focusing by hand needs the autofocus
  off.
- **Drive's follow-ups (#295)**: *Light off* clicked behind a frame, then STOP, on
  the Ti2-E's `DiaLamp`: the light goes off after the stop and the page says so; a
  turret whose positions share a label, or two empty ones, if Micro-Manager allows
  them (the select then shows one option for both, §6.4); `smc objective set '""'`
  in Windows PowerShell 5.1 against an empty position (§6.2 states PowerShell's
  documented behaviour; it was not run here, nor on any PC).
- A newcomer registers a plate on the `demo-sample` stand from the page, without
  a manual (#28's last criterion), with a lab member.
- **The service on a microscope PC** (§7.4):
  - under NSSM in session 0: whether the vendor SDK (Ti2 SDK, PVCAM, Zeiss MTB)
    and the camera driver open there, under the account chosen;
  - Connect, then Disconnect, then NIS-Elements taking the stand, then Connect
    again;
  - `nssm stop` while a run goes: the Ctrl-C reaches Python, the child of the
    venv's launcher, and the stand is released within `AppStopMethodConsole`;
  - `nssm restart` while a Connect is still opening a slow stand: `release()`'s
    wait (8 s) and the late release (§7.2);
  - a Disconnect pressed while a status tick reads a slow device (§7.2);
  - a reboot and a logoff;
  - how long Windows lets the service stop at shutdown;
  - whether the lab's NSSM version names its rotation parameter
    `AppRotateFiles`.
- **A stand opened on the worker thread** that Connect starts and that then ends,
  where the command used to open it on the main thread.
- **The first run (§8)**:
  - a newcomer follows the next step on `demo-sample`, from Connect to the
    export, in a browser, with no terminal and no documentation open;
  - the step's command pasted into PowerShell and `cmd.exe` (it is quoted for a
    POSIX shell; the page says so on Windows, §8.8.6, and what the Windows shells
    do with it is still not run);
  - the *Wells* box set by a redraw while the operator types in it, and emptied
    by the operator in a real browser (§8.8.5);
  - the wrapped cards and the step's region on the PC's screen and over RDP;
  - the owner's walk with Live, Drive, the keyboard alone and a narrow window
    (the walk of #310 pressed none of them);
  - the strip's `assumed:` tail and the Refresh that clears the outcome (§8.8.2,
    §8.8.3) looked at in a browser: `/ui-check` never presses a Run button.
- **Presets (§10)**:
  - the owner's own assay saved, then loaded on another day, at a stand;
  - a preset saved from the service (§7.4) into the profile's folder: whether
    the service's account may write there;
  - a preset file edited in Notepad (a BOM, CRLF line ends) and read back on
    Windows.

## 10. Presets (#319)

Fixed by #319's plan (2026-11-03), from the owner's feedback: the page asks for
the same choices at every run, and an assay repeated every week is typed again
each time.

A **preset** is the set of choices an assay repeats, named and kept in a TOML
file: the plate type, the wells, and the plugins' `--param` pairs. It is a
convenience. **The run document stays the truth**: each record keeps the
values the run used (`params`), and names the preset that was loaded (§10.4).
A preset never holds a position (`refs`, `walls`, a position list) and never
moves anything.

### 10.1 The file (`smc/plugins/presets.py`, new)

```toml
# A preset of smc: the choices an assay repeats. See docs/ui/plate-page.md, Presets.
stand = "demo-sample"
plate = "96-well"
wells = "B2,B11"
saved_utc = 2026-11-03 10:00:00+00:00

[params]
scan-plan = ["coverage=0.4"]
cells = ["detector=blobs"]
```

```python
class Preset(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    stand: str | None = None
    plate: str | None = None
    wells: str | None = None
    saved_utc: AwareDatetime | None = None
    params: dict[str, tuple[str, ...]] = Field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class PresetFile:
    name: str
    path: Path
    preset: Preset | None
    error: str | None = None


class PresetError(Exception): ...


class PresetExistsError(PresetError):
    path: Path


def check_name(name: str) -> str: ...
def preset_dirs(profile: Profile) -> tuple[Path, ...]: ...
def list_presets(profile: Profile) -> tuple[PresetFile, ...]: ...
def load_preset(source: str, profile: Profile) -> PresetFile: ...
def dumps_preset(preset: Preset) -> str: ...
def save_preset(
    name: str, preset: Preset, profile: Profile, *, overwrite: bool = False
) -> Path: ...
```

The module imports no Panel and reaches no device: the command and the page
share it.

**The fields.**

- `stand` is the profile's `microscope.name` where it was saved.
- `plate` is a `useq` plate key.
- `wells` is the text `scan-plan`'s `wells` takes (`A1:D6`, `C*`, `B2,B11`).
- `params` holds, per plugin name, `smc run --param` pairs, as `[suggest]`
  does (§8.1): the preset *is* the command's call.
- Every field may be left out.
- `stand`, `plate` and `wells`, when given, are one non-blank line, else `<field>
  is one non-empty line; leave it out for none`.
- Each list of `params` has the shape `[suggest]`'s `params` has, with the same
  texts. That check moves out of `SuggestSection` into a public
  `check_pairs(items: Sequence[str]) -> None` of `smc/hardware/profile.py`,
  which both call. The one difference is the list's length: an empty list is
  allowed here and is not in `[suggest]`.
- An unknown key is refused (`extra="forbid"`), as in a profile.

**The name** is the file's stem.

- `check_name` accepts 1 to 64 characters, lower-case letters, digits, `-` and
  `_`, starting with a letter or a digit (`[a-z0-9][a-z0-9_-]{0,63}`). Any other
  name raises `PresetError("a preset's name is 1 to 64 lower-case letters,
  digits, - and _, starting with a letter or a digit; got '<name>'")`.
- A name whose upper case is in `RESERVED_NAMES` (`smc.plugins.scan.algorithm`)
  raises `PresetError("'<name>' is a name Windows keeps for a device; choose
  another")`.
- Lower case only, so two names never differ by case alone, and NTFS and APFS
  see two presets where the code sees two (FM-24).

**Where the presets are.** `preset_dirs(profile)` is, in this order, without
duplicates:

1. `<profile.source's folder>/presets`, when the profile was loaded from a file;
2. `<d>/presets` for each `d` of `search_paths()` (`$SMC_PROFILES`, `./profiles`,
   `.`).

Duplicates are compared as `os.path.normcase(os.path.abspath(d))`. A preset of
the stand sits beside its profile, and `profiles/presets/` serves every stand
of the checkout. A missing folder is skipped when presets are read.

- **`list_presets`** reads every `*.toml` of each folder, sorted by name. The
  first file of a name wins, as for profiles. A file that cannot be read, is not
  a valid preset, or whose stem `check_name` refuses is listed with `preset=None`
  and its `error`, never dropped: a failure is a finding.
- **`load_preset(source, profile)`** reads a path as given, by the profile's rule:
  a string that ends in `.toml` or contains `/` or `os.sep`. Its name is the
  stem. Any other source is a name: `check_name`, then the first
  `<dir>/<name>.toml` of `preset_dirs`. It always returns `preset` set; every
  failure is a `PresetError` whose message is the whole diagnosis, on one line:
  - none found: `no preset named <name>; looked in <dirs, joined by ", ">; smc
    presets list shows the presets`;
  - unreadable: `<path>: cannot be read: <strerror>`;
  - not TOML: `<path>: not TOML: <message>`;
  - invalid: `<path>: <loc>: <msg>`, the pydantic errors joined by `; `.

  The text is read as `encoding="utf-8-sig"`: a BOM that Notepad writes is not
  an error.
- **`dumps_preset`** is a header comment, `# A preset of smc: the choices an
  assay repeats. See docs/ui/plate-page.md, Presets.`, then
  `tomli_w.dumps(preset.model_dump(mode="python", exclude_none=True))`.
  `tomli-w>=1.0` becomes a dependency: nothing in the project writes TOML today.
- **`save_preset`** checks the name, then looks for the name as `load_preset`
  does. When one is found and `overwrite` is false, it raises
  `PresetExistsError` with that `path`: `preset <name> exists: <path>`. It then
  writes `preset_dirs(profile)[0] / f"{name}.toml"` through `write_atomically`
  (`smc.run.files`, FM-38, its folder made if missing), as UTF-8 without a BOM,
  and returns the path.
  - An `AtomicWriteError` is a `PresetError`, `<path>: not saved: <strerror>`,
    with `; the new preset is in <kept>` when only the rename failed.
  - An overwrite of a preset found in a later folder writes the first folder's
    file, which then shadows the other. The message of `PresetExistsError` names
    the file that exists, and the page says where it saved (§10.6).

Measured 2026-11-03 (a throwaway prototype of `Preset` and `dumps_preset`,
tomli-w 1.0.0 on Python 3.13.0 with pydantic 2.13.5, and on Python 3.10.10 with
tomli 2.0.1 and pydantic 2.7.0):

- the file above, a key `my.plugin`, a pair with `"`, `é`, `U+007F` and an emoji,
  and an empty list all came back equal through `tomllib.loads`;
- the same text behind a BOM read back equal through `utf-8-sig`;
- an unknown top-level key was refused;
- tomli-w writes a quoted key only where TOML needs one (`"my.plugin"`) and the
  datetime as `2026-11-03 10:00:00+00:00`. The page saves `saved_utc` to the
  second.

### 10.2 A preset checked against a stand

```python
NOT_IN_PARAMS: dict[str, dict[str, str]] = {
    "objective-offsets": {
        "confirm_turns": "the stage is clear only for the run that confirmed it: "
        "every run confirms it again"
    },
    "plate-finding": {
        "centre_x_um": "a preset holds no positions",
        "centre_y_um": "a preset holds no positions",
    },
    "plate-registration": {
        "plate": "the preset's plate holds it",
        "refs": "a preset holds no positions",
        "walls": "a preset holds no positions",
        "objective": "the registration takes the objective in place",
    },
    "plate-walls": {
        "plate": "the preset's plate holds it",
        "refs": "a preset holds no positions",
    },
    "scan-plan": {"wells": "the preset's wells hold them"},
}


@dataclass(frozen=True, slots=True)
class PresetCheck:
    name: str
    plate: str | None
    wells: str | None
    params: dict[str, tuple[str, ...]]
    mismatches: tuple[str, ...]


def registered_plate(doc: RunDocument) -> str | None: ...
def check_preset(
    file: PresetFile,
    models: Mapping[str, type[BaseModel]],
    *,
    stand: str,
    registered: str | None,
    only: str | None = None,
) -> PresetCheck: ...
def command_pairs(
    check: PresetCheck, plugin: str, overrides: Sequence[str]
) -> list[str]: ...
```

**A mismatch is named, never refused silently.** `check_preset` gives what
applies and one `mismatches` line for everything else. `models` maps a plugin's
name to its `Params`. With `only`, only that plugin's pairs are checked and
returned, and the other plugins of the file are not mismatches (the command
runs one plugin, §10.3).

| What is wrong | The line | What is not applied |
|---|---|---|
| `stand` differs from `stand=` | `preset <n> was saved on <stand>; this stand is <stand>` | nothing: it is a note |
| `plate` is not a `useq` plate | `preset <n>: <plate> is not a plate useq knows` | `plate` and `wells` |
| `registered` is set and differs from `plate` | `preset <n> is for a <plate> plate; this run document's plate is registered as a <registered>: its plate and wells are not applied` | `plate` and `wells` |
| a plugin that `models` does not hold | `preset <n> [params.<plugin>]: no plugin named <plugin>` | its pairs |
| a key that is not a field of its `Params` | `preset <n> [params.<plugin>]: <key> is not a parameter of <plugin> (keys: <fields, joined by ", ">)` | that pair |
| a key that `NOT_IN_PARAMS` names | `preset <n> [params.<plugin>]: <key> is not kept under params: <reason>` | that pair |

`PresetCheck.plate` and `wells` are the preset's when applied, else `None`.
`params` keeps the applied pairs in the file's order, and a plugin left with
none is not a key. A value is not checked: a value its plugin refuses is that
run's `ParamsError`, as for `[suggest]`.

The difference from `[suggest]` (§8.3) is deliberate. A suggestion with a bad
key is ignored whole. A preset drops only the pair: a plugin that renamed one
parameter keeps the rest of the assay.

**`registered_plate(doc)`** is the plate this run document has registered:

- it reads the `done` records that provide the slot `plate`
  (`plate-registration`, `plate-finding`);
- among them, the one with the latest `finished_utc`;
- the value is its `result["plate"]` when that is a string, else `None`;
- `None` when there is none.

It reads the document only.

**`command_pairs(check, plugin, overrides)`** gives the pairs the command line
runs, in this order:

1. The preset's held field:
   - `plate=<check.plate>` for `plate-registration` and for `plate-walls` (#371:
     a plugin whose `plate` `NOT_IN_PARAMS` names takes it here, or a run from the
     preset would use the plugin's default plate);
   - `wells=<check.wells>` for `scan-plan`;
   - each when it is applied.
2. Then `check.params[plugin]`.
3. Then `overrides`.

A key that an override gives is dropped from 1 and 2, so `--param` wins. The
key of an item is its text before the first `=`. A malformed override is
passed on as it is, and `parse_params` names it.

### 10.3 The command line (`smc/cli.py`)

```
smc run NAME -p PROFILE --run-doc PATH [--preset NAME|PATH] [--param k=v ...] [--dry-run] [--resume]
smc presets list [-p PROFILE]
smc presets show NAME|PATH [-p PROFILE] [--run-doc PATH]
smc presets save NAME --run-doc PATH [-p PROFILE] [--overwrite]   # §10.9, #324
```

**`smc run --preset`**. Without `--preset`, `run_command` is unchanged and in
its order. With it, the order is:

1. `load_plugin`.
2. `Profile.load`.
3. `load_preset`. A `PresetError` is `typer.BadParameter(<message>,
   param_hint="--preset")`, which exits 2.
4. `_check_run_doc`.
5. `RunDocument.load_or_new`.
6. `check_preset(file, {name: entry.plugin.Params}, stand=<microscope.name>,
   registered=registered_plate(doc), only=name)`.
7. Each mismatch is printed with `_say`, before the run starts.
8. `parse_params(Params, command_pairs(check, name, param or []))`.
9. The rest as today.
10. `run_plugin(..., preset=file.name)`.

Only the plugin run is loaded: the command does not import every plugin to
check a preset.

**`smc presets`** is a Typer group, `presets_app`, attached as `presets`, like
`objective_app`.

- `list` prints one row per preset, aligned by `_aligned`: `<name>  <stand or
  ->  <plate or ->  <plugins, joined by ",">  <path>`. A broken file's row is
  `<name>  cannot be read: <error>  <path>`.
  - Then `searched: <dirs, joined by ", ">`.
  - With none, the output is `no presets; searched: <dirs>`.
  - Exit 0.
- `show` prints the preset:
  - its first line is `preset <name>  <path>`;
  - then `stand`, `plate`, `wells` and `saved_utc`, one per line;
  - then `<plugin>: <pairs, joined by a space>` per plugin.

  It then checks the preset against the whole registry (`discover()`), the
  profile's stand, and `registered_plate` of `--run-doc` when it is given (a
  missing file registers nothing). After that come the mismatches, or `no
  mismatch on <stand>`. Exit 0. A `PresetError` is `_fail(<message>)` and exit
  2 (`_EXIT_REFUSED`).

### 10.4 The run document (`smc/run/document.py`, `smc/plugins/runner.py`)

```python
class StageRecord(BaseModel):
    ...
    error: str | None = None
    preset: str | None = None  # the last field
```

- `preset` is the name of the preset the run was given: `--preset`, or the one
  loaded on the page (§10.5).
- The record's `params` are the values used. When the operator edits a field
  after loading, the record keeps the preset's name and the edited value.
- A `model_serializer(mode="wrap")` drops the key when it is `None`, so a
  record without a preset is written exactly as before.
- `SCHEMA_VERSION` stays 1:
  - an older smc reads every document that names no preset;
  - an older smc refuses a record that names one, by its unknown key `preset`.
- `run_plugin(..., preset: str | None = None)` writes it into **every** record
  the run writes:
  - the first;
  - its checkpoints;
  - the last.

Measured 2026-11-03 with the prototype, pydantic 2.13.5 and 2.7.0:

- the wrap serializer drops `preset: None`, inside a document's `stages` too;
- it keeps `preset: "weekly"`;
- a model without the field (an older smc) reads the record that has none;
- `model_json_schema()` still lists the field;
- `mypy --strict` passes on the serializer's signature,
  `(self, handler: SerializerFunctionWrapHandler, info: SerializationInfo) ->
  dict[str, Any]`.

### 10.5 The controller (`smc/ui/controller.py`)

```python
@dataclass(frozen=True, slots=True)
class LoadedPreset:
    file: PresetFile
    check: PresetCheck
    fields: dict[str, dict[str, str]]
    selection: tuple[str, ...] | None
    mismatches: tuple[str, ...]


class PlatePage:
    @property
    def preset(self) -> LoadedPreset | None: ...
    def presets(self) -> tuple[PresetFile, ...]: ...
    def load_preset(self, source: str) -> LoadedPreset: ...
    def forget_preset(self) -> None: ...
    def save_preset(
        self,
        name: str,
        fields: Mapping[str, Sequence[str]],
        wells: str,
        *,
        overwrite: bool = False,
    ) -> LoadedPreset: ...
```

The loaded preset is the page's shared state, as the plate and the selection
are. Every tab sees it, and it is kept under `_lock`.

**`presets()`** is `list_presets(self._profile)`.

**`load_preset(source)`**:

1. `load_preset(source, self._profile)`. A `PresetError` propagates, and the
   view shows its message.
2. `check_preset` against every registered plugin's `Params`, with
   `stand=self._profile.microscope.name` and `registered=registered_plate(<the
   run document>)`.
3. The page's own mismatch: when the check applies a plate that is not
   `self.plate` while the page holds captures (`refs` or `walls`), the line is
   `preset <n> is for a <p> plate; this page has captures on a <q> plate: its
   plate and wells are not applied`, and neither is applied. `choose_plate`
   would drop the captures.
4. An applied plate is `choose_plate(plate)`.
5. Applied wells are `select_text(wells)`. Its `ValueError` is the mismatch
   `preset <n>: wells <wells>: <message>`, and the selection stays as it was.
   `selection` is the selection the load set, else `None`.
6. `fields` is `check.params` split at each pair's first `=`.
7. `mismatches` are the check's, then the page's.

It needs no stand and is allowed while an activity goes: it reaches no device,
and a run in flight has already read its pairs.

**`forget_preset()`** sets it back to `None`.

**`run()`** passes `preset=self.preset.file.name` to `run_plugin` when a preset
is loaded. The next step's command says it too, below.

**`save_preset(name, fields, wells, *, overwrite=False)`**.

`fields` are the tools' non-empty fields, as the view's `on_run` collects them,
per plugin. Each plugin's pairs go through `parse_params` against its `Params`.
A `ParamsError` is `PresetError("<plugin>: <problems, joined by "; ">; nothing
saved")`, and a plugin that is not registered is `PresetError("no plugin named
<plugin>; nothing saved")`. A preset that its next run would refuse is never
written.

`wells` is the *Wells* box's text:

- with no selection, the preset has no `wells`;
- when the text, stripped, names exactly the selection on this plate
  (`parse_wells(self.plate, text) == self.selection`), it is kept as typed
  (`A1:D6` stays `A1:D6`);
- otherwise the preset's `wells` is `",".join(self.selection)`.

The preset is `Preset(stand=self._profile.microscope.name, plate=self.plate,
wells=..., saved_utc=<now, UTC, to the second>, params=<the pairs of each plugin
that has any>)`.

- `save_preset(name, preset, self._profile, overwrite=overwrite)` writes it.
  `PresetExistsError` propagates: the view asks before overwriting.
- What it saved becomes the loaded preset: the method returns
  `self.load_preset(str(path))`. Loading it again is a no-op on the page: same
  plate, same selection.

**The next step** (§8.3, step 4) takes the loaded preset as its suggestion when
the preset names the tool:

- the pairs are the page's pairs;
- then the profile's suggested pairs whose key the preset does not give;
- then the preset's pairs for the tool.

The why lines are:

- the profile's line, with only the pairs that remain, and none when none
  remain;
- then `<pairs, joined by a space>: from the preset <name>`.

`command_line` gains `preset: str | None = None`, and gives `--preset <preset>`
after `--dry-run` and before the pairs. The step passes `str(file.path)`, as it
passes the profile's path. Run from a terminal, the command then applies the
preset, whose pairs the `--param` pairs repeat, and its record names the preset
as the page's would.

### 10.6 The page (`smc/ui/plate_page.py`, `smc/ui/guide.py`)

```python
class PlatePageView:
    preset_select: pn.widgets.Select
    preset_load_button: pn.widgets.Button
    preset_name: pn.widgets.TextInput
    preset_save_button: pn.widgets.Button
    preset_confirm: pn.Row
    preset_note: pn.pane.Str

    def on_load_preset(self) -> None: ...
    def on_save_preset(self) -> None: ...
    def on_preset_overwrite(self) -> None: ...
    def on_preset_cancel(self) -> None: ...
```

```python
#: smc/ui/guide.py: no Panel, no device
def preset_differences(
    expected: Mapping[str, Mapping[str, str]],
    actual: Mapping[str, Mapping[str, str]],
) -> tuple[str, ...]: ...
def preset_note_text(
    loaded: LoadedPreset | None, differences: Sequence[str]
) -> str: ...
```

**The region** is a bold `Preset`, at the head of the right-hand column, above
*Next step*. A preset is what the operator chooses before the first step.

- One row: `preset_select` (`label="Preset"`, options `{"(none)": "", <name>:
  <name>, ...}` from `presets()`, the broken files left out), then
  `preset_load_button` (`label="Load"`).
- A second row: `preset_name` (`label="Save as"`, `placeholder="weekly"`), then
  `preset_save_button` (`label="Save"`).
- Then `preset_confirm`: a text, then `Overwrite` and `Cancel`, hidden unless
  armed, as `objective_confirm` is.
- Then `preset_note`, wrapped text as the cards are (§8.4), never Markdown
  (FM-139).
- The options are read at `refresh()` and after a save, never by the tick.

**What Load sets** (`on_load_preset`):

- With `(none)`, the button calls `forget_preset()` and the note says `no preset
  loaded`.
- Otherwise it calls `page.load_preset(name)` through `_try`.
- Then it sets **every** field of every tool on the page to the preset's value,
  else the profile's suggested value (`ToolView.suggested`), else `""`. The form
  shows what a fresh page with this preset shows. A field typed before the load
  is replaced: loading is choosing the preset's values.
- These expected values are kept in `_preset_expected`, with the loaded preset.
- `preset_name` takes the preset's name, so that a Save after edits asks to
  overwrite it.
- Then `refresh()`, which draws the plate, the *Wells* box and the next step.
- The fields are set under a guard, `_filling`, so the field watchers below draw
  the note once, after the last.

**The note** is `preset_note_text(page.preset, differences)`:

- `no preset loaded`;
- or `loaded: <name>  (<path>)`, then each mismatch indented by two spaces, then
  either `changed since loading:` with each difference indented, or `the page
  holds the preset's values`;
- the mismatches and the differences are each cut at 8 lines, then `… <n> more`,
  as a card's lines (§2.4).

`preset_differences` compares each expected field with the field's value,
stripped. It gives `<plugin> <key>: <value> (the preset: <expected>)` per field
that differs, in tool order, with `(default)` for an empty text. The view adds
the page's own two lines:

- `plate: <plate> (the preset: <p>)` when the loaded check applied a plate that
  is not `page.plate`;
- `wells: <n> selected (the preset: <wells>)` when the load set a `selection`
  and `page.selection` differs from it.

**When the note is drawn**:

- at every redraw;
- from a watcher on the `value` of every tool field, of the *Wells* box and of
  `plate_select`;
- each watcher registered through `_handler` (FM-171) and proved through a
  session, not only by a direct call (FM-161).

Another tab keeps its own fields: its note names the loaded preset and lists
how its fields differ, which is true of what its Run sends.

**Save** (`on_save_preset`):

- An empty name says `type a name to save the preset under` and saves nothing.
- Otherwise it calls `page.save_preset(name, <the non-empty fields per tool, as
  on_run collects them>, self.select_input.value)`.
- `PresetExistsError` arms the confirmation: `_preset_armed = (name,)`, the text
  `<its message>: overwrite it?`, and `preset_confirm` shown.
- A save that worked:
  - refreshes the options and selects the saved name;
  - sets `_preset_expected` to the fields as they are;
  - says `saved <name> to <path>`, then the note.
- Any other `PresetError` is the page's message, through `_try`.

**The confirmation**:

- `on_preset_overwrite` saves the armed name with `overwrite=True`. It collects
  the fields at that click, which are what the operator sees then.
- When `preset_name` no longer holds the armed name, the click saves nothing and
  says `the name changed: press Save again`.
- `on_preset_cancel` and any change of `preset_name` disarm.

**Every button** is registered through `_handler` (§3, FM-171). Its label is
given as `label=` (FM-147). None is disabled while an activity goes: no button
here reaches the stand.

### 10.7 What this does not do

- **No positions**, and nothing that moves.
- **No exposure or channel.** The page offers neither as a plugin parameter:
  `scan`'s `Params` has none. The objective a scan is planned for is
  `scan-plan`'s `objective`, which a preset holds like any field. *Drive*'s
  objective select, the light and the autofocus are actions, not parameters.
- **No `smc presets save` in #319.** The CLI's equivalent of *Save*, which writes
  a run document's parameters as a preset, is §10.9 (#324).
- **No *Delete* button**: a preset is deleted as a file.
- **No `smc ui --preset`**: the page starts with no preset loaded.
- **The profile's `[suggest]` is unchanged.** A loaded preset wins over it, key
  by key.

### 10.8 Tests and failure modes

The tests are named in #319's plan. **Failure modes**:

- FM-24: a name, a Windows device name, case, the folders;
- FM-38: the write, through `write_atomically`;
- FM-98, FM-125 (a preset's values taken as they come), FM-139;
- FM-147, FM-151 (the options and the note are never drawn by the tick);
- FM-153 (the region looked at with `/ui-check`);
- FM-161, FM-169, FM-171;
- FM-36, FM-37 and FM-72 (the commands' output and help);
- FM-43, FM-44, FM-45.

### 10.9 `smc presets save` (#324)

Fixed by #324's plan (2026-11-05). It is the command line's equivalent of the
page's *Save*: it writes a preset from the values a run document's `done` records
used, so that the next run takes them from the last one and not from a retyped
file. It reads a document and writes a file; it opens no stand and moves nothing.

```
smc presets save NAME --run-doc PATH [-p PROFILE] [--overwrite]
```

**Value to text** (`smc/plugins/params.py`).

```python
def format_param(field: FieldInfo, value: Any) -> str: ...
```

It is public, beside `parse_params`, and is the inverse of `_decode`: for a
recorded JSON value, the text that `--param key=<text>` takes.

- `None` is `null`.
- A `bool` is `true` or `false`.
- The value of a scalar field (`str`, `int`, `float`, `Path`, an `Enum` member, a
  `Literal`; the fields `_is_scalar` names) is its text, a float by `repr`.
- The value of any other field is `json.dumps(value)`, which is ASCII.

It does not promise that the text reads back as the value: a `str | None` field
that holds the string `null` reads back as `None`. The caller reads it back.

**The preset from a document** (`smc/plugins/presets.py`).

```python
@dataclass(frozen=True, slots=True)
class PresetFromRun:
    preset: Preset
    notes: tuple[str, ...]


def preset_from_document(
    doc: RunDocument,
    models: Mapping[str, type[PluginParams]],
    *,
    stand: str,
    saved_utc: datetime,
) -> PresetFromRun: ...
```

`models` maps a plugin's name to its `Params`. The fields of the preset:

- `stand` and `saved_utc` are the arguments.
- `plate` is `registered_plate(doc)`.
- `wells` is the `scan-plan` record's `wells`, as typed, when that record is
  `done` and the value is text.
- `params` has a key for each plugin that has at least one pair, in the order of
  the plugins' names.

**Which records.** The `done` ones. A `stopped`, `failed` or `running` record's
values are not those of a finished run; a dry run's record counts, its values
being the operator's. A document with no `done` record is
`PresetError("the run document has no finished stage; there is nothing to
save")`. When the `done` records give no plate, no wells and no pair, it is
`PresetError("nothing to save: <the plugins' names, joined by ", ">
used only default values")`.

**The pairs of a plugin**, from its record's `params`, which are data taken as
they come (FM-125):

1. A plugin that `models` does not hold gives the note `<plugin>: no plugin of
   that name is loaded; its parameters are not saved`.
2. The record's `params` go through the plugin's `Params.model_validate`; the
   plugin may have changed since the run. A `ValidationError` gives the note
   `<plugin>: its recorded parameters are not valid for this smc (<loc>: <msg>,
   joined by "; "); not saved`.
3. A pair, `<key>=<format_param(field, value)>`, for each field in the model's
   declaration order (the order `smc run --show-params` prints) that is required,
   or whose JSON value differs from the JSON form of its default
   (`to_jsonable_python(field.get_default(call_default_factory=True))`), except
   the keys that `NOT_IN_PARAMS` names for the plugin. A value equal to its
   default is left out: the preset follows the plugin's default, as `[suggest]`
   does.
4. **The pairs are read back.** `parse_params` reads them, with one pair for each
   key `NOT_IN_PARAMS` names (what the run takes from elsewhere: the preset's own
   plate and wells, the operator's positions), and the JSON dump of the result
   must equal the JSON dump of the validated record, key by key. When `parse_params` raises, or a key
   differs, **none of the plugin's pairs is saved**, because a subset may be
   refused (`rows` without `columns`): the note is `<plugin>: <keys, joined by
   ", "> would read back as another value; not saved`, or, when it raised,
   `<plugin>: its pairs do not read back (<the problems, joined by "; ">); not
   saved`.
5. A pair that does not encode as UTF-8 (a lone surrogate, which an objective
   label from a `.cfg` saved in cp1252 leaves in the run document, FM-05) saves
   none of the plugin's pairs: `<plugin>: <key> holds a character that is not
   text; not saved`. A `wells` text that does not encode is left out: `scan-plan:
   wells holds a character that is not text; not saved`.
6. A record whose `profile` is not `stand` gives the note `<plugin> was run on
   <profile>, not on <stand>`, and its pairs are saved.

The `Preset` is built last. A `ValidationError` (a `wells` of several lines) is
`PresetError("nothing saved: <the first message>")`.

**`NOT_IN_PARAMS` gains `plate-finding`'s `centre_x_um` and `centre_y_um`** (§10.2):
the search's centre is a stage position, and a preset holds none. The check then
says so for a hand-written preset that gives one.

**The command** (`smc/cli.py`), in this order:

1. `check_name(NAME)`. A `PresetError` is `typer.BadParameter(<message>,
   param_hint="NAME")`, which exits 2, before any file is read.
2. `Profile.load`.
3. `RunDocument.load(Path(--run-doc))`. A missing or unreadable document is a
   `RunDocumentError`, which exits 1 as `_report` maps it, and nothing is written.
4. `preset_from_document(doc, <the registry's Params>, stand=<microscope.name>,
   saved_utc=<now, UTC, to the second>)`, the registry from `discover_plugins()`
   as `show` reads it. A `PresetError` is `_fail(<message>)`, exit 2.
5. `save_preset(name, preset, profile, overwrite=--overwrite)`. A
   `PresetExistsError` is `_fail("<message>; pass --overwrite to replace it")`,
   exit 2: the message is the exception's own, so that it says what the page
   says. Any other `PresetError` (the write, a missing `tomli-w`) is
   `_fail(<message>)`, exit 1.
6. On success, through `_say`: `saved <name> to <path>`; then the preset's lines
   as `show` prints them (`stand`, `plate`, `wells`, `saved_utc`, `<plugin>: <pairs,
   joined by a space>`), from one helper that both commands call; then each note.

`--run-doc` is required (a usage error, exit 2). A preset that `smc run
scan-plan --preset NAME` then reads, on a document whose plate is registered,
gives `scan-plan` the params the saved document's record holds.

**What it does not do.** It takes no `--plugin` to choose among the records and
no `--dry-run`: it writes a file that moves nothing. It does not judge a value:
a `nis-export` `out` or a `camera-calibration` `from_run_doc` is saved like any
other pair, and `smc presets save` prints every pair it wrote.

**Failure modes**: FM-05 (the surrogate), FM-24 (the name; a Windows path in a
value), FM-36, FM-37 and FM-72 (the output and the help), FM-38 (the write, through
`save_preset`), FM-43 and FM-45 (the tests), FM-107 (what the generator leaves
out is said, not dropped), FM-125 (the record validated again). Its new kind,
for the checklist: *a text generated from a value that its reader reads back as
another value*.

## 11. The plate page at the stand (#332)

Fixed by #332's plan (2026-11-05), from Ti2-E session 2 (#198, report #334): the
first plate registration on the page, on a real stand, where the owner found it
« encore très difficile à prendre en main ». Five findings, each decided here; the
tests and the order of the work are #332's plan. Measured 2026-11-05 on the `demo`
stand (Python 3.13.0, Panel 1.10.0, Bokeh 3.10.1, Tornado 6.6).

This section owns the **captures' target**, **why a tool is disabled**, **the plate
the page starts with** and **what a Run replaces**. It does not own the capture
widgets' arrangement for `plate-walls` (#346) or the wall sides' frame (#327): each
builds on the names below and changes none of them.

### 11.1 Which well a capture records (finding 1)

Measured on the demo with a script that clicks B3, B4, B4 again and B3 again, then
types `C1:C2`:

```text
click B3: selection=('B3',)       current=B3
click B4: selection=('B3', 'B4')  current=B4
click B4: selection=('B3',)       current=B4   # a click that deselects B4
click B3: selection=()            current=B3   # and one that deselects B3
typed C1:C2: selection=('C1','C2') current=B3  # B3 is not even selected
```

`current` is what *Capture centre*, *Capture wall* and *Forget* act on, and nothing
on the page showed it. The session's wall was recorded under B4 because the
operator's last click on the map was B4's.

**Decided: `current` is a well the operator can see.**

- **Rule (controller).** `current` is the well the operator last *selected* by a
  click, or *drove to* (`goto`, which sets it without selecting the well).
  - a click that selects a well sets it; a click that deselects the well that is
    `current` drops it (`None`), and a deselecting click on another well leaves it;
  - a typed range or a preset's wells replace the selection: `current` stays only
    when it is in the new selection, so a driven-to well that the new selection does
    not hold is dropped too;
  - `choose_plate` drops it, as now.

  It is one helper, `_drop_unselected_current()`, called wherever the selection is
  assigned (`toggle`, `select_text`, a preset's wells), so that no path forgets it.
- **The buttons name what they record** (`smc/ui/guide.py`, pure functions, no
  Panel):

  ```python
  def capture_centre_label(well: str | None) -> str: ...
  def capture_wall_label(well: str | None, side: str) -> str: ...
  def forget_label(well: str | None) -> str: ...
  ```

  `Capture centre of B3`, `Capture B3 left wall`, `Forget B3`; with no well, the
  plain `Capture centre`, `Capture wall`, `Forget`, and the three buttons are
  disabled. The side is the *Wall* select's value as it stands: #327 changes what
  the select offers, and the label follows its value.
- **The well on the label is the well recorded** (FM-177). `PlatePageView` keeps
  `_capture_well`, the well the buttons were last drawn for. A capture or a forget
  whose `page.current` is not `_capture_well` records **nothing** and says `the
  well to record changed from B3 to B4: check the button, then press it again`
  (`none` for a `current` that was dropped); the view then redraws. When the
  buttons were drawn with no well, the text is `click a well on the map first`.
  Acting on the label would record B3's walls at a position the operator took for
  B4's; acting on the controller's state would do what the label did not say.
  Neither is safe, so the click asks again.
- **The *Wall* select redraws the label at once**, not at the next tick.
- A disabled button is a courtesy, not a guard (FM-169): `capture_wall` refuses a
  `None` well in the controller's own terms, as it refuses a well off the plate.

### 11.2 Why a tool's Run is disabled (finding 2)

`_draw_buttons` disables every Run while an activity goes, and the note under a tool
read `_blocked` only (a missing input, a closed stand). While Live runs the strip
says `live is running`, three regions away.

**Decided: it stays refused, and says why beside the button.** Not decided for
`plate-registration`: it requires and reads nothing (`requires = ()`,
`reads = ()`), and touches no device, so it could run during Live. Against it:

- one activity at a time is the page's rule (§2.1), and a pure tool goes through the
  same worker, the same `_current_run` and the same record write as `scan`; a
  second slot is a change of §2.1 and of STOP, `close()` and `join()` with them
  (FM-70), for three clicks saved;
- §5.2 decided that Live is not ended for another action, for the reasons it gives.

```python
def busy_note(running: str, *, live: bool) -> str: ...
```

in `guide.py`: `live` gives `Live is running: press End live, then run the tool.`
(the button's own label, `_END_LIVE_LABEL`); any other activity gives `<running> is
running: wait for it to end, or press STOP.` `_draw_buttons` puts it in each tool's
note and in the next step's note when the tool has no `blocked` reason of its own
(the stand closed, a missing input): that reason holds longer than the activity.

### 11.3 The plate the page starts with (finding 3)

`_initial_plate` took the plate of the `plate-registration` record, else of the usable
`plate` slot, else `96-well`. The last answer was silent: on a 24-well plate, wells
captured on a 96-well map and registered with `plate=96-well` put A1 two pitches
wrong, a seed has no residual, and nothing says so. And it ignored `plate-walls`
(#328), a second producer of `plate`: a run document holding an older
`plate-registration` and a newer `plate-walls` opened on the older plate (#346's
note on PR #351).

**Decided: carried over when anything knows, asked when nothing does.** The sources,
in order:

1. the plate of `doc.provider("plate")`: the record of the latest start, whatever its
   status, as the slot is defined (`RunDocument.provider`); its `params["plate"]`;
2. the profile's `[sample].plate`, when the profile has a `[sample]` (the stand knows
   what its camera images);
3. the placeholder `96-well`, which the page **names**.

`PlatePage.plate_chosen: bool` is `True` for 1 and 2, and after `choose_plate(name)`
for any known name, **including the one already shown** (the early return for the
same name only skips the reset). Where `_restore` takes the captures from, it follows
the same record: the latest provider of `plate` when it is `plate-registration`
(`refs` and `walls`) or `plate-walls` (`refs`), else none.

While `plate_chosen` is `False`:

- a note under the *Plate* select says `Which plate is on the stage? 96-well is only a
  placeholder: choose the plate, or press the button if it is a 96-well.`, and a
  button `The plate is a 96-well` (the placeholder's name) confirms it;
- **a tool whose `PAGE_PARAMS` include `plate` does not run**: `PLATE_NOT_CHOSEN =
  "choose the plate on the stage first: the page shows a 96-well placeholder"`
  (`guide.py`) is its `blocked` reason, ahead of every reason but the stand's being
  closed, it is the next step's `stuck`, and `run()` refuses it in the controller as
  the outcome `<plugin>: choose the plate on the stage first ...` before anything is
  read (FM-169). The pairs the next step carries are then empty, as when the step is
  stuck on `CAPTURE_WELLS`: the plugin's own default (`plate=96-well`) must never be
  what a click runs;
- captures stay allowed: a capture is a stage read, and `choose_plate` dropping them
  is the operator's own act, shown on the page.

`CAPTURE_WELLS` is unchanged: the step shows it once the plate is chosen, and
`PLATE_NOT_CHOSEN` before.

*Decided against:* a plate in the stand's profile. A profile is an instrument's, and
the plate changes between experiments; what a real stand suggests is the owner's call
after a session there (§8.1).

### 11.4 What a Run replaces (finding 4)

`RunDocument.provider` lets the latest attempt decide even when it failed: a re-run of
plate registration that fails leaves no plate, rather than the older one silently. The
page did not say it before the click, and after the click the seed that had just been
usable was gone from the document.

**Decided: say it before, and do not refuse.** FM-172 refuses a click that discards
work *no command can bring back*; a registration is a pure function of its parameters,
which are the captures, and the page keeps its captures across a failed run (and
`_restore` reads them back from the failed record after a restart). So the plate is
had again by the same command, minus the capture that was wrong, and the page says so:

```python
def replace_note(result: PlateResult, started_utc: datetime) -> str: ...
```

in `guide.py`: `Run replaces the plate registered 2026-11-03 14:20 UTC (seed, 1 well). A
failed run leaves no plate; the captures stay, so Forget the wrong one and Run again
to get a plate back.` The time is the record's `started_utc` in UTC, to the minute, and
says so (it was the PC's local time with no zone, beside a card that says UTC: §17.12.9
D27); the method and `n_refs` are the result's own (`seed`, `references`,
`lattice-fit`, `wall-images`); `1 well` and `2 wells`.

`PlateView.replaces: Mapping[str, str]` (new, default empty): a tool's name to the
note, for each tool whose plugin `provides` the `plate` slot, when that slot is
usable now (`_slot` returns a result). The page appends it below the tool's own
note. It is **not** drawn for the other slots: a card already says the last result,
and a note under every tool teaches the operator to read none of them.

*Amended by #346 (§12.7)*: the second sentence of the note, `the captures stay, so
Forget the wrong one and Run again`, is true of the tools that run from the page's
captures (`plate-registration`, `plate-walls`) and false under `plate-finding`, which
has none. `replace_note` takes `keeps_captures: bool`, keyword-only, and the note of a
tool that keeps none ends after `A failed run leaves no plate.`

### 11.5 A Ctrl-C that prints one line (finding 5)

Reproduced off Windows, with the page's own server call (`pn.serve(..., threaded=True)`)
and one open session (`bokeh.client.pull_session`), stopped as `serve()` stops it:

```text
ERROR:tornado.application:Uncaught exception GET /ws (::1)
...
  File ".../bokeh/server/views/ws.py", line 322, in on_close
    self.connection.session.notify_connection_lost()
  File ".../bokeh/server/connection.py", line 64, in session
    assert self._session is not None
AssertionError
```

The line numbers are the owner's report's. With no session open the stop is silent
(0.00 s). Cause: a stop discards the sessions and detaches each connection from its
session (`_session = None`) before the socket's own close reaches `on_close`, which
then reads `connection.session`. It is Bokeh's order of work, not a race with a
connection being opened, and every Ctrl-C with the page open in a browser, which is
every Ctrl-C of a session, hits it.

**Decided: `serve()` drops that one record while it stops the server.** A
`logging.Filter` on `tornado.application`, attached around `_stop_server(thread)` and
removed in a `finally`: it drops a record whose message starts with `Uncaught
exception GET /ws` and whose `exc_info` holds an `AssertionError`, counts it, and
every other record passes. The count is one `log.info` line of the page's own logger
(`smc.ui`, not the console): `the server's stop closed N open sessions`. Measured: with
the filter the stop took 0.00 s and dropped exactly one `AssertionError`; without it
the traceback printed. *Decided against:* patching `ServerConnection.session` (a
vendor's class, and a version's) and closing the sockets first (private API).

### 11.6 What this does not do

- It does not add the *plate-walls* button or its card (#346); `PAGE_PARAMS["plate-walls"]`
  there gets §11.3's gate for free by naming `plate` in it.
- It does not change what a wall side means (#327). The *Capture wall* control stays
  under `plate-registration`, with the manual form of the command line.
- It does not let a tool run while Live goes, and does not ask for a plate on a stand
  whose run document or `[sample]` names one.

### 11.7 Tests and failure modes

FM-169 (every refusal is the controller's), FM-172 (a replaced result: decided, with
the reason), FM-177 (the label a capture acts on), FM-143, FM-149 and FM-83 (the stop
path), FM-151 (a view that draws what the shared controller holds: `current` is
shared by every tab), FM-161 (the Ctrl-C test goes through a real server and a real
session, with `interrupt_main`), FM-98 and FM-139 (text, never the error; plain text,
never markup). The new kind, for the checklist: *a record that bounds what a vendor
logs at shutdown by its message alone*, which hides a different failure with the same
words: the filter checks the exception's class too, and only while the server stops.

**Not verified (for the owner)**: the Ctrl-C of `smc ui` at the Ti2-E's PC, with the
page open (Python 3.14, Windows 11); the page walked by a newcomer on a real stand.

## 12. The plate page registers from images (#346)

Fixed by #346's plan (2026-11-09), on the page of #332 (PR #362) and the plugin of #328
(PR #351). m3 §17.5 fixes the interface (`STAGES`, `PAGE_PARAMS`, at least two centres,
a card from `walls`). This section decides the page: where a well is recorded, what the
button says before and during the run, what the card shows, and when the next step is
this tool. Measured 2026-11-09 on the `demo-sample` stand (Python 3.13.0, Panel 1.10.0,
Bokeh 3.10.1), with a script on `PlatePage` that passes the entry point by hand.

**What was measured.**

- *The tool on the page today.* `plate-walls` is there under `More`, with a form that
  offers `plate` and `refs`, and no captures: `page_params("plate-walls")` is `[]`, so
  its Run sends the plugin's own defaults. With `camera-calibration` run (0.2 s), the
  stage moved to A1 and H1 (250 µm and 150 µm off the sample's centres) and
  `capture_centre` called for each, a run with `plate=96-well` and those two centres as
  `refs` took **16.5 s** for 20 frames (10 per well) and gave `method: wall-images`,
  `residual_um` 0.003 and `rotation_deg` 1e-5. **Its card showed the result's first eight
  keys (`a1_center_xy_um: 2 items`, ...) and `… 2 more`: the walls, the part an operator
  wants to read, were the part cut away.**
- *The reason before the calibration* is the run document's own: `the run document has
  no camera-calibration; smc run --list shows which plugin provides it`. It is a sentence
  for a terminal, shown on a page that has the tool one region up.
- `view().replaces` already holds a note for `plate-walls`: it provides `plate`.
- *A Panel widget placed twice in one layout is drawn once.* `pn.Column(pn.Row(b),
  pn.Row(b)).get_root()` holds one Bokeh `Button`, and the widget's `_models` one entry
  per root; two widgets give two models, each with its own label.
- *The entry point.* The main checkout's venv was installed before #351:
  `entry_points(group="smc.plugins")` there has no `plate-walls` (FM-112). A worktree
  set up with `worktree.py setup` has it; the page's tests name the entry points they
  need, as they do for every other tool.

### 12.1 What the operator does

The owner's form, « positionner à la main avec le joystick sur 2 ou 3 wells (on clique
sur les wells sélectionnés), puis la calibration se fait toute seule », as the page
makes it:

1. *Connect*, and choose the plate on the stage (§11.3).
2. Run *camera-calibration*, the first tool of *Set up*, with the objective the
   registration is made at in place, on a field with texture (a well's wall will do):
   `plate-walls` reads it.
3. Drive to the middle of a well with the joystick (or the Drive pad); Live shows it.
4. Click that well on the map: the buttons name it (§11.1). Press **Capture centre of
   B3** in `plate-walls`' section.
5. Again for a second well, far from the first, and a third.
6. Press **Run plate-walls**: the next step's button (§12.4) or the tool's own. The
   strip counts `plate-walls: 3/8 B3 -X` while the stage images each well's four walls;
   then the plate is registered and the card says how well (§12.6).

### 12.2 The tool on the page (m3 §17.5)

- `STAGES`' *Set up* is `("camera-calibration", "plate-registration", "plate-walls",
  "plate-finding", "timing")`.
- `PAGE_PARAMS["plate-walls"] = ("plate", "refs")`: the form offers neither, and §11.3's
  gate (`_needs_plate`) covers the tool with no further code. `KEY_PARAMS` has no entry
  for it: `search_um`, `max_residual_um`, `max_rotation_deg`, `settle_ms` and
  `save_frames` stay under *Advanced*, closed. A newcomer sees buttons.
- `page_params("plate-walls")` is `[f"plate={plate}", f"refs={json}"]`, the `refs` dumped
  by the one function that dumps them for `plate-registration` too: a step and a click
  agree. `_page_pairs` returns them for any number of centres; the number is the gate's
  (§12.3), as the plate's is (§11.3), so that a preset's check of the tool's other
  fields is not refused for it.
- A preset holds the plate as its own field for this tool too (§10.2): a `plate` pair
  under `plate-walls` is the mismatch `plate is not kept under params: the preset's
  plate holds it`, and the step's pairs name the plate once (#371).
- Wall captures stay `plate-registration`'s. `plate-walls` images the walls itself and
  ignores them; the page says so when some exist (§12.5).

### 12.3 Why its Run is disabled, in order

`_blocked["plate-walls"]` is the first of: the stand closed (`NOT_CONNECTED`); the
placeholder plate (`PLATE_NOT_CHOSEN`, §11.3); and, new, in this order:

1. **A dry run** (`WALLS_DRY_RUN`): `plate-walls images the walls, which a dry run does
   not do: serve the page without --dry-run (demo-sample's stage is simulated), or
   register with plate-registration`. The plugin refuses a dry run before it moves
   anything, and its refusal is a `failed` record that replaces a usable plate (§11.4):
   so the controller refuses first, in `run()`, as the outcome `plate-walls: <text>`,
   nothing written (FM-169).
2. **Square wells** (`walls_square_wells(plate)`, *added by #375*): `plate-walls fits
   round wells, and the 384-well plate's are square: register it with
   plate-registration`, the plugin's own words (m3 §17.4, item 2; a test pins the pair).
   The plugin fits circles and refuses a 384- or 1536-well plate before it moves, and
   its refusal is a `failed` record that replaces a usable plate (§11.4): the same
   situation as the dry run, so the same answer. It is asked of the page's plate
   (`useq.WellPlate.from_str(plate).circular_wells`), after the dry run (a mode is the
   reason that holds longer) and before the calibration, which the operator would run
   for nothing. `run()` refuses it as the outcome `plate-walls: <text>`, after the plate's
   refusal and the dry run's, before the parameters are read, nothing written, so a
   registered plate stays the slot's provider (FM-169). One helper,
   `PlatePage._walls_refusal()` (the dry run, then the square wells), is the source of the
   button's reason, of `page_params` and `run()`, and of the next step (§12.4).
3. **The calibration.** What the tool reads, as for every tool; but with **no**
   `camera-calibration` record at all the reason is `WALLS_NEED_CALIBRATION`:
   `plate-walls reads the camera's calibration: run camera-calibration first (Set up),
   with the objective you register with in place, on a field with texture (a well's
   wall will do)`. A calibration that exists and is unusable (another stand, a dry run,
   stale) keeps the run document's own words.
4. **The stand**: what the tool requires (`XYStage`, `Camera`), as for every tool.
5. **The centres**: `walls_centres_problem(len(page.refs))`.

```python
WALLS_MIN_CENTRES = 2
WALLS_MAX_CENTRES = 6


def walls_centres_problem(captured: int) -> str | None: ...
```

in `guide.py`; the two bounds are the plugin's `_MIN_WELLS` and `_MAX_WELLS`, and a test
pins the pair. The function gives `None` from 2 to 6 centres, else:

- 0: `plate-walls needs the centres of 2 or 3 wells: centre a well under the objective
  (Live and the Drive pad), click it on the map and press Capture centre; then a second
  well, far from the first`;
- 1: `1 centre captured, plate-walls needs 2 or 3 wells: centre a second well, far from
  the first, click it on the map and press Capture centre`;
- more than 6: `plate-walls takes at most 6 wells and <n> centres are captured: Forget
  some`.

`page_params("plate-walls")` raises, after the plate's gate and in the order of the list
above, the dry run's text, then the square wells', then `ValueError(<that text>)` for the
count (*amended by #375*: it raised the count's first, so a click on a dry-run page showed
the count while the button said the dry run). The controller's `run()` has no refusal for
the count: the pairs it is given may not be the
page's captures (a step's drawn pairs, a hand-spelled call), and the plugin refuses a
count it does not accept before anything moves. A disabled button is a courtesy, not a
guard (FM-169).

### 12.4 The next step is this tool when the operator took this path

The `plate` slot has several providers (`plate-registration`, `plate-walls`,
`plate-finding`) and §8.3 took the first in `tools()`' order. **Decided: the step is
`plate-walls` when all of these hold, and `plate-registration` as before otherwise:**

- the plate is chosen (§11.3): else `plate-registration`'s `PLATE_NOT_CHOSEN` stays the
  step's reason;
- the page is not a dry run (FM-182: a path the page's own plugin refuses in one mode
  is not offered there, as `scan` is not, §8.8.1);
- the plate's wells are round (*stated by #375*; the plugin fits circles and refuses a
  384- or 1536-well plate, §12.3 item 2; the step stays `plate-registration`, which takes
  square wells). The two conditions are one call, `_walls_refusal() is None`;
- the stand can image: it has an `XYStage` and a `Camera`, or it is not connected (the
  step is then drawn for the stand the operator is about to open, and `NOT_CONNECTED`
  is its reason either way);
- no wall is captured (`page.walls` is empty): touching walls is `plate-registration`'s
  own path, and an operator who did it chose it;
- `walls_centres_problem(len(page.refs))` is `None`.

The step carries `page_params("plate-walls")`'s pairs and the lines of `why`: the slot's
own (`the run document has no plate yet`), then `plate, refs: the 2 centres of B3, D5
captured on this page; plate-walls images each well's four walls around its centre and
moves the stage in X and Y only` (the wells in capture order), then the other providers
as §8.3 lists them (`or plate-registration: ...`). Its `blocked` is the tool's: until the
calibration is run, the step says `WALLS_NEED_CALIBRATION` and the button is disabled.

*Amended by #375.* When `plate-walls` is the step only because it is the slot's first
provider (`plate-registration` did not load), on a dry-run page or a square-welled plate,
`_walls_step` fills **no page pair** (`plate`, `refs`), so the step's command carries no
`--param plate=...` a click or a terminal would run, and its reason is the refusal (§12.3
items 1 and 2), as it is the placeholder plate's when the plate is not chosen (§11.3). A
pair that the profile's `[suggest]` table or a loaded preset gives the tool is still
added after it, here as under the placeholder plate, and the step is blocked by the same
reason either way.

*Decided against:* a step that runs `camera-calibration` first. It moves the stage and
measures at a place nobody chose, and which objective the registration is made at is the
operator's. *The owner may flip the rule*: with two centres captured, `plate-registration`
fits the plate from the centres as they are (by eye), and `plate-walls` measures; the page
offers the measured one first because it is the path the owner asked for. Both stay on
the page.

### 12.5 Where a well is recorded: in the tool's section, with its own widgets

**Decided: `plate-walls`' section holds the centre captures, and only those.** The owner
clicks wells on the map and then presses the tool's button: the capture sits in the
tool's section, under its summary, above its Run. Top to bottom: the summary;
`[Capture centre of B3] [Forget B3]`; the note; the centres captured; the wall note; the
*Advanced* fold, closed; Run; the tool's note; the card.

- **Widgets of their own** (measured above): `walls_capture_button`,
  `walls_forget_button`, `walls_capture_note`, `walls_captures_text` and
  `walls_touches_note`, built beside `plate-registration`'s and wired to the same
  handlers, `on_capture("centre")` and `on_forget()`. `plate-registration`'s section
  keeps every widget it has, by the same names.
- **One well, one check.** `_draw_captures()` sets both sets from the one `current` it
  read, so `_capture_well` stays one value and §11.1's check (FM-177) stays one check: a
  press records the well its label named, whichever button it is. The labels are
  `capture_centre_label(well)` and `forget_label(well)`. `Forget B3` drops B3's centre and
  its wall touches, as `forget` does. Disabling is the registration's: *Capture centre*
  with the stand closed or an activity other than live going, or with no well; *Forget*
  with no well. The note is §11.1's `click a well on the map first: ...` with no well.
- **The centres** are `centres_text(page.refs)`, plain text, never markup (FM-139):

  ```python
  def centres_text(refs: Sequence[WellRef]) -> str: ...
  def wall_touches_note(touches: int) -> str: ...
  ```

  `no centre captured yet`, or `centres captured (2):` and one line for each, in
  capture order, indented by two spaces: `B3 (10182.0, -10087.9) µm`. `wall_touches_note` is `""` for 0 and
  `<n> wall captures are for plate-registration; plate-walls images the walls itself and
  ignores them` otherwise (`1 wall capture is`, `2 wall captures are`): what happens to
  the wall captures is said once, where the operator would wonder.

### 12.6 What the card shows

`_card` builds `lines` from a `done` record's result. For a `plate` result that holds
`walls` it builds these instead:

```python
def walls_card_lines(result: PlateResult) -> tuple[str, ...]: ...
```

(`guide.py`, pure.) One line per well of `walls.wells`, in the order given, then one for
the plate:

```text
B3: centre (10182.0, -10087.9) µm, 15298 µm across, 14 frames
D5: centre (1.0, 2.0) µm, 15298 µm across, 10 frames
plate 24-well: residual 3.2 µm, rotation 0.12°
```

`<well>: centre (<x:.1f>, <y:.1f>) µm, <diameter:.0f> µm across, <n> frames`, where `n`
is the sum of the `frames` of the well's four sides; `plate <plate>: residual <r:.1f>
µm, rotation <deg:.2f>°` (`residual unknown` when `residual_um` is `None`). At most six
wells and the plate line: inside `_CARD_LINES`; the cut `… <n> more` stays the bound for
a hand-edited document. The result's other keys are in the run document and are not
lines of this card; `assumed` is unchanged and carries `two wells: the residual checks
their distance only; a third well checks the fit`. **`files`** gains `folder: <run
folder>/plate-walls/<token>` from `walls.folder` when it is a non-blank text, through
`_file_path` (the frames the operator may open, §8.4). The result is read as data (FM-125):
`PlateResult.model_validate(record.result)`; a result that does not validate, or has no
`walls`, keeps the generic card, and a `plate-registration` card is unchanged.

### 12.7 The replace note under a tool with no captures (#367, item 3)

`replace_note(result, started_utc, *, keeps_captures: bool)` (§11.4's amendment): with
`keeps_captures` the text is §11.4's; without, `Run replaces the plate registered
2026-11-03 14:20 UTC (references, 3 wells). A failed run leaves no plate.`
`_replace_notes` passes `"refs" in PAGE_PARAMS.get(tool.name, ())`: a tool whose pairs
the page fills from captures keeps them.

### 12.8 What this does not do

- It does not run `camera-calibration` for the operator (§12.4), and does not drive the
  stage to a well: the operator drives (joystick, Drive pad). A tool that drives from the
  nominal pitch is the owner's later step (m3 §17).
- It does not capture on a click: a click on the map selects, and the press records,
  because a click does not say the stage is in the well.
- It adds no wall capture to `plate-walls`, and changes neither the *Wall* select nor
  what a side means (#327), the plugin, `plate-registration`, `RunDocument` or the
  profile's `[suggest]` tables.

### 12.9 Tests and failure modes

FM-169 (the dry run and, by #375, the square wells are refused by the controller; the
count by the plugin, decided in §12.3), FM-177 (one `_capture_well` for both button sets),
FM-181 (a capture is refused while the tool moves the stage: unchanged), FM-182 (the step
is walked in the dry-run page, on a square-welled plate and on a stand without a camera),
FM-151 (a view draws what the shared controller
holds: the walls widgets redraw with `refs`), FM-125 (a result and the document are
data), FM-139 and FM-98 (text, never markup or the error), FM-171, FM-161 and FM-162
(the browser walk), FM-147 (no widget spelling that warns), FM-112 (the venv's entry
points). The new kind, for the checklist: *the same Panel widget placed twice in a
layout*, which is drawn once, so that the second place is empty and nothing fails: a
second place gets a widget of its own.

**Not verified (for the owner)**: the walk at the Ti2-E with the joystick, Live and the
page open (steps 3 to 6 of §12.1); the time of a run on a real stand at 10× (16.5 s is
the demo's stage); whether two captured centres should make `plate-walls` the next step
(§12.4); `plate-walls` on a 4× frame.

## 13. The page names the image's sides and what a move does to it (#327)

Fixed by #327's plan (2026-11-09), with the owner's note of 2026-11-03: use the
standard of the microscope software and keep the arrows (it is the stage that
moves, so the image is normally inverted: "do not change what is done in
microscopy"), and say on the controls what a move does to the image. The frames,
the words of each and the arithmetic that maps one to the other are M3 §19
(`smc/plugins/frames.py`); this section is the page's part. FM-189 is the
failure: the operator named a wall as seen on Live, and the layer read it in the
stage's frame.

### 13.1 The captures and the drive take image sides

- **The widgets.** The *Wall* select is labelled `Wall, as on the image` and the
  *Drive to* select `Drive to (wall as on the image)`; their options stay `left`,
  `right`, `top`, `bottom` (and `centre` for the drive). They are image sides
  (`IMAGE_SIDES`, M3 §19.2). The arrows of the pad stay in the stage's axes (§6.4).
- **`PlatePage.capture_wall(well, side)`**: `side` is an image side (a `ValueError`
  for any other word, as now). After the checks it already makes (the well is on the
  plate, the stage is at rest) and before it reads the stage, it takes the
  `matrix_um_per_px` of the **latest usable** `camera-calibration` of the run document
  (`_document()`, then `_slot(doc, "camera-calibration", CameraCalibration, [])`: usable
  means what `RunDocument.unusable` says: done, not stale, of this profile, and not
  a dry run's unless this page is one), whatever its objective (M3 §19.3), and records `WallTouch(side=stage_side_of_image_side(side,
  matrix), …)`. It replaces the earlier touch of the same well and the same
  **stage** side. Two refusals, raised before anything is recorded (FM-169: the
  controller's refusal is the guard, the button's state is a courtesy):
  - no usable calibration: `walls are named on the image, and no camera calibration
    says which stage side that is: run camera-calibration (Set up), then try again`
    (`guide.NO_CALIBRATION_FOR_SIDES`);
  - a calibration whose matrix is off a quarter turn, or cannot be inverted:
    `frames`' own text.
- **`PlatePage.goto(well, side="centre")`**: `centre` is as before; an image side is
  mapped in the same way, and `goto-well` runs with the **stage** side
  (`side=+X`). The mapping comes after `_refuse_another_registered_plate` and before
  `current` changes and before a thread starts, and its refusals are the two above.
  `click(..., drive=True, side=…)` passes the select's value on to `goto`.
- **`PlatePage.walls`** holds stage-side touches, so `_registration_pairs` dumps
  what the plugin takes and a click and a step agree (§11, `_registration_pairs`).
- **`PlateView.camera_matrix: Matrix2 | None = None`**, a field added at the end of
  the dataclass: the matrix of the latest usable calibration, `None` when there is
  none. `view()` reads it with the same `_slot` call that reads the other slots, so a
  calibration whose result does not validate is a line of `problems` and is drawn as
  absent (FM-125); the file is never written.

- **Beside §12.** `plate-walls`' section (§12.5) holds centre captures only and is
  not touched. A missing calibration has a precedent there, §12.3's
  `WALLS_NEED_CALIBRATION`: the same fix (run `camera-calibration`, *Set up*) and a
  text of its own, because here it is a side that cannot be mapped and not a tool
  that cannot run. `plate-registration`'s section keeps its widgets by their names.

### 13.2 What the page says

Two pure functions in `smc/ui/guide.py` build the texts (no Panel; plain text,
FM-139). Each takes the view's `camera_matrix` and has three cases; a matrix that
`frames` refuses gives `frames`' own text, taken as `str(exc)` where it is caught
(FM-98).

```python
def image_sides_note(matrix: Matrix2 | None) -> str: ...
def drive_image_note(matrix: Matrix2 | None) -> str: ...
```

| matrix | `image_sides_note` (under the capture buttons) | `drive_image_note` (under the pad) |
|---|---|---|
| `None` | `Walls are named on the image. No camera calibration says which stage side each one is: run camera-calibration (Set up) to capture a wall or drive to one.` | `Which way the image moves for an arrow is not known: run camera-calibration (Set up).` |
| a quarter turn (the Ti2-E at 10×: `((-1.1, 0.0), (0.0, 1.1))`) | `On the image: left is the stage's +X, right -X, top -Y, bottom +Y (from the camera calibration).` | `On the image, ↑ moves it up, → moves it right; ↓ and ← the opposite.` |
| off a quarter turn | `frames`' text | `frames`' text |

In the second row the words are the matrix's: `left is the stage's {l}, right
{r}, top {t}, bottom {b}` with `l`, `r`, `t`, `b` from `stage_side_of_image_side`,
and `↑ moves it {a}, → moves it {b}` with `a` from
`image_direction_of_stage_step("+Y", …)` and `b` from `("+X", …)`.

- **Where.** `image_note`, a wrapped `pn.pane.Str` beside `capture_note`, under the
  capture row; and `drive_image_note`, a wrapped `pn.pane.Str` between the pad and
  `drive_note`. Both are set in `refresh()` from `view.camera_matrix`, the places
  the rest of the view is drawn; the tick does not rebuild them. A calibration run
  from the page therefore shows after the run's `refresh()`.
- **The button's label.** `capture_wall_label(well, side)` keeps its signature
  (§11.1) and says `Capture B3 wall at image left` (`Capture wall` with no well).
- **The capture list** shows the touch as recorded, in the stage's words: `B3 +X
  wall (17967.9, -10237.1)`; the note above it says what each image side is.
- **A pad that says nothing is not a pad that works on every stand**: the notes are
  informative and disable nothing; the pad's own refusals are §6.

### 13.3 Tests and failure modes

- `tests/unit/test_ui_guide.py`: the six cells of the table above, written out;
  `capture_wall_label`'s new text.
- `tests/unit/test_plate_page_controller.py`: with a calibration seeded in the run
  document (as `tests/test_scan_plan_demo.py`'s `_seed` writes one), `capture_wall(
  "B3", "left")` records `+X`; the same call with no calibration is refused with the
  text above and records nothing; a calibration 6.0° off a quarter turn is refused;
  a later capture of the same stage side replaces the first; `goto("B3", "left")`
  runs `goto-well` with `side=+X` and with no calibration is refused before
  `current` changes and before a run starts.
- **The end-to-end check of FM-189**, `tests/test_plate_page_walls_demo.py` (new,
  unique basename): the demo stand, a calibration whose matrix is the Ti2-E's, the
  stage moved to the four touches of M3 §17.1 and each captured under its image
  name; `plate-registration` through the page gives B3's centre at (10267.7,
  −10038.05) within 0.05 µm. Another test captures the incident's two touches
  (`left`, `bottom`) and finds (10167.9, −10134.1).
- `tests/unit/test_plate_page_drive_view.py` (or a view test of its own): the two
  notes carry the texts of the table for a view with and without a matrix, and the
  labels of the selects are the ones above.

FM-189 (the check itself), FM-169 (every refusal is the controller's), FM-125 (a
result the page cannot read is a problem, not a crash), FM-98 and FM-139 (text, never
the error; plain text), FM-177 (the label a capture acts on: the touch's stage side is
read at the press, from the document then, and a calibration cannot change during a
press because a capture is refused while a run goes).

### 13.4 Not here

- It does not change the pad's axes, the Z direction or the plate map: the map is the
  stage's, with A1 at the top left of what `useq` draws. *The map is no longer always the
  stage's: §26 draws it as the operator faces the plate when the profile names its sides; the
  pad is unchanged (§26 D7).*
- It does not let the page capture a wall without a calibration (M3 §19.6).
- It does not draw anything on Live (M3 §19.6).

**Not verified (for the owner)**: at the Ti2-E, after `camera-calibration` at 10×,
the notes read `left is the stage's +X, …` and `↑ moves it up, → moves it right`
(M3 §19.7), and agree with NIS-Elements' own XY control; B3's four walls captured
under their image names give a centre within a few tens of µm of the one the walls'
midpoints give; the page walked by a newcomer, who names a wall as they see it.


## 14. The map draws the scan plan's fields, and the card says how long the scan takes (#320)

Fixed by #320's plan (2026-11-09). Finding 4 of the owner's walk of the first run
(#310): after `scan-plan done` the map was unchanged, so a newcomer could not see what
`scan` was about to do, and the card did not say how long it would take.

**Measured 2026-11-09 on `demo-sample`** (Python 3.13.0, Panel 1.10.0, Bokeh 3.10.1; a
throwaway script, not committed): `plate-registration`, then `scan-plan wells=B2,B11
coverage=0.4` through the page's controller:

- the result holds 72 `PlannedField`s (6 × 6 in each of the two wells), `fov_um` is
  `(512.0, 512.0)`, `overlap` 0.1, `estimate_s` is `None`; `wells` is `['B11', 'B2']` and
  the fields come B11's first: **the visiting order is not the alphabetical one**;
- the card (§2.4) is `plate_plan: 5 entries`, `wells: 2 items`, `objective: ...`,
  `pixel_size_um: 1`, `matrix_um_per_px: 2 items`, `matrix_source: profile`,
  `image_shape_px: 2 items`, `fov_um: 2 items`, then `… 5 more`: `fov_um` is the 8th
  line, and **`fields` and `estimate_s` are in the cut part**, so the estimate never
  reached the page, `null` or not;
- after `timing` (5.7 s), the same `scan-plan` has `estimate_s` 42.16 (72 fields,
  `move_ms_per_mm` 100.5, `refocus_ms` 400, `snap_ms` 18.1);
- running `timing` again makes `scan-plan` stale: the checklist says `scan-plan read
  its inputs from an earlier run; run it again` and `view()` holds the card with
  `stale` set, as §2.4 says;
- `ScanPlanResult.model_validate` on 5000 and 13,824 fields takes 4 and 9 ms; a Bokeh
  figure with one `rect` glyph of N fields (four columns of N numbers) serialises to
  6.7 kB (72 fields, 8 ms), 455 kB (13,824, 24 ms), 672 kB (20,000, 32 ms) and 1.7 MB
  (50,000, 68 ms): about 33 bytes a field.

### 14.1 The layer

A layer of the plate map, **the fields of the usable scan plan**: one rectangle per
`PlannedField`, `fov_um[0]` wide and `fov_um[1]` high, centred on `(x_um, y_um)`, in
stage µm like the wells. The rules:

- **The same rule as the density layer.** `view()` reads the plan with
  `self._slot(doc, "scan-plan", ScanPlanResult, problems)`: the layer exists only
  while the slot is usable, so a plan that is stale (it read a plate or a timing that
  was produced again since, measured above), made on another profile, or a dry run on
  a page that is not one, draws nothing. The card of such a plan stays, marked as §2.4
  says. A plan that does not validate is `scan-plan: result does not validate: ...` in
  `problems`, drawn as absent (FM-125).
- **The plan's wells, not the selection.** The layer draws every field of the plan
  whatever the *Wells* box says now: the plan is what `scan` will do, and a selection
  changed since has not changed the plan.
- **The footprint's bounding box.** `fov_um` is the footprint's extent *in stage
  axes* (`ScanPlanResult`'s docstring): exact for a camera at 0° or 90°, larger than
  the frame for another angle. The layer draws that box and does not claim more.
- **No field is hoverable** and none is labelled: the wells keep the hover
  (`hover.renderers` stays the wells' renderer), the title and the card carry the numbers.
  The visiting order is not drawn (no line between fields: the route draws its own
  once it exists, and a second line would hide it).

```python
#: smc/ui/controller.py
MAP_FIELDS_UP_TO = 5000


@dataclass(frozen=True, slots=True)
class PlanLayer:
    """The scan plan as the map draws it, in stage µm; ``fields`` is empty when there are too many."""

    count: int  # every field of the plan, drawn or not
    wells: int  # len(result.wells)
    fov_um: tuple[float, float]
    fields: tuple[tuple[float, float], ...]  # (x_um, y_um) in visiting order, or ()
```

`PlateView` gains `plan: PlanLayer | None = None` as its **last** field. `view()` builds
it from the slot: `None` when the slot is not usable; otherwise `PlanLayer(count=len(
result.fields), wells=len(result.wells), fov_um=result.fov_um, fields=<the centres>
if count <= MAP_FIELDS_UP_TO else ())`. A `fov_um` with a side that is not greater
than 0 is `None` and the line `scan-plan: fov_um <fov_um> is not positive; its fields
are not drawn` in `problems` (the model does not bound it, and a rectangle of zero or
negative size is invisible or flipped).

**The bound** (FM-140: bounded per unit and not in all). A plan holds up to 100 × 100
fields per axis in each well (the plugin refuses a larger derived grid), so 1536 wells
at 3 × 3 is 13,824 fields and a plan of 1536 wells at 100 × 100 is 15 million. Past
`MAP_FIELDS_UP_TO` = 5000 fields **nothing is drawn, not a first part**: a first
part would show an arbitrary corner of the plan as if it were all of it. The title
says so (§14.3). The figure is chosen, not measured: 5000 is about 165 kB on the
websocket at each redraw (33 bytes a field, measured above) and more rectangles than
the eye separates on a plate. The 15 million fields are the plugin's concern (the
result would be a document of gigabytes); the bound here keeps the page's payload
bounded whatever a document holds. `view()` is called when the page redraws (a run
ended, the document changed, a click), not by the tick (FM-145); validating a plan is
the 9 ms above.

### 14.2 The page (`smc/ui/plate_page.py`)

`PlatePageView` gains `fields_source = ColumnDataSource({"x": [], "y": [], "w": [],
"h": []})` and one `figure.rect("x", "y", "w", "h", source=self.fields_source,
fill_color="#ff7f0e", fill_alpha=0.2, line_color="#ff7f0e", line_width=1)`, **added
in `__init__` before the route's line**, so that the route is drawn over it, and above
the wells (which are `underlay`). `refresh()` sets `fields_source.data` from
`view.plan` (the `fov_um` repeated in `w` and `h` for each row; empty columns when
`plan` is `None` or has no fields) and `_draw_wells` ends the title with `plan_title(
view.plan)` (§14.3). The orange is a first choice, chosen to differ from Viridis
(the wells' fill) and from the route's red; `/ui-check`'s PNG decides whether it
reads, and a change of colour is not a deviation.

### 14.3 What the title and the card say (`smc/ui/guide.py`, pure)

```python
def plan_title(
    plan: PlanLayer | None, *, drawn_up_to: int = MAP_FIELDS_UP_TO
) -> str: ...
def duration_text(seconds: float) -> str: ...
def scan_plan_card_lines(result: ScanPlanResult) -> tuple[str, ...]: ...
```

(`MAP_FIELDS_UP_TO` lives in `guide.py`, where `controller.py` imports it from; the
`drawn_up_to` keyword is for the test of the bound.) The figure's title, as `_draw_wells`
sets it today (`<plate>: the registered plate`, or the nominal text), gets one suffix:

| `plan` | Suffix of the title |
|---|---|
| `None` | none (as today) |
| 72 fields in 2 wells | `; scan plan: 72 fields in 2 wells` |
| 1 field in 1 well | `; scan plan: 1 field in 1 well` |
| 20000 fields in 1536 wells | `; scan plan: 20000 fields in 1536 wells, too many to draw (over 5000)` |

`duration_text` rounds to the nearest second (Python's `round`), then: under a minute
`<s> s`; under an hour `<m> min <ss> s` (two digits); from an hour `<h> h <mm> min`
(seconds dropped). `0.4` is `0 s`, `42.16` is `42 s`, `192` is `3 min 12 s`, `59.6` is
`1 min 00 s`, `3900` is `1 h 05 min`, `3599.6` is `1 h 00 min`.

**The scan plan's card** is built from the result, like `walls_card_lines` (§12.6),
instead of its first keys, which cut `estimate_s` away (measured above). `_card`
validates `record.result` as `ScanPlanResult` for a `done` record (a result that does
not validate keeps the generic card, never an exception: FM-125) and takes these lines:

```text
wells: 2 (B11, B2)
fields: 72, a grid of 6 × 6 in each well
field: 512 × 512 µm at Nikon 10X S Fluor, overlap 0.1
estimate: about 14 s (the moves, the autofocus locked again in each well, and the snaps of the timings)
```

The figure is the demo's 42.16 s (§17.10.1) less the 70 refocuses of 400 ms that #549 no
longer charges (a lock in each of the two wells, not at each of the 72 fields): derived,
not run; the `/ui-check` of #549's build shows the measured one.

- `wells: <n> (<names>)`: the names in the plan's order (`result.wells`), at most six,
  then `, … <n - 6> more` inside the parentheses (`wells: 96 (B11, B2, B3, B4, B5, B6, … 90 more)`).
- `fields: <len(fields)>, a grid of <rows> × <columns> in each well` when `len(fields) ==
  rows * columns * len(wells)`; else `fields: <len(fields)> of <rows * columns *
  len(wells)>, a grid of <rows> × <columns> in each well, the fields that miss the
  well left out`. The two numbers say that clipping happened; the count is the
  result's own.
- `field: <w:g> × <h:g> µm` then ` at <objective>` when it is not `None`, then
  `, overlap <overlap:g>`.
- `estimate: about <duration_text(estimate_s)> (<what it sums>)` when `estimate_s` is
  not `None`; otherwise **`estimate: unknown, no usable timing: run timing, then
  scan-plan again`**. What the figure sums is what `estimate_s()` sums
  (`scan_plan/algorithm.py`): each move, each snap and, since #549 (m3 §7.4), one
  lock of the autofocus in each well when the stand has one and the timings know its
  cost. `<what it sums>` is, in this order: `the moves, the autofocus locked again in
  each well, and the snaps of the timings` when `estimate_without_autofocus_s` is not
  `None` and is below `estimate_s` (a lock is counted); `the moves and snaps of the
  timings` when it is not `None` and equal (none is); and the text this section gave
  before #549, `the moves, refocus and snaps of the timings`, when it is `None`: a
  plan written before #549 charged a refocus at every field, and says so. It does not
  include a channel change or the cells, the report or the export, and the text says
  what it sums so as not to claim more. An unknown is not a zero (CLAUDE.md, *unknown
  beats guessed*): the line says what to run, and says it once.

The `×` is U+00D7; the source carries `# noqa: RUF001` as `scan_plan/plugin.py` does.
Four lines, never more than `_CARD_LINES`; each goes through `_cut(_flat(...,
_CARD_TEXT_CHARS))`, the limit of a diagnosis (600) and **not a value's 80**: the
clipped form of the `fields:` line is 90 characters and its end says why the two counts
differ, so a cut at 80 would drop exactly the words that explain them (found by the
adversarial review of #320's develop session, `## Plan deviation` on the issue). It is
still bounded (FM-139: plain text, an objective's label is the stand's and may hold
anything: a line break is a space and 10 kB is cut at 600).
`assumed` is unchanged (`no camera calibration for ...`). A scan plan that did not end
`done` has no lines (FM-154), and a **stale** one keeps them (§2.4): the estimate on a
stale card is of the timings it read, and the card is marked stale.

### 14.4 What this does not do

- It does not draw the visiting order, a field's name, a hover on a field, or the
  fields of a plan the operator has not run (a selection is not a plan).
- It does not make `timing` a next step: `timings` is an optional slot, never a step
  (§8.3). The card says what to run, which is where the operator reads the plan.
- It does not draw the fields of `scan`'s result (what was taken) or of `route`'s
  stops: the route has its own layer.
- It does not rotate a field: the box is in stage axes (§14.1).
- It does not change `scan-plan`, `ScanPlanResult` or the run document.

### 14.5 Tests and failure modes

Named in #320's plan. **Failure modes**: FM-125 (a result and a `fov_um` taken as they
come), FM-139 (plain text), FM-140 (the bound in all), FM-145 (`view()`, not the
tick), FM-151 (a second tab draws the shared plan), FM-154 (no lines unless `done`),
FM-170 (an unknown is said with what makes it unknown), FM-204 (a fixture whose wells
are not in alphabetical order: B11 before B2 is the demo's), FM-162 (the browser walk
names what it did not reach).

**Not verified (for the owner)**: the map at a real plate's zoom on the PC's screen
(5000 rectangles, and 72 of 512 µm at the full plate's extent, are a few pixels each
in headless Chromium: `/ui-check` shows what a newcomer sees at the default zoom, not
the stand's screen); the estimate against the time of a real scan on the Ti2-E
(`timing` measured it on the demo's simulated stage here).

## 15. The map says where the stage is on the plate (#410)

Fixed by #410's plan (2026-11-10). The owner's feedback from Ti2-E session 3
(#405), the three requests of the issue: show where the stage is on the plate
before any calibration, as a cross that follows it in real time; and register from
one position in each of three wells. This section decides what the map draws and
says before a registration exists, what the cross follows, and what the
three-well registration is. It adds one profile table and one field of `PlateView`;
it changes no tool, slot or run document.

**Measured 2026-11-10** on `origin/main` at `41e6993` (useq-schema 0.9.2,
Python 3.13.0, Panel 1.10.0, Bokeh 3.10.1), with throwaway scripts on `Profile.demo()`
and on `smc.plugins.plate_registration.algorithm`, not committed:

- **The cross exists.** `PlatePageView.stage_source` is a `cross` scatter that `tick`
  sets from `PageStatus.xy_um` once a second (`status()` reads `Microscope.state()`;
  0.7 ms on the demo). On a `nominal` map it is drawn at the stage's XY on a plate
  whose A1 is at (0, 0): on the Ti2-E, 48.6 mm and 29.2 mm from where the Greiner
  24-well's A1 lies (below), so it shows the stage and no well.
- **Live already reads the position ten times a second.** With Live on, the frame
  numbers over one second were 14 to 23, and every `Frame.xy_um` is the stage's
  position read right after that frame's snap (`_snap_once`: `state()` after
  `snap`). After `jog_xy(300, 0)` from (1000, 2000) during Live, `page.frame().xy_um`
  and `page.status().xy_um` both read (1300.0, 2000.0). A cross that follows the
  frames needs no device read of its own.
- **Where the plate lies on the Ti2-E.** The centre of the plate's grid of wells
  is a stage point, and a plate of equal pitches and round wells turned 180° lands
  on itself, so the centre does not depend on which way round the plate lies. From
  session 3's B3 (10 003, -10 051) µm, at its measured pitches of 19.49 and
  19.43 mm and the plate turned (columns towards -X, rows towards +Y, #414): the
  centre is (258, -336) µm. From session 2's B3 (10 267.7, -10 038.1) µm at
  19.45 mm: (543, -313) µm. **Both lie within 0.55 mm of the stage's origin,
  285 µm apart in X** (the plate was taken off and put back between them). Their
  mean is (400, -325) µm to 5 µm.
- **The Greiner plate centred there** (`greiner-24-well`, #400): A1 (-48 225,
  28 850), B3 (-9 325, 9 400), B5 (29 575, 9 400), C3 (-9 325, -10 050) µm. Row D
  (y = -29 500) is outside the Ti2-E's soft limits of ±29 000 µm: the map shows
  wells the stage cannot reach, as `docs/plugins/plate-registration.md` says of a
  96-well plate.
- **The tolerances of the two tools that take positions by hand.** `plate-walls`
  takes a rough position up to half the well's radius from the centre
  (`search_um`: 3 900 µm on a 24-well, `docs/plugins/plate-walls.md`): ten times the
  estimate's error. `plate-registration` takes centres and refuses a fit whose
  worst residual is beyond `GOOD_RESIDUAL_UM` = 300 µm. Three synthetic centres
  of the Greiner plate, each off by at most 130 µm: residual 121.6 µm, rotation
  0.10°, A1 off by 49.6 µm. One centre 900 µm off in X and the other two exact:
  residuals B3 572.8, B5 351.5, C3 247.2 µm, so the plugin refuses `B3 is 573 µm
  from where the others put it: centre it again`. Three centres each about 290 µm
  off (hand centring at the plugin's own limit) gave 300.5 µm, which the plugin
  also refuses.
- **A drive click on a map with no registered plate moves nothing**: the click on
  B2 of the nominal 96-well map returned `B2`, `goto-well` ended `UpstreamError:
  goto-well reads plate, but the run document has no plate`, and the stage stayed
  at (0, 0).
- **The lookup of a well under a point.** `WellGeometry(...).contains` built from
  a `WellView`'s fields and tried on all 1536 wells of a 1536-well plate: 0.19 ms.
- **`demo-sample`** centres its plate on the stage origin by construction
  (`[sample] a1_center_xy_um` is `None`, `SampleSection`).

### 15.1 Decisions

**D1. The cross keeps its tick, and follows the frames while Live runs.**

- `tick` keeps drawing the cross from `status().xy_um` once a second, as today.
- While Live runs, `frame_tick` draws it from the new frame's `xy_um`, ten times a
  second, and `tick` leaves it alone. A session holds `self._cross_from_frames:
  bool`, false at the start. `frame_tick` sets it when it draws a frame whose
  `xy_um` is not `None` with `page.is_live` true, and `tick` sets it false when
  `page.is_live` is false, and draws the cross from the status in that case and
  when the flag is false. A frame that carries no position (`xy_um` is `None`)
  draws no cross and leaves the flag as it was.
- It reads nothing the controller does not hold: `frame_tick` reads `page.frame()`
  and `page.is_live` and never the status or the view (FM-145). A snap that is not
  Live never moves the cross: its frame is old by the time it is drawn.
- **A faster cross outside Live is not decided here.** It would need a read of the
  stage alone, whose cost on the Ti2-E is not measured (#333 saw `state()` wait up to
  0.5 s during Live there). The Report names the lag: one second.

**D2. The estimate: the profile says where its holder puts the plate.**

A new optional table of the profile:

```toml
[holder]
plate_centre_xy_um = [400.0, -325.0]  # stage XY of the centre of a plate's grid of wells, seated in its holder
measured = "2026-11-10, sessions 2 and 3 (#334, #405): the Greiner 24-well's centre was (543, -313) and (258, -336) um; their mean to 5 um"
```

- **It is one point for every plate the holder takes.** An SBS plate's grid is
  centred on its footprint (assumed from the standard; measured for the Greiner
  24-well only), so the point is the same for a 96-well and a 24-well, and for a
  plate turned 180°. A plate of another footprint (a slide, a dish) is not an SBS
  plate: the title says "estimated" and nothing more is claimed.
- **A value needs its provenance**, as an objective's offset does (m2 §13.3):
  `plate_centre_xy_um` without a non-blank `measured` is refused, naming both. The
  value is two finite numbers within ±150 000 µm (a stage is not longer: a larger
  value is a unit mistake), and a TOML boolean is refused (FM-104, #106).
- **`profiles/nikon-ti2.toml`** gets the table above. **`profiles/demo-sample.toml`**
  gets `plate_centre_xy_um = [0.0, 0.0]` with `measured = "by construction: the
  sample's plate is centred on the stage origin (m1 §8)"`: the sample's wells are
  where the estimate puts them, so a test of the estimate can be checked against
  the camera's image. A `[sample]` that sets `a1_center_xy_um` makes that value
  wrong, and the map still says "estimated". `demo.toml` and `nikon-tie.toml` get
  no table: their plate is *unplaced* (D3).
- **Why the profile and not the last registration.** The profile is read, reviewed
  and versioned, and says where the number comes from. A remembered registration is
  state outside the repository that goes stale without a word, one per plate and
  stand. Writing the table from a registration (a command, as `smc objective offset
  --write` does for `[objectives]`) is a follow-up, not here.
- **An estimate is never a registration.** It fills no slot of the run document, and
  nothing but a deliberate drive acts on it: from #462, `goto-well` reads the profile's
  `[holder]` and drives to the estimate when the page asks it to (m3 §5.5), and its
  record says the target was estimated and not registered (FM-217).

**D3. Four poses.** The map is drawn in one of four states, and says which.

| `MapPose.kind` | When (first that holds) | Where A1 is drawn | `PlateView.nominal` |
|---|---|---|---|
| `registered` | a usable `plate` slot names the page's plate, its `method` is `references`, `lattice-fit` or `wall-images` | the slot's A1 and rotation | false |
| `seed` | the same, and `method` is `seed` | the slot's A1, rotation 0° | false |
| `estimated` | no such slot, and the profile's `[holder] plate_centre_xy_um` is set | the holder's centre minus the grid's centre offset from A1 (the mean of `useq`'s well positions for the plate at the origin), rotation 0° | true |
| `unplaced` | otherwise | (0, 0), rotation 0°, as today | true |

`nominal` keeps its meaning for every user of it: nothing but the title read it,
and `goto-well` still reads only the run document's slot.

**D4. The title says which, in these words.** `guide.map_title(plate, pose)`:

| Pose | Title (before `plan_title`'s suffix) |
|---|---|
| registered | `96-well: the registered plate` (as today) |
| seed | `96-well: placed from one well (B3), not registered: the rotation is assumed 0°, not measured` (a slot with no reference well: `96-well: placed from one well, not registered: ...`, the rest the same) |
| estimated | `24-well: estimated from the stand's holder, not registered: centred at stage (400, -325) µm, not turned, A1 at the top left of this map` |
| unplaced | `96-well: not registered, and this stand does not say where its plate lies: A1 is drawn at stage (0, 0), so the cross shows the stage and not a well` |

The numbers are `round`ed to whole µm (`:.0f`). The `unplaced` text replaces
`nominal map (A1 at 0, 0, not turned), the plate is not registered`, which the
operator could not act on. A title is plain text, never markup (FM-139).

**D5. The cross is labelled with the well it is over.** A `LabelSet` on
`stage_source` (a `text` column), drawn beside the cross:

```python
def stage_label(
    wells: Sequence[WellView],
    pose: MapPose,
    xy_um: tuple[float, float] | None,
) -> str: ...
```

- `""` when `xy_um` is `None`, when the pose is `unplaced` (the cross is on no real
  well), or when the point is on no well (`WellGeometry.contains`, built from the
  view's `WellView`s: the one place that knows a well's shape).
- Otherwise `over B3`, then `" (estimated)"` for an `estimated` pose and `" (rotation
  assumed)"` for a `seed`; nothing after it for `registered`. The first well in the
  view's order that contains the point wins; wells do not overlap.
- Computed from the **last drawn view** (`PlatePageView._view`), by `tick` and by
  `frame_tick`; it never asks for a new view (FM-145). `stage_source.data` is set
  with `x`, `y` and `text` at once.

**D6. A name read off an estimate is an assumption, so nothing acts on it.**
The estimate puts A1 at the top left of the map and does not know how the plate
lies in the holder. A plate turned 180° swaps every name with the same wells at the
same places (row r becomes R-1-r, column c becomes C-1-c: B3 is C4, #422), and no
residual shows it. So:

- **No capture takes its well from the cross.** *Capture centre of B3* still records
  the well the operator clicked (§11.1); the cross says where the stage is, the
  operator says which well it is.
- **Drive stays a registered plate's.** A drive click on an estimated map moves
  nothing (measured above), as on every map with no usable `plate`. *Superseded by
  D10 (§17.2, #462)*: a drive on an estimated map runs `goto-well` to the well's
  centre on the estimate, and its record says that the target was estimated (m3
  §5.5); on an `unplaced` map it is refused before anything starts.
- The title says "A1 at the top left of this map" and the label "(estimated)": the
  operator can compare with the A1 printed on the plate. The choice of orientation
  is #422's, which will place the estimate by it.

**D7. The registration from one position in each of three wells needs no new tool.**
`plate-registration` already fits any number of centres from two up: three of them
fit the plate and check each other (a rotation and a translation from six
numbers), and refuse a centre that is far from where the others put it. The page
already records one centre per well (*Capture centre*, §11.1, §12.5) and runs the
tool. What the plan adds is proof on the lab's plate (the tests named in #410's
plan) and the page's words. What is *not* new, and the owner should know:

- **By eye is only as good as the eye.** `plate-registration` needs centres good to
  a few hundred µm, which an operator cannot judge in the middle of a 15.6 mm well at
  the 10× (the field is about 1.4 mm). The tool that takes a rough position and
  measures is `plate-walls`, whose rough position may be 3.9 mm off: that is the
  path the page offers first when two or more centres are captured (§12.4). Whether
  it registers the Greiner plate from one rough position in each of three wells is
  **verified at Ti2-E session 4** (#404's criterion, with the time it takes).
- **`CAPTURE_WELLS` says three.** It becomes `centre a well under the objective
  (Live and the Drive pad), click it on the map and press Capture centre; three
  wells far apart fit the plate and check each other` (`guide.py`; its test's
  literal changes with it).

**D8. Not here.**

- Registering from the estimate itself (the plate "where the holder puts it", with
  its error said) so that a few wells can be scanned at once. It needs a decision
  about `PlateResult.method` (a slot model m3 §3.2 fixes), `scan`'s refusal of an
  unmeasured plate, and what `assumed` says: a design of its own, the owner's call.
- The plate's orientation (#422): the choice, the names it changes, the map's
  back and front. The estimate assumes "not turned" until then; §16 decides it.
- Writing `[holder]` from a registration; a holder per plate type; the cross
  faster than a second outside Live (D1); a click on the estimated map that
  records a position.

### 15.2 The interface

```python
#: smc/hardware/profile.py
MAX_HOLDER_CENTRE_UM = 150_000.0


class HolderSection(_Section):
    plate_centre_xy_um: tuple[float, float] | None = None
    measured: str = ""
```

`Profile` gains `holder: HolderSection = Field(default_factory=HolderSection)`, after
`objectives`. The validators are the ones of `ObjectiveOffsetEntry.xy_offset_um`
(two numbers, no boolean, finite, bounded by `MAX_HOLDER_CENTRE_UM`) and the
provenance check of its `_a_value_needs_its_provenance`.

```python
#: smc/ui/controller.py
PoseKind = Literal["registered", "seed", "estimated", "unplaced"]


@dataclass(frozen=True, slots=True)
class MapPose:
    kind: PoseKind
    holder_centre_um: tuple[float, float] | None = None  # "estimated" only
    seed_well: str = ""  # "seed" only: the one reference well
```

`PlateView` gains `pose: MapPose = field(default_factory=lambda: MapPose("unplaced"))`
as its **last** field. `PlatePage._registered_geometries(registered)` returns
`(geometries, pose)` where it returned `(geometries, nominal)`; `view()` sets
`nominal=pose.kind in ("estimated", "unplaced")` and `pose=pose`; `click` ignores it
as it ignores `nominal` today. The geometry's cache key stays `(plate, a1,
rotation)`, with the estimate's A1.

```python
#: smc/ui/guide.py (pure; MapPose and WellView are imported for typing only)
def map_title(plate: str, pose: MapPose) -> str: ...
def stage_label(
    wells: Sequence[WellView], pose: MapPose, xy_um: tuple[float, float] | None
) -> str: ...
```

`PlatePageView` gains `self._cross_from_frames`, the `LabelSet` on `stage_source`, a
private `_draw_cross(xy_um)` that sets `stage_source.data` (`x`, `y`, `text`),
`tick` and `frame_tick` as D1 says, and `_draw_wells` sets the title from
`map_title(view.plate, view.pose)` followed by `plan_title(view.plan)`.

### 15.3 Tests and failure modes

Named in #410's plan. **Failure modes**: FM-73 (the estimate's tests use a plate
whose grid is not square, the 96-well, beside the symmetric Greiner plate, so that
swapped axes or a sign flip show), FM-104 (a boolean where a number is expected),
FM-125 (a profile value taken as it comes), FM-139 (plain text), FM-145 (the label
is drawn from the last view; the tick never rebuilds it), FM-151 (a second tab
draws the same pose and the same cross), FM-170 (an unknown says what is unknown:
the `unplaced` title), FM-162 (the browser walk names what it did not reach). A new entry of the checklist, named by its text when the develop
session writes it: *an estimate drawn like a measurement* (a map that places a plate
from an assumption and labels wells by it must say on its face which of measured,
seeded, estimated or unplaced it is, because a name read off it is trusted; a test
for each state).

**Not verified (for the owner)**:

- The estimate against the plate on the Ti2-E: the Greiner plate put in its holder
  (either way round) and the page's cross over a well it is physically over. The
  value of `[holder]` is the mean of two sessions 285 µm apart; a plate put back
  moved by that much.
- The label's names against the printed plate: with the plate turned 180° the page
  says `over B3` where the plate's own label is C4 (D6, #422).
- The cross at the PC's screen and zoom, and its lag at the stand: a second outside
  Live, a tenth of a second in Live (the frame's own read; `state()` on the Ti2-E
  was seen to take up to 0.5 s during Live, #333).
- `plate-walls` from one rough position in each of three wells on the Greiner plate,
  and the time it takes (D7).

## 16. Which way the plate lies, on the page (#422)

The operator says which way the plate lies in its holder in one choice next to the
plate menu, and the map shows what the choice means: which side of the stand is the
back and which the front, and which corner holds A1. The check is the cross (§15):
the operator looks at where the objective really is on the plate and compares it
with the cross on the map; if they disagree, one switch to "turned 180°" corrects it,
and on a registered plate it **renames the wells without measuring again**: the
cross stays where it is and its well's name changes (B3 becomes C4 on a 24-well).
The layer's half, the slot field, the checks and the tool that renames, is m3 §24
(#434); this section uses its interface (m3 §24.3, §24.7) and changes none of it.
**Merging this section decides it.**

### 16.1 What was measured (2026-11-11, planning #422)

Read on main at `fcda44b` for this section, with m3 §24.1's measurements:

- The plate menu is `PlatePageView.plate_select`, first in the row `controls`
  (`plate_select`, `label_select`, `side_select`, `drive_toggle`) at the top of
  the Plate tab. The chosen plate is the controller's (`PlatePage._plate`,
  `choose_plate`), shared by every tab through `_shared_state()` (FM-151).
- The map is in stage µm, X right and Y up, with no word for the stand's sides.
  Names are drawn up to `NAMES_UP_TO_WELLS` (96) wells only. The cross's label is
  `stage_label(view.wells, view.pose, xy_um)` from the last drawn view, so a view
  with renamed wells relabels the cross without moving it.
- The estimate (§15 D2) is built with rotation 0 about A1 = holder centre minus
  the grid's centre offset; its cache key is `(plate, a1, rotation)`.
- The controller writes the run document only through `run_plugin` on its worker,
  one activity at a time, with a connected stand (`run` refuses otherwise).
  ADR-0006 principle 5: nothing exists only in the UI.
- No profile entry says which stage direction is the back of the stand or the
  operator's right. Session 3 (#405, #414; m3 §22.1) suggests, on the Ti2-E, +Y
  is the back (rows ran towards +Y with row A by the operator) and +X the
  operator's right (A1 at the front right of a plate turned 180°): **inferred,
  not checked at the stand**. *Measured later, in session 5 (#540): the reverse.*
  Session 3's plate lay A1 at the back left, so the premise was wrong; the back
  is -Y and the operator's right -X.

### 16.2 Decisions

**D1. The stand's directions are profile knowledge, in `[holder]`.** Two optional
keys, `back` and `right`, each a stage direction (`"+X"`, `"-X"`, `"+Y"`, `"-Y"`):
the way the stage moves towards the back of the stand and towards the operator's
right, seen by the operator at the front. Set both or neither, on different axes,
with their provenance in `directions_measured` (as `measured` is for the centre;
an empty provenance with a direction set is refused). A mirrored pair (the stage's
axes left-handed seen from above) is accepted and labelled as it is: the corner
words of D3 then say where A1 really is. *Amended by m3 §35 (#1037): the pair also says the stand's
layout (`HolderSection.stage_mirrored`), and the plate's wells are placed by it.* `nikon-ti2.toml`: `back = "+Y"`,
`right = "+X"`, `directions_measured` saying inferred from session 3 and to be
checked (session 5 measured `back = "-Y"` and `right = "-X"` and the profile says
so, #540); `demo-sample.toml`: the first values, "by construction: the demo map's
+Y is up and +X right, seen from the front". `demo.toml` and `nikon-tie.toml`
leave them unset.

**D2. The choice: a `Select` next to the plate menu.** `PlatePageView.
orientation_select = pn.widgets.Select(label="Plate lies", options={label: value})`,
second in `controls`, right after `plate_select`; values are m3's
`PlateOrientation`, labels from `guide.orientation_label`. Its handler calls
`PlatePage.choose_orientation(value)` inside `_try`, then `refresh()`, as
`on_choose_plate` does; `refresh()` re-syncs it from the view.

**D3. The words name A1's corner.** With the directions known, a stage direction
is `back`/`front` (`back` and its opposite) or `right`/`left`; A1's corner is
`-X +Y` not turned and `+X -Y` turned (m3 §24 D1), said back-or-front first:
"A1 at the back left" and "Turned 180°: A1 at the front right" on a stand whose back
is +Y and whose operator's right is +X (the demo sample's); the Ti2-E's are the other
way round, "A1 at the front right" and "Turned 180°: A1 at the back left" (#540).
Without them, in stage terms: "Not turned: A1 at stage -X +Y" and "Turned 180°: A1
at stage +X -Y", and the note under the menu says the stand does not say which
side is the back (`[holder] back`, `right`). The words are never stored.
*Amended by §26 D3: with the sides known the choices read `A1 at the back left` and `A1 at the front
right`, the usual pose first; the stage's terms stay without them.*
*Amended by m3 §35 D9 (#1037): on a mirrored stand A1's corner is `-X -Y` not turned and
`+X +Y` turned; on the Zeiss `not-turned` reads `A1 at the back left`.*

**D4. What the choice does.** `PlatePage.choose_orientation(orientation)`:

- **On a registered plate** (a usable `plate` slot naming the page's plate) whose
  orientation differs: it starts `plate-orientation` with `orientation=<value>`
  through `run`, the path of every tool, and returns. A refusal (no stand, a run
  going) leaves everything as it was and says why in the outcome, as any Run does.
  The new names show on the first refresh after the activity ends `done` (the
  tick's, within a second). A plate of the same orientation is a no-op.
- **Otherwise** (an estimate, an unplaced map, no plate chosen): it sets the
  controller's `_orientation`, which the estimate and the next fit's parameters
  use.

`PlatePage.orientation` is the registered plate's `orientation` when there is one,
else `_orientation`; `_setup` starts from the `plate` slot's orientation when it
names the page's plate, else `not-turned`. `choose_plate` keeps the orientation (the
next plate is likely put down the same way). `_shared_state()` gains it (FM-151).

**D5. The page fills `orientation` for every plate tool.** `PAGE_PARAMS`:
`plate-registration` and `plate-walls` gain `"orientation"`; `plate-finding` and
`plate-orientation` get `("orientation",)`; `page_params` emits
`orientation=<PlatePage.orientation>` for each. No form offers it a second time.

**D6. Names follow the turn; positions do not move.** When a `plate-orientation`
activity ends `done` with the orientation changed, the controller renames its
captures (`refs[].well`, `walls[].well`) through `turned_well`; `current` is
cleared; the selection keeps its **names** (a well chosen as B3 is the printed B3,
which is what a selection by name means everywhere, m3 §24 D10), and the note under
the map says so once: "the selection kept its names; with the plate turned they
lie elsewhere". After a restart, `_restore` takes the captures of a
`plate-orientation` provider from the stage it read (`reads["plate"]`, that
record's `refs` and `walls` parameters), renamed when the orientations differ.

**D7. The estimate turns about the holder's centre.** With no registered plate, the
estimate's rotation is `ORIENTATION_DEG[orientation]` and A1 is the holder's centre
minus the grid's centre offset turned by it: for `turned-180`, A1 = holder centre
**plus** the offset. The grid's centre is the same point either way (§15 D2), so
the switch renames the estimated wells in place too.

**D8. The map shows the stand's sides and A1.**

- **Sides**: with the directions known, up to four plain-text labels, "back of the
  stand", "front of the stand", "operator's left", "operator's right", each at the
  middle of a side of the drawn wells' bounding box, half a well pitch outside it
  (`PlateView.sides`, built in `view()`; drawn from a `side_source` `LabelSet`).
  Without them, none, and D3's note.
- **A1**: the A1 well's name is always drawn, bold, from an `a1_source`, whatever
  the number of wells (`NAMES_UP_TO_WELLS` hides the others above 96).
- **Title**: `MapPose` gains `orientation` and `a1_corner` (D3's corner words);
  `map_title` says them: a registered plate "…: the registered plate, A1 at the
  back left"; a seed's rotation is "taken from the declared orientation", no longer
  "assumed 0°"; the estimate's "not turned, A1 at the top left of this map" names
  the declared orientation and the map corner A1 is at (top left not turned, bottom
  right turned). *Amended by §26 D5: when the map is drawn as the operator faces the plate, the
  estimate's title says `declared A1 at the back left`; the sentence above is the stage's axes'.*

**D9. Not here.** A warning that the cross and the plate disagree (only the
operator sees the plate); a choice of 90°; a picture of the plate in the holder.

### 16.3 The interface

```python
#: smc/hardware/profile.py
StageDirection = Literal["+X", "-X", "+Y", "-Y"]


class HolderSection(_Section):  # gains
    back: StageDirection | None = None
    right: StageDirection | None = None
    directions_measured: str = ""
```

```python
#: smc/ui/controller.py
@dataclass(frozen=True, slots=True)
class MapPose:  # gains, after seed_well
    orientation: PlateOrientation = "not-turned"
    a1_corner: str = ""


@dataclass(frozen=True, slots=True)
class SideLabel:
    text: str
    x_um: float
    y_um: float
```

`PlateView` gains `orientation: PlateOrientation = "not-turned"` and `sides:
tuple[SideLabel, ...] = ()` after `pose`. `PlatePage` gains the property
`orientation` and `choose_orientation(orientation: PlateOrientation) -> None`.

```python
#: smc/ui/guide.py (pure)
def a1_corner(
    orientation: PlateOrientation, back: str | None, right: str | None
) -> str: ...
def orientation_label(
    orientation: PlateOrientation, back: str | None, right: str | None
) -> str: ...
def side_words(back: str | None, right: str | None) -> dict[str, str]: ...
```

`a1_corner("not-turned", "+Y", "+X") == "the back left"`, `a1_corner("turned-180",
"+Y", "+X") == "the front right"`, `a1_corner("not-turned", None, None) == "stage
-X +Y"`; `side_words("+Y", "+X") == {"+Y": "back of the stand", "-Y": "front of the
stand", "+X": "operator's right", "-X": "operator's left"}`, `{}` without both.

### 16.4 `/ui-check`

A sixth state, `turned`, after `with-route` (it needs results, so it is in
`STATE_NAMES[3:]`): on the Plate tab, the orientation select set to its turned
label, then a wait for the outcome line of `plate-orientation`, then the
photograph. `with-route` is the not-turned state; the two are compared by eye: the
same cross, other names. `tests/test_dev_ui_snap.py`'s list of names and reachable
split, and the skill's state table, follow.

### 16.5 Docs

`docs/ui/plate-page.md`: a section "Which way the plate lies" (the choice, the
check with the cross, the switch after a registration, what it never does), the
map's sides and A1 label in the map's section, and its *Not verified* lines
updated; `profiles/README.md`: `[holder] back`, `right`, `directions_measured`.

### 16.6 Tests and failure modes

- `tests/unit/test_profile_holder.py` gains
  `test_holder_directions_need_both_and_their_provenance`,
  `test_holder_directions_on_one_axis_are_refused`,
  `test_the_ti2_holder_says_back_is_plus_y_and_right_is_plus_x`.
- `tests/unit/test_ui_guide.py` gains
  `test_the_a1_corner_is_in_the_operators_words_when_the_stand_says_its_sides`
  (both orientations, and `back = "+X"`, so that a word is not tied to an axis:
  FM-73), `test_the_a1_corner_is_in_stage_terms_when_the_stand_does_not`,
  `test_side_words_follow_back_and_right`,
  `test_a_seeds_title_takes_its_rotation_from_the_declared_orientation`.
- `tests/unit/test_plate_page_orientation.py` (new; controller, `fake_microscope`,
  stub plugins as in `test_plate_page.py`):
  `test_the_orientation_reaches_every_plate_tool_as_a_parameter`,
  `test_switching_on_a_registered_plate_runs_plate_orientation`,
  `test_switching_on_an_estimate_turns_it_about_the_holder_centre`
  (96-well, so that a swap of rows and columns shows),
  `test_switching_without_a_stand_changes_nothing_and_says_why`,
  `test_the_orientation_shown_is_the_registered_plates`,
  `test_a_turn_renames_the_captures_and_keeps_the_selection_by_name`,
  `test_captures_are_restored_through_a_turn_after_a_restart`,
  `test_choosing_another_plate_keeps_the_orientation`,
  `test_a_second_tab_draws_the_new_orientation` (FM-151).
- `tests/unit/test_plate_page_orientation_view.py` (new; Panel):
  `test_the_orientation_select_is_next_to_the_plate_menu`,
  `test_the_map_labels_the_stands_sides_and_a1`,
  `test_a1_is_labelled_on_a_384_well_plate`,
  `test_without_directions_the_map_has_no_side_labels_and_says_why`.
- `tests/test_plate_page_orientation_demo.py` (new; `demo_microscope`, the page
  over the real runner): a 24-well registered from three centres of a turned plan
  declared `turned-180`, the stage on B3:
  `test_switching_renames_the_wells_and_the_cross_stays` (the cross's `x`, `y`
  unchanged, its label from `over B3` to `over C4`, no stage move, no new
  `plate-registration` record), `test_selecting_b3_on_a_turned_plate_drives_to_the_printed_b3`
  (a drive click, the stage at the turned plan's B3 within 1 µm).

**Failure modes**: FM-73, FM-151, FM-217 (the map says whether its orientation was
declared on an estimate or registered), FM-139 (plain text), FM-169 (a select
disabled in the browser whose handler still runs: `choose_orientation` checks the
stand and the activity itself), FM-162 (the `turned` state waits on the outcome
line, not on a delay).

**Not verified (for the owner)**: the Ti2-E's `back` and `right`, at the stand; the
switch read by an operator who has not read this section; that the selection keeping
its names after a turn is what the operator expects.

## 17. The page as one guided scan (#431)

Fixed by #431's plan with the owner (2026-11-11). The owner's words: "l'UI a aussi
besoin de beaucoup d'amélioration" (2026-11-11), "c'est pas évident, la configuration
est complexe" (2026-10-30), "des pré-réglages car on utilise souvent la même chose
d'expérience en expérience" (2026-11-03), "wall-centring is very long … show the
plate position … a live cross" (2026-11-10). The page grew by additions (§2 to §16)
and works; this section redesigns the whole as **one path of five screens, one
decision each**, with today's page kept as the **expert view** behind one switch.
It adds no tool, no slot and no command: every button is still a plugin run or a
capability call with its command (ADR-0006 principle 5), and every guard of the
layer holds. The mock-up the owner decided on is
[`mockups/m5-guided-scan.html`](mockups/m5-guided-scan.html) (static, opens in a
browser; nothing in it talks to a stand).

### 17.1 What the page is today (evidence, 2026-11-11)

`/ui-check` on `main` at `149e1d7`, `demo-sample`, 1600 x 1000, 5 of 6 states
reached (`wells-selected` not reached: #395), 0 server and 0 browser errors; and an
inventory of `plate_page.py`, `controller.py` and `guide.py` at the same commit.

- **One long column of forms.** The right-hand column (`width=420`) holds the
  preset, the next step, the drive and an accordion of every plugin with every stage
  open: `after-density-full.png` is about 6700 px high at a 1600 px width. The result
  cards, the next step's 12-line `command:` and the run document's checklist are below
  the fold or clipped at the right edge (`after-density.png`: the light note runs off
  the viewport).
- **The map and the image are two tabs.** The operator who centres a well (Live,
  then the arrows) does not see the map, and the one who clicks a well does not see
  the image; a Snap switches the tab by itself.
- **The same choice in several places.** The plate: the *Plate* menu, the *The plate
  is a …* confirmation and the preset. The objective: the drive's select, which turns
  the turret, and `scan-plan`'s free-text `objective` field. Sides: three separate
  selects (drive to, wall capture, density label). Two Run paths for one tool (the
  next step's pairs, the form's fields).
- **Overlaps.** The *Drive (next click moves the stage)* toggle is drawn over the
  preset's *Save as* label (`empty.png`).
- **What a newcomer met** (#293's walk, #310's walk, Ti2-E sessions 2 and 3): the
  order of the tools left to the reader, results below the fold, a registration that
  took most of a session (#405: "centring on the walls is very long"), the place of
  the stage on the plate unknown before a registration (#410, now a cross).

### 17.2 Decisions

- **D1 Layout** (owner, on the mock-up). The status strip with STOP on top; under
  it the step bar, five steps and the *Expert view* switch; under that the **step
  panel** on the left (`STEP_PANEL_WIDTH_PX = 400`) and the **centre**, where the
  map and the image sit **side by side**, each `sizing_mode="stretch_width"`, at every
  width from 1280 px; the drive bar under the image. There are **no tabs**: neither
  figure is ever hidden, which also retires FM-174's cause (a figure's view destroyed
  by a dynamic tab).
- **D2 Free steps with a suggested one** (owner). Every step opens at any time, and
  none is disabled. The page opens on `opening_step` (§17.5); afterwards only the
  operator changes the screen (a click on a step, or a screen's *Continue to …*
  button). An action that cannot run is drawn disabled with its reason beside it, as
  today (§11.2). A run's end, a Snap or a tick never changes the screen.
- **D3 The guided registration is three centres by eye** (owner). The Plate screen
  offers only `plate-registration` from three captured centres (proven on #410: a
  residual of 121.6 µm and 0.10° for centres off by about 130 µm, and a centre 900 µm
  off refused and named). `plate-walls` and `plate-finding` are named under *Other
  ways to register* and are run from the expert view.
- **D4 The expert view replaces the step panel** (owner). The switch swaps the left
  panel's contents for today's regions (the preset, the next step, the page's
  controls, the accordion of every plugin). The strip, the step bar, the map, the
  image and the drive bar stay. The steps keep the screen they showed: switching the
  expert view off shows it again, and a click on a step while the expert view is on
  turns the switch off and shows that step.
- **D5 One instance per widget, swapped, never hidden.** The step panel is one
  `pn.Column` whose `objects` are replaced by the screen's list. A value widget (the
  plate menu, *Plate lies*, *Wells*, a tool's field) is **one instance**, listed on
  every screen that shows it, and drawn once because only one list is rendered.
  **Measured** (2026-11-11, a throwaway Panel app driven by headless Chromium, Panel
  1.10.0 / Bokeh 3.10.2 and Panel 1.9.4 / Bokeh 3.9.2, the oldest allowed): a
  `TextInput` and a `Select` listed on two screens keep the value typed on one when the
  other is shown; a value set by the server while the widget is off screen is drawn
  when it comes back; the watchers fire once per change; 15 fast swaps leave no
  console error. A **button** may have several instances (a step's own *Register the
  plate* and the accordion's *Run plate-registration*): it holds no value, and every
  instance goes through the same `_handler` and the same controller call. **The
  figures are never in a swapped list** (FM-174).
- **D6 The step is per browser tab.** The screen shown and the expert switch belong to
  the view, not to the controller: two tabs may show two screens. What they draw is
  still the controller's (FM-151).
- **D7 What the page knows is not asked again.** Every value a screen shows that came
  from somewhere says where, on one line under it: `from the preset <name>`, `from
  the profile's suggestions`, `from the profile's sample`, `the objective in place`,
  `the page's placeholder: choose the plate on the stage`. The objective of a scan is
  the one in place, shown, never typed on a screen (`scan-plan`'s `objective` stays a
  field of the expert view).
- **D8 Texts.** English, sentence case, plain verbs; a screen's title is the question
  it answers; an action says what it does (*Register the plate*, *Lay out the
  fields*, *Start the scan*), and its result line uses the same verb (*Registered*,
  *Laid out*, *Scanned*). The command of each action is under a closed *Command*
  disclosure, never a 12-line block in the way (principle 5 keeps it one click away).
- **D9 What this section does not change**: a plugin, a slot, the run document, a
  command, the guards, `--dry-run`, the checklist's order (`_CHECKLIST`), the next
  step's logic (§8.3, which each screen draws for its own tools), the module and class
  names (§0). D10's change to `goto-well` is a plugin change, so it is #462's, outside
  this section; the Plate screen uses it.

The owner walked B1's shell on `demo-sample` through Claude in Chrome
(2026-11-11, findings on #431). The walk used a 1280 x 800 window, which gives a
1280 x 623 page. Three decisions came from that walk:

- **D10 Go to before registration** (owner). Before a plate is registered,
  `goto-well` ends `UpstreamError: … the run document has no plate` and nothing moves
  (measured again on the walk; §15 measured it first). The largest jog step is
  1 000 µm, about 80 clicks from (0, 0) to A1. `goto-well` therefore reads `plate` as
  optional (#462). Without a plate, it drives to the well's centre on the map's
  `estimated` pose (§15 D3). Its record says that the target was estimated from the
  holder and not registered. On an `unplaced` pose it refuses, and nothing moves.
  The interface is m3 §5.5: the plugin reads `[holder]` from the profile, the page
  passes `plate` and `orientation`, and the answer of a drive is drawn beside the
  *Drive* toggle (`PageStatus.goto`).
- **D11 Go to and Live** (owner). A *Go to* is a `goto-well` run, refused while Live
  runs (§5.2). *Capture centre* is accepted while Live runs (measured on the walk),
  and so are the arrows. The Plate screen's *Go to* is drawn disabled while Live
  runs, with `GOTO_NOT_DURING_LIVE` beside it. Per well, the path is: Go to, Live, the
  arrows, Capture, End live. Nothing ends Live on its own.
- **D12 Height** (owner). On the Stand and Plate screens, a screen's title, lead,
  fields and first action fit a **1280 x 620** page under the header. The **header**
  is one sticky column: the strip, the outcome lines and the step bar with its
  summaries. It stays on screen when the page scrolls, because the walk lost the step
  bar on a scroll. The figures keep `FIGURE_HEIGHT_PX`. `/ui-check` adds a 1280 x 620
  shot of both screens (§17.8).

### 17.3 The layout

```
┌ [Connect][Disconnect]  demo-sample | XY … | Z … | 10x | autofocus off | light on | DRY RUN   [Resume] [STOP] ┐ strip
│ outcome lines (connection, run, message, problems): an empty one takes no height                            │
├ [1. Stand ✓][2. Plate ✓][3. Wells][4. Scan][5. Results]                                   [Expert view]    ┤ step bar
│  demo-sample   96-well, registered   now                                                                     │ summaries
├ step panel (400 px) ─┬─ map (stretch) ──────────────────────┬─ image (stretch) ───────────────────────────────┤
│ title (the question) │ [Density of ▾] [Refresh]             │ [Snap] [Live]                                   │
│ lead (one sentence)  │                                      │                                                 │
│ fields + "from …"    │   plate map, cross, fields, density  │   frame                                         │
│ [Action]             │                                      │                                                 │
│ why it waits         │                                      ├─────────────────────────────────────────────────┤
│ result line          │                                      │ drive bar: arrows, XY step, Z±, Z step,         │
│ [Continue to …]      │                                      │ autofocus, objective, light, drive-on-click,     │
│ ▸ Other ways         │                                      │ wall side; its notes                            │
│ ▸ Command            │                                      │                                                 │
└──────────────────────┴──────────────────────────────────────┴─────────────────────────────────────────────────┘
```

- `FIGURE_HEIGHT_PX = 460` for both figures (560 today), so that at 1280 x 800 the
  strip, the step bar, both figures and the drive bar are on screen. `/ui-check` at
  1280 x 800 is the proof; a figure lower than 400 px is a deviation to report, not a
  fix. B1 measured 400; §17.12 D15 (#452) compacts the header and the drive bar, and
  allows 360 as the floor.
- `_TEXT_WIDTH = 370` (380 today) and every fixed width in the step panel at most
  370, so that nothing in the 400 px panel runs past its edge (the notes of 520 px,
  `_PLATE_NOTE_WIDTH`, become `None` with the wrapped style).
- The step panel scrolls on its own (`scroll=True`) when a screen is taller than the
  window; the strip, the step bar and the figures never scroll away.
- From B2 on (D12), the strip, the outcome lines and the step bar are **one header
  column** with the strip's sticky style (`_STICKY_STRIP`). The walk saw the strip
  hold when the page scrolled, while the step bar scrolled away. `show_step` sets the
  step panel's `scroll_position` to 0. The walk opened Plate scrolled as far as Stand
  had been, with its title out of view. **Measured** (2026-11-11, Panel 1.10.0 /
  Bokeh 3.10.2, headless Chromium): a `Column(scroll=True)` scrolled in the browser
  reports `scroll_position` 900 to the server, and after its `objects` are replaced,
  setting 0 scrolls it back to the top.
- The drive bar is a `pn.FlexBox(flex_wrap="wrap")` of today's drive widgets, plus the
  map's *Drive to* select and the *Drive (next click moves the stage)* toggle, which
  leave the map's controls row.

### 17.4 The five screens

Each screen below is the list the step panel shows. *Fields* are existing widgets
unless marked new. *Waits* are the reasons drawn under the action (the controller
refuses on its own: FM-169). Every action button is a new `pn.widgets.Button`
through `_handler` (FM-171), calling the same controller method as the tool's own
Run.

**17.4.1 Stand** (`"stand"`)
- Title: *Which stand, and which preset?* Lead: *The preset fills in the plate, the
  scan's coverage and the cell detector. You can change any of them later.*
- Shows: the stand line (`<stand>: connected` / `<stand>: not connected`) and a
  *Connect <stand>* button (a second instance, same handler as the strip's) while
  closed; the preset select with *Load*, *Save as* and *Save* (today's region);
  a "known" block, new, `pn.pane.Str`: `Objective: <label>, in place`, `Camera:
  calibrated at <objective> on <date>` or `Camera: not calibrated (the arrows cannot
  say which way the image moves)`, `Light: on|off|not known`.
- Action: *Load the preset* (today's Load). When the camera has no calibration for the
  objective in place, a second action, *Calibrate the camera*, runs
  `camera-calibration` with the profile's suggested pairs (into the run document; §18.6 D19: into
  the position's own document when the plate was registered from its walls under another
  objective).
- Continue: *Continue to Plate*.
- Order (D12): the stand line, the preset select and *Load the preset* come first,
  then the "known" block, then *Calibrate the camera*. The next-step region is not
  on this screen (the walk found `plate-registration`'s 12-line command there), and
  each action's command is under its *Command* disclosure (D8).

**17.4.2 Plate** (`"plate"`)
- Title: *Where is the plate?* Lead: *Centre three wells far apart by eye, with Live
  and the arrows, and capture each centre.*
- Fields: *Plate* (`plate_select`) with its *from …* line; *Plate lies*
  (`orientation_select`); the plate confirmation of §11.3 when the plate is the
  placeholder.
- The centres list, new: one row per **suggested well**, `guide.suggested_centres`
  (three wells far apart: A1, the last column of row A, the last row of column 1,
  as printed on the plate whatever its orientation; the corners of the wells the
  stand can reach instead, where its soft limits cut the plate's: §19, #512), each
  with its state (`captured
  at (x, y) µm with <objective>` / `go there, centre it, capture`) and *Go to
  <well>* or *Redo*. A capture of another well (clicked on the map) is listed too;
  the suggestion is not a rule.
- Actions: *Capture the centre of <well>* (`capture_centre`), *Register the plate*
  (`plate-registration` with the captured refs, the pairs of today's next step). Waits:
  `CAPTURE_WELLS`, `PLATE_NOT_CHOSEN`, the stand, a run going. On a profile with a
  `[sample]` of this plate the list says `known from the profile's sample, not
  measured` and Register runs from the sample's refs (§8.3).
- Result line: `Registered: residual <r> µm, turned <deg>°` and the card's `assumed`
  lines. Other ways: *From the walls of 2–3 wells (slower; measures the wells' size
  too) or automatically (surveys the plate, about 7 minutes): in the expert view.*
- Continue: *Continue to Wells*.
- #373 (the objective a plate records) is decided in §17.12 D13: *Register the plate*
  is refused across a turn. The list shows the objective of each capture.
- From the walk (D10, D11):
  - *Go to* `<well>` is `PlatePage.goto(well)`, the same call as a drive click. Before
    a registration it drives to the holder's estimate (#462), and the row says
    `estimated position: centre it by eye`. It is disabled while Live runs, with
    `GOTO_NOT_DURING_LIVE`. A refused or failed *Go to* is drawn on its row. On the
    walk, an armed drive click was spent with no word on the page.
  - *Capture the centre of* `<well>` stays enabled while Live runs: the operator
    centres in Live and captures there.
  - There is one *Register the plate*. The tool's form and its *Run
    plate-registration* stay in the expert view: the walk found two Run buttons, one
    under the other. The walls (*Capture wall*, *Wall, as on the image*) are in the
    expert view only.
  - Before any capture, nothing is drawn in the warning colour. The rows say what
    to do. `CAPTURE_WELLS` is the wait under *Register the plate* only.
  - After a registration, the screen shows its result line and *Continue to Wells*.
    It does not show the next step: the walk found *Run scan-plan* here.

**17.4.3 Wells** (`"wells"`)
- Title: *Which wells?* Lead: *Click wells on the map, or type them. The map shows the
  fields and the time the scan will take.*
- Fields, in this order (the action is on the page without a scroll, as D12 asks of the
  first two screens): *Wells* (`select_input`) with its line (`no well chosen yet`, `from
  the preset <name>`, `chosen on this page`); `scan-plan`'s `coverage` field and
  `scan`'s `autofocus` field (the tools' own `TextInput`s, one instance each, D5), each
  with its *from …* line: `from the preset <name>`, `from the profile's suggestions`,
  `typed on this page`, or `the tool's default: <default>` while it is empty. A string
  default is shown without its quotes in the placeholder (`if-engaged`, not
  `'if-engaged'`: finding 13 of the walk).
- Action: *Lay out the fields* (`scan-plan`, the same handler as the tool's *Run*).
  Waits, the first that holds: the stand is closed, the plate is not chosen
  (`PLATE_NOT_CHOSEN`), no usable registered plate (`REGISTER_FIRST`), the tool's other
  reason (a checkpoint, a missing capability), `SELECT_WELLS`; a run going says
  `busy_note`.
- Under the action, a "known" block (§17.10.3): `Objective: <label>, in place`, `Fields:
  <n> in <w> wells`, `Time: about <duration_text>` from the plan's `estimate_s` (§14.3)
  and, with an autofocus on the stand, the words of §17.10.3 that say which autofocus
  mode the figure is for (the `autofocus` field right above), then the plan's own
  `assumed` lines. Before a plan, `Fields: not laid out yet`; a plan
  the run document no longer holds usable says why (`Fields: out of date (<the
  checklist's reason>)`); a plan made with no timing says `Time: not known (no timing
  measured; the expert view's timing tool measures it, then lay out the fields again)`:
  an unknown, never a zero (FM-170). When the wells selected are not the plan's, a note
  says which wells the plan is for: the plan is what *scan* does (§14.1), and a selection
  changed since has not changed it.
- A *Command* disclosure (D8), then *Continue to Scan*.

**17.4.4 Scan** (`"scan"`)
- Title: *Scan <wells>*, from the **plan's** wells (the selection while there is no
  plan, the static title while there is neither), in plate order and not in the
  visiting order: `Scan B2`, `Scan B2 and B11` (the demo visits B11 first, §14),
  `Scan A1, A2 and A3`, and from four wells `Scan 12 wells`. Lead: *<n> fields at
  <objective>. STOP, at the top right, stops the scan.*, the plan's own count and
  objective; on a stand whose profile says `stop_refused_by`, the lead adds *A move
  already sent finishes first on this stand.*, and, when the profile also cuts a
  refused role's moves into segments, *; a long one ends at the end of its current
  segment (at most 5000 µm in XY, 100 µm in Z)* (§17.12.10).
- Action: *Start the scan* (`scan`, the same handler as the tool's *Run*). Waits, the
  first that holds: the stand is closed, no usable plan (`LAY_OUT_FIRST`), the tool's
  other reason (a checkpoint: the page never starts a stage afresh over one, §2; from
  #470, §17.12 D17, the screen offers *Continue the scan* and *Start again* instead), a
  run going (`busy_note`). `DRY_RUN_NO_FRAME` is a **note** under the action on a page
  served with `--dry-run`, not a wait: a dry run walks the fields and is the mode the
  page was asked for (`/ui-check` serves it so), and the note says what it leaves out.
- While it runs, and after it until another activity starts: a `pn.indicators.Progress`
  (`value=done`, `max=total`) and the lines `Field <done> of <total>`, `Elapsed <t>`,
  `Left about <t> (estimated from the fields so far)`. They come from `PageStatus.progress`
  and `PageStatus.clock` (§17.10.2): a `Progress` carries no time, so the controller
  stamps each report. The rate is the one **between the first report and the latest**,
  never from the click: the demo's scan takes 4.6 s to its first field and 0.19 s for
  each of the next (measured, §17.10.1), so a rate from the click would say 2 min 47 s
  left at the second field, where 13 s were. `Left` says `not known yet (it needs two fields)` until there are
  two reports a clock tick apart (FM-197), and is not drawn once the last field is done.
  While the plan has no timing it says `Left: not known (no timing measured yet)` and no
  number (§17.12.9 D24).
- The map draws the plan's first `done` fields as imaged while the scan runs (the
  plan's fields are in visiting order, §14.1, and the scan visits them in it: measured,
  the reports' names are the plan's in order), and, from the run document afterwards,
  the fields the usable `scan` has a frame for (§17.10.2): the failed ones are not
  marked, and a dry run, which takes no frame, marks none.
- Result line, from the usable `scan` record, `Scanned: <frames> frames, <failed>
  failed`, and `Scanned in a dry run: no frame was taken`; under it the card's
  `assumed:` lines and its `folder:` line.
- Continue: *Continue to Results*.
- **The frames as they arrive** on the image: m3 §25 (#447). The scan hands each
  frame it has written to the page through `RunContext.show_frame`; the image shows the
  newest at the frame tick, and the screen draws nothing of its own for it.

**17.4.5 Results** (`"results"`)
- Title: *Results*. Lead: *Each step reads the one before. Run the next one, or all
  that are left.*
- **First the action**, so that it is on the page without a scroll: *Run all that are
  left* (`PlatePage.run_chain`, §17.11.2), its wait under it, and, once a chain has run,
  one line that says what it did (§17.11.3).
- Then the rows, new, one per tool in checklist order (`cells`, `density`, `route`,
  `report`, `nis-export`). A row is: the plain name (*Count the cells*, *Density per
  well*, *Route through the densest fields*, *Report*, *Export for NIS-Elements*) in
  bold; a state line (`Done <time> UTC` when the tool is done, the run document's
  reason when its result is not usable, `after <name>` when an input it reads is
  missing, `Ready`, `Running now`); *Run* or *Again* with its wait beside it, and under
  *Again* what it replaces; and one closed disclosure, *Choices and command*: the key
  fields the profile or the preset fill (`detector` of `cells`; `labels` and
  `fields_per_well` of `route`), each with its *from …* line (D7), then the tool's
  command (D8) with the Windows note under it (FM-175). A row with no choice holds the
  command only. A choice is the tool's own `TextInput`, one instance (D5).
- *Run all that are left*: `PlatePage.run_chain` (new, §17.11.2) starts each tool that
  is not done, in order, when the one before ended `done`, and stops at the first that
  does not (failed, stopped, refused), saying which; STOP ends the chain. The chain is
  the controller's (FM-169, FM-151), not a view's loop.
- The map's colour bar has a title, `<class> cells per mm²` (#293, item 6): the class
  the *Density of* select names.
- *Where the files are*: one line for each file a step wrote, by the step's plain name,
  then the run document's path (§17.11.3).
- **Not on this screen**: the next step and the tools' own sections (the rows replace
  them), and the run document's checklist: all three stay in the expert view. A step
  that waits says why in its row (§17.11.3), and `cells` on a dry-run page over a dry-run
  scan says `DRY_RUN_NO_FRAME`, as the next step did.

**The expert view** (`"expert"`): the preset region, the next-step region, the
page's controls (*Plate*, *Plate lies*, *Wells*, the plate confirmation) and the
accordion of every stage, as today.

### 17.5 The steps (`smc/ui/guide.py`, pure)

```python
StepName = Literal["stand", "plate", "wells", "scan", "results"]

STEPS: tuple[StepName, ...] = ("stand", "plate", "wells", "scan", "results")
STEP_TITLES: Mapping[StepName, str] = {
    "stand": "Stand",
    "plate": "Plate",
    "wells": "Wells",
    "scan": "Scan",
    "results": "Results",
}
#: Which screen holds the tools of a checklist slot (m5 §17.5). A slot not listed
#: (a third party's) belongs to no screen and is in the expert view only.
STEP_OF_SLOT: Mapping[str, StepName] = {
    "camera-calibration": "stand",
    "timings": "stand",
    "plate": "plate",
    "scan-plan": "wells",
    "scan": "scan",
    "cells": "results",
    "density": "results",
    "route": "results",
    "report": "results",
    "nis-export": "results",
}


@dataclass(frozen=True, slots=True)
class StepState:
    step: StepName
    done: bool
    suggested: bool
    summary: str


def step_states(
    checklist: Sequence[CheckItem],
    *,
    connected: bool,
    stand: str,
    preset: str | None,
    plate: str,
    plan: PlanLayer | None,
) -> tuple[StepState, ...]: ...
def opening_step(states: Sequence[StepState]) -> StepName: ...
def step_button_label(index: int, state: StepState) -> str: ...
```

- `done`: *stand* when `connected`; *plate*, *wells*, *scan* when every
  non-optional slot of `STEP_OF_SLOT` mapped to it is `ok`; *results* when all of its
  slots are `ok`. The optional slots never decide.
- `suggested`: the step that holds `next_slot(checklist)`, or *stand* while not
  connected; at most one step is suggested, none when everything is done.
- `summary`, one line, at most 40 characters: *stand* `<stand>` or `<stand>, preset
  <name>`, `not connected`; *plate* `<plate>, registered`; *wells* `<w> wells, <n>
  fields` from `plan`; *scan* `scanned`; *results* `<k> of 5 done`; `""` for a step
  neither done nor suggested, `next` for the suggested one.
- `opening_step`: the suggested step, else *results*.
- `step_button_label(2, state)`: `"2. Plate ✓"` when done, `"2. Plate"` otherwise.
  The number makes each step button's accessible name unique (*Plate* is also a select's
  label and the map's title, which `/ui-check` locates by text).

### 17.6 The view (`smc/ui/plate_page.py`)

- `PlatePage.stand_name` (new property): the profile's `microscope.name`, read
  without the stand, since `refresh()` must not call `status()` (its cost during Live
  on the Ti2-E, #333).
- `PlatePageView.step: StepName` (starts at `opening_step` on build) and
  `PlatePageView.expert: bool` (`False`), per view (D6).
- `step_buttons: dict[StepName, pn.widgets.Button]`, `step_summaries:
  dict[StepName, pn.pane.Str]`, `expert_toggle: pn.widgets.Toggle(name="Expert
  view")`, `continue_button: pn.widgets.Button` (one instance; its label is
  `Continue to <next title>`, hidden on *results*), `step_panel: pn.Column`.
- `screens: dict[StepName | Literal["expert"], list[Viewable]]`, built once in
  `__init__`; `show_step(step)` and `show_expert(on)` replace `step_panel.objects`
  with a **copy** of the list and restyle the step buttons (`button_type="primary"`
  for the step shown, `"light"` otherwise; `css_classes=["smc-step",
  "smc-step-shown"]` on the step shown and `["smc-step"]` on the others, which
  `/ui-check` reads as `.smc-step-shown button`, measured on Panel 1.10.0 and 1.9.4).
  `refresh()` rewrites the labels and summaries from `guide.step_states`, never
  `step_panel.objects`, and `tick()` calls nothing new.
- Today's `_layout` is replaced by the regions of §17.3. The `pn.Tabs`, `_PLATE_TAB`,
  `_IMAGE_TAB` and the tab switches of `on_snap` and `on_live` go. The accordion stays
  as built, and is listed in `screens["expert"]` only.
- **Every handler is still registered through `_handler`.**
  `test_every_handler_the_page_registers_is_guarded` walks `screens` as well as the
  layout: a screen not shown is not in the layout, and `Viewable.select` would not see
  its buttons (the gap FM-171 records for the accordion).

### 17.7 Build order (each step leaves the page usable)

Every build issue edits `plate_page.py` and, from B2 on, `controller.py` and
`guide.py`: they run **one after another**, never in parallel.

- **B1, the shell** (#443). The regions of §17.3, the step bar, the swap, the expert
  switch, the guide's §17.5, `/ui-check` at 1280 x 800 on the new layout (§17.8). The
  five screens are **provisional**, made of today's regions: *stand* the preset
  region, `camera-calibration`'s and `timing`'s sections (the connection line stays
  under the strip); *plate*
  the plate controls and `plate-registration`'s section; *wells* *Wells* and
  `scan-plan`'s section; *scan* `scan`'s section; *results* the sections of `cells`,
  `density`, `route`, `report` and `nis-export`, then the run document's path and its
  checklist (`run_document_text`, `checklist_text`, also in the expert view). Each
  screen's title, lead and
  `continue_button` are §17.4's. The next-step region (§8.3) is listed at the top of
  **every** provisional screen and in the expert view: one instance, drawn once. Its
  place does not depend on the state, so `refresh()` never rewrites a screen's list.
  B2 to B4 drop it from the screens they replace, whose own action is the next step.
- **B2, the Stand and Plate screens** (#444): §17.4.1 and §17.4.2 in full,
  `guide.suggested_centres`, the "known" block, the *from …* lines, the header and the
  scroll of D12. It comes after #462 (D10), which edits `goto_well.py` and
  `controller.py`.
- **B3, the Wells and Scan screens** (#445): §17.4.3 and §17.4.4, the progress and
  the imaged fields; their interface is §17.10.
- **B4, the Results screen** (#446): §17.4.5, `PlatePage.run_chain`, the colour bar's
  title; their interface is §17.11.
- **The scan's frames on the image** (#447): a channel from a plugin to the page for
  its frames, m3 §25. It edits `controller.py` and not `plate_page.py`, and runs
  apart from B2 to B4 all the same.
- **The walks** (#431's last criterion, the owner): on `demo-sample` after B4; then a
  lab member at the Ti2-E: a plate registered and two wells scanned with no document
  open.

### 17.8 `/ui-check`

From B1 on, the viewport is **1280 x 800** (the floor of D1; `--width` and
`--height` stay). The states keep their names and change their actions: `empty` (as
it opens), `wells-selected` (the *3. Wells* step, then `A1:B2` in *Wells*: its label
is unique once the step panel shows one screen, which ends #395's double match),
`snap` (the image's *Snap*, the screen unchanged), a new `expert` (the switch on, the
photograph, the switch off; fourth, so that both stands reach it: `STATE_NAMES[:4]`),
`after-density` (the chain, a Snap, no Refresh, then *5. Results*), `with-route`, and
`turned` (*2. Plate*, then *Plate lies*). `summary.txt`'s `active tab` line becomes
`step`, the label of the step button drawn as `primary`. B2 to B4 each read
the states of their screens; each walks its screens at 1280 x 800 and says in its
Report what is below the fold. From B2 on (D12), two more shots run at **1280 x
620**: `stand-620` (*1. Stand*, connected) and `plate-620` (*2. Plate*). In both,
the title and the first action are inside the page. B4 adds
`results-all` (§17.11.4).

### 17.9 Tests and failure modes

- `tests/unit/test_ui_guide.py` gains, in B1:
  `test_every_checklist_slot_has_a_step`,
  `test_a_step_is_done_when_its_required_slots_are_ok`,
  `test_the_suggested_step_holds_the_next_slot`,
  `test_the_page_opens_on_the_stand_until_it_is_connected`,
  `test_a_done_steps_summary_names_what_it_holds`,
  `test_step_labels_are_unique_and_numbered`.
- `tests/unit/test_plate_page_steps_view.py` (new, Panel), in B1:
  `test_the_step_panel_shows_one_screen_at_a_time`,
  `test_a_widget_on_two_screens_keeps_its_value_across_a_switch`,
  `test_the_expert_view_holds_every_tool_and_the_step_comes_back`,
  `test_both_figures_stay_in_the_model_tree_whatever_the_screen` (FM-174),
  `test_the_strip_and_stop_are_outside_the_step_panel`,
  `test_the_next_step_is_on_every_provisional_screen_and_drawn_once`,
  `test_a_snap_or_a_runs_end_never_changes_the_screen`,
  `test_two_views_show_their_own_screens`.
- `tests/unit/test_plate_page.py`: the tab tests
  (`test_the_tabs_are_not_dynamic_so_the_plate_figure_keeps_its_view_and_its_frame`,
  `test_both_figures_stay_in_the_model_tree_whichever_tab_is_shown`) are replaced by
  the FM-174 test above, and FM-174's *Check* names it.
- **Failure modes**: FM-139 (plain text), FM-151 (two tabs, D6), FM-161 (every
  handler looked at in a browser), FM-169 (a disabled button's handler runs: every
  new action checks in the controller), FM-171 (every new button through
  `_handler`, the guard test walks `screens`), FM-174 (the figures never in a swapped
  list), FM-181 (the Plate screen's capture is today's `capture_centre`).

### 17.10 The Wells and Scan screens' interface (#445, B3)

Fixed by #445's plan (2026-11-12). §17.4.4 says the progress comes "from
`PageStatus.progress`", which carries no time (`Progress(plugin, done, total, message)`,
m3 §1.4): Elapsed and Left need a clock the controller keeps. This section fixes it, the
layer of the imaged fields, and the texts; the build is #445.

#### 17.10.1 What was measured (2026-11-12, planning #445)

On `demo-sample` (macOS, Python 3.13.0, Panel 1.10.0), a throwaway
script driving `PlatePage` as the screens do: Connect, `plate-registration` from the
sample's refs, `select_text("B2,B11")`, `scan-plan` with `coverage=0.4`, `scan`:

- **The reports.** `scan` calls `ctx.progress(done, total, name)` once per field, after a
  failed field too (`done` counts the fields visited, not the frames written): 72 reports,
  `total` 72 each, `message` the field's name. The names are the plan's `fields` in
  order (`B11_0000` first: the demo visits B11 before B2). A poll of `status()` every
  50 ms saw all 72.
- **The clock.** The first report came 4.65 s after the click (the scan's own
  start-up: checks, the stand's state, the folder), then every 0.05 to 0.11 s, the
  last at 18.08 s: `scan done in 18.1 s`. The rate between the first report and the
  last is 0.189 s a field; from the click, 0.251 s.
- **After the run.** `status().progress` keeps the last report (`done=72, total=72`)
  until another activity starts (`_start_activity` resets it).
- **The records.** The usable `scan` result holds `frames` (72, each with its `well`,
  `index` and `name`), `failed` (0) and `folder`; the card's `files` line is the
  folder's absolute path. `scan-plan`'s `estimate_s` is `None` without a `timing`
  run, with `assumed` `no camera calibration for Nikon 10X S Fluor: rotation 0 and no
  mirror assumed`; with the demo's `timing` it was 42.16 s (§14).
- **A page served with `--dry-run`** (what `/ui-check` serves): the same path ends
  `scan done in 0.0 s; assumed: dry run: 72 fields walked, no frame taken`; the record has
  `frames` 0 and `failed` 0, `dry_run` true, and a poll every 10 ms saw one report, the
  last. A dry-run scan cannot be photographed mid-run.
- **The widgets.** `pn.indicators.Progress(value=0, max=72)` takes `value` and `max` in
  either order and does **not** refuse a `max` below the `value` (Panel 1.10.0): the page
  never hands it one (`value=min(done, max)`). A Bokeh `ColumnDataSource` takes `.data`
  assigned whole, as the page's other sources do.
- **The fields' defaults.** `coverage` is a key field of `scan-plan` (default `1.0`,
  suggested `0.4` on `demo-sample`); `autofocus` is the key field of `scan`, and its
  default as `describe_params` gives it is `'if-engaged'`, with its quotes. `timing` has
  no key field.

#### 17.10.2 The interface

```python
#: smc/ui/controller.py
@dataclass(frozen=True, slots=True)
class RunClock:
    """How long the latest activity has run, and its progress reports as they came.

    ``elapsed_s`` is since the activity started, fixed when it ended. ``first`` and
    ``last`` are ``(seconds since the start, done)`` of the first and the latest report.
    """

    elapsed_s: float
    first: tuple[float, int] | None
    last: tuple[float, int] | None
```

- **`PageStatus.clock: RunClock | None = None`**, after `goto`. `_start_activity` stamps
  the start and clears the two reports, as it clears `_progress`; `_run_plugin` passes
  `on_progress=self._on_progress` instead of `self._queue.put`, which stamps the report
  (`time.monotonic()` at the worker, under `_lock`, never at the tick's drain, which is one
  second coarse) and then puts it on the queue; `_work`'s `finally` stamps the end. `live`
  reports no clock (it sets its own `_progress`). `elapsed_s` of a running activity is read
  at `status()`. Nothing else reads a clock: the tick draws from the status.
- **`PlanLayer`** gains, after `fields`, four defaulted fields: `well_names:
  tuple[str, ...] = ()` (the plan's wells in visiting order), `objective: str | None =
  None`, `estimate_s: float | None = None`, and `imaged: tuple[tuple[float, float],
  ...] = ()` (*#549 adds `estimate_without_autofocus_s: float | None = None` after
  `estimate_s`*, the plan's own, §17.10.3): the `(x_um, y_um)` of the plan's fields that have a frame in the **usable**
  `scan` record of this plan (a field is matched to a frame by its `name`), `()` while
  there is no usable `scan`, when it has no frame (a dry run) and, as `fields`, past
  `MAP_FIELDS_UP_TO`.
- **`ScanSummary(frames: int, failed: int, dry_run: bool)`** (frozen, slots), and
  **`PlateView.scanned: ScanSummary | None = None`**, the last field: built by `view()`
  from `self._slot(doc, "scan", ScanResult, problems)`, so a scan that is stale (the plan
  was laid out again), made on another profile or that does not validate is `None` and
  the card says why (FM-125, FM-154). A `scan` that did not end `done` has none.
- **The view.** `PlatePageView.imaged_source` (a `ColumnDataSource` with `x`, `y`, `w`,
  `h`) and one `figure.rect` with a green fill and outline, added **after** `fields_source`'s
  glyph and before the route's line. `refresh()` sets it from `view.plan.imaged`
  **unless a `scan` is running** (`self._running == "scan"`); `tick()` sets it from
  `plan.fields[:min(done, len(plan.fields))]` while one is, only when `done` changed, and
  clears it when the run's `done` is lower than what the view drew (a new run). The view
  keeps `_imaged_drawn: int` for that; it is per view (D6, FM-151).

```python
#: smc/ui/guide.py (pure; types under TYPE_CHECKING, as plan_title's)
REGISTER_FIRST = "register the plate first: step 2, Plate"
LAY_OUT_FIRST = "lay out the fields first: step 3, Wells"


def wells_text(wells: Sequence[str]) -> str: ...
def scan_title(plan_wells: Sequence[str], selection: Sequence[str]) -> str: ...
def scan_lead(
    plan: PlanLayer | None,
    *,
    stop_refused: bool,
    stop_segments_um: Sequence[tuple[str, float]] = (),  # §17.12.10, #509
) -> str: ...
def wells_known_lines(
    *,
    objective: str | None,
    plan: PlanLayer | None,
    out_of_date: str | None,
    assumed: Sequence[str],
    autofocus: str = "",  # #549: the scan tool's autofocus field, as typed
) -> tuple[str, ...]: ...
def plan_selection_note(plan_wells: Sequence[str], selection: Sequence[str]) -> str: ...
def field_source_line(
    *,
    value: str,
    default: str,
    preset: str | None,
    preset_value: str | None,
    suggested: str | None,
) -> str: ...
def wells_from_line(
    selection: Sequence[str],
    preset: str | None,
    preset_selection: Sequence[str] | None,
) -> str: ...
def lay_out_wait(
    *,
    connected: bool,
    plate_chosen: bool,
    registered: bool,
    blocked: str | None,
    selected: int,
) -> str | None: ...
def scan_wait(
    *, connected: bool, blocked: str | None, plan_usable: bool
) -> str | None: ...
def scan_progress_lines(
    done: int,
    total: int,
    clock: RunClock | None,
    *,
    running: bool,
    timing_known: bool = True,  # §17.12.9 D24, #514
) -> tuple[str, ...]: ...
def scanned_line(summary: ScanSummary) -> str: ...
def plain_default(default: str) -> str: ...
```

#### 17.10.3 The texts

- `wells_text`: one well `B2`; two `B2 and B11`; three `A1, A2 and A3`; four or more
  `12 wells`. The names are in plate order (the letters, then the number as a number: `B2`
  before `B11`), whatever order they come in.
- `scan_title`: `Scan ` + `wells_text(plan_wells)`; with no plan wells, the selection's;
  with neither, `SCREEN_TITLES["scan"]` unchanged (`Scan the selected wells`).
- `scan_lead`: `<n> fields at <objective>. ` or `<n> fields. ` (`1 field`; no
  objective), then `STOP, at the top right, stops the scan.`, then ` A move already sent
  finishes first on this stand` when `stop_refused`, then `; a long one ends at the end
  of its current segment (at most <cap> µm in XY, <cap> µm in Z)` for the roles of
  `stop_segments_um` (§17.12.10), then `.`. With no plan, `SCREEN_LEADS["scan"]` plus the
  same addition.
- `wells_known_lines`, in order, each line only when it applies: `Objective: <label>, in
  place` or `Objective: not known`; `Fields: <n> in <w> wells` (`1 field in 1 well`),
  `Fields: out of date (<out_of_date>)` when the plan is unusable and the checklist says
  why, else `Fields: not laid out yet`; with a plan, the `Time` line below
  or `Time: not known (no timing measured; the expert view's timing tool measures it,
  then lay out the fields again)`; then `assumed: <line>` for each of the plan card's
  `assumed` lines. The text is plain (FM-139).
- **The `Time` line** (#549, m3 §7.4). `wells_known_lines` takes `autofocus: str = ""`,
  the text of the `scan` tool's `autofocus` field (§17.4.3), which the page passes and
  redraws when the field changes (`_on_field_changed` draws the known block again; it
  drew it only at a refresh). The mode is the text stripped: `off` and `required` are
  themselves, and **every other text, the empty one and a mistyped one included, reads as
  `if-engaged`**, the tool's default: `scan` refuses a mistyped value when it runs, with
  its own words. With `on = estimate_s` and `off = estimate_without_autofocus_s`, the
  line is, the first that holds:
  - `off` is `None` (a plan written before #549), or equals `on` (no autofocus on the
    stand, or no lock time known: nothing was charged to leave out):
    `Time: about <duration_text(on)>`, as before;
  - mode `off`: `Time: about <duration_text(off)>, with the autofocus not used`;
  - mode `required`: `Time: about <duration_text(on)>, with the autofocus locked again in
    each well`;
  - mode `if-engaged`: `Time: about <duration_text(on)>, with the autofocus locked again
    in each well; about <duration_text(off)> if it is off at the start`, the clause after
    the semicolon left out when the two durations read the same (`42 s` and `42 s`):
    `scan` does not use an autofocus that is off when it starts, and the page cannot know
    which it will find.
- `plan_selection_note`: `""` when the two hold the same wells; else `The fields laid out
  are for <wells_text(plan_wells)>; the wells selected now are <wells_text(selection)>.
  Lay out the fields again to scan these.`, and with an empty selection `The fields laid
  out are for <wells_text(plan_wells)>; no well is selected now.`
- `field_source_line`, the first that holds: `value == ""`: `the tool's default:
  <plain_default(default)>`; `preset is not None and value == preset_value`: `from the
  preset <preset>`; `suggested is not None and value == suggested`: `from the profile's
  suggestions`; else `typed on this page`.
- `wells_from_line`: `no well chosen yet` for an empty selection; `from the preset
  <preset>` when `preset_selection` is not `None` and equals the selection; else `chosen
  on this page`.
- `lay_out_wait`, the first that holds: not `connected` or not `plate_chosen`: `blocked`
  (the controller's order puts `NOT_CONNECTED` and `PLATE_NOT_CHOSEN` first); not
  `registered`: `REGISTER_FIRST`; `blocked`; `selected == 0`: `SELECT_WELLS`; else `None`.
- `scan_wait`, the first that holds: not `connected`: `blocked`; not `plan_usable`:
  `LAY_OUT_FIRST`; else `blocked`, which is `None` when nothing waits.
- `scan_progress_lines(done, total, clock, running=…)`: `Field <done> of <total>`;
  `Elapsed <duration_text(elapsed_s)>` (nothing without a clock); then, while `running`
  and `done < total`: `Left about <duration_text(left)> (estimated from the fields so
  far)`, `left = (total - done) * (last_t - first_t) / (last_done - first_done)` when
  `last_done > first_done` and `last_t > first_t`, else `Left: not known yet (it needs
  two fields)`. Never negative, never a division by zero (FM-197). With `timing_known`
  false (the plan has no `estimate_s`) the last line is `Left: not known (no timing
  measured yet)` instead, whatever the clock says (§17.12.9 D24).
- `scanned_line`: `Scanned: <frames> frames, <failed> failed` (`1 frame`), and for a dry
  run `Scanned in a dry run: no frame was taken`.
- `plain_default("'if-engaged'")` is `if-engaged`: one pair of matching quotes, `'` or
  `"`, is dropped from a string default; anything else is as it came. It is the
  placeholder of every tool's field, so that no field shows a quote the operator would
  type.

#### 17.10.4 `/ui-check`

Two states join the nine of §17.8, after `plate-620`, both reached on `demo-sample` only and
both on the dry-run page the script serves (they move nothing): `wells-laid-out`
(Connect, *2. Plate*, *Register the plate*, *3. Wells*, `B2,B11` in *Wells*, *Lay out the
fields*) and `scanned` (then *4. Scan*, *Start the scan*). The skill's rule that the
script never clicks a tool's *Run* gains one clause: the buttons of the guided screens
(*Register the plate*, *Lay out the fields*, *Start the scan*) are clicked, on the
dry-run page only. A mid-scan look needs a stage that moves, so it is a one-off browser
session on `demo-sample` served **without** `--dry-run` (a simulated stand), in the
develop session's scratch directory, cited in its Report and not committed.

#### 17.10.5 What this does not do

- It does not frame the map on the plan's wells: a field of 512 µm on a plate of
  127 mm is a pixel or two at 1280 px (finding 12 and 16 of the walk), and the orange
  and green outlines are what shows. Framing the view is the map's own change (FM-174's
  cause: a view that keeps the union of the plates it had).
- It does not run `timing`: the *Time* line says what is not known. Whether the Wells
  screen offers *Measure the timing* as the Stand screen offers *Calibrate the camera* is
  the owner's (it moves the stage; a follow-up).
- It does not change `scan`, `scan-plan`, `Progress`, the run document or a command.

### 17.11 The Results screen's interface (#446, B4)

Fixed by #446's plan (2026-11-12). §17.4.5 says `run_chain(plugins)` "starts each tool when
the previous one ends `done`". It does not say what the chain is to the controller (one
activity or five), where the tools' typed fields come from, what a refusal inside a chain
is, what STOP does between two tools, or how a row knows what it waits for. This section
fixes them, the texts and the screen's `/ui-check` state; the build is #446.

#### 17.11.1 What was measured (2026-11-12, planning #446)

On `demo-sample` (macOS, Python 3.13.0, Panel 1.10.0), by throwaway scripts that drive
`PlatePage` as the screens do (Connect, `plate-registration` from the sample's refs,
`B2,B11`, `scan-plan` with `coverage=0.4`, `scan`, then the five tools with the profile's
`detector=blobs`) and by a throwaway test with a stub for each tool:

- **The chain is quick on the demo and may be long on a real sample.** After the scan (7 to
  18 s): `cells` 2.0 s cold and 0.2 to 0.35 s warm; `density`, `route`, `report` and
  `nis-export` 0.00 to 0.01 s each. A real `cells` over a trained model and real frames
  was not timed here and will take longer than the demo's blobs: a row says `Running now:
  <done> of <total>` from the tool's own progress, and nothing in the chain is timed.
- **After the scan, `cells` is runnable and the others are blocked** with the document's
  words (`the run document has no cells; smc run --list shows which plugin provides it`),
  which are for a terminal: the row says `after Count the cells` instead.
- **A refused `run()` starts nothing.** A parameter the plugin refuses (`route
  labels=nonsense`) or a blocked tool sets the outcome (`route: ParamsError: …`),
  `status().running` stays `None`, `join()` returns at once and the run document is as it
  was. The checks of `run()` are about thirty lines in front of `_start_activity`.
- **Again.** `cells` again over a done chain leaves `density`, `route`, `report` and
  `nis-export` `unusable` (`route read its inputs from an earlier run; run it again`).
  `report` and `nis-export` again over fresh inputs end `done` with a new file, `nis-export`
  with no `overwrite` (its default file is named by a token of the run).
- **STOP.** `cells` stopped at once ends `cells stopped`, with the stop note `cells told to
  stop; stopped: the stand is halted (Resume clears the halt)`; its record is `stopped` and
  every tool after it is `unusable`. The stand is `halted`, and a later `cells` is not
  refused for that: these tools move nothing.
- **A dry-run page over a real chain's records** (what `/ui-check` serves): `route`, `report`
  and `nis-export` run and end `done`, their records `dry_run` true, and `blocked` names
  none of the tools whose inputs were there. The next step's `DRY_RUN_NO_FRAME` is not in `blocked`: `_next_step`
  computes it for a tool that reads a `scan` that was a dry run (§8.8.1).
- **The mechanism of §17.11.2**, prototyped in a test with a stub for each of the five tools
  (named as the real ones, each with its `reads`) over a seeded plate, plan and scan: one
  `_start_activity` named after the first tool; `_current_run` replaced by `(tool, event)`
  before each tool; each tool through `check_ready` and `_run_plugin`; the chain ended at
  the first outcome that is not `<tool> done`. A stub that raises `PluginRunError` ended
  it (`stopped at route: …; done: cells, density`, and the later tools never ran). A stub
  that waits on an `Event` and a `page.stop()` ended it `density stopped`, with the stop
  note `density told to stop; …`, and `status().running` was `density` meanwhile; the stub
  does not look at the stop by itself, so the test releases its `Event` after the stop
  (FM-44).
- **Not measured, and nothing here relies on it**: Panel 1.9.x (the py3.10 job resolves
  it), a real `cells` over real frames, and a STOP on a stand that refuses it while a
  chain runs.

#### 17.11.2 The interface

```python
#: smc/ui/controller.py
@dataclass(frozen=True, slots=True)
class ChainEnd:
    plugin: str
    how: Literal["done", "failed", "stopped", "refused"]
    outcome: str


@dataclass(frozen=True, slots=True)
class ChainStatus:
    plugins: tuple[str, ...]
    ended: tuple[ChainEnd, ...]
    current: str | None


class PlatePage:
    def run_chain(
        self, plugins: Sequence[str], params: Mapping[str, Sequence[str]]
    ) -> None: ...
```

- **`ChainEnd.how`**: `done` (the record ended `done`), `failed` (the run raised: its
  record is `failed`), `stopped` (the record is `stopped`), `refused` (the checks of
  `run` said no and nothing was written). `outcome` is the text a single run of that tool
  would have left. **`ChainStatus.plugins`** are the tools the chain runs, in order, and
  **`current`** the tool going, `None` once it ended.
- **`PageStatus.chain: ChainStatus | None = None`**, after `clock`. `_start_activity`
  clears it; the chain's worker sets it as its first act and replaces it at each tool's
  start and end, under `_lock`. It is kept after the end until another activity starts, as
  `progress` and `clock` are.
- **`run_chain(plugins, params)`** raises `RuntimeError` as `run` does (`<name> is running`,
  or the page is closed: FM-169, the caller's `_try` says it). With the stand closed it
  sets the outcome `run all: the stand is not connected` and starts nothing. `params` are
  the pairs of each tool, **read by the view at the click** from the page's own values and
  the fields the operator typed, as `on_run` reads them: the controller knows no widget.
- **What is left.** The tools of `plugins` whose slot (the plugin's `provides`) is not `ok`
  in the run document **read now**; a name no plugin has is kept and refused at its turn.
  A tool that is `ok` is never run by a chain: running it again would make every tool after
  it out of date (§17.11.1). **Amended by §17.12 D14** (#475): a tool that is `ok` but reads,
  through `reads` or `reads_optional`, the slot of a tool left before it is left too. None left: the outcome `run all: nothing is left: every step
  is done` and nothing starts.
- **One activity.** `_start_activity(left[0], body)`; the worker replaces `_current_run` by
  `(tool, event)` under `_lock` before each tool, and then clears `_progress`, the queue
  and the clock's two reports (`RunClock.elapsed_s` stays the chain's). So the strip, `stop`,
  `close`, `join`, `_refuse_if_busy` and `busy_note` all say the tool that goes, and a second
  run or activity is refused the whole time, between two tools too, because the activity is
  never let go of between them. `_lock` is never held across `_prepare`, a run or a device
  call (FM-70).
- **Each tool, on the worker.** `prepared = self._prepare(tool, params.get(tool, ()),
  preset)`. A `str` is a refusal, the very text `run` would have set as its outcome: the
  chain ends with that tool `refused`, and nothing was written for it. A `_Prepared`
  goes to `_run_plugin`, which now returns `_Ended(outcome, status)`, `status` one of
  `done`, `stopped`, `failed`. `preset` is read **once, at the click**, as `run` reads it:
  every record of the chain names the preset the operator saw.
- **`_prepare(plugin, params, preset) -> _Prepared | str`** is the checks of `run` as they
  stand and in their order, moved out of it so that a chain and a single run refuse with one
  code: the stand, the plate's gate (`_needs_plate`), `plate-walls`' refusal, the plugin and
  its parameters (a third party's validator's exception is an outcome: FM-113), `check_ready`,
  the reachable checkpoint (FM-172). `run` becomes `_refuse_if_busy`, the preset's read,
  `_prepare` and `_start_activity`: its behaviour, its refusals and their texts do not
  change, and its tests pass as they are.
- **STOP.** The activity's event is the chain's, and each tool gets it as its `stop`. The
  worker looks at it **after** each tool and **before** the next. A STOP that lands in a
  tool ends that tool `stopped`; one that lands between two tools, or on a tool that
  ignores it and ends `done`, ends the chain `stopped before <next>`. Without the second
  look the STOP would be lost, and the next tool would start.
- **The end.** The activity's outcome (the strip's) is `run all done in <s> s: <tools>`
  when every tool ended `done`; otherwise `run all stopped at <tool>: <that tool's
  outcome>`, or `run all stopped before <tool>` after a STOP between two, then `; done:
  <tools>` and `; not run: <tools>` when there are some. Whatever the chain's own code
  raises is the outcome `run all: <Type>: <message>`, the text and never the exception
  (FM-98). `activities_ended` counts the chain once, at its end (§2.1: what an activity
  does while it goes is never an activity).

```python
#: smc/ui/guide.py (pure; CheckItem, ResultCard and ChainStatus are imported for typing only)
RESULT_TOOLS: tuple[str, ...] = ("cells", "density", "route", "report", "nis-export")
RESULT_NAMES: Mapping[str, str]  # §17.4.5's plain names, by tool
RESULT_READS: Mapping[str, tuple[str, ...]] = {
    "cells": ("scan",),
    "density": ("scan-plan", "scan", "cells"),
    "route": ("scan-plan", "scan", "cells"),
    "report": ("scan-plan", "scan", "cells", "density"),
    "nis-export": ("route",),
}
RESULT_CHOICES: Mapping[str, tuple[str, ...]] = {
    "cells": ("detector",),
    "route": ("labels", "fields_per_well"),
}
SCAN_FIRST = "scan first: step 4, Scan"


@dataclass(frozen=True, slots=True)
class ResultRow:
    plugin: str
    name: str
    state: str
    button: Literal["Run", "Again"]
    wait: str
    missing: bool
    done: bool


def results_left(checklist: Sequence[CheckItem]) -> tuple[str, ...]: ...
def result_row(
    plugin: str,
    *,
    checklist: Sequence[CheckItem],
    card: ResultCard | None,
    blocked: str | None,
    dry_scan: bool,
    running: str | None,
    progress: tuple[int, int | None] | None,
) -> ResultRow: ...
def run_all_wait(rows: Sequence[ResultRow], left: Sequence[str]) -> str | None: ...
def again_note(plugin: str, checklist: Sequence[CheckItem]) -> str: ...
def chain_line(chain: ChainStatus | None) -> str: ...
def files_lines(cards: Mapping[str, ResultCard]) -> tuple[str, ...]: ...
def colour_bar_title(label: str | None) -> str: ...
```

- **`RESULT_READS` is the page's copy of the five plugins' `reads`**, as
  `WALLS_MIN_CENTRES` is of `plate-walls`' bounds (§12.3): a test pins each row to the
  plugin (`test_the_results_reads_are_the_plugins_reads`). The input a row waits for is
  found from it and from the checklist, never read out of the document's sentence.
- **The view** (`smc/ui/plate_page.py`). `_SCREEN_TOOLS["results"]` becomes `()`. New:
  `run_all_button` (*Run all that are left*, primary, `label=`), `run_all_wait` and
  `chain_text` (wrapped text panes, hidden while empty: `_say`), `result_rows: dict[str,
  _ResultRow]` with one row of widgets for each name in `RESULT_TOOLS` (the name, the state,
  the *Run* or *Again* button, its wait, the replace note, and a closed `pn.Card` titled
  *Choices and command* that holds the tool's own fields for the keys of `RESULT_CHOICES`,
  each with its *from …* line, then the command and the Windows note), `files_heading`,
  `files_text`, and `colour_bar` (the `ColorBar` the figure already adds, kept). The row's
  button goes through `_handler(self._runner(tool))`, the tool's own handler (`on_run`).
  `on_run_all` reads each loaded tool's pairs, `[*page.page_params(tool), *self._typed(tool)]`, and
  calls `page.run_chain(...)` with the tools of `RESULT_TOOLS` that loaded (a name that did
  not load has a row that says so, and is not passed).
- **The list of `screens["results"]`**, in this order: the title, the lead, `run_all_button`,
  `run_all_wait`, `chain_text`, the five rows, `files_heading`, `files_text`,
  `run_document_text`, `continue_button` (hidden on the last screen). It lists no next step,
  no tool section and no checklist: all three are in `screens["expert"]` only.
- **Drawing.** `_draw_results_screen(status)` is called by `tick()` and `refresh()` as B3's
  screens are: text only, from the last view and this status, and it reads nothing new
  (FM-145). A tool's end redraws the rows **inside a chain**: `tick()` compares
  `len(status.chain.ended)` with the view's own `_chain_ended` (per view: D6) and a change
  calls `refresh()` once, unless the end-of-run refresh of the same tick does it. A second
  tab sees the same chain through the shared status (FM-151). `_draw_buttons` disables a
  row's button while any activity goes or a wait is drawn, and says the wait or
  `busy_note`; the controller refuses each call on its own (FM-169). `_on_field_changed`
  redraws the rows' *from …* lines and commands, as it does the Wells screen's.
- **`dry_scan`** is `status.dry_run` and the latest `scan` card is a dry run: the rule
  `_next_step` uses for `DRY_RUN_NO_FRAME`, applied to the tools of `RESULT_READS` that read
  `scan`. `_blocked` is not changed: the expert view's *Run cells* after a dry scan stays
  enabled as it is today.
- **The colour bar.** `colour_bar` keeps its `title` at `colour_bar_title(label_select.value)`;
  `_draw_wells` sets it with the wells' values, so a change of the *Density of* select
  changes it.

#### 17.11.3 The texts

- `results_left`: the slots of `RESULT_TOOLS` whose item is not `ok` (`not run` or
  `unusable`), in the checklist's order.
- `result_row`, the **state line**, the first that holds: `running == plugin`: `Running now`,
  `Running now: <done> of <total>` from `progress`, `Running now: <done>` with no total; the
  item is `ok`: `Done <card.when_utc> UTC`, then ` (dry run)` when the card says so, `Done`
  alone with no card; the item is `unusable`: `Not usable: <its reason>` (`Not usable`
  with no reason); an input is missing (the first slot of `RESULT_READS[plugin]` whose item
  is not `ok`, an absent item included): `after <RESULT_NAMES[slot]>` for a tool of this
  screen, `LAY_OUT_FIRST` for `scan-plan`, `SCAN_FIRST` for `scan`, `after <slot>` for any
  other; else `Ready`.
- `ResultRow.button` is `Again` exactly when the item is `ok`, else `Run`; `done` is the
  same fact; `missing` is true exactly for the fourth state. `wait`, the first that holds:
  `""` while `missing` (the state line says it); `blocked` when it is not `None` (the stand
  is closed, a checkpoint, a capability: the controller's words); `DRY_RUN_NO_FRAME` when
  `dry_scan` and the tool reads `scan`; else `""`. The view adds `busy_note` while an
  activity goes, and says `<tool> did not load: the problems line says why` for a tool that
  did not.
- `run_all_wait(rows, left)`, the first that holds: `left` empty: `Nothing is left: every
  step is done.`; the row of `left[0]` is `missing`: its `state`; its `wait` is not empty:
  the `wait`; else `None`. The chain would stop at once on any of the three.
- `again_note(plugin, checklist)`: `""` unless the tool's own item is `ok` and some tool
  after it in `RESULT_TOOLS` is `ok` too; else `Again replaces this result. What comes after
  it and is done (<names, in order, separated by ", ">) is out of date then: Run all that are
  left runs it again.` (§11.4's idea, for the one place a click replaces a result that
  others read.)
- `chain_line(chain)`: `""` for `None`; while `current` is set, `Running <name> (<k> of
  <n>).` with `k = len(ended) + 1`; every tool ended `done` and none is left: `Done: <names>.`;
  else, after the last tool that ended: `failed`, `Stopped at <name>, which failed: <its
  outcome>`; `refused`, `Stopped at <name>, which cannot run: <its outcome>`; `stopped`,
  `Stopped at <name> by STOP.`; or `done` with tools left (a STOP between two), `Stopped
  before <next name> by STOP.`; then ` Done: <names>.` when some ended `done`, and ` Not run:
  <names>.` for the tools after the one it stopped at or before. A name is `RESULT_NAMES`'
  or the tool's own. Plain text, never markup (FM-139): an outcome and a name come from
  outside.
- `files_lines(cards)`: for `scan`, then each tool of `RESULT_TOOLS`, in that order, each
  entry of its card's `files` as `<name>: <path>`, the name `Scan frames` for `scan` and
  `RESULT_NAMES`' for the others, the path what follows the first `: ` of the entry (the
  whole entry when there is none). `files_text` is these lines, or `No step has written a
  file yet.`; the heading is `Where the files are`. A card has files only when it ended
  `done` (FM-154), so a stopped or failed tool names none.
- `colour_bar_title(label)`: `""` for `None` or an empty label, else `<label> cells per
  mm²`.

#### 17.11.4 `/ui-check`

One state joins the others: `results-all`, between `with-route` and `turned`, on
`demo-sample` only. After `with-route` the run document holds a real `cells`, `density`
and `route`; the script opens *5. Results*, waits for the density row to say `Done`, presses
*Run all that are left* on the dry-run page, which runs `report` and `nis-export` (a run
that moves nothing, measured above) and waits for the strip's `run all done`. It is read
for the five rows, the files block, whether the title and *Run all that are left* are inside
the 800 px page, and for what is below the fold. `after-density` waits for the density row's
state line (`Done …`) instead of the checklist's `✓ density`, which is not on this screen
any more. The rule that the script never presses a tool's own *Run* gains one clause: the
buttons of the guided screens, *Run all that are left* included, are pressed on the dry-run
page only. A chain in motion, with a step running and the others waiting, needs a stage that
moves: a one-off browser session on `demo-sample` served **without** `--dry-run`, in the
develop session's scratch directory, cited in its Report and not committed (as §17.10.4's).

#### 17.11.5 Tests and failure modes

- `tests/unit/test_ui_guide.py` gains the texts above; `tests/unit/test_plate_page_run_chain.py`
  (new) is the controller's chain on stubs; `tests/unit/test_plate_page_results_view.py`
  (new, Panel) is the screen; the demo end to end, from Connect to the export with no tool's
  own button, is `@pytest.mark.demo`.
- **Failure modes**: FM-169 (`run_chain` refuses on its own: busy, closed, the stand), FM-171
  (every new handler through `_handler`, and the guard test walks `screens`), FM-172 (a chain
  never starts a stage afresh over a checkpoint: `_prepare` is `run`'s check), FM-151 and
  FM-145 (the rows follow the shared status; the tick reads no view), FM-139 (plain text),
  FM-154 and FM-125 (a row's state from the checklist and a card read only when `done`), FM-226
  (the old Results region's notes: each tool's blocked reason, the dry-run text, the Windows
  note under a command; the next step, the sections and the checklist leave the screen on
  purpose), FM-70 and FM-117 (STOP takes no lock the worker holds; the stop note), FM-44.
  **A new entry**, named by its text: a STOP that lands between two steps of a chain is lost
  unless the chain looks at the stop before it starts the next.

#### 17.11.6 What this does not do

- It adds no plugin, slot or command, and changes no tool: `run_chain` is `run` several times,
  one activity.
- It does not run `scan-plan` or `scan` in a chain: those are the screens before, with their
  own buttons. It does not retry or skip a tool that failed: the chain says which one and why,
  and the row's *Run* is there.
- It does not resume: a stage stopped with a checkpoint is refused, as `run` refuses it, and
  the row says the command that continues it (FM-172). The Scan screen's own *Continue the
  scan* is §17.12 D17 (#470).
- It does not change `_blocked`, the expert view or any tool's own *Run*.
- It draws no bar for a running tool: the row says `Running now: <done> of <total>` and the
  strip says the same.

**Not verified (for the owner)**: the page read by a newcomer; the layout on the
stand PC's screen and over RDP; a 1280 px window with the browser's own zoom.

### 17.12 Round 2: the owner's walk and the build's leftovers (#475, #470)

Fixed by #475's plan with the owner (2026-11-13). The owner walked the five screens
on `demo-sample` in Chrome (a 1280 x 800 window, a 1280 x 623 page, `main` at
`f861f98`, served without `--dry-run`), from Connect to the export, with a STOP in
the scan. The findings are on #431 (`## Findings (live walk, 2026-11-13)`), each
with its outcome. This section is what they, the Reports of B1 to B4 (#443 to
#446) and #452, #457, #465, #470 and #373 change. It is built in two parts, one
after the other (both edit `controller.py`, `guide.py` and `plate_page.py`):

- **Part A** (#475): the texts, the header and the drive bar, the map's frame, the
  notes drawn once, the chain's rule, the objective of a registration, Live's dark
  frame, the files that open, the Wells screen's words. It changes what the page
  draws and two refusals, and starts no tool in a new way.
- **Part B** (#470): the Scan screen after a STOP or a failure (*Continue the scan*,
  *Start again*), a scan that replaces another, and *Measure the time* on the Wells
  screen. It starts `scan` with `resume=True` and `timing` from the guided screens:
  tools that move the stage, started in a way the page did not have.

#### 17.12.1 What the walk found (2026-11-13)

- **After a STOP the scan could not go on from the page.** The record was `failed`
  (`MotionStoppedError`: the STOP stopped a move, FM-64), the checkpoint stood,
  *Start the scan* stayed disabled after *Resume* with `failed with a checkpoint:
  continue it with smc run scan --resume (close this page first)`, and the expert
  view's next step proposed `smc run scan` without `--resume`, the command that drops
  the checkpoint. The progress block (`Field 36 of 72`, half a bar) stayed under
  `Scanned: 72 frames` once the scan had been continued from a terminal.
- **The same sentence under every row.** During a *Go to*, `goto-well is running:
  wait for it to end, or press STOP.` four times on the Plate screen; during Live,
  `End live to go to another well; Capture works during Live` three times (the chain's
  busy sentence on Results, #446's Report, is the same defect).
- **A row's answer was the tool's whole outcome**: `goto-well done in 5.9 s; assumed:
  target estimated from the stand's holder, … (+2 more, on the card)`, where no card
  is. After the registration the drive bar still said `… not registered`.
- **A capture far from its well was accepted with no word**: H1 captured at A12's
  place (99 mm off), two captures at one point, side by side until *Register*.
- **Internal names**: `camera-calibration done in 0.2 s`, `run all done in 0.5 s:
  cells, density, route, report, nis-export`, `run camera-calibration (Set up)` (a tab
  that no longer exists), `coverage`, `autofocus`, `if-engaged`.
- **The header took 180 px of 623**: the strip, `Disconnect releases demo-sample for
  another program (NIS-Elements, ZEN)` on every screen, one or two outcome lines that
  come and go (the page jumps by 27 px each time), the step bar, summaries wrapped on
  two lines. The drive bar needed a scroll in every state, and the wheel over the image
  zooms the image.
- **The map**: the plate fills about 60 % of the map's width and the aspect stretches
  the rest, so the 72 fields of B2 and B11 are specks; `operator's left` and `back of
  the sta…` are clipped, `over A1 (estimated)` is drawn over `back of the stand` and the
  well labels, `over A12` is cut at the right edge; the *Density of* select, empty, is
  above the map from the Stand screen on; the colour bar's title is cut.
- **Results**: a four-line *Again replaces …* under every row at all times, times in
  UTC, the report and the export as paths that cannot be opened from the page;
  `Registered: residual 62.3 µm` with no word of whether that is good; `Time: not known
  (… the expert view's timing tool …)` on the Wells screen.

#### 17.12.2 Decisions

- **D13 The objective of a registration** (owner, #373). A capture keeps the turret
  label read with it (B2's `capture_objectives`). *Register the plate* is **refused**,
  in the controller and before anything starts (FM-169), when the captures it would
  send were made with different objectives, or with another objective than the one in
  place; the refusal says which and the two ways out (turn back, or redo the centres).
  A capture whose objective is not known (a capture restored from a run document, a
  turret that could not be read) is not compared: it can refuse nothing, and the
  registration's `assumed` lines are the tool's as today. Captures are never cleared by
  a turn. So a plate registered on the page records the objective its centres were
  captured with, which #382's offsets step reads.
- **D14 The chain's rule** (owner, #446's `## Plan deviation`, option 2). At the click,
  `left` is the tools that are not `ok`, **and** each `ok` tool that reads, through
  `reads` or `reads_optional`, the slot of a tool already in `left` before it,
  transitively, in the chain's order. The chain makes no tool out of date that it does
  not run after; its line counts them from the start (`Running Report (<k> of <n>)`). The
  rule of §17.11.2 becomes: a tool that is `ok` and that nothing left before it feeds is
  never run by a chain.
- **D15 The header and the drive bar** (owner, #452: compact). The header is the
  strip, **one** outcome line that always takes its height (empty or not), the
  connection line only while a connect or disconnect goes or after it failed, the
  message and problems lines only when they hold a text, the step bar, and summaries of
  one line (at most 22 characters, cut with `…`). `Disconnect releases <stand> for
  another program (NIS-Elements, ZEN)` leaves the header for the Stand screen's known
  block. The drive bar is two columns and two rows: the pad and *XY step* on the left;
  Z±, *Z step*, the autofocus pair and the light pair on the right; then *Objective* and
  *Change objective* on one row, *Drive to* and the drive toggle on one row; the notes
  under them. **Budget**, at a 1280 x 800 viewport with the stand connected and one
  outcome line: the drive bar's controls, down to the drive toggle, are inside the
  viewport (`/ui-check`'s `on screen: drive bar` in `wells-selected`); the notes may be
  below. If the budget is not met at `FIGURE_HEIGHT_PX = 400`, the figures go down to
  **360** (the floor) and the Report says the height measured; no lower. The wheel over
  a figure keeps zooming it (Bokeh's `wheel_zoom`): the page scrolls with the wheel
  anywhere else, and that is said in `docs/ui/plate-page.md`.
- **D16 The map's frame** (owner). The map's two `DataRange1d` follow **one invisible
  renderer**, the frame (`frame_source`, two points, the frame's corners), and nothing
  else; a view sets the frame's two points, and the map reframes, keeping
  `match_aspect`. On the Stand and Plate screens and in the expert view the frame is
  the plate's outline with one pitch of margin on each side; on Wells, Scan and Results,
  with a plan, it is the plan's wells' outlines with one pitch of margin; without a plan,
  the plate. **Measured** (2026-11-13, Panel 1.10.0 / Bokeh 3.10.2, Chrome, a throwaway
  app): changing a `DataRange1d`'s `renderers` after the page is drawn does **not**
  reframe (the range stayed `-111382, 111382`); setting `start` and `end` reframes but
  drops the aspect (an 86 000 x 5 000 µm frame drawn on a square plot); a range that
  follows one invisible renderer's data reframes when the data changes and keeps the
  aspect (`-47300, 47300, 7859, 37141` for a frame of `±43000, 20000..25000`). An
  operator's own zoom or pan stops the range following until the toolbar's reset; that
  is Bokeh's, and accepted. The side labels are drawn **inside** the frame (left and
  right turned 90° along the plate's sides), and the label by the cross has a white
  background at 0.8 and is aligned away from the frame's nearer edge.
- **D17 The Scan screen after a STOP or a failure** (owner; part B). A `scan` whose
  record is `stopped` or `failed` with a checkpoint that `reachable_checkpoint` finds
  is offered **two actions**: *Continue the scan* (primary: `run("scan", params,
  resume=True)`, the runner's own resume and its own checks, `check_ready(...,
  resume=True)`) and *Start again* (secondary), which asks a second click (`Start again
  drops the <done> fields already taken: press again to drop them`) and then runs `scan`
  afresh with `afresh=True`, the one deliberate way a click gives up a checkpoint
  (FM-172 holds: one click never does). While the stand is halted, both wait with
  `Press Resume (top right) first: the stand is halted`. The screen says what ended the
  scan: `Stopped by STOP at field <done> of <total>` when STOP was pressed during that
  activity (whatever the record's status: a STOP that lands in a move ends `failed`,
  FM-64), else `Failed at field <done> of <total>: <one line>`. The progress block is
  not drawn once the scan's record is `done`. The expert view's next step for a stage
  with such a checkpoint names `smc run <stage> --resume`. The checkpoint reason
  (`close this page first`) leaves the page's texts for `scan`; the other stages keep
  it (§17.11.6).
- **D18 *Measure the time*** (owner; part B). On the Wells screen, while the plan says
  `Time: not known`, a button *Measure the time* runs the chain `("timing",
  "scan-plan")` (`run_chain`, D14's rule puts `scan-plan` in `left` because it reads
  `timings` optionally), with `timing`'s profile-suggested pairs (as *Calibrate the
  camera* runs `camera-calibration`'s). The Wells screen draws the chain's line under
  it. `timing` moves the stage out and back from where it is (200 µm and 9 mm by
  default) and switches the autofocus; it is the expert view's own tool, with every
  guard of the layer, and #454's rule for a locked PFS across a wall applies to it
  (m3 §12, #513: the lock is timed first, then PFS is switched off before the probe
  and left off, and the result's first `assumed` line says so).
- **D19 A reason common to every action of a screen is drawn once.** The busy sentence
  (`busy_note`) and `GOTO_NOT_DURING_LIVE` are drawn once per screen, under the
  screen's first action (Plate: above the centre rows; Results: under *Run all that are
  left*), never under each row; a row's wait says only what is the row's own.
- **D20 Plain words and local time.** The outcome line names a tool by its plain
  title (`TOOL_TITLES`), never its plugin name; a tool's exception is its one-line
  message without the type name (the type goes to the log) and with no API call in it
  (`resume()`, `Microscope.stop()`: the page says *press Resume*, #544; `stop()` and
  `wait()` too, §17.12.12 D36); the guided screens give
  times in local time to the minute (`local_time`); the expert view's cards keep UTC.
  The Wells screen says in plain words what `coverage` and `autofocus` are, on a line
  above each (the fields are the tools' own, one instance, D5, and keep their names in
  the expert view). The residual line names the bound the tool refuses beyond
  (`GOOD_RESIDUAL_UM`, 300 µm). The *Again* note is one line of short names.
- **D21 The files open from the page.** *Where the files are* draws each file of a
  usable Results card as a link that opens it in a new tab, through one route of the
  page's server, `/run-files/<path relative to the run document's folder>`, which
  serves **only** the files the run document's usable records name (an allowlist the
  controller computes at each request), and 404 for anything else. **Measured**
  (2026-11-13, Panel 1.10.0): `pn.serve(..., static_dirs=...)` refuses a folder that does
  not exist yet (the tools' folders appear after the page is served) and would serve the
  whole run folder; a tornado `RequestHandler` passed as `extra_patterns=[(r"/run-files/(.*)",
  handler)]` to `pn.serve(threaded=True)` serves a listed file (200) and answers 404 for
  an unlisted one and for `../`. A file outside the run document's folder, and the scan's
  frames folder, stay a path.
- **D22 Live says when the frame is dark or saturated** (#457). The page tests each new
  frame it read from the camera (Snap and Live, `bit_depth > 0`; a plugin's frame, whose
  `bit_depth` is 0, is not tested) with `carries_signal` and `saturated`, which move to a
  pure module of their own, `smc.plugins.frame_signal`, imported by `camera-calibration`
  and by the page. **Measured** (2026-11-13, numpy, this Mac): `carries_signal` takes
  4.5 ms on 512 x 512, 16.5 ms on 1200 x 1200 (the Prime 95B), 70.8 ms on 2048 x 2048, and
  the saturation fraction under 2 ms; the test runs once per new frame, never per tick,
  and on a frame larger than 1600 x 1600 on every other row and column.
- **D23 What stays as it is.** `Left` across a well change (#470): the pace stays the one
  between the first report and the latest; the Ti2-E's real scan decides whether a pace
  per well is worth it. The registration's sample path (`from_sample`) keeps its rows'
  words, and the screen says once, above the rows, that *Register the plate* uses the
  profile's sample while nothing is captured.

#### 17.12.3 The interface, part A (#475)

**`smc/plugins/frame_signal.py`** (new, pure: numpy only). `MIN_SIGNAL_SPREAD_COUNTS`,
`MIN_FEATURE_FRACTION`, `signal_spread`, `signal_floor_counts` and `carries_signal` move
here from `camera_calibration/algorithm.py` unchanged (their docstrings and the
measurements they cite with them); `camera_calibration/algorithm.py` imports them back
with explicit re-exports (`from smc.plugins.frame_signal import carries_signal as
carries_signal`, …), so that its importers and tests are unchanged. New:

```python
#: A frame is saturated when at least this fraction of its pixels sits at the camera's
#: full scale. Assumed (one percent), not measured on a stand: labelled so in the docs.
SATURATED_FRACTION = 0.01


def saturated(frame: npt.NDArray[Any], bit_depth: int) -> bool: ...
```

`saturated` is `False` for `bit_depth <= 0` (not known), else whether the fraction of
pixels `>= 2**bit_depth - 1` is at least `SATURATED_FRACTION`.

**`smc/ui/guide.py`** (pure), new or changed:

```python
#: The plain title of each built-in tool, for the outcome line (m5 §17.12 D20). A tool
#: not listed (a third party's) is named by its plugin name.
TOOL_TITLES: Mapping[str, str] = {
    "camera-calibration": "Camera calibration",
    "timing": "Timing",
    "goto-well": "Go to",
    "plate-registration": "Registration",
    "plate-walls": "Registration from the walls",
    "plate-finding": "Plate finding",
    "plate-orientation": "Plate orientation",
    "scan-plan": "Field layout",
    "scan": "Scan",
    "cells": "Count the cells",
    "density": "Density per well",
    "route": "Route",
    "report": "Report",
    "nis-export": "Export for NIS-Elements",
    "stage-report": "Stage report",
}
#: The short names the Again note lists (D20).
RESULT_SHORT: Mapping[str, str] = {
    "cells": "Count",
    "density": "Density",
    "route": "Route",
    "report": "Report",
    "nis-export": "Export",
}


def tool_title(plugin: str) -> str: ...
def local_time(when_utc: datetime) -> str: ...
def frame_hint(image: npt.NDArray[Any], bit_depth: int) -> str: ...
def capture_note(
    well: str,
    captured_um: tuple[float, float],
    expected_um: tuple[float, float] | None,
    pitch_um: float,
    others: Mapping[str, tuple[float, float]],
) -> str: ...
def register_objective_refusal(
    objectives: Mapping[str, str | None], in_place: str | None
) -> str | None: ...
def goto_row_text(answer: GotoAnswer | None, well: str) -> str: ...
def map_frame(
    outlines: Sequence[tuple[float, float, float, float]], pitch_um: float
) -> tuple[tuple[float, float], tuple[float, float]]: ...
```

- `tool_title`: `TOOL_TITLES.get(plugin, plugin)`.
- `local_time`: `when_utc.astimezone().strftime("%Y-%m-%d %H:%M")` (as `replace_note`
  does); a naive datetime is taken as UTC.
- `frame_hint`: `""` when `bit_depth <= 0`; `FRAME_SATURATED` when `saturated`; else
  `FRAME_DARK` when not `carries_signal(image, bit_depth)`; else `""`. A frame larger than
  1600 x 1600 is tested on `image[::2, ::2]` (D22).
- `capture_note`: `""` unless the capture is more than one pitch from `expected_um`
  (the map's centre of that well in the pose drawn: registered, seed or estimated;
  `None` on an unplaced map), or within one pitch of another well's capture in `others`;
  then `CAPTURE_FAR` or `CAPTURE_SAME_PLACE`, the first that holds. A note, never a
  refusal: the registration's own residual bound refuses a bad fit.
- `register_objective_refusal`: `None` when the known labels among `objectives` are one
  label equal to `in_place`, or when no label is known, or when `in_place` is `None` (a
  turret not read refuses nothing: the tool's own `assumed` says the objective); else
  `REGISTER_OBJECTIVES_DIFFER` when the known labels differ, else
  `REGISTER_ACROSS_A_TURN`.
- `goto_row_text`: the Plate screen's answer on the row a *Go to* was pressed on
  (`""` for another row): `GOTO_ROW_GOING`, `GOTO_ROW_AT_ESTIMATE`, `GOTO_ROW_AT`, or the
  refusal or failure's one line, without the tool's name.
- `map_frame`: the bounding box of `outlines` (each `x0, y0, x1, y1`) grown by `pitch_um`
  on each side, as the frame's two corner points `((x0, x1), (y0, y1))`.
- Changed: `registered_line` adds the bound, `Registered: residual 62.3 µm of the 300 µm
  allowed, turned -0.01°` (`GOOD_RESIDUAL_UM` from `plate_registration.algorithm`, which
  the page already imports); `result_row`'s `Done …` and `known_text`'s calibration time
  use the local time: `ResultCard` and the calibration note each gain `when_local: str`
  (last field, default `""`), which the controller fills with `local_time(<the record's
  start>)` where it fills `when_utc`; the expert view's cards keep `when_utc`; `again_note` returns one line, `AGAIN_NOTE.format(names=…)` with
  `RESULT_SHORT`; `drive_image_note(None)` names the Stand screen's button
  (`CAMERA_NOT_CALIBRATED_NOTE`); `known_text` gains the line `DISCONNECT_RELEASES`
  while connected; `step_states`' summaries are cut at 22 characters with `…`;
  `wells_known_lines`' no-timing line is `TIME_NOT_KNOWN` (part B replaces it with the
  button); `plate_rows_note(*, running, live, from_sample) -> str` is the one note above
  the centre rows (D19, D23).

**`smc/ui/controller.py`**:

- `GotoAnswer` (new, frozen dataclass, defined in `guide.py` because the pure
  `goto_row_text` takes it, and imported here): `well: str`, `phase: Literal["going",
  "at", "refused", "failed"]`, `estimated: bool`, `text: str` (the refusal's or
  failure's one line). `PageStatus` gains `goto_answer: GotoAnswer | None = None` (last field);
  `goto: str` stays for the drive bar's line. `goto()` sets `_goto_answer` with `_goto`.
  A click refused because an activity runs (`_refuse_if_busy`) **leaves `_goto` and
  `_goto_answer` as they were** and raises (the view's `_try` says it): the running
  drive's text is not overwritten (#444's Report). When a run of a tool whose `provides`
  is `plate` ends, `_goto` and `_goto_answer` are cleared: a drive's text never outlives
  the plate it was measured on.
- The outcome line (`_run_plugin`, `_chain_outcome`, `stop`): `<tool_title> done in
  <s> s…`, `<tool_title> stopped`, `<tool_title> failed: <one line>`, `Run all that are
  left: done in <s> s (<titles>)`; a run during which STOP was pressed and that ended
  `failed` on `MotionStoppedError` or `MicroscopeHaltedError` says `<tool_title> stopped
  by STOP` (its record stays `failed`, FM-64). `_stop_note`'s `<plugin> told to stop` says
  the title too.
- `run_chain`: `left` per D14, from the registry's `reads` and `reads_optional` of each
  tool of `plugins` (a name no plugin has reads nothing). The rest of §17.11.2 holds.
- `_prepare("plate-registration", …)`, when the `refs` sent are the page's captures:
  `register_objective_refusal(self.capture_objectives, <objective in place>)`; a
  refusal is the outcome `Registration: <text>` and nothing starts (FM-169), as
  `_prepare`'s other refusals are. `PlateView` gains `register_refusal: str | None`, the
  same text before the click, which the view draws as *Register the plate*'s wait.
- `PlatePage.run_file(relative: str) -> Path | None` (new): the path of
  `<run document's folder>/<relative>` when it is one of the files the usable records of
  the run document name (read now, under the same rules as the cards' `files`), else
  `None`; never raises for a bad path (`..`, an absolute path, a missing file: `None`).
- `PlatePage.served_files()` is not added: the allowlist is computed per request.

**`smc/ui/plate_page.py`**:

- `serve()` passes `extra_patterns=[(r"/run-files/(.*)", RunFileHandler, {"page": page})]`;
  `RunFileHandler` (new, tornado `RequestHandler`) answers `page.run_file(path)` with the
  file's bytes and a content type from `mimetypes` (`text/html` for the report,
  `application/xml` for the export, `application/json`), and 404 for `None`.
- *Where the files are* is a `pn.pane.HTML` whose links are built by the guide
  (`files_html(cards, run_folder) -> str`, new, pure: every text is escaped with
  `html.escape`, every href is `/run-files/` plus the URL-quoted POSIX relative path,
  `target="_blank"`, `rel="noopener"`); a file outside the run folder is escaped text.
  It is the one HTML pane of the page: FM-139 holds for every other text.
- The header (D15): `connection_text` drawn only while a connect or disconnect goes or
  after one failed; `run_text` with a `min_height` of one line; `message` and
  `problems_text` visible only with a text.
- The drive bar (D15): `_drive_bar()` builds the two columns and two rows.
- The map (D16): `frame_source` and its renderer (`alpha=0`, not in the hover), the
  ranges' `renderers=[frame]` set once at build; `_draw_map` sets `frame_source.data` from
  `map_frame(...)` for the screen shown, and `show_step`/`show_expert` call it. The side
  labels' `angle` and `text_align` per side; the cross's label `background_fill_color` and
  `text_align`. `label_select` is visible only with options.
- The Plate screen: one `plate_rows_note` pane above the rows; each row's wait holds only
  its own reason; each row's answer is `goto_row_text(status.goto_answer, well)`; each
  captured row adds `capture_note(...)` in the warning colour.
- The Results screen: `busy_note` under *Run all that are left* only; the chain's line
  is drawn after the rows' refresh in the same tick (#446's Report).
- The image: `frame_hint` drawn beside *Snap* and *Live* (the pane that says `the stand
  is not connected`), computed when the frame's number changes.
- `tick()`: `_draw_wells_screen` and `_draw_scan_screen` each run inside a guard that
  logs and goes on, so that a raise there never skips the strip and the buttons (#470).
- `describe_params`' tuple default in plain words (`single`, not `('single',)`): the
  guide's `plain_default` reads a tuple's repr as its items joined by `, `.

#### 17.12.4 The interface, part B (#470)

- `PlatePage.run(plugin, params, *, resume: bool = False, afresh: bool = False)`:
  `resume` passes `resume=True` to `check_ready` and `run_plugin` (the runner's checks:
  parameters that differ from the record's are its `ResumeError`, said as the outcome);
  `afresh` skips `_prepare`'s checkpoint refusal for that one call, and only that one.
  `resume and afresh` is a `ValueError`. The view's *Start again* passes `afresh=True`
  only on the second click (D17), and nothing else in the page passes it.
- `PlateView.scan_end: ScanEnd | None` (new): `kind: Literal["stopped", "failed"]`,
  `done: int`, `total: int`, `text: str`, `resumable: bool` (a checkpoint
  `reachable_checkpoint` finds), from the `scan` record and the progress the controller
  kept; `stopped` when STOP was pressed during that activity.
- `guide.scan_end_lines(end: ScanEnd) -> tuple[str, ...]`, `guide.scan_actions_wait(*,
  connected, halted, running) -> str | None`, and the texts of §17.12.5.
- The Scan screen: under *Start the scan*, when `scan_end` stands, its lines and the two
  buttons *Continue the scan* and *Start again*, *Start the scan* hidden; the progress
  block not drawn once the record is `done`; when a `Scanned:` result stands, *Start the
  scan* says `SCAN_REPLACES` under it before the click, and the old result line is not
  drawn while a scan runs.
- The next step (§8.3) for a stage with a reachable checkpoint names `smc run <stage>
  --resume`.
- The Wells screen: *Measure the time* (D18) under the known block while the plan's
  `estimate_s` is `None`; it calls `run_chain(("timing", "scan-plan"), params)`; the Wells
  screen draws `chain_line(status.chain)` when the chain's first tool is `timing`, and the
  Results screen only when it is a Results tool.
- `/ui-check`: two states, `scan-stopped` (STOP pressed during the scan, `demo-sample`
  only) and `scan-continued` (*Resume*, then *Continue the scan*, to `Scanned:`), on the
  dry-run page the script serves. Not measured here: whether a dry-run scan stopped by
  STOP leaves a checkpoint that `reachable_checkpoint` finds on a dry-run page. Part B
  measures it first; if it does not, the two states are a one-off browser session on
  `demo-sample` served without `--dry-run`, cited in the Report and not committed (as
  §17.11.4's chain in motion).

#### 17.12.5 The texts

```python
#: smc/ui/guide.py, part A
FRAME_DARK = "The frame is dark: is the light on, and the light path on the camera?"
FRAME_SATURATED = "The frame is saturated: lower the exposure."
CAPTURE_FAR = (
    "{well} was captured {distance_mm:.1f} mm from where the map puts it: is the "
    "stage over {well}? Redo it there."
)
CAPTURE_SAME_PLACE = (
    "{well} and {other} were captured at the same place: redo the one that is wrong."
)
REGISTER_ACROSS_A_TURN = (
    "The centres were captured with the {captured}; the {in_place} is in place: turn "
    "back to the {captured}, or redo the centres with the {in_place}."
)
REGISTER_OBJECTIVES_DIFFER = (
    "The centres were captured with different objectives ({which}): redo them with "
    "one objective."
)
GOTO_ROW_GOING = "Going to {well}…"
GOTO_ROW_AT_ESTIMATE = (
    "At {well}, the holder's estimate: centre it by eye with Live and the arrows, then "
    "capture."
)
GOTO_ROW_AT = "At {well}."
AGAIN_NOTE = "Again makes {names} out of date; Run all that are left runs them again."
CAMERA_NOT_CALIBRATED_NOTE = (
    "Which way the image moves for an arrow is not known: Calibrate the camera, on "
    "the Stand screen, measures it."
)
DISCONNECT_RELEASES = "Disconnect releases {stand} for NIS-Elements or ZEN."
SAMPLE_REGISTERS = (
    "Register the plate uses the profile's sample while no centre is captured; "
    "capture three to measure this plate."
)
TIME_NOT_KNOWN = "Time: not known (no timing measured yet)"
COVERAGE_WORDS = "How much of each well's width the fields span: 0.4 is 40 %."
AUTOFOCUS_WORDS = (
    "Autofocus: if-engaged uses it when it is on and locked; required refuses to "
    "start unless it is; off never uses it and refuses to start when it is on. "
    "The scan never switches it on."
)

#: part B
SCAN_STOPPED = "Stopped by STOP at field {done} of {total}."
SCAN_FAILED = "Failed at field {done} of {total}: {text}"
SCAN_CONTINUE = "Continue the scan"
SCAN_START_AGAIN = "Start again"
SCAN_START_AGAIN_CONFIRM = (
    "Start again drops the {done} fields already taken: press again to drop them."
)
SCAN_HALTED = "Press Resume (top right) first: the stand is halted."
SCAN_REPLACES = "Starting the scan again replaces this one ({frames} frames)."
MEASURE_THE_TIME = "Measure the time"
```

The outcome line's words (D20) are built in `controller.py` from `tool_title`; the
expert view's buttons keep the plugin names (`Run scan-plan`), which are the commands'.

#### 17.12.6 `/ui-check`

Part A: `wells-selected` says `on screen: drive bar: yes` at 1280 x 800 (D15), and the
summary's `on screen:` line gains the header's height (`header: <px>`). `after-density`
shows the colour bar's title whole and the map framed on the plan's wells. Part B: the
states `scan-stopped` and `scan-continued` (§17.12.4). Every state keeps 0 server and 0
browser errors.

#### 17.12.7 Tests and failure modes

- Part A: `tests/unit/test_frame_signal.py` (new: the moved functions keep their tests'
  results; `saturated` at the bound and one pixel under it; `bit_depth=0`);
  `tests/unit/test_ui_guide.py` (the new texts and functions); the controller's
  `run_chain` (D14), `goto` (the busy click that leaves the running text), the plate
  registration's objective refusal and `run_file` in the existing controller modules;
  `tests/unit/test_plate_page_run_files.py` (new: the route serves a listed file, 404 for
  an unlisted one, for `..`, for an absolute path; on Windows a path with `\\`).
- Part B: the resume and the second click in `tests/unit/test_plate_page_scan_status.py`
  and `test_plate_page_wells_scan_view.py`; a demo test (`@pytest.mark.demo`) that STOPs
  a scan, continues it and finds every field once.
- **Failure modes**: FM-169 (every refusal in the controller), FM-171 (every new handler
  through `_handler`), FM-172 (one click never drops a checkpoint: *Start again* is two),
  FM-139 (plain text everywhere but `files_html`, whose every text is escaped), FM-151
  and FM-145 (the tick reads the shared status; `frame_hint` once per frame), FM-174 (the
  figures are never in a swapped list; the frame renderer is the view's own), FM-64 (a
  STOP in a move is `failed`: the words say stopped, the record does not change), FM-175
  (the Windows note under every command), FM-217 (the cross's label keeps the pose's
  words), FM-229 (the chain's reads are the plugins'). **New entries**, named by their
  text: *a reason common to every action of a screen drawn under each of them* (D19);
  *a route that serves files from a folder serves the folder* (D21).

#### 17.12.8 What this does not do

- It adds no plugin, slot or command, and changes no tool's behaviour; part B uses the
  runner's resume as `smc run --resume` does.
- It does not resume a stage other than `scan` from the page (the rows of Results keep
  their checkpoint reason), and does not retry or skip a tool.
- It does not judge `Left` across wells (D23), does not open a folder from the page,
  and does not change the expert view's cards (UTC).

**Not verified (for the owner)**: the page read by a newcomer once more (#475's last
criterion); the layout on the stand PC's screen and over RDP; a STOP at the Ti2-E on a
stand whose profile says `stop_refused_by`; *Measure the time* at the Ti2-E with PFS.

#### 17.12.9 Small page points from the Ti2-E session 5 rehearsal (#514, 2026-11-16)

Five points found by the hardware-session prep on the demo stands. Additive: nothing above
is renamed or removed, and D23's "what stays" is answered for one case (the first point).

- **D24 *Left* is not a number while the plan has no timing.**
  `scan_progress_lines(done, total, clock, *, running, timing_known=True)`: with
  `timing_known` false and the scan running with fields left, the last line is
  `Left: not known (no timing measured yet)` (`LEFT_NOT_KNOWN_NO_TIMING`), whatever the
  clock holds. The page passes `plan is not None and plan.estimate_s is not None`. The
  pace of the fields inside a well says nothing of the stage's travel between two wells
  (the rehearsal read `Left about 1 s` for the 8 s that travel took, at field 9 of 18), a
  plan with no timing has no figure for that travel either, and the Wells screen already
  says `Time: not known` for it: the two screens agree. With a timing the line is §17.10.3's
  (the pace between the first report and the latest): D23's question, whether a pace per
  well is worth it, stays open for a plan that has one.
- **D25 The STOP note names the segments.** `PageStatus` gains `stop_segments_um:
  tuple[tuple[str, float], ...] = ()` (last field): `(role, segment_um)` for each role of
  `stop_refused_by` whose key is set (`xy_stage` with `max_segment_um`, `focus` with
  `max_z_segment_um`), in the profile's order. **The strip's words below are replaced by
  §17.12.12 D38** (the strip says that a move is cut, and the note after a STOP and the Scan
  lead say where and by how much); the field, the order and the unsegmented text stand.
  `stop_refused_note(roles, segments_um)`
  (`plate_page.py`) is the strip's words: with no role cut they are as they were (`a move
  under way runs to its target`); a cut role says `an xy_stage move ends at the end of its
  current segment (sent in segments of at most 500 µm)` (`a focus move …` for focus; the
  size is the profile's, `:g`), clauses joined by `; `, and `; any other move under way
  runs to its target` when a refused role is not cut. As the CLI's `!` line has said since
  #507. The Scan lead's `A move already sent finishes first on this stand.` stayed in this
  point, since the segment sent finishes first; §17.12.10 (#509) adds the cut to it.
- **D26 The drive line takes its height.** `drive_text` is an outcome line like
  `run_text` (`visible` always, `min_height = _RUN_LINE_PX`) and its text is the toggle's:
  `DRIVE: the next click on a well moves the stage there` while Drive is armed, empty
  otherwise. A line that appeared with the toggle moved the map down by one line under a
  click aimed before arming (the header is one line taller in every state; D15's budget is
  measured again, below). A click in drive mode that falls on no well spends Drive as
  before and says so on the same line: `No well was under that click, so nothing moved.
  Drive is off again.` (`DRIVE_MISSED`); the next toggle replaces the text, and so does the
  next tap in select mode. A refusal (a click on a well that `goto` refuses) stays the
  message's. A select-mode click on no well says nothing.
- **D27 One zone on the expert view's note.** D20 stands: the guided screens say local time
  to the minute (no zone: the person at the PC reads it as theirs), the expert view's cards
  say UTC. `replace_note` (§11.4, §12.7), which sits in the expert view under a tool's
  *Run* beside the card's `done <time> UTC`, said the registration's start in local time
  with no zone: it now says UTC to the minute, with the word: `Run replaces the plate
  registered 2026-11-03 14:20 UTC (seed, 1 well). …`. The fallback for a start UTC cannot
  hold is the record's ISO text, as before.
- **D28 Cosmetic.** The segment log line (`safety.py`) writes a target to hundredths of a
  µm (`segment 1 of 3 to -83.33 µm`); the diagnosis of a segment that did not land keeps
  the full values, since it compares a reading with a tolerance. The offsets preview
  (`smc objective offset --from-run-doc`, and the Plate screen's card) rounds a shift to
  hundredths **before** `+ 0.0` removes a `-0.0`: `-0.001` printed `(-0.00, -0.00)`.

**Header budget, measured again** (`/ui-check`, 1280 x 800, 2026-11-16, Chromium, Panel
1.10.0, every state): the header is **154 px** with its outcome line and drive line empty
(it was 137 px; `drive_text` has no vertical margin, so it costs the 17 px of its text:
with Panel's default margins the line took 27 px and the header 164). D15's budget holds in
every state with one outcome line: the drive bar is at y 758 to 789 of 800 (it was 741 to
772), the title and the first action are inside the 620 px page on the Stand screen (first
action y 302 to 333) and the Plate screen (y 462 to 494), and `_STEP_PANEL_MAX_HEIGHT` is
`calc(100vh - 157px)`. The one state that leaves the budget is `turned`, whose outcome wraps
to two lines (header 171 px): the *Drive* toggle is at y 775 to 806, 6 px below the page
(it was inside, by 11 px). D15 already says that a long outcome makes the header taller; the
Report says it.

#### 17.12.10 The Scan lead names the segments (#509, 2026-11-16)

Fixed by #509's plan. #507 taught the CLI's `!` line, its Ctrl-C line and the emergency
stop that a move on a stand whose profile cuts it into segments ends with its current
segment (m2 §11.12 D5); D25 above taught the strip. The Scan lead still says only `A move
already sent finishes first on this stand.`, so on the Ti2-E, the one stand with the keys,
the page and the CLI describe STOP differently. D25 left it, because the segment sent does
finish first; the sentence is true and errs on the safe side, but it says that the *move*
finishes, and a 9 mm step between two wells does not (it ends after the segment under way,
5000 µm at most). #509 asks that the lead say what the strip says. **This reverses D25's
last sentence** (the choice for the owner to overrule: close #509 on D25's reason instead).

**What was measured** (2026-11-16, `main` at `1058638`, throwaway script, not committed):
`_stop_segments_um(Profile.load("profiles/nikon-ti2.toml").safety)` is `(("xy_stage",
5000.0), ("focus", 100.0))`, the profile's order, so the lead needs no new field and no new
read. The lead of a 72-field plan at the Ti2-E is 121 characters today and 209 with the
clause below. The step panel is 400 px wide (`STEP_PANEL_WIDTH_PX`) and the text is
about 7.2 px a character (#326's figure, from `/ui-check`'s PNGs), so the lead goes from three
lines to four: an estimate from those two numbers, not a browser measure. The build
measures it and says so in its Report.

- **D29 The words.** On a stand with `stop_refused` and a non-empty `stop_segments_um`
  the lead's second sentence is `A move already sent finishes first on this stand; a long
  one ends at the end of its current segment (at most 5000 µm in XY, 100 µm in Z).` Each pair of
  `stop_segments_um`, in the order it comes, gives `<size:g> µm in <axis>`, the axis being
  `XY` for `xy_stage` and `Z` for `focus`; the pairs are joined by `, `; a role that is not
  one of the two is skipped, and when none is left the sentence is today's. One role cut
  says `(at most 5000 µm in XY)`: a Z move of a stand that refuses it and does not cut it
  is still the first half's. The sentence is the same with a plan and without (the
  addition goes to `stop`, as today's), and a stand with no refusal (`stop_refused` false)
  gets none, whatever `stop_segments_um` holds (the controller already drops a key on a
  role that is not refused, D25).
  - Why the first half stays: a move no longer than a segment is one segment and still
    finishes first, and every stand without the keys keeps its text, pinned.
  - Why `XY` and `Z`, not `xy_stage` and `focus`: the strip is the engineer's line (it
    names the roles the profile names); the lead is read at the Scan step by the operator,
    whose status line says `XY (…) µm | Z … µm`. The size is the profile's, never typed
    here, in `:g` as the strip and the CLI write it.
  - Not chosen: *the strip's clause again* (`an xy_stage move ends at the end of its current
    segment (sent in segments of at most 5000 µm)`, and a focus one): 183 characters
    on top of today's 121, in a 400 px panel. *Dropping the first
    half on a stand whose refused roles are all cut*: a move within a segment still runs to
    its target, and the sentence stays true on every stand that has the key.
- **The interface.** `smc/ui/guide.py` (pure): `STOP_SEGMENT_AXES: Mapping[str, str] =
  {"xy_stage": "XY", "focus": "Z"}`, `stop_segments_clause(segments_um: Sequence[tuple[str,
  float]]) -> str` (the text between `on this stand` and the full stop, `""` when no role is
  left), and `scan_lead(plan, *, stop_refused, stop_segments_um=())` as §17.10.2 says. The
  view passes `status.stop_segments_um` (`()` while there is no status). No new
  `PageStatus` field, no new read of the profile or of a device (FM-239); the lead is drawn
  from the status as before, with the stand open or closed.
- **Tests and failure modes.** `tests/unit/test_ui_guide.py` pins the clause (one role, two,
  `:g`, an unknown role, none) and `scan_lead` with and without segments, with and without
  a plan, and with segments but no refusal; today's two pins of the unsegmented lead stay
  as they are. `tests/unit/test_plate_page_wells_scan_view.py` drives the view over a
  profile with the keys and over one without. FM-117 (a text says what the stop does, per
  stand, never more), FM-139 (plain text), FM-239 (nothing is read for it). The new entry
  of the build, named by its text: *a page text that restates a layer's rule goes stale
  when the layer refines the rule* (#507 refined the CLI, the errors and `close()`; the
  strip followed in #527, the lead in #509).
- **Not here.** The strip (D25), the CLI, `Microscope.stop()` and the errors; the Plate
  and Stand screens; the strip's three lines on the Ti2-E's profile (#529).

#### 17.12.11 Leftovers of #470: a single run and a stopped scan, the chain's name, the page's keys (#499, 2026-11-16)

Fixed by #499's plan, from the two reviews of #496 and its develop Reports. None of it is a
defect on the default path (STOP, *Resume*, *Continue the scan*): each point is a place where
the page says less than it knows, or goes wrong one step off that path. Additive: nothing above
is renamed or removed, D14's rule and D18's chain keep their tools, and the points that need no
decision (the last bullet of the decisions) are built as the issue lists them.

**What was measured** (2026-11-16, `main` at `909db32`, throwaway probes on the `demo`
profile over `FakeCore`, with the tests' stub scan, which saves a checkpoint after field 4 of 12
and is STOPped at field 5; not committed):

- **One click on *Lay out the fields* with that scan stopped** took `reachable_checkpoint("scan")`
  from `stopped` to `None` and `scan_end.resumable` from true to false. The Scan screen still said
  `Stopped by STOP at field 5 of 12.`, with *Start the scan* enabled and no word of the checkpoint
  that was gone.
- **After a layout the page itself ran** (the plan's record then reads `{'plate': <attempt>,
  'camera-calibration': None, 'timings': None}`), a lone `timing` run made `scan-plan` and `scan`
  stale: `plan` was unusable and `resumable` false, from the expert view's *Run*. A
  `camera-calibration` run does the same (an optional read that was absent and now has a provider),
  and so does a run of any provider of `plate`. The slots `scan` reads, through the plugins'
  `reads` and `reads_optional` and the providers' own, are `scan-plan`, `plate`,
  `camera-calibration` and `timings`; the tools that feed it are `scan-plan`, `timing`,
  `camera-calibration`, `plate-registration`, `plate-walls`, `plate-finding` and
  `plate-orientation`. `_chain_drops_a_checkpoint` follows the first level only.
- ***Measure the time* on a page served with `--dry-run`**: `blocked["timing"]` is `None`, and a
  click that arrives (FM-169) ran `timing`, whose own refusal is a **failed record**
  (`PluginRunError: timing: a dry run cannot time the stand ...`, written over any usable
  `timings`). The strip said `Run all that are left: Timing failed: timing: a dry run cannot
  time the stand ...; not run: Field layout`: the label is `RUN_ALL_LABEL` for every chain.
- **A terminal's `scan` record** (`failed`, `OSError: disk full`, another attempt) written over
  the stopped one: `scan_end` read `kind='stopped', done=5, total=12, text='OSError: disk full'`.
  `_reported` and `_stopped_activity` are keyed by the tool's name, so the page said `Stopped by
  STOP at field 5 of 12.` for a disk that was full.
- **The Scan screen's *Command* disclosure**: after a redraw while a continued scan runs it says
  `smc run scan ...` with no `--resume` (no scan end stands while the record is `running`). The
  leftover's wording holds only between the click and the next redraw, which the tick does not
  make (it reads the run document).
- **`Microscope` has no `halted`.** `Executor.halted` is private to it; the issue's "the facade's
  `halted`" is `state().halted`. `_halted()` runs after `_refuse_if_busy()`, so no activity holds
  the camera, and `state()` costs 0.4 ms idle (FM-239).

**Decisions** (the first is for the owner to overrule):

- **D30 A single run of a tool that feeds a stopped scan says so before the click; it is not
  refused.** The question was *refuse or warn*. A chain runs tools the operator did not name, so
  FM-236 refuses it. A single run names its tool, and *Lay out the fields* is the one way the
  operator changes the plan after a STOP: a refusal would leave *Start again* as the only way to
  give the checkpoint up, and it runs the scan with the plan the operator wants to change. A way
  to give a checkpoint up without running the scan does not exist (it is not designed here), so
  the page **warns where the click is**:
  - `PlateView.checkpoint_notes: Mapping[str, str]` (last field): for each registered tool whose
    slot a stage with a reachable checkpoint reads, through the closure below, and that is not
    that stage, the note of the first such stage in the registry's order (`CHECKPOINT_NOTE_SCAN`
    for `scan`, else `CHECKPOINT_NOTE`, §17.12.11's texts). Empty with no such checkpoint, and
    for a stage whose checkpoint `reachable_checkpoint` does not find. Built in `view()`, the
    same rules as `_chain_drops_a_checkpoint` (profile, dry run, stale).
  - It is drawn under *Lay out the fields* (the `layout_wait` text, after the stand, the plate,
    the registration, the selection and the busy note: a wait comes first), and under the
    expert view's *Run* of each tool in the map (`tool_notes`, on the line after the reason and
    the replace note). *Calibrate the camera* and *Register the plate* run feeders as well and
    keep their words: the same defect one click from the Stand and Plate screens, and a note
    under each would teach the operator to read none (§11.4's reason).
  - **The closure** is one rule for the chain's refusal and the notes: a stage's slots are its
    plugin's `reads` and `reads_optional`, then those of every plugin that provides one of them,
    and so on (a visited set; `RunDocument.is_stale` is transitive by the records' own reads, the
    plugins' declared ones are what the page can know before a run). `_chain_drops_a_checkpoint`
    uses it, so that a chain of `timing` alone is refused for a stopped scan (§17.12.11's
    first measure); its reason is as it was.
  - The run itself is unchanged: a click on a tool with a note runs it. FM-236's last sentence
    becomes *a single tool's own Run is the operator's deliberate choice, is not refused, and
    says what it puts out of date before the click*.
- **D31 A chain names itself.** `run_chain(plugins, params, *, label: str = RUN_ALL_LABEL)`; the
  label opens every outcome of the chain (each `RUN_ALL_LABEL` prefix of `run_chain`,
  `_run_chain`'s bug line and `_chain_outcome`) and is kept in
  `ChainStatus.label` (last field, default `RUN_ALL_LABEL`), so that a second tab draws the same
  (FM-151). *Measure the time* passes `MEASURE_THE_TIME`: `Measure the time: done in 8.0 s
  (Timing, Field layout)`. §17.12.4's rule *the Wells screen draws the chain's line when the
  chain's first tool is `timing`* becomes **the chain's label names the screen**: Wells draws
  `chain_line` when the label is `MEASURE_THE_TIME`, Results when it is `RUN_ALL_LABEL`, and a
  chain with another label is drawn on neither (whoever adds a chain button names its screen
  in `_draw_chain_line`). A chain whose first tool was not `timing` (`timing` already `ok`) is
  drawn on Wells now.
- **D32 A chain says what its tools assumed.** `ChainEnd.assumed: tuple[str, ...] = ()` (last
  field) holds the card's `assumed` lines of a tool that ended `done` (the same flat, bounded,
  plain-text lines the single run's tail is made of), and `()` for any other end; `_Ended`
  carries them. The strip's all-done outcome ends as a single run's does (`; assumed: <first
  line> (+n more, on the card)`), the first line being that of the first tool that has any and
  `n` the lines left over all the chain's tools. The chain's line ends `Done: Timing, Field
  layout. Assumed: <the same first line>.`, with no count: the guided screens have no card
  (§17.12.1's finding on a row's `(+2 more, on the card)`). A chain that stopped or failed says
  nothing of assumed lines. `timing` puts its autofocus statement first (m3 §12, #513), so that
  *Measure the time* says on the Wells screen that PFS was left off (FM-165).
- **D33 `timing` is refused on a dry-run page by the controller.** `_timing_refusal()` returns
  `MEASURE_NOT_IN_A_DRY_RUN` while the page is a dry run, in `_prepare` (after `plate-walls`'
  refusal, before the parameters, nothing written: `Timing: A dry run cannot time ...`) and in
  `_blocked` (so that the expert view's *Run* waits with it too: its refusal was a `failed`
  record that replaced a usable `timings`, §11.4). The view's `_draw_measure_time` takes the
  reason from `blocked`; its own `status.dry_run` branch goes (one source, FM-169, FM-182).
- **D34 The page's account of how a scan ended belongs to the record's attempt.** `PlatePage`
  keeps, under `_lock`, the `attempt` of each plugin's record as its latest activity left it
  (`_attempts`): read from the run document **outside** the lock when `run_plugin` returns or
  raises (an unreadable document keeps none: nothing is raised, FM-98), dropped with
  `_reported` and `_stopped_activity` at the start of an activity or a chain's tool. `_scan_end`
  uses the kept count and the STOP flag only when the kept attempt is the scan record's
  `attempt`; otherwise `done` and `total` are `None` and `kind` is the record's (`stopped` for a
  `stopped` record, else `failed`): a terminal's later run says its own end, as a new page does.
- **D35 *Start again* ignores a second click within a second of the first.** A double-click
  delivers both clicks, and the second confirms. `SCAN_AGAIN_MIN_AGE_S = 1.0` (`plate_page.py`):
  the arm records when the first click armed (the view's `_clock`, `time.monotonic`, so that a
  test moves it), and a click younger than that is dropped: nothing runs, the arm stays and the
  confirm line stays. A deliberate second click follows the reading of the confirm line, which
  takes longer. No label change: the confirm line appears on the same click, beside the button.
- **Points that need no decision**, built as the issue lists them: `planned` (`_prepare`) counts
  the plan's fields whose well is in `plan.wells`, since `wells_to_scan` drops the others and
  `_on_progress` adds `planned - total` back to a resumed scan's counts, so an edited run
  document with a field of a well outside `plan.wells` no longer offsets them; `_halted()` keeps
  `state()` and says why in its docstring (the measure above; a facade property would be a
  public accessor in `smc.hardware` for 0.4 ms at an idle click); `_draw_scan_command`'s
  docstring says that the command is the one of the last redraw and a test pins the measure.

```python
#: smc/ui/guide.py
CHECKPOINT_NOTE_SCAN = (
    "This puts the {status} scan out of date: Continue the scan will not be offered "
    "any more, and Start the scan takes it from the first field."
)
CHECKPOINT_NOTE = (
    "This puts the {status} {stage} out of date: smc run {stage} --resume cannot "
    "continue it afterwards."
)
CHAIN_ASSUMED = "Assumed: {line}"
```

`{status}` is `stopped` or `failed`, `{stage}` the plugin's name (the command's). The functions are
`guide.checkpoint_note(stage: str, status: str) -> str` (pure) and the change of `chain_line`
(same signature; the `Assumed:` sentence ends the all-done line).

- **Tests and failure modes.** `tests/unit/test_plate_page_run_chain.py` (the chain's label, the
  refusals' words, `timing` on a dry run, the closure), `test_plate_page_wells_scan_view.py` (the
  line's screen, the note under *Lay out the fields* and the expert *Run*, the assumed sentence,
  *Start again*'s age, the command), `test_plate_page_scan_status.py` (the attempt's key, the
  resumed counts) and `test_ui_guide.py` (`checkpoint_note`, `chain_line`). FM-169 (D33's refusal
  is the controller's), FM-172 and FM-236 (the closure; a single run's note), FM-165 (D32), FM-151
  (the label is in the status), FM-139 (every text from a plugin is plain), FM-98 (D34 keeps
  text), FM-64 (a STOP in a move is still `failed`: the words are D34's), FM-44 (D35's tests move
  a clock and never sleep), FM-239 (`_halted`). FM-236's last sentence is amended (D30). **New
  entries**, named by their text: *a page's account of a record kept under the tool's name
  outlives the record* (D34); *a confirm that a double-click answers* (D35).
- **`/ui-check`.** The states are unchanged, and `ui_snap.py` is not edited: a dry-run scan ends
  in 0.03 s, before a STOP can land (§17.12.4). The Wells screen's note and the Results chain
  line with an assumed sentence are measured in a one-off session on `demo-sample` served
  without `--dry-run` (STOP in a scan, *Resume*, the Wells screen at 1280 x 800), cited in the
  Report and not committed.
- **Not here.** A way to give a checkpoint up without running the scan; notes under *Calibrate
  the camera* and *Register the plate* (above); `Left` per well (D23); the strip's three lines
  on the Ti2-E's profile (#529).

#### 17.12.12 Leftovers of the session-5 fixes: a stop's call names, the strip's STOP line, the lock notes while halted, the card's cap on assumed lines (#592, 2026-11-23)

Fixed by #592's plan, from the Reports of #578, #582, #588 and #589 and the lane notes of
2026-11-18. None of it blocks a session. Of the issue's five items, items 1 to 3 are decided
here; item 4 (a profile default for *Plate lies*) is the owner's, on #613, and item 5
(`camera-calibration`'s reason) is a feature of its own, #614. **Merging this section decides
it.** Where a decision below is one the owner may prefer otherwise, it says what the
alternative costs.

**What was measured** (2026-11-23, `main` at `c271baf`, Python 3.13 and, for the walk, 3.10;
throwaway scripts, not committed; Chromium 1280 x 800, Panel 1.10.0):

- A walk of the syntax tree of `src/smc` (without `ui/` and `cli.py`) over the string literals
  that are not docstrings, an f-string with each formatted value written `it`, finds **11** that
  name `stop()`, `resume()` or `wait()`, all in `src/smc/hardware` (the walk gives the same
  literals under Python 3.10 and 3.13). `page_words` (D20, FM-254) says 3 of them in the
  page's words: the halted error's and the emergency stop's two endings. **8 reach the page as
  the layer wrote them**, through the same `page_words` that does not know them (`_one_line`,
  the cards' errors, the Scan screen's text), so into every outcome line, note and card error:
  - `MotionInProgressError`: ``wait for it (`wait()`) or stop it (`stop()`), or, if it never
    settles, check the stand and call `resume()` `` (for several devices the layer reads
    ``wait for them (`wait()`) or stop them (`stop()`), or, if them never settles, …``), then
    the error's detail in brackets;
  - `Executor.wait`'s `DeviceTimeoutError`: ``… is still busy after 0.05 s; `wait()` stops
    nothing, so it may still be moving. Stop it (`stop()`) if it should not be, or wait
    longer.``;
  - a device that cannot be stopped from smc, the line inside `the stop failed: …`:
    ``… cannot be stopped from smc; wait for it, or check the stand and call `resume()` ``;
  - five autofocus texts of `mm.py` that end `it may still move Z: stop() and check the
    stand, then resume()`.
  The same walk finds other call names that are **not** this section's: the autofocus's
  `engage()`, `disengage()`, `focus_by_um()`, `offset_by_native()` and DF2's
  `learn_reference()`, `stabilize_now()` (*Not here*).
- The *Resume* button is `visible = status.halted`. STOP is always on the page and, pressed
  with nothing running, ends halted (`PlatePage.stop()`, then `status().halted` is True). So
  *STOP, check the stand, then Resume* is a sequence the page can always follow; *Resume* alone
  is not, while nothing is halted. `Executor.resume()` also **drops every tracked motion**: a
  *Resume* offered to a stand that is not halted, with a motion still tracked, would let the
  next action run over a stage that may still be moving, which is the case the layer's guard
  exists for.
- The strip's note on the Ti2-E's three safety keys (`stop_refused_by`, `max_segment_um` 5000,
  `max_z_segment_um` 100) is **296 characters**; the note after a STOP that three devices
  refuse, 334; the clause the Scan lead and that note share (`stop_segments_clause`), 88.
  Served in dry run on a copy of `demo-sample.toml` with those three keys, #529's recipe: the
  strip's box is **985 px** wide, and the strip wraps to three lines with the current note
  (arming *Drive* moves the page up by 9 px, *Refresh* at y 179.0 then 170.0, the *Drive*
  toggle's bottom at y 809 of 800: #529's symptoms, reproduced). With the note shortened to
  191 characters (the Scan lead's clause in place of the strip's own, sizes kept, a strip of
  292 characters) it is **still three lines**, the same y. With 169 characters (a strip of
  270) it is two lines, nothing moves and the bottom is at 792, but it fills the two lines
  (a 292-character strip does not fit) and the Ti2-E's own values (XY, Z, objective, autofocus,
  light) are about ten characters longer than the demo's. With the note of D38 (the strip says
  *that* a move is cut, without the sizes; a strip of 241 characters) it is **two lines**,
  nothing moves when *Drive* is armed (*Refresh* at y 161.8 before and after) and the toggle's
  bottom is at **792**, with about twenty characters to spare on the Ti2-E's values.
- After *Measure the time* on the declared fake stand (§20.1) the status's chain is the chain
  (`label` `Measure the time`), `autofocus_locked` is `False` and the Wells note is drawn.
  After a **Snap** the chain is `None` (every activity starts with `_chain = None`) and the note
  is gone while `autofocus_locked` is still `False`. After a **STOP**, `halted` is True,
  `autofocus_locked` is `False` and `scan_lock_note("required", …)` still returns D3's text,
  which advises *Autofocus on*, a click the halt refuses.
- `scan-plan`'s `assumed` at its longest, counted from the code (not run): the frame's one
  line, the camera basis's three, the timings' five (each with its `timings: ` prefix) and the
  estimate's two, **11**. Session 5's run documents carry one or two (they predate #549's two
  `estimate:` lines). The card keeps 8 and a `… <n> more` entry, so a plan that reaches 9
  loses its last `estimate:` line behind `… 1 more` (the review of #588 reproduced it with
  seven earlier lines).

**What the page shows of a stop** (the contract that §17.12 D20 and #544 leave to the code,
and the one #592's acceptance asks for; every text is the page's, and the command line keeps
the layer's own):

| What happened | Where | The page says |
| --- | --- | --- |
| STOP, taken | the stop note under the outcome (`run_text`) | `[<Tool> told to stop; ]stopped: the stand is halted (Resume clears the halt)` |
| STOP with nothing connected | the same | `[<Tool> told to stop; ]the stand is not connected: nothing to stop` |
| STOP, refused as the profile declares | the same | `[prefix]the stand is halted (Resume clears the halt) and the autofocus (<label>) is switched off. <devices> refuse a stop on this stand: a move already sent finishes first[; a long one ends at the end of its current segment (at most <size> µm in XY, <size> µm in Z)]. Use the stand's own controls to stop a move that must not finish.` (§17.12 D25's fields; #544) |
| STOP, failed (a device would not take it, not declared) | the same | `[prefix]the stop failed: <the facade's text, in the page's words>`, ending `then press Resume` (D36 for the per-device clause) |
| the stand refuses a stop, always | the strip | `STOP is refused by <roles> on this stand: a move under way runs to its target[, or to the end of its segment if cut]` (D38) |
| an action while halted | its outcome | `… press Resume to continue` (D20) |
| an action refused because a motion is still tracked | its outcome | `` `<name>` is still moving; wait for it or press STOP; if it never settles, press STOP, check the stand, then press Resume `` (`are`, `them` and `they` for several; D36) |
| the Scan screen on a stand that refuses | the lead (D29) | `A move already sent finishes first on this stand[; a long one ends … (at most … µm in XY, … µm in Z)].` |

**Decisions**

- **D36 The stop family's call names are said as the page's buttons.** The layer's advice
  is "wait, or stop, or if it never settles check the stand and resume"; the page's words for
  its calls are *STOP* and *Resume*, and a *Resume* is on the page only after a STOP. So
  `page_words` (`guide.py`) says each of the eight texts above as the sequence the page can
  follow, and the layer's texts do not change (the CLI keeps them). Its table
  `_LAYER_PHRASES` is the three entries it has and five new ones, each written whole as the
  layer writes it (the plural's `if them never settles` included) and said as the page does:

  ```python
  _LAYER_PHRASES = (
      (" (`Microscope.stop()`)", ""),
      ("call `resume()` to continue", "press Resume to continue"),
      ("then call `resume()`", "then press Resume"),
      (
          "wait for it (`wait()`) or stop it (`stop()`), or, if it never settles, check the stand and call `resume()`",
          "wait for it or press STOP; if it never settles, press STOP, check the stand, then press Resume",
      ),
      (
          "wait for them (`wait()`) or stop them (`stop()`), or, if them never settles, check the stand and call `resume()`",
          "wait for them or press STOP; if they never settle, press STOP, check the stand, then press Resume",
      ),
      (
          "`wait()` stops nothing, so it may still be moving. Stop it (`stop()`) if it should not be, or wait longer.",
          "the wait stops nothing, so it may still be moving. Press STOP if it should not be, or wait longer.",
      ),
      ("check the stand and call `resume()`", "check the stand and press Resume"),
      (
          "stop() and check the stand, then resume()",
          "press STOP and check the stand, then press Resume",
      ),
  )
  ```

  The order matters: the two motion-error phrases contain ``check the stand and call
  `resume()` ``, so they come before it (measured on the real errors; the existing three
  entries stay first, and none of the new phrases contains one of them). Why a sequence and not a
  *Resume* button that shows while a motion is tracked: see the measure above (`resume()`
  drops the tracked motions, so offered unhalted it invites the unsafe order). Why not a
  sentence built from `error.moving`: a stored `record.error` is text only, and the cards and
  the Calibrations list read it. **Owner's alternative**: show *Resume* whenever
  `status.moving` is not empty; it costs a button state and the unsafe order above.
- **D37 A walk keeps the table complete.** `tests/unit/test_ui_guide.py` walks the syntax tree
  of `src/smc` (without `ui/` and `cli.py`) exactly as the measure above does, and asserts that
  after `page_words` no literal that names `stop()`, `resume()` or `wait()` still does
  (`\b(?:stop|resume|wait)\(\)`). A layer that words a new advice with a call fails there
  until the table says it. The test also asserts that the walk **finds** the families it
  guards (a sentinel literal for the motion error, the busy timeout, the device that cannot be
  stopped and the autofocus), so that moving a text in the source cannot make the walk empty
  and the test vacuous (FM-45). The tuple of call names the walk looks for is a constant:
  extending the page's words to the autofocus's calls adds names and table entries, nothing
  else.
- **D38 The strip says that a move is cut; the note after a STOP and the lead say where.**
  The strip's permanent line was 296 characters on the Ti2-E and wrapped to three lines. Its
  new text for a stand where a refused role is cut (`stop_segments_um` holds a pair whose role
  is in `stop_refused` and in `STOP_SEGMENT_AXES`) is
  `STOP is refused by <roles> on this stand: a move under way runs to its target, or to the
  end of its segment if cut`, and the unsegmented text is unchanged
  (`... a move under way runs to its target`, pinned since #514). The sizes leave the strip:
  they are in the note a STOP gives and in the Scan lead (D29), both from the profile through
  `stop_segments_clause`, so that no text of the page types a size. `stop_refused_note(roles,
  segments_um)` keeps its signature (`segments_um` now says whether a refused role is cut)
  and loses `_SEGMENTED_MOVE_NAMES`. The owner's remark on #589 is answered this way round
  because the strip is always on screen and in the header's height budget (D15), while the
  note appears when a STOP has been pressed and is the text that says what to do next. **Not
  chosen**: the lead's clause in the strip, sizes kept (a strip of 292 characters, measured:
  still three lines), and a 169-character note (a strip of 270: two lines, and the Ti2-E's
  values add about ten). **#529 is the same line**: this decision is its first of the two remedies; the build measures the header on the
  Ti2-E's keys as #529 describes and says whether #529's two symptoms are gone, which closes
  #529 or narrows it.
- **D39 The Wells note leaves with the chain's line.** D2 hangs the note on the chain
  `Measure the time` has ended, and every activity (a jog, a light, a Snap) starts with
  `_chain = None`, so the note goes with the line, measured above. It stays so. The Scan
  screen's note (D3) says the same thing where the consequence is, before the scan, whatever the
  operator did since, and the strip says `autofocus off` all along. A note that outlived its
  chain would need a memory of *Measure the time ran since this Connect* with its own resets
  (a Connect, a Disconnect, a second *Measure the time*, a STOP, a lock read), for a line the
  operator reads once, and FM-155 says to read the stand and not the page's own flags.
  **Owner's alternative**: that memory, one boolean in the controller, cleared by those five
  events; it costs a test for each reset.
- **D40 The lock notes say nothing while the stand is halted.** After a STOP the autofocus
  reads off (the stop switches it off first) and the stand is halted, so both notes would say
  *press Autofocus on*, a click that the halt refuses (its outcome reads `… press Resume to
  continue`, D20). FM-252's rule applies: where the advice is wrong in a state, the note stays
  silent in it, and the page already says what comes first (`HALTED` in the strip, *Resume*
  on the page, `SCAN_HALTED` over the checkpoint's buttons). So `relock_note` and
  `scan_lock_note` take `halted: bool`, keyword-only **with no default** (a caller decides),
  and say `""` when it is true; the view passes `status.halted`. After *Resume* the next tick
  draws them again from the same read. No note names *Resume*: the item's second half is
  answered by silence, not by a longer text. **Owner's alternative**: a clause *press Resume
  first* in each text while halted; it costs two texts and their pins.
- **D41 The card keeps 12 assumed lines.** The cap on `assumed` is its own constant,
  `_CARD_ASSUMED_LINES = 12` (`controller.py`), no longer `_CARD_LINES` (8, which stays for
  `lines`). 11 is the longest list of the one plugin whose lists were counted (`scan-plan`'s,
  above; the other built-ins were not), and 12 is one more. The bound is still a bound (FM-140:
  2000 assumptions give 12 lines and `… 1988 more`, at most about 7.3 kB for the assumed lines
  at the 600-character cut, and the worst card about 9.4 kB where §2.4 said 7 kB). The
  estimate's two `estimate:` lines stay **last**, as m3 §7.4 D5 orders them (the CLI prints them in that order
  and the frame's line first is what the rest rests on); a test builds `scan-plan`'s longest
  list and asserts none of it is cut. Not chosen: moving the `estimate:` lines first in the
  plugin (it changes the CLI and D5 for a card's sake), a cut from the middle (a card that
  knows the prefix `estimate:`), and leaving the cap (the caveat on the figure the Wells screen
  shows would be the line that disappears). The notes of a calibration read for
  `objective-offsets` (`CalibrationRead`, the Plate screen's list) keep `_CARD_LINES`: they are
  not a card.
- **D42 `/ui-check` reads the time line: the state `wells-timed`.** `ui_snap.py` gains the
  state, after `wells-laid-out` and before `scanned` (`GUIDED_STATES = ("wells-laid-out",
  "wells-timed", "scanned")`, 13 states). Its action: a real `smc run timing --param repeats=1`
  beside the dry-run page (`Stand.run_chain([Step("timing", (("repeats", "1"),))])`, on the
  simulated stage as the chain's steps are: `timing` refuses a dry run, so it cannot be a click
  of the page), *Refresh* in the map's header row (the page reads the run document again), *Lay
  out the fields* again (the plan reads `timings` optionally, so the old plan is out of date),
  and a wait for the known block's `Time:` line to read a duration (`Time: about`, never a
  delay, FM-162). It then reads that line for the three values of the scan's `autofocus` field,
  the default `if-engaged` (the field left empty), `off` and `required` (typed, Enter, a wait
  for the line to change), and puts the field back before the photograph. `summary.txt` says
  `time (autofocus default): …`, `time (autofocus off): …` and `time (autofocus required): …`.
  Reached on `demo-sample` only, with or without `--no-results` (it needs no result of the
  chain); on `demo`: `not reached: the demo has no sample to register from`. A `timing` step
  that fails is named as every chain failure is. The one-off session #588 ran for these three
  lines is what this state repeats: `Time: about 14 s, with the autofocus locked again in each
  well; about 13 s if it is off at the start`, `… about 13 s, with the autofocus not used`,
  `… about 14 s, with the autofocus locked again in each well` on the demo.

**The interface.** `smc/ui/guide.py` (pure): `page_words` and `_LAYER_PHRASES` (D36),
`relock_note(..., halted)` and `scan_lock_note(..., halted)` (D40, §20.3). `smc/ui/plate_page.py`:
`stop_refused_note` (D38), `_draw_chain_line` and `_scan_lock_note` pass `status.halted`.
`smc/ui/controller.py`: `_CARD_ASSUMED_LINES` and the cut of `assumed` in `_card` (D41). No new
`PageStatus` field, no new read of the stand (FM-178, FM-239). `scripts/dev/ui_snap.py`,
`.claude/skills/ui-check/SKILL.md`, `docs/ui/plate-page.md` (D42, D38, D36, D41). No change in
`smc.hardware`.

**Tests and failure modes.**

- `tests/unit/test_ui_guide.py`: `page_words` over the real errors, each built from the layer
  (`MotionInProgressError` for one, two and with a detail; `Executor.wait` on a motion that
  stays busy; `Executor.stop` on a motion that cannot be stopped; the autofocus texts are held
  by D37's walk), the whole page text asserted (FM-45) and no backtick call left; D37's walk and
  its sentinels; `relock_note` and `scan_lock_note` with `halted`.
- `tests/unit/test_plate_page.py::test_the_stop_note_says_where_a_segmented_move_ends` is
  rewritten for D38 (the four shapes and the closed stand), the unsegmented text pinned
  unedited.
- `tests/unit/test_plate_page_stop_words.py`: a scan that ends on the layer's real
  `MotionInProgressError` says the page's words and no call (the helper that asserts no call
  names `stop()` and `wait()` too).
- `tests/unit/test_plate_page_relock.py` (or the view tests of the Wells and Scan screens): the
  panes empty while halted by a STOP and drawn again after *Resume*; the Wells note gone after a
  Snap (D39, pinned).
- `tests/unit/test_plate_page_controller.py`: the assumed cap (12 shown whole, 13 cut to 12 and
  a count; the 2000-assumption bound), and `scan-plan`'s longest list through `_card`.
- `tests/test_dev_ui_snap.py`: the state's place, its reach on both stands, its steps and the
  three `time (…)` facts, on the fake page the module already uses.
- **Failure modes**: FM-254 (extended: the stop family is done; its last sentence says what
  remains), FM-243 (the sizes are said by the two texts that read them from the profile through one
  function, and the strip no longer types them), FM-252 (a fourth state,
  halted, where the advice is wrong: silent), FM-205 (extended: a bound on a **count** of lines,
  held above the longest list a built-in writes), FM-155, FM-169 (the notes never disable a
  button), FM-139, FM-140, FM-117 (the strip says no more than the stop does), FM-162 (D42
  waits on text), FM-45. No new entry is planned; one found by the build's review is named by
  its text.
- **`/ui-check`.** D42 adds a state; the other twelve are unchanged. The strip on the Ti2-E's
  keys is not a state (the script serves `demo-sample` and `demo` only): the build measures it
  in a one-off session as #529 describes and cites it.

**Not here.** Items 4 and 5 (#613, #614). The other call names of the layer's texts, found by
D37's walk and not said by the page: the autofocus's (`engage()`, `disengage()`,
`focus_by_um()`, `offset_by_native()`; `mm.py` words a Z move refused while the autofocus is on
and not locked as `wait for the lock (engage()), or disengage() it to focus with Z`, read from
the code and not run) and DF2's (`learn_reference()`, `stabilize_now()`).
Each has a button or a plain name on the page (*Autofocus on*, *Autofocus off*, the Z jog), so
the same table can say them; they are a follow-up of their own, listed by the build's Report
from the walk, because each text's words are a choice (D37 makes the walk the way to find
them). A *Resume* that shows while a motion is tracked (D36's alternative), a memory behind
the Wells note (D39's), a *press Resume first* clause (D40's), and the strip's sizes (D38's)
are the owner's if the owner prefers them.

## 18. The page measures the offsets between objectives (#382)

Fixed by #382's plan (2026-11-14). M3 §20 (`objective-offsets`, #380) measures how far
each other objective's view of a registered plate is shifted from the objective the
plate was registered with, and `smc objective offset --from-run-doc` writes the result
into the profile; §17.12 D13 (#373) makes a plate registered on the page record the
objective its centres were captured with. This section is the page's part: **one
block** that starts the tool after the turns are confirmed, says which objective is in
place, draws what was measured, and writes the profile after showing what it replaces.
It adds no plugin, slot or command, and changes no tool: the tool's checks, refusals and
texts stay M3 §20's, and the write is M3 §20.11 (a library the command and the page
share).

### 18.1 What was measured (2026-11-14, planning #382)

Throwaway scripts that are not committed, on `main` at `70d5753`, pymmcore-plus 0.18.1,
Python 3.13.0, Panel 1.10.0: a copy of `profiles/demo-sample.toml` with its `[sample]`
turned as M3 §20.1 did (camera 30° and mirrored, plate 1.2°, shifts 10X `(5.0, -2.5)`,
20X `(0, 0)`, 40X `(-32.5, 9.75)`), the documents built through `run_plugin`
(`camera-calibration` under the 20X and the 40X into one document each, and under the
10X with `plate-walls` on A1, H12 and A12 into `run.json`), the controller opened on
`run.json` and connected.

- **The page's own run.** `PlatePage.run("objective-offsets", [targets=<JSON>,
  calibrations=<JSON>, confirm_turns=true])` ran to `done`: 62.8 s for two targets and three
  wells on the demo stage's default 10 mm/s (the walk between two wells is 12 s; the tests
  raise `Velocity`), 24 reports `<target>: <well> <side>`, `done in 62.8 s`. `view().cards`
  held `measures: 2 items` and `offsets: 2 items`: the generic card tells an operator
  nothing, and the tool's `assumed` lines were five.
- **Without `confirm_turns`** the record is `failed` with the tool's text (`objective-offsets
  turns the turret to <t1>, <t2> with the plate on the stage: … then give confirm_turns=true`)
  and `status().objective` still read the 10X: nothing turned.
- **The objective in place is live.** `status().objective`, polled every 20 ms: the 10X, then
  the 40X at 0.03 s (the first report came at 5.9 s, after the walk to A1), and the 20X at
  the **last report of the 40X's walk** (the report still said `40X: A12 -Y` while the status
  said 20X), whose first report came 9.9 s later. So the status moves with each turn and the
  report lags it by a walk: the page reads both, never the report alone.
- **A failed run replaces the usable result.** After a refusal for a missing calibration the
  checklist's `objective-offsets` read `unusable` (`the last run of objective-offsets ended
  failed; run it again`) and the `error` of its card was `PluginRunError: objective-offsets:
  no camera calibration of <t> in calibrations: …`: the latest attempt decides the slot (§11.4).
- **`calibration_from`** (M3 §20.3) returned, for a document of the build above, the
  objective and the date (`2026-11-14T14:06:37+00:00`); it refused a missing file
  (`<path>: does not exist`) and a file that is not JSON (`<path>: is not valid JSON: …`) as
  `PluginRunError`s whose `reason` is the text without the tool's name, and it **accepted
  `run.json`** (a calibration of the plate's own objective, which the tool refuses later).
- **The next step** after the walls registration is `scan-plan`; `objective-offsets` is an
  extra, optional slot of the checklist and is not on the path (`_CHECKLIST` is unchanged).
- **The preview** of `smc objective offset --from-run-doc` on that run, with `--session
  "session 3 (#412)"`, is these lines, which D7 draws as they are:

  ```text
  'Nikon 40X Plan Fluor ELWD'  shift from 'Nikon 10X S Fluor' (-37.51, +12.25) µm, spread 0.03 µm over A1, H12, A12 (bound 2.00 µm)
  'Nikon 20X Plan Fluor ELWD'  shift from 'Nikon 10X S Fluor' (-5.02, +2.49) µm, spread 0.03 µm over A1, H12, A12 (bound 2.00 µm)
  'Nikon 40X Plan Fluor ELWD'  xy (-37.51, +12.25) µm  was unknown
  'Nikon 20X Plan Fluor ELWD'  xy (-5.02, +2.49) µm  was unknown
  reference 'Nikon 10X S Fluor'  (new: the profile named none)
  measured = "2026-11-14, session 3 (#412), objective-offsets in run.json"
  ```

- `Profile.load` of `demo-sample.toml` and of `nikon-ti2.toml`: 0.2 and 0.3 ms, with no
  cache: a load at each click reads the file as it is.
- A profile loaded from a file has a `source` (a path); the built-in `demo` has none.
- **Not measurable here**: what the Ti2-E's turret reads *during* a turn (M2 §8.11: a
  position between two objectives, unknown). The block says `not known` for a `None`.

### 18.2 Decisions

- **D1 One block, on the Plate screen and in the expert view.** *Measure the offsets
  between objectives*: one `pn.Card` (that text is its title), listed on the **Plate screen
  after *Other ways to register* and before *Continue to Wells***, and in the **expert view
  after the next-step region**; one instance (D5 of §17.2). The next step (§8.3) and the
  checklist (`_CHECKLIST`) are **not** changed: an offset is measured once per stand, not
  once per scan, and the scan's chain must not stop on it. The issue's *next step after a
  registration* is this block, drawn as soon as the plate is registered from its walls. The
  tool's own section in the accordion (under *More*) stays as it is: its form, with its
  `confirm_turns` checkbox, is the expert's own way, and `PAGE_PARAMS` is **not** changed for
  it (a pair the page fills silently could not confirm a turn: FM-14).
- **D2 When it is offered.** `view().offsets` is an `OffsetsOffer(plate_objective)` exactly
  when the usable `plate` slot is the page's plate, its `walls` is not `None` (registered
  from images, M3 §17) **and** its `objective` is recorded (§17.12 D13); `None` otherwise,
  and the block is hidden. A plate registered by eye, by `plate-finding` or before
  `objective` existed is no case for the tool (M3 §20.6 item 3). `OTHER_WAYS_TO_REGISTER` is
  unchanged; `docs/ui/plate-page.md` says that the offsets need a registration from the walls.
- **D3 The objectives are the calibrations' (the one choice the owner may overrule at this
  PR).** The block has **one** field, `calibrations_input` (`pn.widgets.TextAreaInput`, three
  rows): one run document per objective to measure, one path per line, in the order the turret
  is to turn (the last one stays in place). The page reads each document with
  `calibration_from` (M3 §20.3) and the objective to measure is **the objective that document
  holds**: the page derives `targets` and never asks for them, so a document with no target and
  a target with no document cannot be typed. A pasted path loses one pair of surrounding `"`
  (Windows' *Copy as path* adds them) and a blank line is nothing. Under the field, one line per
  document: `<path as typed>: calibrated at <objective> on <date>` or the tool's reason
  (`<path>: does not exist`, …). The page adds three refusals of its own, the first that holds
  in line order: `<objective> is the objective the plate was registered with: its offset from
  itself is zero; leave its document out`, `<objective> is not on the turret: <labels>`,
  `<objective> is in two documents: <a> and <b>`; and `at most 5 objectives in one run`
  (`MAX_TARGETS`: the sixth line is not read). These are foresight (FM-206): the tool checks
  every one again.
- **D4 The turns' confirmation, two clicks (FM-14).** *Measure the offsets* only **arms**: it
  reads the documents (`offsets_step`) and, when nothing waits, draws the confirmation and its
  two buttons, *Turn and measure* and *Cancel*; nothing turns. The text is
  `offsets_confirm_text` (§18.3), and the *Turn and measure* click calls `measure_offsets(armed,
  text)`, the **only** place in the page that writes `confirm_turns=true`. The armed objectives
  belong to the view (`_offsets_armed`, per tab: FM-151) and are dropped by *Cancel*, by an edit
  of the field, by a Disconnect and by any activity that goes (as the drive's confirmation is, in
  `_draw_drive`). The controller refuses on its own
  (FM-169): `measure_offsets` reads the documents **again** and, when the objectives are not the
  armed ones, turns nothing and says `the objectives changed since you confirmed them (<was> →
  <now>): measure again`. A *Turn and measure* with nothing armed turns nothing and says
  `choose the documents and press Measure the offsets again`.
- **D5 The objective in place, before, during and after.** The block's second line is
  `Objective in place: <label>` from the tick's `PageStatus.objective` (`not known` when it is
  `None`: a turret between two objectives, or a read that failed), redrawn at **every** tick,
  text only (FM-145). The confirmation names it (`In place now: <label>`) before the turns.
  While the tool runs, the line under it is the tool's last report with its count, `<report>
  (<done> of <total>)`, and before the first report `no report yet: the turn and the walk to the
  first well come first` (the first report came 5.9 s after the click, §18.1); the report names
  the target it measured, and the in-place line moves at each turn ahead of it. After the run:
  `Objective in place: <label> (the turret is not turned back)`. Nothing in the page turns it
  back (FM-88).
- **D6 The card.** `_card` builds the `objective-offsets` record's lines with
  `offsets_card_lines(result)` when the result validates as `ObjectiveOffsetsResult`, as it builds
  `plate-walls`' and `scan-plan`'s: the same card in the block and in the accordion. One line per
  target, `<objective>: shift from <plate objective> (<+x>, <+y>) µm, spread <s> µm over A1, H12,
  A12 (bound <b> µm)` (`:+.2f`, `+ 0.0` against `-0.0`, `:.2f` for the spread and the bound), then
  `offsets to write: <label> (<+x>, <+y>) µm, …` and `the turret is left at <label>`; each line
  through `_cut(_flat(…), _CARD_TEXT_CHARS)`, with the test of FM-205 for a line that carries a
  label. The `assumed` lines (up to seven) are the card's. A refusal is the card's `error`, drawn
  by the block **as the tool words it**, without the exception's type (`error_words`); for this
  tool only its bound is `_OFFSETS_ERROR_CHARS = 2000` and not 600: the spread refusal names every
  well of every target (about 230 characters a target, so five targets and six wells come to about
  1 400, which a cut at 600 would clip). A stale result says so (`out of date: the plate was
  registered again since`).
- **D7 The write, after what it replaces.** Under the card: *Session* (`offsets_session_input`, a
  `TextInput`: it goes into each offset's `measured` text; optional) and the **preview**, the
  `lines` of M3 §20.11's `plan_offsets` drawn as they are, under `Writing these replaces what
  <profile path> holds:`; the old values are in them (`was xy (…) µm, measured …`, `was unknown`,
  a dropped Z). The preview is drawn at every `refresh()` that finds a usable result and at each
  change of the session text (`value`, not each key), from a **fresh load of the profile's file**
  (`Profile.load(source)`), never the page's in-memory profile: the command's reading. The button
  *Write these offsets into <file name>* is enabled when a plan exists and no run goes.
  `write_offsets(session, shown)` recomputes the plan and writes only when its `lines` equal the
  `shown` ones the view drew: if the offsets, the profile or the session changed, it writes
  nothing and says `the offsets or the profile changed since they were shown: look at them again
  (Refresh)`. A plan the library refuses (another profile's result, a reference changed since the
  run, a result that does not validate) is the preview's place: the refusal's text, no button.
  After a write the block says `Written into <path>. The page keeps the offsets it was started
  with: restart it to use these.` while the result is the one written (its `finished_utc`, kept by
  the controller); the write **does not reload the page's profile**, so a stand already connected
  goes on with the offsets it opened with. A profile with no `source` (the built-in `demo`) has no
  file: `this stand's profile is built into smc, with no file to write`, no button.
- **D8 One helper for what the page foresees (FM-206).** `PlatePage._offsets_refusal(doc)` returns
  the first of: a dry-run page (`a dry run cannot turn the turret or image the walls; run it without
  --dry-run`), then, **when the `plate` slot is usable**, M3 §20.6 item 3's three texts for a plate
  that is not from the walls, records no objective, or whose wall images name another objective
  (the tool's words, verbatim); `None` otherwise (an unusable or absent plate gives `None`: the
  reason that follows it in `_blocked`, from `reads`, says that, as for every tool). It is
  called from `_blocked` (the accordion section's reason, **before** `reads`', as
  `plate-walls`' dry run is), `_prepare` (the refusal of `run("objective-offsets", …)` before
  anything is parsed or written, `Objective offsets: <reason>`), `offsets_step` (the block's
  wait) and nowhere else: a
  failed record replaces a usable result, which a refusal the page can foresee must not do. What
  depends on the stand or on a document alone (a calibration of another frame, a Z that moves) is
  the tool's, after the click; D3's reading of documents serves the block's own click only, and
  the accordion's form is as `smc run` is: the tool's refusals are a failed record.
- **D9 Where the page does not go.** It does not make the calibration documents in this section's
  build (#501 makes them, a run into a document other than `run.json`: §18.6); the block's closed
  *How to make a calibration document* says how, in words (the commands of M3 §20), and that the
  terminal needs the stand: *Disconnect* on the Stand screen, the commands, *Connect* again (after
  #501 it is titled *Or make a document in a terminal*, §18.6.3). It offers no `wells`,
  `search_um`, `max_spread_um` or `settle_ms` field (the accordion's form has them), does not turn
  back, does not write a Z offset, and keeps no preset for the block (`NOT_IN_PARAMS` is
  unchanged).
- **D10 `/ui-check`.** The script serves `demo-sample` always with `--dry-run`, and the tool
  refuses a dry run, so the block is **not** one of its states and must not appear in them: the
  dry-run page's plate is registered from the sample's centres, not from walls, so the block is
  hidden, which is the regression to read. The block is checked in a **one-off browser session**,
  as the scan in motion is (`/ui-check`, *A scan in motion*): a scratch copy of `demo-sample.toml`
  with `[sample]` turned and `objective_shift_um` set (M3 §20.1, §20.8), a scratch run folder
  holding the documents of §18.1, the page served **without** `--dry-run`, driven through the
  Plate screen to the card and the preview; the PNGs are in the Report and never committed. A run
  takes about a minute at the demo's default velocity, long enough to photograph the block while
  it measures. `SKILL.md` of `/ui-check` gains a paragraph that names it.

### 18.3 Interface

`smc/ui/guide.py` (pure, no Panel):

```python
OFFSETS_TITLE = "Measure the offsets between objectives"


def offsets_others(labels: Sequence[str], plate_objective: str) -> tuple[str, ...]: ...
def calibration_paths(text: str) -> tuple[str, ...]: ...
def offsets_lead(plate_objective: str, others: Sequence[str]) -> str: ...
def objective_in_place_line(objective: str | None, *, running: bool) -> str: ...
def offsets_run_line(progress: Progress | None) -> str: ...
def offsets_confirm_text(in_place: str | None, targets: Sequence[str]) -> str: ...
def offsets_card_lines(result: ObjectiveOffsetsResult) -> tuple[str, ...]: ...
def error_words(text: str) -> str: ...
```

- `offsets_others`: the turret's labels in order, without the empty ones and without
  `plate_objective`. `calibration_paths`: the lines of `text`, each stripped of its line ends and
  of one pair of surrounding `"`, blank ones dropped.
- `offsets_lead`: `The plate was registered with <O>. Other objectives on the turret: <a>, <b>.
  The page turns the turret to each objective of the documents below, finds the walls of the
  wells it registered again, and says how far the same wells moved.`; with no other label,
  `The plate was registered with <O>. The turret has no other objective.`.
- `objective_in_place_line`: `Objective in place: <label>`, or `Objective in place: not known`
  and, when `running`, ` (the turret may be turning)`.
- `offsets_run_line`: D5's two forms (`no report yet: …`, `<report> (<done> of <total>)`); an
  unknown total is the report alone.
- `offsets_confirm_text`: `Turn the turret to <a>, then <b>, with the plate on the stage? Check
  that each objective clears the plate (its working distance, the plate's height) and that the
  stage is clear. In place now: <label, or not known>. The turret is left at <b>, not turned
  back, and the autofocus is switched off and not engaged again.`
- `error_words`: `text` without a leading `<Name>Error: ` and without the tool's own
  `objective-offsets: ` prefix; other text unchanged.
- Every text is plain (FM-139) and one line (`_flat`); a label is the stand's, a path the
  operator's.

`smc/ui/controller.py`:

```python
@dataclass(frozen=True, slots=True)
class CalibrationRead:
    path: str
    objective: str | None
    measured: str
    problem: str | None


@dataclass(frozen=True, slots=True)
class OffsetsStep:
    pairs: tuple[str, ...]
    targets: tuple[str, ...]
    reads: tuple[CalibrationRead, ...]
    wait: str | None


@dataclass(frozen=True, slots=True)
class OffsetsOffer:
    plate_objective: str


@dataclass(frozen=True, slots=True)
class OffsetsPlanView:
    file: str
    lines: tuple[str, ...]
    problem: str | None
    written: bool
```

```python
PlateView.offsets: OffsetsOffer | None = None  # a new field with a default


def offsets_step(self, calibrations_text: str) -> OffsetsStep: ...
def measure_offsets(self, armed: Sequence[str], calibrations_text: str) -> None: ...
def offsets_plan(self, session: str) -> OffsetsPlanView: ...
def write_offsets(self, session: str, shown: Sequence[str]) -> None: ...
```

- `offsets_step`: `reads` has one entry for each path of `calibration_paths(text)` (at most
  `MAX_TARGETS`), by `calibration_from("objective-offsets", Path(path), profile=<the page's
  profile name>, dry_run=<the page's mode>)`; a `PluginRunError` is `problem = exc.reason`, any
  other exception `problem = "<path>: <Type>: <one line>"` (a typed path is data: FM-125, FM-98:
  the text, never the exception). `targets` are the objectives of the reads, in line order.
  `wait` is the first of: the stand closed (`NOT_CONNECTED`), `_offsets_refusal`, a run going
  (`busy_note`), no document (`Give the camera calibration of each objective to measure: one run
  document per line.`), the first read with a `problem` (its text), then D3's three. With a
  `wait`, `pairs` is `()`; otherwise `pairs` is `("targets=<json.dumps(list)>",
  "calibrations=<json.dumps(list of the paths as typed)>")`: JSON, so that a Windows path's
  backslashes are doubled by the encoder and not by the operator. It reads the turret's labels
  with `objective_labels()` inside a read a Disconnect waits for.
- `measure_offsets`: D4. It runs `run("objective-offsets", [*step.pairs, "confirm_turns=true"])`;
  the controller's own refusals (`_prepare`) apply.
- `offsets_plan` and `write_offsets`: D7, through M3 §20.11's `plan_offsets` and `write_offsets`
  on `RunDocument.load_or_new(self.run_doc)`, `Profile.load(source)` (`file` is `source.name`,
  `""` for none) and the record of the usable `objective-offsets` slot. `write_offsets` is
  refused while an activity goes (`RuntimeError`, as `run`), sets the outcome `Offsets written
  into <file name>` and keeps `(finished_utc, source)` of what it wrote.
- `_card` uses `offsets_card_lines`; `ResultCard` is unchanged.

`smc/ui/plate_page.py` (`PlatePageView`): `offsets_box` (the `pn.Card`), `offsets_lead_text`,
`objective_in_place_text`, `calibrations_input`, `calibration_reads_text`, `calibration_how_card`
(closed: the commands and the Disconnect note), `offsets_measure_button` (*Measure the offsets*),
`offsets_wait_text`, `offsets_confirm_text`, `offsets_turn_button` (*Turn and measure*),
`offsets_cancel_button` (*Cancel*), `offsets_run_text`, `offsets_result_text`,
`offsets_session_input`, `offsets_plan_text`, `offsets_write_button`, `offsets_write_note`;
`_offsets_armed: tuple[str, ...] | None`; handlers `on_offsets_measure`, `on_offsets_turn`,
`on_offsets_cancel`, `on_offsets_write` and `_on_calibrations_changed`, every one registered
through `_handler` (FM-171) and every text through `_say`; drawers `_draw_offsets(status)` from
`tick()` (text only, FM-145) and `_draw_offsets_view()` from `refresh()` (the offer, the lead, the
card, the preview). The block is listed in `screens["plate"]` and `screens["expert"]` and is a
container, never a figure (FM-174).

### 18.4 Tests and failure modes

- `tests/unit/test_profile_offsets.py` (M3 §20.11) is new; `tests/test_cli_objective_offsets.py`
  stays untouched and green.
- `tests/unit/test_ui_guide.py` gains the pure tests of D3, D5, D6 and §18.3 (names in the plan).
  `tests/unit/test_plate_page_offsets_view.py` (new, Panel) holds the block's widgets and
  handlers; `tests/test_plate_page_offsets_demo.py` (new, `@pytest.mark.demo`) holds the
  controller on `demo-sample` with the shifts: a real run through the confirmation, the refusals
  before anything turns or is written, and the write.
- **Failure modes**: FM-14 (the turn is confirmed by a click that names what it turns), FM-24 and
  FM-50 (typed paths: as typed, never resolved, JSON-encoded), FM-36 (the preview's brackets),
  FM-38 (the library's atomic write), FM-64 (a STOP in a walk), FM-88 (nothing turns back), FM-98,
  FM-113 and FM-125 (a typed path and a record are data), FM-139 (plain text: labels and paths come
  from outside), FM-145 (the tick reads nothing new), FM-151 (the armed objectives and the typed
  field are the view's), FM-169 (every refusal in the controller; the confirm click with nothing
  armed), FM-171 (every handler through `_handler`; the guard test walks `screens`), FM-172 (what
  the write replaces is shown, and only what was shown is written), FM-182 (the block walked on a
  dry-run page), FM-205 (the card's longest lines through the bound), FM-206 (one helper for what
  the page foresees), FM-216 (a document of its own per objective), FM-226 (the accordion's section
  keeps its own notes). **New entry**, named by its text and written by the develop session only if
  a review confirms a variant the tests miss: *a confirmation the controller does not compare with
  what it then runs* (D4's armed objectives).

### 18.5 What this does not do

- It does not make the calibration documents (#501: §18.6), turn the turret back, write a Z offset,
  or reload the profile of a connected page.
- It does not measure from a plate registered by eye, by `plate-finding` or before the objective
  was recorded; it says so by hiding the block (D2), and the accordion's section gives the tool's
  own refusal.
- It does not guard the accordion's own *Run objective-offsets* against the tool's refusals that
  depend on the documents (a failed record replaces a usable result there, as `smc run` does): the
  block is the protected way.

**Not verified (for the owner)**: the block at the Ti2-E (a turn at the plate's height, what the
turret reads during it, the run's time, the offsets 4× → 10× and 4× → 40×: M3 §20.10) and read by a
newcomer; the profile written from the page on the stand PC.

### 18.6 The page makes the camera calibration of each objective (#501)

Fixed by #501's plan (2026-11-17). §18's block measures the offsets from **one camera-calibration
run document per objective** (M3 §20, "A calibration per target") and D9 left making them to a
terminal: *Disconnect*, two commands per objective, *Connect* again. This section lets the block
make them: with an objective in place and the stage on a well's wall, one button runs
`camera-calibration` into a document of its own, the block lists what it holds, and *Measure the
offsets* uses it without a typed path. It changes no tool and none of §18's checks: D3's field, D4's
two clicks and D7's write stand as they were. Its decisions are numbered on from §18.2's.

Amended by #557's plan (2026-11-23), after the owner accepted D16 and D17: **D19** has the Stand
screen's button write into the position's document when the plate was registered under another
objective (it replaces D17's note), **D20** puts the light into `calibrate_wait`, **D21** checks a
document against the position of its file, **D22** says a folder the page cannot look into once, and
**D23** gives `/ui-check`'s summary a line for the block. D12, D15, D16, D17 and D18 each end with a
pointer to the decision that amends them.

Amended by #617's plan (2026-11-25), the follow-up D19 left open (the Wells and Scan screens at
another objective): **D24** has the page give `scan-plan` the held document of the plan's objective,
decided at the click, **D25** is what that click reads and the one refusal it makes, **D26** says it
before the click (the Wells screen's note and the command under *Lay out the fields*), and **D27** is
what stays as it was. D19 ends with a pointer to D24.

#### 18.6.1 What was measured (2026-11-17, planning #501)

Throwaway scripts that are not committed, on `main` at `405590c`, pymmcore-plus 0.18.1, Python
3.13.0, Panel 1.10.0: `demo-sample` turned as §18.1, the 10X's calibration and `plate-walls` on A1,
H12 and A12 in `run.json`, the controller connected.

- **The Stand screen's *Calibrate the camera* breaks the registration, today.** `PlatePage.run
  ("camera-calibration", [])` with the 40X in place after the registration under the 10X, which is
  what that button sends and what `needs_calibration` offers for every objective but the
  calibration's: `Camera calibration done in 0.1 s`, and then `view().registered` is `None`, the
  checklist's `plate` reads `unusable` (`plate-walls read its inputs from an earlier run; run it
  again`), `blocked["objective-offsets"]` says the same and `view().offsets` is `None`: the block is
  gone with the plate. It is FM-216 on the page, one screen before the block: the operator who has
  just turned the turret on the Stand screen is shown that button.
- **A calibration into a document of its own.** `run_plugin` of `camera-calibration` with the 20X
  and with the 40X in place into `<folder>/calibrations/position-4.json` and `position-1.json`
  (the index of the label in `Microscope.require(ObjectiveTurret).labels()` plus one: the demo's
  turret reads `Nikon 40X Plan Fluor ELWD`, `Nikon 10X S Fluor`, `Objective-2`, `Nikon 20X Plan
  Fluor ELWD`, `Objective-4`, `Objective-5`): 0.15 s and 0.13 s, 0.4995 and 0.2498 µm per pixel
  (the ratio of the two objectives, read from the documents), and **no `run.json` is made or
  touched**. `calibration_from` (M3 §20.3) read both back with their objective and date.
- **The folder must exist.** Into `calibrations/` before it exists the run raises `RunDocumentError:
  <path>: could not be written (No such file or directory…)`: `write_stage` makes no parents (a
  mistyped `--run-doc` folder is refused, not created), so the page makes the folder itself.
- **A failed attempt replaces the document's usable calibration.** A dry-run stand's refusal (`a dry
  run cannot measure the camera; run it without --dry-run`) written into `position-4.json` left
  `calibration_from` saying `in <path>: the last run of camera-calibration ended failed; run it
  again` and the objective unknown: the latest attempt decides a document's slot (§11.4) in its own
  document as in `run.json`. A dry-run **page** reads a real document without complaint.
- **A folder named like a document** reads `<path>: is a folder, not a run document; name a file`.
- **The generic card** of a `camera-calibration` record is `image_shape_px: 2 items`,
  `matrix_um_per_px: 2 items`, `… 3 more`: nothing an operator reads.
- **What the read costs.** `Path.exists` for positions 1 to 12 and `_read_calibration` of the three
  that exist: 0.08 to 0.23 ms, warm (the first read of a file was not timed apart).
- **Not measured**: the run at the Ti2-E (a quarter field at the 4×, 10× and 40× on a well's wall at
  the plate's height), what the turret reads between two positions, any Windows path.

**Measured again for #557 (2026-11-23, planning #557)**: throwaway scripts that are not committed,
on `main` at `c437635`, pymmcore-plus 0.18.1, Panel 1.10.0, Python 3.13.0, Playwright 1.65.2 with
Chromium 1255 (the project asks 1.64), `demo-sample` turned as above and registered under the 10X.

- **The Stand screen's button, still.** With the 40X in place its click ended `Camera calibration
  done in 0.2 s`; then `view().registered` was `None`, `view().offsets` was `None`, the checklist's
  `plate` read `unusable`, and `camera_calibration.objective` was the 40X. Its note, drawn before the
  click, was D17's text.
- **A position's document reused into `run.json`** (`camera-calibration from_run_doc=<path of
  position-1.json>` with the 40X in place, through `PlatePage.run`): `Camera calibration done in 0.0 s;
  assumed: camera calibration reused from <path>, measured <date>`, nothing moved, `run.json` changed,
  `camera_calibration.objective` the 40X and `registered` `None`. That is the way to register the
  plate afresh at another objective once D19 stops the Stand screen's button from writing there.
- **A dark frame replaces a usable document.** The demo camera cannot be darkened by its light (its
  light is a `State` device: `is_on()` reads `None` and `set_on` refuses), so the frame was zeroed by
  an override of `Camera`: the click at the 40X, over a usable `position-1.json`, ended `Camera
  calibration failed: camera-calibration: the camera's frame is dark or flat (the 1st to 99th
  percentile spans 0 counts, under 50): is the light on and the light path on the camera? nothing was
  moved`, and the list then held `position 1: the last calibration failed: ...` with no objective:
  the usable document was gone (FM-206's shape). A stub `LightSource` whose `is_on()` reads `False`,
  put in with `Microscope.override`, made `status().light_on` `False`: the page knows the light
  before the click and does nothing with it.
- **A document in another objective's file.** The 10X's calibration run into `position-1.json` (the
  40X's file) is listed as `Nikon 10X S Fluor: calibrated on 2026-11-23; the plate's objective, not
  measured from itself` with `Nikon 40X Plan Fluor ELWD: no calibration yet` below it, and
  `offsets_step("")` waits for a calibration: nothing says that the file is the wrong one. For an
  objective other than the plate's the empty field would have measured with it.
- **A folder the account cannot look into** (`chmod 0` on `calibrations/`, macOS): `view().
  calibrations` held 12 entries, each `<path>: PermissionError: [Errno 13] Permission denied: '<path>'`
  (the path twice), and `<label>: no calibration yet` under them for every objective of the turret.
  `Path.stat` patched to raise `PermissionError` for names under `calibrations` (what a test can do
  on every platform) gave the same twelve entries. A file's `stat` asks only to search its folder
  (POSIX), so the first denial is the folder's.
- **Whether a browser tells a hidden block from a shown one.** On the Plate screen
  `get_by_role("button", name="Measure the offsets", exact=True, include_hidden=True)` counted 1 and
  `is_visible()` was `False` with an empty run document (the block hidden), `True` with the
  registration (shown); in the expert view the same; on the Stand screen it counted 0 with either
  (Panel draws only the screen shown). The default role query counts 0 for a hidden block, so it
  cannot tell *hidden* from *not on the screen*.
- **Not measured**: the light read at the Ti2-E (`LightSource.is_on()` of its lamp), a Windows account
  without the right to list a folder (NTFS can bypass traverse checking, so a file's `stat` may
  succeed where the folder's listing would not), Panel 1.9.4, Python 3.10, the turn at the handset
  between the click's read and the tool's (the stub that turns the turret in its run stands for it).

**Measured again for #617 (2026-11-25, planning #617)**: throwaway scripts that are not committed, on
`main` at `1068d25`, pymmcore-plus 0.18.1, Python 3.13.0, `demo-sample` turned as above and registered
under the 10X, the 40X calibrated by the Stand screen's button (`calibrate_camera`, into
`position-1.json`), the page's own `PlatePage.run`.

- **What the click makes today.** `run("scan-plan", ["wells=A1"])` at the 40X: `done`,
  `matrix_um_per_px ((0.25, 0.0), (0.0, -0.25))` for a camera turned 29.97° and mirrored,
  `matrix_source` `profile`, `calibration_from` `None`; its `assumed` lines are the objectives'
  offset, `camera calibration not used: it is of Nikon 10X S Fluor, the plan is for Nikon 40X Plan
  Fluor ELWD; give calibration, ...` and `no camera calibration for Nikon 40X Plan Fluor ELWD:
  rotation 0 and no mirror assumed`. The strip says `Field layout done in 0.0 s; assumed: the offset
  between ... (+2 more, on the card)`: the first line it shows is the offset's, and the two that say
  the camera was not used are on the card. That is the quiet failure.
- **The same click with the document.** `calibration=<position-1.json, absolute>`: matrix
  `((-0.2164, 0.1248), (-0.1246, -0.2164))` (turned and mirrored, as the document's),
  `matrix_source` `camera-calibration`, `calibration_from` the path as given, `calibration_measured`
  the record's time to the second, and `assumed` only the offset's line and the gaps' one (`the camera
  is turned 29.9° from the stage axes: ...`).
- **What the tool refuses, and what a refusal costs.** Typed `objective=<the 10X>` beside the 40X's
  document: `Field layout failed: scan-plan: the calibration in <path> is of Nikon 40X Plan Fluor
  ELWD, the plan is for Nikon 10X S Fluor: ...`, and the `scan-plan` record is `failed`: a document
  the tool refuses replaces the usable plan (§11.4, FM-206). A document whose `image_shape_px` was
  edited to `[1024, 1024]` (the camera gives `(512, 512)`) is **read as usable by the page's own
  `_read_calibration`** (`problem` `None`, the objective right: `CalibrationRead` holds no frame), and
  the tool then fails with `the calibration in <path> is of a frame of (1024, 1024), the camera gives
  (512, 512) (binning or the region changed): ...`. With `pixel_size_um=0.3` beside `calibration`:
  `scan-plan: ParamsError: ... give pixel_size_um or calibration, not both`, nothing written; with
  `calibration` twice: `'calibration' given twice`. A pair the page adds is therefore added only when
  neither is typed.
- **What `parse_params` reads.** `objective=null` is `None`, `objective=` (blank) is `''` (the tool
  refuses it: `objective '' is not on the turret`), `calibration=null` is `None`.
- **The camera's frame.** `Camera.image_shape()` is `(512, 512)` on the demo, 4.6 µs a call (1000
  calls), a tuple of ints equal to the `image_shape_px` of a document the same camera made, and it
  reads on a halted stand (`state().halted` was `True`): a read is not a move. `FakeCore.image_shape`
  is `(512, 512)` and a plain attribute; the unit module's `_calibration` helper writes `(384, 512)`,
  so a document made with it is of another frame than the fake camera's until one of the two is set.
  `Microscope.override(Camera, <a class that delegates by __getattr__>)` is refused (`TypeError: ...
  does not implement Camera: it lacks one of its methods`): a test that wants another frame changes
  the document's or the fake core's.
- **The test seam.** A stub tool named `scan-plan` with `Params = ScanPlanParams`, loaded from its own
  entry-point value, is parsed by `_prepare("scan-plan", ["wells=A1"])` into a `ScanPlanParams`, and
  `run` hands the stub that same object (`seen[0].calibration` `None`).
- **Session 6's hand-typed form.** The report of Ti2-E session 6 (#620) shows `scan-plan ...
  calibration=<position-3.json>` typed by the owner in step 9b, so the form works on that stand.
- **Not measured**: the frame at the Ti2-E's camera (its binning), a Windows path in `calibration=`
  and in the command shown, the page at the Ti2-E.

#### 18.6.2 Decisions

- **D11 Where the documents are, and what names them.** `<the run document's folder>/calibrations/
  position-<n>.json`, **beside `run.json` and never inside it** (FM-216: a calibration run into
  `run.json` replaces the one the plate was registered with and makes `plate` stale; §18.6.1 measured
  it). `<n>` is the objective's **turret position**, the index of its label in `objective_labels()`
  plus one, from the layer's `ObjectiveTurret.labels()` ("every position's label, in position order,
  empty positions included", M2 §8.3), and not the device's own numbering. A label is free text that
  an operator or a configuration renames, and a path is built from none of it (FM-24, FM-77): the
  file name is a small integer the page writes itself. The objective to measure is still the one
  **inside** the document (D3), so a label renamed since is a document whose objective is no longer
  on the turret (D16 says so and leaves it out), never a silent mislabel. The page reads positions 1
  to `MAX_POSITIONS = 12` and no others (the Ti2-E's `Nosepiece` has 6 positions,
  `docs/hardware/nikon-ti2.md`, and the demo's turret 6; that no other nosepiece the lab uses has
  more than 7 is assumed, not measured; the bound is a read's, so that a folder with 10 000 files
  costs nothing). A path is the page's own `run_doc.parent / "calibrations" /
  "position-<n>.json"`, **as the page was given the run document**, never resolved (FM-24, FM-50): a
  relative `run.json` gives a relative `calibrations/position-<n>.json`, read from where `smc ui` was
  started, as the tool reads it.
- **D12 The button, where it waits and what it says.** One button in the block, *Calibrate the
  camera at `<objective>`* (`calibrate_label`), over a line that says why it waits (`calibrate_wait`,
  one pure function the view draws and the controller refuses with: FM-169, FM-206). The label names
  the **objective in place** from the tick's `PageStatus.objective`, and **the click carries that
  label** (`calibrate_objective(expected)`): the controller reads the turret again and runs only if it
  still reads the label the button showed, because a label drawn up to a second ago is not what the
  turret says now (FM-177: another tab, or the operator at the turret, changed it). The first that
  holds, in this order: the stand is closed (`NOT_CONNECTED`); an activity goes (`busy_note`); the page
  is a dry run (`CALIBRATE_DRY_RUN`, the tool's own words, pinned to its raise by a test); the objective
  is not known (`CALIBRATE_NOT_KNOWN`); the objective is the plate's (`calibrate_is_the_plates`: its
  calibration is `run.json`'s, and the block asks for the others). The label is `Calibrate the camera
  at another objective` while it waits for the last two, `Calibrate the camera again at <objective>`
  when the position holds a usable document (D13), else `Calibrate the camera at <objective>`. Under
  the block's lead, `CALIBRATE_LEAD` says what the operator does: turn the turret to the objective
  (Stand screen, *Change objective*), bring a well's wall into the image, press the button, and that
  the stage moves by about a quarter of the field in X, then in Y, and comes back. The button is
  **shown whenever the block is** (a newcomer sees what is missing before it is possible), disabled
  with its reason. *Amended by D20: `calibrate_wait` also takes the light, last in the order.*
- **D13 What the click runs.** `camera-calibration` with the fields the operator typed in its form
  (`step_um`, `settle_ms`: what the Stand screen's button sends, so that a stand that needs a settle
  has it here too) into `calibrations/position-<n>.json`, as an activity named `camera-calibration`
  (the strip, STOP, a second run refused, the clock: as any run). **Nothing in it turns the
  turret**: the tool reads the label and moves the stage a probe in +X, a probe in +Y and back (FM-88:
  the return only after a normal end; after STOP the stage stays where it is, as for the Stand
  screen's button), so there is **no confirmation** (FM-14 is about turns; the stage's own guards are
  the layer's). The controller refuses, as the outcome `Camera calibration: <text>` and with nothing
  written, in this order: the stand is closed; **the run document cannot be read** (its error as the
  words, `run document: <text>`, as `offsets_step` says it: an unreadable document is not an empty one,
  FM-229); **the plate is not registered from its walls** (no offer, D2:
  `CALIBRATE_NO_OFFER`, which sends the operator to the Stand screen's button, the run document's
  own calibration); then `calibrate_wait`'s dry run, unknown objective and the plate's; the
  button named none (`CALIBRATE_NAMES_NONE`) or another objective than the turret reads
  (`calibrate_changed`); **the position is not known** (`calibrate_position_unknown`: the labels could
  not be read, two positions carry the label, or it is past position 12); **the stand is halted**
  (`SCAN_HALTED`, read now by `_halted()`: a click is a place where that read is allowed, FM-145; the
  tool would switch the autofocus off and fail at its first move, and the failed record would replace
  the position's usable document). **A new calibration replaces the position's document**, and a
  failed or stopped one leaves it with none (§18.6.1, §11.4): the button says `again` and the line
  beside it `calibrate_replaces` (`A new calibration replaces the one of <date>: if it fails or is
  stopped, <objective> has none until one succeeds.`), so that the replacement is read before the
  click (FM-172). Rejected: running into a scratch file and moving it over the document on success,
  which keeps the old one through a failure but needs a replace the page cannot make atomic on a
  Windows share while another program holds the document open, for a 5 s run that is cheap to repeat.
- **D14 The run into another document.** The controller's run machinery takes the document's path
  as an argument (`doc_path`, default `self._run_doc`): `_prepare` loads that document and runs
  `check_ready` against it, `_run_plugin` and `_run_plugin_once` hand it to `run_plugin`. What a
  run does to **the page's own document** is skipped for it: `_note_attempt` (the Scan screen's
  account of a record, FM-244, is `run.json`'s), and the main document is neither read nor written by
  it. The worker makes the folder first (`mkdir(exist_ok=True)`, in the worker because a folder on a
  share that does not answer must not hold the loop that handles STOP, FM-238; an `OSError` is the
  outcome `Camera calibration failed: could not make <folder>: <one line>`, FM-98, and a folder left
  behind is no harm: the next click finds it, FM-210). A document that cannot be read is the
  outcome and is left as it is (the runner's rule). The strip's outcome is the tool's own
  (`Camera calibration done in 0.1 s`, `... failed: <reason>`, `... stopped by STOP`), and the
  block's own account of the run is the list of D15, read from the document the run wrote: **its
  own outcome and card, which the main document's view never reads**.
- **D15 What the page holds, and how it says it.** `PlateView.calibrations`: for each position 1 to 12
  whose file exists, a `HeldCalibration(position, read)`, `read` being §18.3's `CalibrationRead` of the
  document (the page's path, its objective and date, or the tool's reason) with **the calibration's
  own `assumed` lines** (`notes`: each one line, cut at `_CARD_TEXT_CHARS`, at most `_CARD_LINES`),
  and, for a record that ended **`failed`**, `problem` is the record's own words (`the last
  calibration failed: <the tool's words>`, from the record's `error` through `error_words`) and not
  the generic `ended failed; run it again`, because the reason (the light path, a field with no
  texture, a step that wrapped) is what the operator acts on and the strip's outcome is gone at the
  next activity. It is `()` unless the block is offered, and is read in `view()` as the run document
  is, which is beside it (the tick reads nothing new: FM-145); a file that cannot be read, a folder
  named like one, a document of another stand are a `problem`, never an exception (FM-98, FM-113,
  FM-125). The block draws, under its second line, `calibrations_held_text`: `Camera calibrations the
  page holds, one document per objective, in <folder>:`, then one line per document and, for each of
  the turret's other objectives that no usable document names, `<label>: no calibration yet` (from
  the page's own copy of the labels, as the lead's are). A usable document is `<objective>:
  calibrated on <date>` (`, at an unknown time` for no date), with `; the plate's objective, not
  measured from itself` when it is the plate's and `; not on the turret now: calibrate its position
  again, or type the documents to use` when its objective is no label of the turret now; a document
  with a problem is `position <n> (<label of that position, when known>): <problem>`; each note is
  `<objective>: <note>`, indented two spaces, under its document. All plain text (FM-139: labels,
  paths and a tool's words come from outside). *Amended by D21 (a document is the position's: the
  `; not on the turret now` suffix becomes a line of its own, for the label changed since and for a
  turn during the run) and D22 (a folder the page cannot look into is one line).*
- **D16 The empty field measures with them.** `calibrations_input` (D3) is **optional**: when it
  holds no path, `offsets_step` takes the documents the page holds that are **usable, not the plate's
  objective's, and on the turret now**, in position order, as if their paths were typed (the same
  reads, waits, refusals, `MAX_TARGETS` and the same `targets` and `calibrations` pairs: the
  armed-objectives comparison of D4 is untouched, and `measure_offsets` reads the same default
  again). A document left out is **said in D15's list, never silently** (its line says why). A
  non-empty field is used as in D3 and the list is shown anyway; the two are never merged (a path
  typed that is also a held document is D3's `in two documents`, with nothing to merge). Nothing
  writes into the field (it is the view's, per tab: FM-151, and a refill would overwrite what an
  operator typed). The lines under the field are the typed ones: with an empty field they are empty
  (the list above is what is read). With nothing held and nothing typed the wait is
  `OFFSETS_NO_DOCUMENT`, whose words change (§18.6.3). More usable documents than `MAX_TARGETS` is
  `OFFSETS_TOO_MANY`, as for lines. *Amended by D21: "on the turret now" is "the label of its own
  position now".*
- **D17 The Stand screen's button says what it replaces.** *Replaced by D19, which routes the click
  into the position's document instead of warning; what follows is what was decided on 2026-11-17 and
  is kept for its reasons.* Its run into `run.json` stays (it is the
  way to register the plate with another objective, which needs that objective's calibration in the
  run document), but when the block is offered and the objective in place is known and is not the
  plate's, `calibrate_note` carries `calibrate_replaces_plate` (`The plate was registered with <O>
  using this calibration: a calibration at <X> here replaces it, and the plate goes out of date. To
  measure the offsets, calibrate at <X> in Measure the offsets between objectives (Plate screen): it
  keeps a document of its own.`), after the tool's own reason and the busy note. Text only, from the
  status and the last view (FM-145). Not done: routing the Stand screen's button into the position's
  document (re-registering at another objective would lose its calibration), hiding it, or refusing it
  in `_prepare` (a refusal there is a deadlock for that re-registration: the plate is unusable only
  once the calibration has run), or the same note on the expert view's *Run camera-calibration*,
  whose `replaces` note is a plate tool's (§11.4).
- **D18 `/ui-check`.** §18.2 D10's one-off session gains the page's own calibrations: the scratch
  run folder holds **only** the 10X's calibration and `plate-walls` in `run.json` (no calibration
  document), the page served without `--dry-run`, the turret turned on the Stand screen to the 40X
  and to the 20X (*Change objective*, confirmed), *Calibrate the camera at …* pressed for each, the
  list photographed, the field left empty, *Measure the offsets* through its confirmation, the card
  and the written profile read as §18.1's numbers. The dry-run states of `ui_snap.py` still show the
  block hidden. `SKILL.md`'s paragraph says so. *Amended by D23: the summary says, for every state,
  whether the block is shown.*

- **D19 The Stand screen's *Calibrate the camera* keeps the plate's calibration** (the owner's
  request of 2026-11-17, after D16 and D17; replaces D17's note). D17 left the button's run into
  `run.json` and warned; the owner asked that, when the plate was registered under another objective,
  the button write into `calibrations/position-<n>.json`. D17's reason against it, that registering
  afresh at another objective needs that objective's calibration in `run.json`, is met by §18.6.1's
  reuse (`from_run_doc` of the position's document into `run.json`: 0.0 s, nothing moves), which the
  expert view's *Run camera-calibration* does and which D17 left alone.
  - **The click is `calibrate_camera(expected, pairs)`**, and carries the label the button showed
    (`_stand_calibrate_for`, the tick's objective, `""` for none: FM-177). The controller decides
    the destination from the turret read again at the click, by the pure function the note, the
    command and the refusal share (`calibration_goes_to_a_document`, FM-169).
  - **Into `calibrations/position-<n>.json`** (D11, D13, D14: the same run, the folder made by the
    worker, the same refusals) when the block is offered (the usable `plate` is the page's, was
    registered from its walls and records its objective: D2) and the objective in place is known
    and is not the plate's. **Into `run.json`** otherwise, as before: with no offer there is no
    registration from walls to protect (a plate registered by eye does not read the calibration),
    and at the plate's own objective the run document's calibration is the one `plate-walls`
    reads. With no offer the click is `run("camera-calibration", pairs)` unchanged, a closed stand
    and an unreadable run document included (their refusals are `run`'s, and write nothing).
  - **With an offer, the refusals** are the outcome `Camera calibration: <text>`, with nothing
    written and nothing started, in this order: the stand is closed (`NOT_CONNECTED`: the turret is
    read to choose); the objective in place is not known
    (`CALIBRATE_NOT_KNOWN`: the destination cannot be chosen, and `run.json` is not a safe default);
    the button named none (`CALIBRATE_NAMES_NONE`) or another objective than the turret reads now
    (`calibrate_changed`): the destination was chosen for the label shown, and a turn at the handset
    since would send the 40X's calibration into `run.json` and put the plate out of date (the
    converse of FM-177: the button of D12 had only the other direction). Then, for a document only:
    `calibrate_wait`'s dry run and the light (D20), a typed `from_run_doc` (`CALIBRATE_REUSE_ROUTED`:
    that field reuses a calibration into the run document, where it would replace the plate's, so it
    is the expert view's), the position not known (`calibrate_position_unknown`) and the halt
    (`SCAN_HALTED`). For a document only `step_um` and `settle_ms` are sent; for `run.json` every pair
    typed is sent, as before.
  - **The note and the button** (`calibrate_note`, from the status and the last view, FM-145): the
    tool's own reason (`_blocked`) first; then, when a document is the destination, `calibrate_wait`'s
    reason (it carries the busy note) or, when the view's copy of the labels does not give the
    position, `calibrate_position_unknown`; then, **after the reason and never instead of it** (as
    D17's note followed the busy note), `calibrate_stand_routed` and, for a usable document of that
    objective at the position, D13's `calibrate_replaces` (FM-172), both only when the position is
    known (they name its file); when `run.json` is the destination the busy note, as before. The button is disabled by the same reasons. D17's
    `calibrate_replaces_plate` is deleted: it described a click that no longer happens.
  - **The *Command* disclosure shows the call the click makes** (ADR-0006, principle 5): for a document
    `smc run camera-calibration -p ... --run-doc <the position's path> --param ...` and under it
    `calibrate_command_folder_note` (the page makes the folder, a terminal does not);
    `PlatePage.command_for` takes the run document as an optional argument.
  - **Unchanged**: the expert view's *Run camera-calibration* (the expert's way into `run.json`, which
    `plate-walls` reads), the Stand screen's "known" block and `needs_calibration` (the button stays
    offered at an objective whose calibration is a document, and its note says what it holds), the
    arrows' note (rotation and mirror belong to the optical path, §13). The Plate screen's list and
    *Measure the offsets* read the document that this button made as one the block's own button
    made: both go through the same function into the same file, and the list redraws after the
    run's end (D15). **What this leaves undone**: the Wells and Scan screens read `run.json`'s
    calibration, the plate's objective's, so `scan-plan` at another objective sets it aside
    (`camera calibration not used: ...; give calibration, a run document whose camera-calibration was
    made with <objective> in place`) and plans with rotation 0 and no mirror, as it already did for
    every objective but the calibration's. Before this decision the same click put the plate out of
    date, which was loud; the page did not yet give `scan-plan` the pair: D24 (#617) does.
- **D20 The light in `calibrate_wait`** (the deferred finding of #501's review; FM-206). A calibration
  that the tool refuses for a dark frame is a `failed` record, and it replaces the position's usable
  document (§18.6.1). `calibrate_wait` takes `light_on: bool | None`, keyword-only and **required** so
  that the view, the controller and the Stand screen cannot forget it (FM-169), and after the plate's
  own objective says `CALIBRATE_LIGHT_OFF` when it is `False`. `None` (no switch smc knows, a read that
  raised) refuses nothing: the tool decides, and an unknown is not a refusal the page can justify. The
  view passes the tick's `PageStatus.light_on` (FM-145); the controller reads the light **at the
  click**, in the one read that gives the turret's label and labels (`_turret_reading`), never the
  tick's copy (FM-177), and a read that raises is `None` (FM-98, nothing kept). **What it does not
  cover** is said, not hidden: a frame that is dark with the light on (the light path on the eyepiece,
  a light with no switch, the step leaving the lit sample) is still the tool's refusal, and that
  record still replaces the position's document: D13's `calibrate_replaces` says so before the click.
  Rejected: judging the last frame the page shows (`frame_hint`), which can be a snap from an hour ago;
  snapping inside the click, a second copy of the tool's pre-flight (FM-169) and an exposure on the
  worker for the one cause the tool already names.
- **D21 A document is its file's position's** (the other deferred finding; FM-216's shape, a
  per-objective value in a per-position file). The file names a position (the turret label's index
  plus one when the button was pressed) and the document names an objective (the one the tool read when
  it ran). Between the click's read and the tool's own, the operator can turn the turret at the
  handset, and a relabelled turret does the same later: the file then holds another objective's
  calibration, and the objective it should hold has none and lost its own (§18.6.1). The pure function
  `calibration_at_its_position(labels, position, objective)` says whether the objective is the label
  at the position now (`None` when the labels were not read). The list (the view's copy of the labels),
  the empty field's default (the click's labels) and the controller after a run use it. A document
  that does not fit is **not offered as the position's calibration**: its line is
  `calibration_held_line`'s new one (`at_position=False`, which replaces D15's `; not on the turret
  now` suffix: that was its case where the label changed), it names no objective, so the objective it
  should hold is listed `no calibration yet`, and the default leaves it out (D16). Nothing is moved
  or deleted, and the objective inside a document is still what the tool measures at (D3). **After a
  run that ended `done`**, the worker reads the record it wrote (`_read_calibration`, the page's own
  read) and, when it names another objective than the button's label, the outcome is
  `Camera calibration: <calibrate_measured_other>` and not `done`: what is on the disk is the other
  objective's calibration. It holds for the block's button and for the Stand screen's alike. The page
  cannot undo it: the run replaced the previous document, and D13 rejected a copy kept aside.
- **D22 A folder the page cannot look into** (the fifth item of #557). `_held_calibrations` returns
  the documents it read and, apart, one line about the folder: a `PermissionError` of the look
  (`stat`) at any position is the folder's, said **once** as `calibration_denied(folder, reason)`
  (`reason` is the error's class and its `strerror`, never its file name: plain text, one line,
  FM-139), and no position is listed for it; the positions the look did reach are listed as before.
  While it is said, **no objective is listed `no calibration yet`** (the page does not know), the
  empty field's default holds the documents that were read, and its wait, with none, is that line
  (`OFFSETS_NO_DOCUMENT` would send the operator to a button that cannot work). `PlateView.
  calibrations_denied: str | None = None` carries it (a new field with a default). Another failure
  of the look (a name the OS refuses) stays one line for its position, as D15 has it. The claim is
  POSIX's (§18.6.1): a Windows account without the right to list may raise something else, and the
  grouping is by the error's class for that reason.
- **D23 `/ui-check`'s summary says whether the block is shown** (the Report's friction, #501). `ui_snap.py`'s
  `_on_screen` ends, for every state, with `offsets block: shown`, `offsets block: hidden`, `offsets
  block: not on this screen` or `offsets block: ?` (the browser refused the read), from
  `get_by_role("button", name=OFFSETS_MEASURE, exact=True, include_hidden=True)` (§18.6.1): none
  counted is *not on this screen* (Panel draws only the screen shown), one counted and `is_visible()`
  false is *hidden*, true is *shown*. `OFFSETS_MEASURE` is the script's copy of the guide's
  `OFFSETS_MEASURE_LABEL` (the script imports nothing of smc at import), and a test pins the two and
  the widget's label together (FM-45). Never an assertion: `SKILL.md` says to read it. The dry-run
  states still show the block hidden or off the screen. Not done: a way for the page to say that the
  block is long at 1280 x 800 (the lead, the list, then the button), which is the owner's walk with a
  newcomer, not a test.

- **D24 The page gives `scan-plan` the held document of the plan's objective, decided at the click**
  (#617; the second half of FM-216, left by D19). After a registration under the 10X, *Lay out the
  fields* at the 40X planned with the profile's size, rotation 0 and no mirror (§18.6.1: the strip
  shows the offset's `assumed` line, the two that say the camera was not used are on the card), where
  the 40X's calibration is in `calibrations/position-<n>.json` and the tool has a parameter for it.
  - **Where.** `PlatePage._prepare`, for `plugin == "scan-plan"` run into the page's own document
    (`doc_path is None`) when the parsed parameters are a `ScanPlanParams`, between
    `RunDocument.load_or_new` and `check_ready`. Every way to run the tool goes through it: *Lay out
    the fields*, the expert view's *Run* of the tool, the next step's *Run* (`on_next`) and the
    `scan-plan` of the chain *Measure the time* (on the worker, after `timing`). `_prepare` parses the
    pairs as given and, when the decision below gives a document, parses again with
    `calibration=<path>` added, so the record's `params` and the run are a typed pair's. **`page_params
    ("scan-plan")` and the next step's pairs are unchanged**: they are read at a view (FM-145: no read
    of the stand) and `on_next` runs the pairs as drawn, so a pair carried in them would be a copy that
    a turn or a new calibration has made old (FM-177, FM-151).
  - **The plan's objective** is `parsed.objective` when it is set (the expert view's field: the tool
    reads it so), else the label the turret reads at the click. A blank one is no objective.
  - **The decision** is one pure function, `plan_calibration` (§18.6.3), that the click, the Wells
    screen's note and the command read (FM-169). The first that holds:
    1. no offer (`plate_objective` is `None`: the plate was not registered from its walls, D2):
       nothing, no note. The calibration is `run.json`'s, where the Stand screen's button writes it
       for such a plate (D19), and `scan-plan` reads it there;
    2. the parameters already hold `calibration` or `pixel_size_um` (`given`): nothing, no note. The
       operator chose; the tool's rules (`given twice`, `not both`, §18.6.1) stay the tool's, and a
       pair the page makes never causes them;
    3. no objective, or a blank one: nothing, no note (the tool says `no objective is in place`);
    4. not `calibration_goes_to_a_document(plate_objective, objective)`, the plan being for the
       plate's own objective: nothing, no note (D19's condition; the plate's calibration is
       `run.json`'s);
    5. no turret position for the objective (`turret_position(labels, objective)` is `None`: the
       labels were not read, two positions carry it, or it is past position 12): nothing, and the note
       says it (`calibrate_position_unknown`);
    6. the held document at that position: **no file**: nothing, the note says `none has been made`;
       **a `problem`** (a failed record, a file that cannot be read, a document of another stand, a
       document made in a dry run for a real plan: `_read_calibration` reads as the tool does):
       nothing, the note says the problem; **no document read because the folder was denied** (D22):
       nothing, the note says the `denied` line;
    7. the document's objective is not the plan's (`calibration_at_its_position`, D21: a turn during
       a run, a relabelled turret): nothing, the note names the objective the file holds;
    8. at the click only, the camera's frame is known and is not the document's `image_shape_px`
       (`CalibrationRead` holds it since #617): **refused** (D25);
    9. else the document, as `Path(read.path).absolute()` (never `resolve()`: FM-24, FM-50), given as
       `calibration=<path>`. Absolute so that the command the page shows runs from any folder, as
       its `--run-doc` does (`command_for`).
  - **Rejected**: `page_params` filling it (a copy, and a read of the stand at every redraw); a mode
    of the tool that takes the document "if it fits" (a change of a tool: m3 §23 keeps a document
    that was asked for refused, and the page is the one that can know what fits before the click);
    copying the document into `run.json` (FM-216: it replaces the registration's calibration);
    sending `objective=` beside the pair so that the tool cannot read another label than the page
    did (a pair nobody typed, closing only the milliseconds between the click's read and the tool's:
    a turn at the handset in that window is a `failed` record that says `the calibration in <path>
    is of <X>, the plan is for <Y>`, loud, **not covered**).
- **D25 What the click reads, and its one refusal.**
  - **Reads**, never the tick's copies (FM-177, FM-151): `_plan_reading` gives the turret's label,
    every position's label and `Camera.image_shape()` in one read a Disconnect waits for, and
    `_held_calibrations()` (D15: twelve `stat`s and at most three reads, 0.1 to 0.2 ms warm,
    §18.6.1) the documents. They are read only when the offer exists, the parameters hold neither
    `calibration` nor `pixel_size_um` and the plan's objective is not the plate's (items 1 to 4,
    asked first), so a layout at the plate's own objective reads no document. A frame that cannot be
    read (no camera, a read that raised, a side under 1) is `None`: nothing is added and nothing is
    refused (unknown beats guessed; the tool then decides, as it did), and a read that raised is one
    WARNING line with the error's class and one line, never kept (FM-98). Nothing here moves or turns
    anything (FM-14, FM-88).
  - **The one refusal** is item 8. The document exists, the Wells screen has said that the plan uses
    it, and the camera's frame is the one thing the tick does not read; the tool would refuse it with
    a `failed` record that replaces the usable plan (measured; FM-206). So `_prepare` returns
    `Field layout: <plan_calibration_frame(...)>` as the outcome, **nothing written and nothing
    started**, before `check_ready`. Every other case the page can see before the click adds nothing
    and **says so before the click** (D26): the tool's own `assumed` lines stay. The frames are
    compared as the tool compares them, `(height, width)` with `==`: a transposed frame is another
    frame (FM-73). The way out is to calibrate again at the objective (the Stand screen's button,
    whose run replaces the document).
  - A dry-run page reads a real document without complaint, and a document made in a dry run is, for
    a real plan, a `problem` (the tool's own rule, through `_read_calibration(dry_run=...)`): nothing
    added, said in the note (FM-182). A chain's `scan-plan` is prepared by the worker after `timing`,
    reads the same, and a refusal ends the chain as any `_prepare` refusal does.
- **D26 The Wells screen says it before the click, and the command says what the click makes.**
  - **A note under *Lay out the fields*** (`layout_calibration_text`, a text pane under `layout_wait`
    that takes no height while it says nothing, `_say`): the line `plan_calibration` gives for the
    objective of the last tick, drawn **by the tick** and by every redraw (a turn at the handset is
    followed at the next tick), from the status's objective and connection, the offer, the view's
    `calibrations` and `calibrations_denied`, the page's copy of the labels and the typed
    `objective`, `calibration` and `pixel_size_um` of the `scan-plan` fields (`null` reads as unset,
    as `parse_params` does). **No stand and no file is read** (FM-145), and the frame is not compared
    (`frame_px=None`: only the click reads the camera). Nothing is drawn with the stand closed or
    without a view. It is a note and never a wait: the button is not disabled by it, since the
    operator may want rotation 0 and the tool's `assumed` lines say it after the plan. It says
    either `Lay out the fields uses the camera calibration of <O> made on <date>
    (calibrations/position-<n>.json): the camera's turn and mirror are measured, not assumed.` or
    `No camera calibration of <O> can be used (<why>): Lay out the fields assumes the profile's pixel
    size, rotation 0 and no mirror, and the positions of cells in the fields will be wrong if the
    camera is turned or mirrored. To get one: Stand screen, Calibrate the camera, with <O> in place.`
  - **The command** under *Lay out the fields* gets `calibration=<the path>` appended to the pairs it
    is given when the same decision gives a path (`_draw_layout_command`: the page's pairs, the typed
    fields, this one), so that the line is the call the click makes (ADR-0006, principle 5) and a
    terminal's run of it plans the same. The tick draws it again **when the path changed** since the
    last drawing, from the pairs of the last redraw (no new read of the run document). It is the
    tick's copy, one tick old after a turn or a new calibration, which the click's own read makes
    harmless.
  - What is designed is what the line must say (what is used or assumed, and where to get it); the
    final words are the owner's walk with a newcomer to confirm (the issue's note).
- **D27 What stays.** The expert view's `calibration` field still works and wins: typed, it is the
  only one in the pairs, the note is silent and the command is the typed one; so does a typed
  `pixel_size_um`, and a typed `objective` is the plan's objective for the decision. The Stand
  screen's routed note (D19) says what uses the document now: `calibrate_stand_routed` ends `Lay out
  the fields (Wells screen) and Measure the offsets between objectives (Plate screen) use it.` (it
  said only the second). The next step's command (the expert view) is the pairs of its last view and
  is **not** changed: its *Run* does give the document at the click, and the *Command* under *Lay out
  the fields* shows the whole call. A plate registered by eye has no offer, and nothing is added for
  it (item 1). The Scan screen has nothing to add: the plan's matrix goes with the plan, which `cells`
  and `route` read (m3 §23). No new button and no new handler (FM-171 is not touched), no tool
  change, no `ui_snap.py` change.

#### 18.6.3 Interface

`smc/ui/guide.py` (pure, no Panel). Constants, with the texts character for character:

```python
CALIBRATIONS_FOLDER = "calibrations"
MAX_POSITIONS = 12
CALIBRATE_DRY_RUN = "a dry run cannot measure the camera; run it without --dry-run"
CALIBRATE_NOT_KNOWN = "the objective in place is not known: wait for the turret to stop turning, or check the stand"
CALIBRATE_NO_OFFER = "the plate is not registered from its walls: calibrate with the Stand screen's button, into the run document"
CALIBRATE_NAMES_NONE = (
    "the button names no objective: wait until it does, then press it again"
)
CALIBRATE_LEAD = "To calibrate the camera at an objective: turn the turret to it (Stand screen, Change objective), bring a well's wall into the image (the arrows, Live), then press the button. The stage moves by about a quarter of the field in X, then in Y, and comes back."
```

```python
def calibration_file(position: int) -> str: ...
def turret_position(labels: Sequence[str], objective: str | None) -> int | None: ...
def calibrate_wait(
    *,
    connected: bool,
    running: str | None,
    live: bool,
    dry_run: bool,
    objective: str | None,
    plate_objective: str,
    light_on: bool | None,
) -> str | None: ...
def calibrate_label(
    objective: str | None, plate_objective: str, *, again: bool
) -> str: ...
def calibrate_is_the_plates(objective: str) -> str: ...
def calibrate_changed(expected: str, now: str) -> str: ...
def calibrate_position_unknown(label: str) -> str: ...
def calibrate_replaces(objective: str, measured: str) -> str: ...
def calibrations_held_heading(folder: str) -> str: ...
def calibration_held_line(
    position: int,
    label: str | None,
    objective: str | None,
    measured: str,
    problem: str | None,
    *,
    plate_objective: str,
    at_position: bool | None,
) -> str: ...
def calibration_missing_line(label: str) -> str: ...
def calibration_note_line(objective: str, note: str) -> str: ...
def calibration_failed(words: str) -> str: ...
```

- `calibration_file(n)` is `position-<n>.json`; `ValueError` outside `1..MAX_POSITIONS`.
  `turret_position` is the index plus one of the **one** label equal to `objective`, `None` for no
  objective, a blank one, no such label, **two** such labels, or a position past `MAX_POSITIONS`.
- `calibrate_wait`: D12's order, `NOT_CONNECTED`, `busy_note(running, live=live)`, `CALIBRATE_DRY_RUN`,
  `CALIBRATE_NOT_KNOWN` (a blank label is not known), `calibrate_is_the_plates`, then (D20)
  `CALIBRATE_LIGHT_OFF` for `light_on is False`, else `None`.
- `calibrate_label`: `Calibrate the camera at another objective` for no objective, a blank one or the
  plate's; `Calibrate the camera again at <objective>` with `again`; else `Calibrate the camera at
  <objective>`.
- `calibrate_is_the_plates(O)`: `<O> is the objective the plate was registered with: its calibration
  is the run document's (Stand screen, Calibrate the camera); turn the turret to an objective to
  measure`. `calibrate_changed(e, n)`: `the objective in place is <n>, not <e> as the button said:
  press it again`. `calibrate_position_unknown(L)`: `the turret position of <L> is not known: its
  labels could not be read, two positions carry that label, or it is past position 12`.
- `calibrate_replaces(O, m)`: `A new calibration replaces the one of <date>: if it fails or is
  stopped, <O> has none until one succeeds.`, `<date>` the first ten characters of `m` when it is an
  ISO time and `an unknown time` otherwise (as `calibration_read_line` shows a date).
  `calibrate_replaces_plate` (D17's text) is deleted by D19.
- `calibrations_held_heading(f)`: `Camera calibrations the page holds, one document per objective, in
  <f>:`. `calibration_held_line`, `calibration_missing_line`, `calibration_note_line` and
  `calibration_failed(w)` (`the last calibration failed: <w>`): D15's lines. Every text is one line
  (`_flat`).
- Changed, text for text: `OFFSETS_NO_DOCUMENT` is `Calibrate the camera at each objective to measure
  (the button above), or give one run document per line.`; `offsets_lead`'s last sentence says `each
  objective of the calibrations below` for `of the documents below`; `error_words` also drops a
  leading `camera-calibration:` and the space after it; the field's label is `Other calibration
  documents (optional), one path per line, in the order the turret turns`, its placeholder `leave empty to measure with the
  calibrations listed above`; the how-to card is titled `Or make a document in a terminal`, its text
  unchanged.

`smc/ui/controller.py`:

```python
@dataclass(frozen=True, slots=True)
class CalibrationRead:
    path: str
    objective: str | None
    measured: str
    problem: str | None
    notes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class HeldCalibration:
    position: int
    read: CalibrationRead
```

```python
PlateView.calibrations: tuple[HeldCalibration, ...] = ()  # a new field with a default


@property
def calibrations_folder(self) -> Path: ...
def calibrate_objective(self, expected: str, pairs: Sequence[str] = ()) -> None: ...
def _held_calibrations(self) -> tuple[HeldCalibration, ...]: ...
def _prepare(..., doc_path: Path | None = None) -> _Prepared | str: ...
def _run_plugin(..., doc_path: Path | None = None) -> _Ended: ...
```

- `calibrations_folder` is `self._run_doc.parent / CALIBRATIONS_FOLDER`, not resolved.
  `_held_calibrations` reads positions 1 to `MAX_POSITIONS` in order, each in a `try` of its own
  (D15), and is called by `view()` (only with an offer) and by `offsets_step`.
- `calibrate_objective`: D13. It raises `RuntimeError` as `run` does (an activity goes, the page is
  closed); every other refusal is the outcome `Camera calibration: <text>` and starts nothing; the
  run is `_prepare("camera-calibration", pairs, doc_path=<the position's path>)` and `_start_activity
  ("camera-calibration", …)`, whose body makes the folder and calls `_run_plugin(…, doc_path=…)`.
- `_read_calibration` fills `notes` from the calibration's `assumed`; nothing else of §18.3 changes,
  and `CalibrationRead`'s default keeps every existing construction valid.
- `offsets_step`: with `calibration_paths(text)` empty it takes D16's default (the held reads, which
  are its `reads`; it reads the turret's labels once for the filter), and with a non-empty one it is
  as before. It still opens nothing while an activity goes (FM-238).

`smc/ui/plate_page.py` (`PlatePageView`): in the block, between `objective_in_place_text` and
`calibrations_input`, `calibrations_held_text`, `calibrate_lead_text` (the constant's text, once),
`offsets_calibrate_button` and `offsets_calibrate_wait`; `_calibrate_for: str | None` (the label the
button names, per tab: FM-151, FM-177); handler `on_offsets_calibrate`, registered through `_handler`
(FM-171), which sends `self._calibrate_for or ""` and `self._typed("camera-calibration")` to
`calibrate_objective` and ticks; drawers: the tick's `_draw_offsets` also sets the button's label,
`disabled` and the wait line (text and flags only, from the status and the last view: FM-145), and
`_draw_offsets_view` draws the list. `calibration_reads_text` is empty while the field is. The
Stand screen's button is D19's (below; D17's note is gone). The button carries `label=` (FM-147);
every text goes through `_say`.

**Added by #557's plan (2026-11-23)**, texts character for character, in `smc/ui/guide.py`:

```python
OFFSETS_MEASURE_LABEL = "Measure the offsets"
CALIBRATE_LIGHT_OFF = "the light reads off, so the camera's frame would be dark and the calibration would fail: switch it on (Light on, in the drive bar), then press the button again"
CALIBRATE_REUSE_ROUTED = "the form's from_run_doc reuses a calibration into the run document, where it would replace the plate's: clear it to calibrate into the objective's own document, or use Run camera-calibration in the expert view"
```

```python
def calibration_goes_to_a_document(
    plate_objective: str | None, objective: str | None
) -> bool: ...
def calibration_at_its_position(
    labels: Sequence[str], position: int, objective: str | None
) -> bool | None: ...
def calibrate_stand_routed(plate_objective: str, objective: str, file: str) -> str: ...
def calibrate_command_folder_note(folder: str) -> str: ...
def calibrate_measured_other(expected: str, measured: str | None, file: str) -> str: ...
def calibration_denied(folder: str, reason: str) -> str: ...
```

- `OFFSETS_MEASURE_LABEL` is the label of *Measure the offsets* (`plate_page.py` uses it; `ui_snap.py`
  holds a copy that a test pins, D23). `calibrate_wait` is changed above (D20); the three texts of
  D19 to D20 are the constants.
- `calibration_goes_to_a_document(P, O)` (D19): `True` exactly when `P` is not `None` (the block is
  offered) and `O` is neither `None` nor blank and `O != P`. It is the one condition the Stand
  screen's note, its command, its disabled state and the controller's route read.
- `calibration_at_its_position(labels, n, O)` (D21): `None` for no labels (they were not read);
  else `True` exactly when `1 <= n <= len(labels)` and `labels[n - 1] == O`, `False` otherwise (a
  position past the labels, an objective that is `None` or blank, another label).
- `calibrate_stand_routed(P, X, f)` (D19): `The plate was registered with <P>: a calibration at <X> here
  is kept in its own document, calibrations/<f>, and the plate's calibration stays as it is.
  Measure the offsets between objectives (Plate screen) uses it.` (`<f>` is `calibration_file(n)`;
  *its last sentence is D27's since #617*). `calibrate_command_folder_note(F)`: `The folder <F> must exist first: the page makes it, a terminal
  does not.`
- `calibrate_measured_other(e, m, f)` (D21): `it measured <m>, not <e> as the button said (the turret
  was turned during the run): <f> holds a calibration of <m> and <e> has none; put <e> in place and
  press the button again`, `<m>` being `an unknown objective` for `None`; the outcome is `Camera
  calibration: ` and this text.
- `calibration_denied(F, r)` (D22): `<F>: the page cannot look into this folder (<r>); which objectives
  have a calibration is not known`.
- `calibration_held_line` (D21): `on_turret` is renamed **`at_position`**, whether the document's
  objective is the label of its own position (`calibration_at_its_position`). With `problem` unset
  and `at_position` `False` the line is `<where>: the document holds a calibration of <named>, not of
  the objective at this position now (the turret was turned during a run, or relabelled since):
  <act>`, `<where>` being the `problem` lines' own (`position <n> (<label>)`, or `position <n>`),
  `<named>` the objective or `an unknown objective`, `<act>` `calibrate <label> again, or type the
  documents to use` with a label and `type the documents to use` without. It replaces D15's `; not on
  the turret now: ...` suffix, which is gone; the `; the plate's objective, not measured from itself`
  suffix is unchanged. All of them are one line (`_flat`).

`smc/ui/controller.py`:

```python
def calibrate_camera(self, expected: str, pairs: Sequence[str] = ()) -> None: ...
def command_for(
    self, plugin, params, *, resume=False, run_doc: Path | None = None
) -> str: ...
def _held_calibrations(self) -> _Held: ...  # NamedTuple: documents, denied
def _turret_reading(self) -> tuple[str | None, tuple[str, ...], bool | None]: ...


PlateView.calibrations_denied: str | None = None  # a new field with a default
```

- `calibrate_camera` (D19) is the Stand screen's click. It raises `RuntimeError` as `run` does; with
  no offer it is `run("camera-calibration", pairs)`; with one it chooses the destination and
  refuses as D19 says, and for a document it shares `calibrate_objective`'s tail (the folder, the
  `_prepare(..., doc_path=...)`, the activity named `camera-calibration`, D21's check after the run)
  and **one private helper for the refusals both buttons make**, so that they refuse alike (FM-169).
  `calibrate_objective` is unchanged for its callers; its objective-is-the-plate's refusal stays.
- `_held_calibrations` (D22) returns `_Held(documents, denied)`; `view()` puts `denied` in
  `PlateView.calibrations_denied` and `documents` in `calibrations`; `_default_calibrations` uses
  `calibration_at_its_position(labels, position, objective) is True` for its filter when the labels
  were read (they filter nothing out when they were not); `offsets_step`'s wait is the `denied` line
  when the field is empty, no document is usable and one was denied.
- `_turret_reading` also reads the light, `LightSource.is_on()` inside the same read: `None` when there
  is none or the read raises (D20).

`smc/ui/plate_page.py`: `_stand_calibrate_for: str | None` (per tab: FM-151, FM-177), written by
`_draw_stand` with the tick's objective; handler `on_stand_calibrate`, registered through `_handler`
(FM-171) **in place of** the `_runner("camera-calibration")` of the Stand screen's button only (the
expert view's *Run* keeps `on_run`), which sends `self._stand_calibrate_for or ""` and the pairs
`on_run` sends (`page_params` and the typed fields) to `calibrate_camera`; a helper that gives the
held document at an objective's position, shared by `_draw_calibrate` and the Stand screen's note
(one decision of `again`, FM-247); `_draw_stand_plate_buttons` draws D19's button state and note
and `_draw_calibrate_command` the routed command with its folder note, all from the status and the last
view (FM-145); `_calibrations_held_lines` passes `at_position`, draws `calibrations_denied` under the
heading and lists no `no calibration yet` while it is set. `scripts/dev/ui_snap.py`: `OFFSETS_MEASURE`
and `_offsets_block_line(page)`, which `_on_screen` appends (D23).

**Added by #617's plan (2026-11-25)**, texts character for character, in `smc/ui/guide.py`:

```python
PLAN_CALIBRATION_NONE_MADE = "none has been made"
```

```python
def plan_calibration_used(objective: str, file: str, measured: str) -> str: ...
def plan_calibration_missing(objective: str, why: str) -> str: ...
def plan_calibration_other_objective(file: str, found: str | None) -> str: ...
def plan_calibration_frame(
    objective: str, file: str, held_px: tuple[int, int], camera_px: tuple[int, int]
) -> str: ...
```

- `plan_calibration_used(O, f, m)` (D26): `Lay out the fields uses the camera calibration of <O> made
  <when> (calibrations/<f>): the camera's turn and mirror are measured, not assumed.` `<when>` is `on
  <the first ten characters of m>` when `m` is an ISO time and `at an unknown time` otherwise, as
  `calibration_held_line` says a date; `<f>` is `calibration_file(position)`.
- `plan_calibration_missing(O, w)` (D26): `No camera calibration of <O> can be used (<w>): Lay out the
  fields assumes the profile's pixel size, rotation 0 and no mirror, and the positions of cells in
  the fields will be wrong if the camera is turned or mirrored. To get one: Stand screen, Calibrate
  the camera, with <O> in place.` `<w>` is, by D24's items, `calibrate_position_unknown(O)`,
  `PLAN_CALIBRATION_NONE_MADE`, the held document's `problem` as it is, the `denied` line as it is,
  or `plan_calibration_other_objective(f, n)`.
- `plan_calibration_other_objective(f, n)` (D24 item 7): `calibrations/<f> holds a calibration of
  <n>`, `<n>` being `an unknown objective` for `None`.
- `plan_calibration_frame(O, f, h, c)` (D25): `the camera calibration of <O> in calibrations/<f> is
  of a frame of <h0> by <h1> px, the camera gives <c0> by <c1> (binning or the region changed):
  calibrate the camera at <O> again (Stand screen, Calibrate the camera)`; the outcome is that text
  after `tool_title("scan-plan")` (`Field layout`), a colon and a space. Every text is one line
  (`_flat`), plain (FM-139: a label and a path come from outside).
- Changed, text for text (D27): `calibrate_stand_routed` ends `... and the plate's calibration stays
  as it is. Lay out the fields (Wells screen) and Measure the offsets between objectives (Plate
  screen) use it.`

`smc/ui/controller.py`:

```python
@dataclass(frozen=True, slots=True)
class PlanCalibration:
    path: Path | None = None
    note: str = ""
    refusal: str | None = None
```

```python
def plan_calibration(
    *,
    plate_objective: str | None,
    objective: str | None,
    given: bool,
    labels: Sequence[str],
    documents: Sequence[HeldCalibration],
    denied: str | None,
    frame_px: tuple[int, int] | None,
) -> PlanCalibration: ...
```

```python
CalibrationRead.image_shape_px: tuple[int, int] | None = None  # new, with a default


def _plan_reading(
    self,
) -> tuple[str | None, tuple[str, ...], tuple[int, int] | None]: ...
def _plan_calibration_for(
    self, doc: RunDocument, parsed: ScanPlanParams
) -> PlanCalibration: ...
```

- `plan_calibration` is D24's list, in its order, and nothing else decides: `path` is the document
  (item 9), `note` the line of items 5 to 7 and of item 9 (`plan_calibration_used`, from the held
  read's objective and time), `""` for items 1 to 4, and `refusal` the text of item 8, with `path`
  `None`. `frame_px` is `None` when the caller does not read the camera (the tick) or could not
  (the click): the frames are then not compared. A `documents` entry is the one whose `position` is
  `turret_position(labels, objective)`.
- `_read_calibration` fills `image_shape_px` from `found.image_shape_px`; nothing else of §18.3
  changes. `_plan_reading` is `_turret_reading` without the light and with the frame: one
  `_reading()`, `(None, (), None)` with the stand closed. *(Pinned by #617's develop session: a
  frame that could not be read never reaches `plan_calibration` at the click, since D25 says
  nothing is added and nothing is refused for it: `_plan_calibration_for` returns
  `PlanCalibration()` before it reads the documents, and `frame_px` is `None` only for the tick.
  A held read with no `image_shape_px` compares no frame either.)*
- `_plan_calibration_for` is D25's reads and the two cheap conditions asked first; it returns a
  `PlanCalibration()` (nothing) for a page with no offer. `_prepare` calls it for `scan-plan` only (`doc_path`
  `None`, the parsed parameters a `ScanPlanParams`), and returns `f"{tool_title(plugin)}: {refusal}"`
  for a refusal, or parses again with the pair for a path.

`smc/ui/plate_page.py` (`PlatePageView`): `layout_calibration_text` under `layout_wait` in
`_wells_region` (a `_wrapped_text()`, hidden while empty); `_plan_calibration_drawn()`, which calls
`plan_calibration` with the status's objective (the typed `objective` if there is one), the view's
offer, labels, `calibrations` and `calibrations_denied`, `given` from the typed `calibration` and
`pixel_size_um`, and `frame_px=None`; `_draw_wells_screen` draws the note from it at every tick;
`_draw_layout_command` appends `calibration=<path>` to its pairs, and the tick calls it again when
the drawn path changed (`_layout_path_drawn`, per tab: FM-151). `_on_field_changed` already calls
`_draw_layout_command`; it draws the note too, since a typed field changes what the decision says.
All from the status and the last view (FM-145).

#### 18.6.4 Tests and failure modes

- `tests/unit/test_ui_guide.py` gains the pure tests of §18.6.3 (names in the plan);
  `tests/unit/test_plate_page_calibrations.py` (new) holds the controller's part on a stub
  `camera-calibration` and the refusals; `tests/unit/test_plate_page_calibrations_view.py` (new, Panel)
  the block's widgets and handlers; `tests/test_plate_page_calibrations_demo.py` (new,
  `@pytest.mark.demo`) the whole chain on `demo-sample` with the shifts: two calibrations made by the
  page, `run.json` byte-identical, the offsets measured with an empty field. #557 edits the same
  four modules and `tests/test_dev_ui_snap.py` (names in its plan), and rewrites the tests that
  pinned D17's note (`calibrate_replaces_plate`, the Stand screen's note, the demo module's assertion
  on it) or `calibrate_wait`'s old signature and `on_turret`.
- **Failure modes**: FM-216 (a document of its own per objective; the registration's document
  never holds two objectives' values, and the page's own Stand-screen button is the second instance
  found), FM-206 (one pure function for what the page foresees: a failed record replaces a usable
  one), FM-177 (the click acts on the label it shows: the turret changes without a tick), FM-169
  (every refusal in the controller), FM-64 and FM-88 (a STOP in the run leaves the stage where it is
  and the other documents alone), FM-14 (nothing here turns the turret: said, and the plan's tests
  assert the turret is where it was), FM-24, FM-50, FM-77 (a file name that is an integer, a path as
  the page was given it, never resolved), FM-98, FM-113, FM-125 (a held document is data; a failure
  is a line), FM-139 (plain text), FM-145 (the tick draws from the status and the last view; the
  read of the documents is `view()`'s and the click's), FM-151 (`_calibrate_for` is the view's), FM-171
  (the handler through `_handler`), FM-172 (what a new calibration replaces is said first), FM-182
  (the block walked on a dry-run page that holds a real registration), FM-229 (an unreadable run
  document is said, not taken for a plate that is not registered), FM-205 (the lines that carry
  a label or a tool's words through the card's bound), FM-210 (a folder that cannot be made, or is
  left behind), FM-238 (the click's read opens nothing while an activity goes), FM-244 (the Scan
  screen's account is `run.json`'s: a calibration run does not write it). **#557 adds**: FM-216 (the
  Stand screen's button now routes into the position's document, D19, and a document is checked
  against its file's position, D21), FM-206 (the light, D20: a row of the tool's "before anything
  moves" list that depends on the stand, read at the click and named, with what stays uncovered),
  FM-177 (the click carries the label for both destinations, and the record is read against it after
  the run, D19, D21), FM-169 (one helper for both buttons' refusals), FM-98 and FM-139 (a folder's
  one line is text, never the error), FM-45 (`ui_snap.py`'s copy of a label is pinned), FM-175 (the
  routed command on a Windows page keeps the quoting note). **FM-216 already has a line** for the
  Stand screen's button (§18.6.1, D17): the develop session of #557 edits its last *Check* to say
  that the button now routes, and FM-206's and FM-177's *Check* with the light and the record; a new
  entry only if a review confirms a kind the tests miss.
- **#617 adds** the tests of D24 to D27 in three new modules (`tests/unit/test_plate_page_plan_calibration.py`,
  the controller's part on a stub `scan-plan` whose `Params` is `ScanPlanParams`;
  `tests/unit/test_plate_page_plan_calibration_view.py`, Panel; `tests/test_plate_page_plan_calibration_demo.py`,
  `@pytest.mark.demo`, the whole chain on `demo-sample` with the camera turned and mirrored) and edits
  `tests/unit/test_ui_guide.py`, the two modules of §18.6.4's first bullet that pin the Stand screen's
  routed note, and `tests/unit/test_plate_page_calibrations.py` for `CalibrationRead.image_shape_px`.
  **Failure modes**: FM-216 (the third instance: a per-objective value that the page's own
  `scan-plan` call did not take from the document the page itself keeps; the page gives it, from the
  document of the objective's turret position, and never copies it into `run.json`), FM-206 (a row
  of the tool's refusals that depends on the stand, the camera's frame, read **at the click** and
  refused before anything is written, where every other row is the note's; a document the tool would
  refuse is never sent), FM-177 and FM-151 (the click reads the turret, the documents and the frame
  again and never sends the tick's copy; a turn at the handset between the tick and the click sends
  the new objective's document or none), FM-169 (one pure function for the note, the command and the
  click), FM-145 (the note and the command are drawn from the status and the last view; the reads are
  the click's), FM-125 and FM-98 (a held document is data; a read that raised is text, nothing kept),
  FM-24 and FM-50 (an absolute path, never resolved; compared with `samefile` or `as_posix`), FM-73
  (a transposed frame is another frame), FM-139 (plain text), FM-175 (the command with a
  `calibration=` path on a Windows page keeps the quoting note), FM-182 (a dry-run page walked), FM-238
  (the held documents are read at a click that `run` has already checked for a busy page, or on the
  worker), FM-45 (every text is asserted whole), FM-14 and FM-88 (nothing here moves or turns
  anything: asserted by the turret's label and the stage's position after the click). **FM-216 and
  FM-206 already have lines**: the develop session of #617 edits FM-216's last *Check* to say that the
  page's `scan-plan` takes the position's document, and FM-206's to name the camera's frame as the
  row read at the click; a new entry only if a review confirms a kind the tests miss.

#### 18.6.5 What this does not do

- It does not calibrate the plate's own objective from the block (the run document's calibration is
  made on the Stand screen, before the registration), turn the turret (the operator does, on the
  Stand screen), delete or move a document, or keep a document per stand: a folder shared by two
  stands holds one position's document of whichever ran last, and the other's reads as `camera-
  calibration was run on <stand>, this is <stand>`.
- It does not write the position's calibration anywhere but its own file. *(It did not give
  `scan-plan` the document of the plan's objective either, M3 §23's parameter being the expert's;
  D24 to D27, #617, do, at the click, for a plate registered from its walls under another
  objective.)* It still gives nothing to a plate registered by eye, whose calibration is
  `run.json`'s, nor to the next step's command (D27), and it does not change `scan-plan`.
- It does not hide or refuse the Stand screen's *Calibrate the camera* (D19 routes it, only for a
  plate registered from its walls under another objective), and does not guard the expert view's
  *Run camera-calibration*, which still writes `run.json`.
- It does not keep the previous document through a failed or stopped calibration (D13), nor judge a
  frame the page has not read (D20): a dark frame whose cause is not the light's switch still replaces
  the position's document, said before the click.

**Not verified (for the owner)**: the block's calibrations at the Ti2-E (a well's wall in the image
at the 10× and the 40× at the plate's height, the run's time, the stage's return), the offsets 4× →
10× and 4× → 40× measured with them, a Windows PC's `calibrations\position-<n>.json` and the
block read by a newcomer. For #557: the Stand screen's button routed at the Ti2-E (the note, the
folder made, the document read back, `run.json` untouched), the light read there (`LightSource.is_on()`
of its lamp) and the refusal it gives, and `Path` denials on a Windows account. For #617: the Wells
screen's note and *Lay out the fields* at the 40× at the Ti2-E (the plan's matrix the document's, the
camera's frame as `Camera.image_shape()` reads it there, the cells' positions of a route landing on the
cells), the command's `calibration=` path pasted in a Windows shell (FM-175), and the note's wording read
by a newcomer (the owner's walk).

## 19. The Plate screen suggests wells the stand can reach (#512)

Fixed by #512's plan (2026-11-16). §17.4.2's centres list names "A1, the last column of
row A and the last row of column 1". On the Ti2-E, whose `[safety] xy_soft_limits_um`
are narrower than a plate in its holder, two of those three wells lie outside the travel,
and *Go to* is refused for them (found in the hardware-session prep of Ti2-E session 5, #512). This
section decides which wells the rows suggest then. It adds no plugin, slot or command and
changes no guard: the layer's refusal of a target outside the soft limits stays, and stays
unforceable. **Merging this section decides it.**

### 19.1 What was measured (2026-11-16, planning #512)

Throwaway scripts that are not committed, on `main` at `dd1b473`, Python 3.13.0,
useq-schema 0.9.2: `holder_estimate(plate, (400, -325), orientation)` for the `[holder]`
of `profiles/nikon-ti2.toml`, against its `xy_soft_limits_um = [[-49000, 49000],
[-29000, 29000]]` (the estimate is the one `goto-well` drives to, M3 §5.5 D2).

- **The issue's positions, reproduced.** `greiner-24-well`, not turned: A1 (−48 225,
  28 850), A6 (49 025, 28 850), D1 (−48 225, −29 500) µm. A1 is inside by 775 µm in X and
  150 µm in Y, A6 outside by 25 µm, D1 by 500 µm. B2 (−28 775, 9 400), B5 (29 575, 9 400)
  and C2 (−28 775, −10 050) are inside by 18 950 µm or more.
- **The wells that are inside, by how far inside.** Margin 0 to 150 µm: A1, A5, C1 (15 wells
  of 24). 151 to 775 µm: B1, B5, C1. 776 to 18 950 µm: B2, B5, C2, the eight wells of rows
  B and C, columns 2 to 5. The same at 1 000 µm turned
  by 180°. The plate's grid is centred on the holder, so a turn renames the wells but
  keeps the block.
- **Other plates on this stand** (margin 1 000 µm): `96-well` B2, B11, G2 (its A1 at
  −49 100 and its A12 at 49 900 µm are outside too), `384-well` C2, C23, N2; `6-well` and
  `12-well` keep their corners (every well is inside). A margin of one well's radius
  would leave `6-well` no well at all (its radius is 17.4 mm, the Y travel 29 mm each way).
- **Cost.** The reach of every well of a plate: 0.1 ms for 24 wells, 4 ms for 1536. The
  Plate screen redraws on an event, never on the tick (FM-145), so there is no cache to
  build.
- **`suggested_refs` has two callers**: `guide.suggested_centres` and
  `sample_refs` (the demo sample's own references, M5 §8.2). No command calls it: the CLI
  takes the operator's wells and says nothing about which to take, except in the plugin
  docs.

### 19.2 Decisions

- **D1 The rows suggest the far corners of the wells the stand can reach.** A well is
  *reachable* when its estimated centre lies `REACH_MARGIN_UM` or more inside the soft limits
  on both axes (the edge counts, as `WellGeometry.contains` counts it). Over the plate's grid
  of names (`all_well_names`, rows by columns) the rows are, in this order, **a** the
  reachable well with the smallest (row, column); **b** the reachable well of a's row with
  the largest column; **c** the reachable well of a's column with the largest row; a well
  named twice is listed once. When every well is reachable this is A1, the last well of row
  A and the last well of column 1, §17.4.2's list as it was: a stand with no soft limits,
  the demo ones included, sees no change. The Ti2-E's `greiner-24-well` gets B2, B5, C2
  (58 mm apart in X, 19 mm in Y, not in a line) and its `96-well` B2, B11, G2.
- **D2 The estimate is the holder's, whatever the pose.** The plan is
  `holder_estimate(plate, [holder] plate_centre_xy_um, orientation)`, never the registered
  plate's: the rows do not move under the operator's hands when a capture or a registration
  changes the page's idea of A1 by hundreds of µm, and a turn renames them by the same rule
  (the block is symmetric about the holder's centre on a plate that is). Without
  `[holder] plate_centre_xy_um` (the *unplaced* map) nothing is placed, and without
  `[safety] xy_soft_limits_um` nothing is cut: the rows are the plate's corners, as they
  were.
- **D3 The margin is a constant, 1 000 µm: `REACH_MARGIN_UM`.** It is the room the
  operator needs after *Go to*: the holder's centre has been 285 µm apart between two
  seatings of the same plate (`[holder] measured`, sessions 2 and 3), and the arrows that
  centre the well by eye are bound by the same limits. 1 000 µm is three and a half times
  that spread, and it puts A1 of the greiner (775 µm inside in X) out of the list. It is
  not the well's radius: that would leave a 6-well nothing, and the wall search is the
  expert view's `plate-walls`, which checks its own walk against the limits before it moves
  and refuses with the well and the side (M3 §5.7); the rows promise a centre, not a wall.
  It is not a profile key: nobody has yet measured a need to tune it, and a key added
  before a session shows one is a number to explain.
- **D4 A plate no well of which is reachable keeps the corners, and says so.** The rows are
  built once (§17.2 D5): an empty list would leave a screen with nothing to press. The
  corners stay, *Go to* is refused on its row with the layer's own words, and the note
  below the rows says why (D5).
- **D5 One line says why the corners are not the rows.** A plain-text pane under the three
  rows, hidden and taking no height while it has nothing to say (§17.3, D12):
  - some wells reachable and the rows are not the corners: `Not the plate's far corners
    (A1, A6 and D1): the stage's soft limits cut them, as the holder places this plate.`
    (the corners are `suggested_refs`, joined with commas and `and`: `A1 and A4` for two,
    `A1` for one);
  - no well reachable: `No well of this plate lies inside the stage's soft limits as the
    holder places it, so Go to will be refused: check the profile's [holder] and [safety].`
  - otherwise, and whenever D2 says nothing is cut, the pane is empty.
- **D6 The operator naming the wells is not built.** A choice of three wells on the guided
  screen would be one more control on a screen kept to a few, and the three that are
  suggested are far apart on every plate the Ti2-E takes (D1). The map's
  click in the expert view stays the one way to capture another well, and a capture of
  another well is listed after the three (§17.4.2). Revisit it when a stand's travel holds
  fewer than three wells of a plate.
- **D7 A profile whose `[sample]` is of the page's plate keeps the corners.** The sample's
  own references are the plate's corners (§8.2) and a row then says `known from the
  profile's sample`: the rows must name the wells the references name. The test is the
  profile's (`sample_plate == plate`), never `registers_from_sample`, which turns false at
  the first capture and would reshuffle the rows then (D2). No profile has both a
  `[sample]` and soft limits today; this keeps the two sources of truth one.

### 19.3 The interface

`smc/plugins/plate_registration/algorithm.py`, beside `suggested_refs`, whose behaviour
does not change:

```python
REACH_MARGIN_UM = 1000.0


def reachable_refs(
    plan: useq.WellPlatePlan,
    xy_limits_um: tuple[tuple[float, float], tuple[float, float]],
    *,
    margin_um: float = REACH_MARGIN_UM,
) -> tuple[str, ...]: ...
```

`xy_limits_um` is `((x_low, x_high), (y_low, y_high))`, as `[safety]` has it. The result is
D1's rule over the wells whose `plan` position is inside both ranges, shrunk by
`margin_um`; `()` when there is none. Raises `ValueError` for a `margin_um` that is
negative or not finite, as `WellGeometry.contains` does. Positions come from one
`plan.all_well_positions` call, as `nominal_offsets` does (never one `well_geometry` per
well, FM-145).

`smc/ui/guide.py` (pure):

```python
def suggested_centres(
    plate: str,
    *,
    holder_centre_um: tuple[float, float] | None = None,
    orientation: PlateOrientation = "not-turned",
    xy_limits_um: tuple[tuple[float, float], tuple[float, float]] | None = None,
) -> tuple[str, ...]: ...


def centres_reach_note(
    plate: str,
    *,
    holder_centre_um: tuple[float, float] | None = None,
    orientation: PlateOrientation = "not-turned",
    xy_limits_um: tuple[tuple[float, float], tuple[float, float]] | None = None,
) -> str: ...
```

With a `holder_centre_um` and `xy_limits_um` both given, `suggested_centres` is
`reachable_refs(holder_estimate(plate, holder_centre_um, orientation), xy_limits_um)`, and
`suggested_refs(plate)` when that is empty or when either is `None` (D2, D4).
`centres_reach_note` is D5's text for the same arguments, `""` when nothing is cut. Both
raise `ValueError` for a plate `useq` does not know, as today. The two texts are the
constants `CENTRES_CUT_NOTE` (with `{corners}`) and `CENTRES_UNREACHABLE_NOTE`.
`centre_rows` gains `suggested: Sequence[str] | None = None` (`None` means the plate's
own `suggested_centres(plate)`, as before); every other line of it is unchanged.

`smc/ui/controller.py`: `PlatePage.suggested_centres()` and `PlatePage.centres_reach_note()`
call the two with the page's plate, `profile.holder.plate_centre_xy_um`, `self.orientation`
and `profile.safety.xy_soft_limits_um`: the profile is the page's for its whole life, and the
limits are the ones `Microscope` builds its `Safety` from. With `sample_plate == plate`
(D7) they pass no holder and no limits, so the rows are the corners and the note is empty.

`smc/ui/plate_page.py`: `_draw_plate_screen` passes `suggested=page.suggested_centres()` to
`centre_rows` and says `page.centres_reach_note()` in a new `self.reach_note` pane
(`_wrapped_text()`, hidden, drawn with `_say`), listed in `screens["plate"]` right after the
three rows and before `other_captures` (FM-171's guard walks `screens`).

### 19.4 Tests and failure modes

- `tests/unit/test_plate_registration.py`: `reachable_refs` on the Ti2-E's numbers (D1, typed
  out), the margin (700 µm against A1's 775: B1, B5, C1; 1 000 µm: B2, B5, C2), the edge, a
  travel that holds the plate (the corners, for several plates), a travel that holds no
  well (`()`), the margin's refusals, and a `hypothesis` property: every well returned has
  its centre inside the limits by the margin.
- `tests/unit/test_ui_guide.py`: `suggested_centres` and `centres_reach_note` (the three
  states, both orientations, no holder, no limits), `centre_rows` with `suggested`, and the
  layer's own test: `Safety(...).check_xy_target_um` accepts the centre of every suggested
  well and refuses A6 and D1.
- `tests/unit/test_plate_page_stand_plate_view.py`: the rows, the buttons and the note on a
  page whose profile has the Ti2-E's limits and holder; the rows after a capture and after
  a registered plate; the note hidden on a stand with no limits; the corners kept with a
  `[sample]` of the plate (D7).
- A demo test (`@pytest.mark.demo`): the real `goto-well` drives to each suggested well on
  such a stand, and `A6` is refused with the layer's text.
- **Failure modes**: FM-169 (the layer's refusal stays the guard; the suggestion is a
  courtesy), FM-206 (the page foresees a refusal from the state it holds: the profile's
  limits and holder), FM-217 (the rows are suggestions from an estimate, and the note says
  what it was estimated from), FM-145 (no `well_geometry` per well), FM-151 (the plate and
  the orientation are in the shared state, and the profile does not change), FM-139 (plain
  text). **New entry**, named by its text: *a list of suggested targets built without the
  guard those targets must pass* (§17.4.2's A6 and D1).

### 19.5 What this does not do

- It does not change a soft limit, `suggested_refs`, `sample_refs`, `goto-well` or a guard,
  and does not make a refusal forceable.
- It does not cut the Wells screen's choice or `scan-plan`'s fields by the soft limits: a
  well the operator clicks outside the travel is refused at the move, as it is today. That is
  its own question, and the owner has not asked it.
- It does not make the guided path reach the offsets step: *Register the plate* runs
  `plate-registration`, while §18 needs a plate from `plate-walls` (the issue's last
  paragraph). That is §17.4.2's other-ways line and §18's D2, not this change.
- It does not look at the wall search of `plate-walls` (D3), nor at a well's fields.

**Not verified (for the owner)**: the rows at the Ti2-E with the plate in its holder (that
B2, B5 and C2 are reachable by *Go to* and that a well centred there by eye stays inside
the travel); the 1 000 µm margin against a seating that is further off than the two
measured; the note read by a newcomer.

## 20. The page says how to lock again after a tool switched the autofocus off (#546)

Fixed by #546's plan (2026-11-18). At the Ti2-E (session 5, F10), *Measure the time*
timed the PFS lock at offset 7808 and then switched PFS off before its 9 mm probe, as
§17.12 D18 and m3 §12 say. The chain's line ended `Assumed: the autofocus was switched off
before anything moved, so that no lock crossed a well's wall: engage it again on the
sample.` The checklist had the operator *Disconnect* and run `smc autofocus engage`,
which refused: the offsets seen locked live in the `MMAutofocus` of the process that
opened the stand (m2 §12.2 D1), and each `smc` command opens it anew. The operator redid
a lock from the floor. The page's own *Autofocus on*, in the connection that had read
7808 locked, was not tried, and nothing on the page named it. This section adds three
texts and one field of the status. It adds no plugin, slot, command or guard, and changes
no guard: the unseen-offset refusal stays, and stays unforceable. **Merging this section
decides it.**

### 20.1 What was measured (2026-11-18, planning #546)

Throwaway scripts, not committed, on `main` at `1aeee0e`, Python 3.13, on
`FakeCore.demo_like()` with `Profile.demo()` plus `[autofocus] engage_drives_z_to_offset
= true` and `[safety] max_engage_excursion_um = 50`:

- Before any lock, the page's `PlatePage.autofocus(True)` is refused with m2 §12.5's
  unseen-offset text (`offset 0 has not been seen locked with objective 'Nikon 10X S
  Fluor' since the stand was opened (seen: none)`).
- With the offset set to 7808 and the autofocus switched on at the "stand"
  (`core.enableContinuousFocus(True)`), `PlatePage.run("timing", ["repeats=1"])` and
  `run_chain(("timing",), {"timing": ["repeats=1"]})` both end `done`, with the autofocus
  off and the offset still 7808. `PlatePage.autofocus(True)` then ends `autofocus engage:
  autofocus locked`, with one `enableContinuousFocus(True)` and nothing else sent: no
  offset written, no floor step, Z where it was. **So the page's *Autofocus on* already
  locks again at the timed offset in the same connection; no code of the layer changes.**
- A second `Microscope.from_core` on the same core (what another `smc` command is) refuses
  `engage()` at 7808 with `(seen: none)`.
- `PageStatus.autofocus` is `describe_autofocus(state)`'s words (`autofocus locked`,
  `autofocus off`, `autofocus on, not locked`, `autofocus ?`) from the tick's one
  `Microscope.state()` read; the state's `autofocus_engaged` and `autofocus_locked` are
  not on the status, and FM-155 forbids deciding from the words.

### 20.2 Decisions

- **D1 The status carries whether the autofocus reads locked.** `PageStatus` gains
  `autofocus_locked: bool | None = None` (last field). It comes from the same
  `Microscope.state()` read as `autofocus` (no new read on the tick, FM-178): `None` while
  the stand is closed, without an autofocus, or when `autofocus_known(state)` is false;
  otherwise it is `False` when the autofocus reads off, `True` when it is on and locked,
  and `None` when it is on and not locked (PFS searching). **Amended before the merge by
  the owner's decision on #546 (option a)**: the first plan folded on and not locked into
  `False`, and the Scan note then said the scan would not use an autofocus that the scan
  refuses (FM-252); while PFS searches, in the documented first lock from below, no note
  is drawn, and the strip's `autofocus on, not locked` is the only word. During an
  activity it is the latest read's, as every stand field is. Every tab draws the same
  (FM-151).
- **D2 The Wells screen says how to lock again after *Measure the time*.** Under the
  chain's line (`wells_chain_text`), a plain-text pane `wells_relock_text` says
  `RELOCK_NOTE` when the chain whose line the Wells screen draws (label
  `MEASURE_THE_TIME`) has ended (`current is None`), the page is not a dry run, and
  `autofocus_locked is False`; otherwise it is empty and takes no height (`_say`). The
  condition is the read, never the tool's own flag or the words of its `assumed` line
  (FM-155): an autofocus the timing found off, or one the operator locked again at the
  stand's own controls since, is drawn as it reads. The chain's line itself is unchanged:
  it quotes the tool's `assumed` line, which is the plugin's, for the CLI too.
  **Amended by #592 (§17.12.12 D39, D40)**: the note **leaves with the chain's line**, by
  decision, and it says nothing **while the stand is halted** (*Autofocus on* is refused then;
  the strip says `HALTED` and *Resume* is on the page).
- **D3 The Scan screen says it before the click.** A plain-text pane `scan_lock_text`,
  right after `scan_wait_text` on the Scan screen, says `SCAN_NEEDS_A_LOCK` when the scan's
  `autofocus` field means `required`, and `SCAN_WITHOUT_A_LOCK` when it means
  `if-engaged`, in both cases only while the page is connected, not a dry run, no activity
  goes, and `autofocus_locked is False` (the autofocus reads off). `off`, an unknown read
  (`None`: the strip says `autofocus ?`, or `autofocus on, not locked` while PFS
  searches), and a value the tool would refuse say nothing. What the field means is
  its value as the click would send it: the widget's text stripped, or the tool's default
  when it is empty, each through `plain_default`. It is a note, not a wait: *Start the
  scan* and *Continue the scan* stay enabled. The scan's own check (`_check_autofocus`) is
  the one guard (FM-169), and a status about a second old must not hold a button the
  operator may press right after locking at the stand. It is drawn whether *Start the
  scan* or the checkpoint's two buttons are offered: a refused `required` start is a
  failed scan, and its end line is the plugin's text (`engage PFS on the stand and let it
  lock on the sample before the scan`); the note under it names the page's button. **Both
  texts carry the condition of D2's** (`if this page has read the offset now set locked
  since Connect`; the owner's decision on #546, option c): after a fresh Connect no lock
  has been read, the status does not say which offsets were, and *Autofocus on* is then
  refused by design (m2 §12.5). The note is shown on every default scan of such a stand
  until a lock has been read; the refusal of a click is a finding, not a hazard (no
  motion). **Amended by #592 (§17.12.12 D40)**: both texts are also silent **while the stand
  is halted** (a STOP switches the autofocus off, so it reads off and the note would advise a
  click the halt refuses).
- **D4 Not on a dry-run page.** *Autofocus on* sends nothing in a dry run, so pressing it
  never locks: both notes say nothing there (FM-182). `timing` refuses a dry run anyway
  (§17.12.11 D33).
- **D5 The console refusal says that another process's lock does not count.** m2 §12.5's
  unseen-offset reason gains, after `(seen: …)`: `; each smc command and each Connect of
  the page opens the stand anew, so a lock read by another one does not count`. It is the
  layer's one text for the refusal, so the page's outcome says it too, and the relock's
  `AutofocusLostError`, which embeds the reason, carries it. The refusal itself does not
  change (m2 §12.2 D1).
- **D6 The plugins' `AUTOFOCUS_OFF_LINE` does not change.** It is shared by `plate-walls`,
  `objective-offsets`, `plate-check` and `timing`, and is read on the CLI, where no
  *Autofocus on* exists; naming a page's button there would be wrong in a terminal. The
  page adds its line beside it (D2, D3).

### 20.3 The interface

`smc/ui/guide.py` (pure):

```python
RELOCK_NOTE = (
    "The autofocus is not locked: Autofocus on, under the image, locks it again at the "
    "offset now set if this page has read that offset locked since Connect. After a "
    "Disconnect, or from smc autofocus engage in a terminal, no lock has been read, and "
    "the engage is refused."
)
SCAN_NEEDS_A_LOCK = (
    "Autofocus is required and it is not locked, so the scan will refuse to start: "
    "press Autofocus on, under the image, first, if this page has read the offset now "
    "set locked since Connect."
)
SCAN_WITHOUT_A_LOCK = (
    "The autofocus is not locked, so the scan will not use it (if-engaged): press "
    "Autofocus on, under the image, to scan with it, if this page has read the offset "
    "now set locked since Connect."
)


def relock_note(
    chain: ChainStatus | None,
    *,
    autofocus_locked: bool | None,
    dry_run: bool,
    halted: bool,
) -> str: ...


def scan_lock_note(
    mode: str, *, autofocus_locked: bool | None, dry_run: bool, halted: bool
) -> str: ...
```

(`halted` was added by #592, §17.12.12 D40: a keyword with no default, so that a caller
decides and a new one cannot forget it.)

`relock_note` is D2's rule: `RELOCK_NOTE` when `chain` is not `None`, has `plugins`, its
`label` is `MEASURE_THE_TIME`, `current is None`, `not dry_run`, `not halted` and
`autofocus_locked is False`; `""` otherwise. `scan_lock_note` is D3's text for `mode`
(already through `plain_default`): `SCAN_NEEDS_A_LOCK` for `"required"`,
`SCAN_WITHOUT_A_LOCK` for `"if-engaged"`, each only when `not dry_run`, `not halted` and
`autofocus_locked is False`; `""` for any other mode or state. The view passes the connection and the activity by not calling it
(D3). Both return plain text (FM-139).

`smc/ui/controller.py`: `PageStatus.autofocus_locked` (D1), filled where `autofocus` is
(`_StandRead` gains the same field; the closed and failed reads leave it `None`).
`smc/hardware/backends/mm.py`: D5's clause in `_check_engage`'s unseen-offset `reason`.

`smc/ui/plate_page.py`: `wells_relock_text` and `scan_lock_text` (`_wrapped_text()`,
hidden), listed in `_wells_region` right after `wells_chain_text` and in `screens["scan"]`
right after `scan_wait_text` (FM-171's guard walks `screens`). `_draw_chain_line(status)`
draws `wells_relock_text`; `_draw_wells_scan_buttons` draws `scan_lock_text` from
`self._status` and the scan's `autofocus` field (`_AUTOFOCUS_FIELD`, `tool_fields`,
`_field_defaults`), `""` with the stand closed, while an activity goes, or when `scan`
did not load.

### 20.4 Tests and failure modes

- A page test on the declared fake stand (§20.1's set-up): the operator's lock at 7808,
  *Measure the time*'s `timing` through `run_chain`, then `autofocus(True)`: the outcome is
  `autofocus engage: autofocus locked`, the offset is still 7808, one switch-on and nothing
  else was sent, Z did not move. The same stand opened a second time refuses with D5's
  whole text.
- `tests/unit/test_ui_guide.py`: `relock_note` and `scan_lock_note` over each condition,
  one input changed at a time, whole texts (FM-45).
- The controller's `autofocus_locked` for locked (`True`), off (`False`), on and not
  locked (`None`), a failed read and a closed stand; and the two panes driven through the
  real read of an autofocus that is on and not locked, which say nothing (FM-252).
- The view: each pane drawn and empty in its states, on a page with a fake status.
- **Added by #592** (§17.12.12 D39, D40): both functions over `halted` (True says nothing,
  one input changed at a time), both panes on a page whose stand was halted by a STOP
  (empty) and after *Resume* (drawn again, from the same read), and the Wells note after a
  Snap (gone with the chain's line, the autofocus still reading off: D39's decision, pinned).
- **Failure modes**: FM-155 (the notes follow the read, not the tool's flag or its
  words), FM-178 (no new read on the tick), FM-169 (the notes never disable a button; the
  scan's check stays the guard), FM-182 (dry run), FM-151 (from the status every tab
  reads), FM-139 (plain text), FM-45, FM-44. **New entry**, named by its text: *a guard's
  memory that lives in one process, advised as a step to a command that opens another*
  (F10: the checklist planned a console engage that could never pass).

### 20.5 What this does not do

- It does not change the seen offsets, the engage check, the first lock from below or the
  unseen-offset refusal; a console engage still cannot use a lock a page read (D5 says so).
- It does not engage the autofocus for the operator after `timing`, nor make the scan
  switch it on: engaging drives Z (m3 §12, FM-129), and it stays the operator's click.
- It does not add notes after the other tools that share `AUTOFOCUS_OFF_LINE`
  (`plate-walls`, `objective-offsets`, `plate-check`): the Scan screen's note (D3) covers
  the scan that follows any of them.

**Not verified (for the owner)**: *Autofocus on* at the Ti2-E after *Measure the time*, in
the same connection, at the 10× and at the 40× (that PFS locks again at the timed offset
with Z within the band); the three texts read at the stand.

## 21. The Results screen chooses how `route` selects and orders the fields (#569)

Fixed by #569's plan (2026-11-23). Since #567 `route` takes a selector and an orderer by
name (algorithms §5.6), and `smc run route --param selector=my-selector` runs a
collaborator's algorithm. The page offers the four parameters as four plain text fields
under *Advanced* (§21.1): choosing an algorithm there means knowing its name and writing
JSON. This section is the page's half of the issue pair of algorithms §7.2: the *Route*
row of the Results screen offers the installed selectors and orderers, each with its
summary, their parameters as fields, and a preset keeps what was entered; the map and the
report show a stop's score. It adds no plugin, slot, command, key of the run document or
guard, and changes none: `route` still validates everything the page sends it, with the
words it has. **Merging this section decides it.**

### 21.1 What was measured (2026-11-23, planning #569)

Throwaway scripts, not committed, on `main` at `ef80c91`, in the worktree's own `.venv`
(Python 3.13.0, Panel 1.10.0, macOS):

- **What the page offers today.** `describe_params(RouteParams)` has `selector` (`str`,
  default `'most-cells'`), `selector_params` (`dict[str, JsonValue]`, `{}`), `orderer`
  (`'nearest'`) and `orderer_params`. `KEY_PARAMS["route"]` names two keys, so the four are
  `TextInput`s under *Advanced*, and the row's *Choices and command* holds `labels` and
  `fields_per_well` only (`RESULT_CHOICES`).
- **The registry.** `selector_names()` is `('most-cells',)`, `orderer_names()` is
  `('as-chosen', 'nearest')`; `selector('most-cells').Params` is `MostCellsParams`, whose
  fields are `min_cells` and `candidate_step_fraction`, the two `RouteParams` keeps for it
  (algorithms §5.4). `describe_params` reads a selector's `Params` (a `SelectorParams`, not a
  `PluginParams`). Importing `smc.selection.registry` and calling `selectors()` leaves
  `pymmcore_plus` out of `sys.modules`.
- **The CLI's rule on a selector's `Params`.** `parse_params(Params, pairs)` works at run
  time on a `SelectorParams` subclass (mypy wants a `cast`: its bound is `PluginParams`). On a
  model of a float, an int, a `tuple[str, ...]`, a bool and a str, the pairs
  `min_density_per_mm2=20`, `keep=4`, `tags=["a","b"]`, `on=yes`, `mode=20` give, through
  `model_dump(mode="json")` and `json.dumps`,
  `{"min_density_per_mm2": 20.0, "keep": 4, "tags": ["a", "b"], "on": true, "mode": "20"}`.
  A bad value raises `ParamsError` whose `problems` is a tuple of one line per key
  (`keep: Input should be a valid integer, unable to parse string as an integer`).
- **What `route` says** (`parse_params(RouteParams, ...)`): `selector: Value error,
  selector 'nope' is not registered; known: most-cells`; `parameters: Value error,
  selector_params: x: Extra inputs are not permitted` (also for `orderer_params`);
  `orderer=as-chosen` with `min_cells=2` is accepted. The refusal of `min_cells` beside
  *another* selector was **not** measured (only `most-cells` was registered); algorithms
  §5.6 says it, and a test with a second selector registered shows it.
- **Panel's `Select`.** A value that is not among its `options` is assigned with no
  exception and no warning (warnings as errors), fires the watcher and draws blank; the value
  stays when `options` are replaced (Panel 1.10.0). Panel 1.9.x, which the py3.10 job
  resolves, was **not** measured: the page adds an option before it assigns a name.
- **Presets, by reading** `smc/plugins/presets.py` and `PlatePage.save_preset`: `check_preset`
  looks at keys and never at values, so a preset naming a selector that is not installed
  loads; `save_preset` validates the pairs through `parse_params(RouteParams, ...)`, so a
  preset whose `selector_params` the selector refuses is not written.
- **The map.** The route is a `figure.line` and a `figure.scatter` of 5 px circles over
  `route_source` (columns `x`, `y`, `order`, `well`); the hover is the wells' only
  (`self.hover.renderers = [renderer]` in `_ensure_renderer`), and `RouteStop` holds the
  order, the well and the position.
- **The report.** `_route_fields` draws a stop as a rectangle with
  `<title>name: held</title>` and the number `order + 1`; the route's `assumed` lines, which
  name a selector or an orderer other than the default (algorithms §5.8), are already under
  *What was assumed*. `RoutePosition.score` and `.measures` are finite (`SlotValue`'s
  `allow_inf_nan=False`). `f"{score:.3g}"` of `0.0`, `0.823456` and `1234.5678` is `0`,
  `0.823` and `1.23e+03`; `smc.data.draw.label_of` writes `3 (0.823)` with the same rule.

### 21.2 Decisions

- **D1 The two names are the tools' own fields, as `Select`s.** In the route row's closed
  *Choices and command* card, after `labels` and `fields_per_well`, come *Select the fields
  with* and *Visit the fields in this order*. Each is `tool_fields["route"]["selector"]`
  (`["orderer"]`): the same instance in the expert view's *Advanced* (D5 of §17.2), so a
  run, a chain, a preset, the *from …* line, the command and the preset note read it as they
  read any field. Its `.value` is a `str`: `""` for the default entry, as an empty field
  means the tool's default everywhere on the page, and the algorithm's name for any other.
  The default's name is read from the route tool's row (`_field_defaults[("route",
  "selector")]` through `plain_default`), never written in the page. Options are `{label:
  value}`: the default first (value `""`), then the others by name; a label is
  `<name> (default) — <summary>` or `<name> — <summary>`, the summary cut at 80 characters
  with `…`. `RESULT_CHOICES["route"]` becomes `("labels", "fields_per_well", "selector",
  "orderer")`, so each Select has the *from …* line of the other choices: *the tool's
  default: most-cells*, *typed on this page*, *from the preset X*.
- **D2 The summary of the chosen algorithm is under its Select, whole.** The label is cut
  and a closed `<select>` clips; a plain-text pane (`_wrapped_text`, hidden while empty)
  holds the chosen algorithm's summary, or `NOT_INSTALLED` for a value that is not an
  installed name (D6).
- **D3 The parameters of the chosen algorithm are fields under its Select.** One group per
  algorithm, a `pn.Column` built once, only the chosen algorithm's group visible. For an
  algorithm named in `ROUTE_OWN_PARAMS` (`most-cells`: `min_cells` and `candidate_step_fraction`, the two
  parameters `RouteParams` keeps for it) the group is `route`'s own two fields, the same
  instances as in *Advanced* (so a preset and a profile fill them as they do). For any other
  algorithm, one `TextInput` per row of `describe_params(Params)`: `label` the key,
  `placeholder` `plain_default(default)`, `description` `<type>  <notes>`, as
  `_tool_section` makes a tool's own. An algorithm with no row has no group: the built-in
  orderers show a Select and a summary, nothing else.
- **D4 The JSON text is the truth, and the group's fields edit it.** `selector_params` and
  `orderer_params` stay as they are, `TextInput`s in *Advanced*, because a preset, a run and a
  command carry them as the one pair `selector_params={...}` (§10.1: a preset *is* the
  command's call). The fields of a group (not the route's own two) follow them both ways, with
  `_syncing_algorithms` set while the page itself writes, so that neither direction calls the
  other:
  - *fields to text*: an edit of a field rewrites the whole text: `algorithm_params_text(model,
    values)` of the group's fields, `""` when all are blank; a problem it returns is drawn in
    the group's note;
  - *text to fields*: a change of the text that the page did not write (a preset's load, an
    edit in the expert view, the end of `_fill_fields`) puts each key's text in its field and
    empties the fields the text does not hold: `params_from_text(text, model)`. A key the
    algorithm lacks, or a text that is not a JSON object, is named in the note
    (`UNKNOWN_KEYS`, `NOT_A_JSON_OBJECT`) and left in the text: Run refuses it with `route`'s
    own words, which a rewrite would hide. The next edit of a field rewrites the text whole
    and the note goes.
  - **A value the algorithm refuses is kept as typed**: `algorithm_params_text` puts the typed
    strings in the JSON object (`{"keep": "abc"}`) and returns the problem, so that the
    run's refusal, `selector_params: keep: Input should be a valid integer …`, names the
    same key as the note. An accepted value is typed (`20.0`, `true`, `["a", "b"]`): the
    run document records what `smc run --param 'selector_params={"x": 20}'` records.
- **D5 A change of algorithm drops what belonged to the old one.** A Select that changes (the
  operator's, not a load's) empties its own text (`selector_params`, `orderer_params`) and,
  for the selector, the route fields of the algorithm it left when that is in
  `ROUTE_OWN_PARAMS` (`min_cells` and `candidate_step_fraction`: `route` refuses a value
  other than their default beside another selector, so they must not travel hidden), then
  fills the new group from the empty text. The old group's hidden fields are emptied the
  next time they are chosen, by the same fill. A preset's load assigns every field as it
  holds it and is not "a change" (D6).
- **D6 A name that is not an option is shown, not lost.** A preset or the profile's
  `[suggest.route]` may name an algorithm that is not installed on this PC (values are never
  checked on load). Before it assigns such a value to a Select, the page adds the option
  `{"<name> (not installed)": "<name>"}`, so the Select says what the preset says; the summary
  pane says `NOT_INSTALLED`; no group is visible; Run is refused by `route` with the
  registered names (§21.1). The option stays until the page is reloaded.
- **D7 No algorithm, or one that does not load.** The names are read from the registry once,
  with the tools, never by the tick (FM-145): `PlatePage.algorithms(kind)`, from
  `selector_names()` and `orderer_names()`, then `selector(name)` or `orderer(name)` for
  each, and `describe_params` of its `Params`. An algorithm that raises on either is **no
  option and a line of `problems`**, in the registry's own words (`selector 'x' could not be
  imported: ModuleNotFoundError: …`; a `describe_params` failure is `<kind> <name>:
  <Type>: <message>`), as a plugin's is (FM-113): text, never the exception (FM-98). A kind
  with **no** installed algorithm (a venv not reinstalled after the entry points were
  written, FM-112) keeps its generic `TextInput` and one line of `problems`, the registry's
  refusal for the default name. A `route` that did not load builds none of this.
- **D8 Where the fields are drawn.** Built with the route row (`_build_results`: the card's
  `inside` list gains, after a choice that has them, its summary pane, its note and its
  group); drawn by `_draw_algorithm_choices()`: the summary, the note, which group is
  visible. Called at the end of the build, from `_on_field_changed` (after the sync of D4 and
  D5, which it runs first: one watcher per widget, so the order is not Panel's), and at the
  end of `_fill_fields` after its guard is down (a load must also fill the groups). The tick
  and `refresh()` do not call it (FM-145, FM-151: another tab's change comes through the
  shared preset and the shared run document, which this page draws as it does the other
  fields).
- **D9 One text for a score.** `score_text(score)` is `f"{score:.3g}"` and `measures_text(
  measures)` is `key value` pairs sorted by key, at most six, then `, +N more`, both in
  `smc/plugins/slots/route.py` next to `RoutePosition`; the page's hover and the report
  import them, and a test pins `score_text` to the rule of `smc.data.draw.label_of`
  (the drawing of §6 writes `3 (0.823)`).
- **D10 The map says what a stop is.** `RouteStop` gains `name`, `score` and `measures`
  (all with defaults, so every caller that builds one by position stays valid);
  `route_source` gains a `tip` column, one text per stop (`stop_tip`: `A1_r002 (visit 3)`,
  then `, score 0.823` when it has one, then `; density_per_mm2 41.2, nn_median_um 35` when
  it has measures); the route's circles are `self.route_points`, and `_ensure_renderer`
  sets `self.hover.renderers = [renderer, self.route_points]`. The frame renderer stays in
  no hover's list (FM-174). A stop of the default route has a tip too (its name and visit):
  the map's route was not hoverable before, and `docs/ui/plate-page.md` says so.
- **D11 The report shows the score in two places, and only when there is one.** A stop's
  field `<title>` (hover) ends `, score 0.823` and, with measures, ` (density_per_mm2 41.2,
  …)` after `name: held`; a well that has a stop with a score gets one line under its
  counts, `<p class="counts scores">Selector scores: E8_r000 0.823, E8_r001 0.791, and 3
  more</p>` (the stops in visiting order that have a score, the first 12, then `and N
  more`; `counts` is the class that already gives the line its style, so the stylesheet is
  not touched). No visible number is added in the drawing: a 40× field is smaller than a
  score's text at the number's font. A route with no score on any stop is written **byte
  for byte as before**. Every name and key in them is escaped (FM-139).
- **D12 What `route` is sent is what the card shows.** `_typed("route")` is unchanged: the
  non-empty fields in the tool's order. The command under the row, a click on *Run*, *Run all
  that are left* and *Save as* read it. `selector=my-selector` and
  `selector_params={"min_density_per_mm2": 20.0}` are pairs like `labels=["single",
  "doublet"]`, and the Windows note under every command (`posix_quoting_note`, FM-175) holds
  for them; on Windows the saved preset is the way in.

### 21.3 The interface

`smc/plugins/slots/route.py` (public, in `__all__`):

```python
def score_text(score: float) -> str: ...


def measures_text(measures: Mapping[str, float], *, limit: int = 6) -> str: ...
```

`smc/ui/selection.py` (new, pure: no Panel, no Bokeh, no registry; `cast` of the model for
`parse_params`, with the reason in a comment):

```python
#: The algorithms whose parameters are fields of RouteParams itself (algorithms §5.6).
ROUTE_OWN_PARAMS: Mapping[str, tuple[str, ...]] = {
    "most-cells": ("min_cells", "candidate_step_fraction")
}
SELECT_LABEL = "Select the fields with"
ORDER_LABEL = "Visit the fields in this order"
LABEL_SUMMARY_CHARS = 80
NOT_INSTALLED = "{name} is not installed on this PC; installed: {names}."
UNKNOWN_KEYS = (
    "{carrier} also holds {keys}, which {name} does not take: Run will refuse it."
)
NOT_A_JSON_OBJECT = "{carrier} is not a JSON object ({problem}): Run will refuse it."


@dataclass(frozen=True, slots=True)
class AlgorithmChoice:
    name: str
    summary: str
    params: tuple[tuple[str, str, str, str], ...]  # describe_params rows
    model: type[BaseModel]


def option_label(name: str, summary: str, *, default: bool) -> str: ...
def options(
    choices: Sequence[AlgorithmChoice], default_name: str
) -> dict[str, str]: ...
def summary_text(
    value: str, choices: Sequence[AlgorithmChoice], default_name: str
) -> str: ...
def algorithm_params_text(
    model: type[BaseModel], values: Mapping[str, str]
) -> tuple[str, str | None]: ...
def params_from_text(
    text: str, model: type[BaseModel]
) -> tuple[dict[str, str], tuple[str, ...], str | None]: ...
def stop_tip(
    *, name: str, order: int, score: float | None, measures: Mapping[str, float]
) -> str: ...
```

- `options`: `{option_label(default, …): ""}` first, then the others sorted by name,
  `{label: name}`; `default_name` not among `choices` gives no default entry (the
  caller's fallback, D7).
- `summary_text(value, …)`: the summary, whitespace collapsed, of `value or default_name`
  when it is in `choices`; else `NOT_INSTALLED` with the installed names, sorted and joined
  by `, `.
- `algorithm_params_text(model, values)`: blank texts (after `strip()`) are left out; none
  left: `("", None)`. Else the rest go through `parse_params(model, [f"{k}={v.strip()}",
  …])`: accepted, the text is `json.dumps` of those keys' typed values in the model's
  field order (`model_dump(mode="json")`), and the problem is `None`; refused, the text is
  `json.dumps` of `{key: typed string}` and the problem is `"; ".join(exc.problems)`.
- `params_from_text(text, model)`: blank text gives `({}, (), None)`. A JSON object gives
  each key the model has as text (`format_param`'s: a `str` as it is, `true`, `null`, a
  number as `repr`, anything else `json.dumps`), the keys it lacks in the text's order, and
  `None`. Anything else (not JSON, or JSON that is not an object) gives `({}, (), "<what
  `json` says, or 'a JSON object is expected'>")`.
- In the texts, `{carrier}` is `selector_params` or `orderer_params`, `{keys}` the keys
  joined by `, `, `{name}` the algorithm's name, `{names}` the installed names sorted and
  joined by `, `, and `{problem}` the third item `params_from_text` returned. Plain text,
  never markup (FM-139).

`smc/ui/controller.py`:

```python
class PlatePage:
    def algorithms(
        self, kind: Literal["selector", "orderer"]
    ) -> tuple[AlgorithmChoice, ...]: ...
```

Read once (like `_tools_found`), `()` when `route` did not load; its findings are
`_algorithm_problems()` and are appended to `PlateView.problems` after `_plugin_problems()`.
`RouteStop` gains `name: str = ""`, `score: float | None = None` and `measures:
tuple[tuple[str, float], ...] = ()` (the record's, sorted by key); `view()` fills them from
the `RoutePosition`.

`smc/ui/plate_page.py`: `_tool_section` builds `selector` and `orderer` of `route` as
`pn.widgets.Select(label=…, options=options(...), value=<suggestion or "">,
sizing_mode="stretch_width")` when `algorithms(kind)` is not empty (a suggestion that is
not an option is added first, D6), through `self._handler(self._on_field_changed)` like
every field; `_build_results` adds the summary panes, the notes and the groups (D8);
`_algorithms: dict[str, _AlgorithmWidgets]` holds, by kind, the Select, the summary, the
note, the carrier key, and per algorithm its group and its fields; `_syncing_algorithms:
bool`; `_draw_algorithm_choices()`; `_ensure_option(select, name)`;
`self.route_points` (the scatter of the route's circles). A `Select` is a locked callback
(FM-171), and every handler of this section still goes through `_handler`.

`smc/ui/guide.py`: `RESULT_CHOICES["route"]` (D1). `smc/plugins/report/render.py`:
`_route_fields` and `_panel` (D11).

### 21.4 Tests and failure modes

- `tests/unit/test_slots_route_text.py` (new): `score_text` and `measures_text`
  (`0.0` is `0`, sorted keys, the limit and `+N more`, an empty mapping is `""`), and the
  pin of `score_text` against `smc.data.draw.label_of` on `0.0`, `0.823456`, `1234.5678`,
  `0.00012345`.
- `tests/unit/test_ui_selection.py` (new): every function of §21.3 on its cases, whole
  texts (FM-45): the labels and the cut, the default first with value `""`, the summary of
  a name that is not installed, the typed JSON, the refused value kept as typed with its
  problem, an empty field left out, the text-to-fields direction for a string, a bool, a
  list and a key the model lacks, a text that is not an object, `stop_tip`, and the pin
  `ROUTE_OWN_PARAMS` against `MostCellsParams.model_fields` and `RouteParams.model_fields`.
  A mutant that changes a rule is killed by one of them.
- `tests/unit/test_plate_page_algorithms.py` (new): `PlatePage.algorithms` over a registry
  replaced as `tests/unit/test_route_selection.py` does (`registry.entry_points`): the
  installed ones with their rows; one that does not import is no option and a problem line
  in the registry's words; none registered says to reinstall and lists none; read once (a
  second call and a `view()` import nothing again); `RouteStop` carries the name, the
  score and the measures of a stop, and a default route's stops have none.
- `tests/unit/test_plate_page_algorithms_view.py` (new, Panel): D1 to D8 and D12 on the real
  `route` with a second selector registered: the options and their labels; the default is
  chosen and a run sends no `selector` pair; choosing the second sends its name and the
  command shows it; its fields write `selector_params` as typed JSON and a refused value as
  typed; a text typed in the expert view fills the fields; a key the selector lacks is
  named in the note and stays in the text; choosing another selector empties the old text
  and the two most-cells fields, and choosing most-cells again shows them empty; a preset
  saved with the second selector and its parameters loads into a fresh page (the Select, the
  fields, the *from the preset* line) and its file holds the one pair; a preset naming an
  algorithm that is not installed loads, shows `<name> (not installed)` and a run is refused
  with the installed names; a registry with no selector leaves the text fields and the
  problem; `run_all` sends the pairs to the chain; a hostile summary, key and description
  stay plain text (FM-139); `test_every_handler_the_page_registers_is_guarded` and the
  results view's plain-text test still pass with the new widgets in the screens. The
  existing assertion that the card's own `TextInput`s are `labels` and `fields_per_well`
  (`test_a_rows_run_is_the_tools_own_handler_with_the_typed_choices`) stays as it is: the
  groups are `Column`s, whose fields are not the card's own objects.
- The map: `route_source` carries a `tip` of the length of the stops' columns, the hover
  names the wells' renderer **and** `route_points`, the frame renderer is in none
  (a test beside FM-174's).
- `tests/unit/test_report.py`: a stop with a score has it in its `<title>`; a well with scored
  stops has the `scores` line, capped at 12 with `and N more`; a stop with measures and no
  score has them in its title and no `scores` line; a route with no score is written as
  before (no `scores`, no `score` in a title); hostile names and keys are escaped.
- `tests/test_plate_page_algorithms_demo.py` (new, `@pytest.mark.demo`): on `demo-sample`,
  with a throwaway selector registered, choosing it on the page and running `route` gives a
  route whose stops have the selector's scores, the map's `tip` names them, `report` writes
  them, and `nis-export` ends `done` with `positions` equal to the number of stops and
  the route's names in the route's order (the score travels nowhere into the list).
- **Failure modes**: FM-113 and FM-112 (a registry read at the page's start: findings, and a
  stale install), FM-98 and FM-139 (text, plain), FM-145 and FM-151 (the tick reads nothing;
  every tab draws the shared preset and run document), FM-147 (`label=` on every widget),
  FM-169 (a disabled Run is a courtesy; the controller refuses), FM-171 (`_handler` on every
  new watcher, the Select's included), FM-125 (a record's score is what its model reads),
  FM-174 (the frame renderer in no hover), FM-175 (the command's quoting), FM-45 (whole
  texts). **A new entry**, named by its text: *a control whose options are read when the page
  starts and whose value can arrive from a file* (a preset, a profile) *names something the
  options do not hold*; the *Check*: the option is added before the assignment, whatever
  the widget library does with a value it does not know (Panel 1.10.0 accepts it silently,
  older releases were not measured).

### 21.5 What this does not do

- It does not change `route`, the registry, a selector's contract, `parse_params`, the
  preset file or the run document: the page sends pairs and reads records.
- It does not preview a selector's choice (that is `route`'s run), draw a stop's
  `measures` on the map (they are in the hover and in the record), or put a score in
  `nis-export`'s list (it ignores both, algorithms §5.6).
- It does not rename the row (*Route through the densest fields*), which is the tool's
  name for the default; a rename is a separate decision for the owner.
- It does not install or register an algorithm: entry points are read when smc is
  installed (FM-112), and a page started before a `pip install -e .` does not see the new
  one until it is restarted.
- It does not add `/ui-check` state: the card is closed in every state. The build is looked
  at once in a one-off session with the card open and a throwaway selector registered,
  cited in its Report and not committed (§17.10.4's way).

**Not verified (for the owner)**: the choice made at a stand with a selector other than
the default and its positions loaded in NIS-Elements (#569's last criterion; #570's
selector or a throwaway one); the hover on the map in a real browser at 1280 px, on the
stand PC and over RDP; the long option labels in the stand PC's browser; Panel 1.9.x.

## 22. The Stand screen says a calibration that failed (#625)

Fixed by #625's plan (2026-11-25). At the Ti2-E (session 6, F14) the owner pressed *Calibrate the
camera* on the Stand screen at fields where the tool refuses it, and did not see why: the strip said
it, once, and the screen kept nothing. This section adds one line to the Stand screen. It adds no
plugin, slot, command or guard, and changes none of the Stand screen's other texts. **Merging this
section decides it.**

### 22.1 What was measured (2026-11-25, planning #625)

Throwaway scripts, not committed, on `main` at `60c6c44`, Python 3.13, Panel 1.11.0, over
`fake_microscope` with the real `camera-calibration` (the fake camera's frame is flat, so the tool
refuses it with `the camera's frame is dark or flat ...`):

- After the click on the Stand screen's button, `view.run_text` (the strip, in the header) reads
  `Camera calibration failed: camera-calibration: the camera's frame is dark or flat (...)`, in the
  default colour: `run_text` carries no colour, `message` and `problems_text` carry `_WARNING`.
  `view.known_block` still reads `Camera: not calibrated (the arrows cannot say which way the image
  moves)`, as before the click, and the button is still offered.
- After *Refresh* (`clear_outcome`, §8.8.3) the strip is empty and no line of the Stand screen says
  that a calibration failed. The run document's record does (`failed`, with the error), and the
  expert view's card is persistent: `failed 2026-11-25 09:29:06 UTC`, then `error: PluginRunError:
  camera-calibration: ...`.
- What the owner saw on the afternoon of 2026-11-24 is not known: the page's console was not saved,
  and the owner reported `done`. No state of the page that says `done` for a refused calibration was
  found: a run that raised ends `<title> failed: <line>` (§17.12 D20). This section does not
  guess; it makes the failure stay where the operator works.

### 22.2 Decisions

- **D1 A line under the button.** The Stand screen's calibrate box (`calibrate_box`) gets a text pane,
  `calibrate_failed`, between `calibrate_note` and the *Command* disclosure, in the warning colour
  (`_WARNING`), taking no height while it is empty (`_say`). Its text is `The last calibration
  failed: <words>` (`calibration_failed(words)` of §18.6 D15 with its first letter in capitals, so
  that the Plate screen's block and this line say one thing).
- **D2 From the document the click writes to.** Into the run document (the click is not routed:
  `_stand_destination` says `False`) the words are those of the run document's latest
  `camera-calibration` record **when it ended `failed` with an error**: a new field of the view,
  `PageView.calibration_failed: str | None = None` (the last field), read from the `doc` that
  `view()` already holds, never from the stand (FM-145). Into the position's own document (routed,
  D19) the line is the problem text of the document the page holds at the objective in place's
  position (`_at_position(objective, objective).held.read.problem`) **when it begins with the words
  of `calibration_failed`**, which is what D15 gives a record that ended `failed`: any other problem
  of that document (no file, not JSON, another objective) is the block's, not this line's. A
  document that holds a usable calibration, or none, gives no line.
- **D3 The tool's words.** `PageView.calibration_failed` is `_failed_calibration_words`'s text for a
  record (one line, without the exception's type and the tool's name, cut at the card's bound), and
  the helper is split so that the same words come from a path (D15's) and from a record (this).
  Nothing is raised for a record that cannot be read (FM-98): the line is then empty and the strip
  and the card say what they say.
- **D4 It stays.** The line lives as long as the record: *Refresh*, the next activity, a closed
  stand and *Disconnect* leave it, and a calibration of that document that ends `done` replaces
  the record and takes the line away. A calibration stopped by STOP is a `failed` record (FM-64)
  and reads here as `The last calibration failed: <the error's words>`; it is not special-cased.
- **D5 What does not change.** The strip's outcome and its colour (all tools share it), the expert
  view's card, the Stand screen's known block and note, the Wells and Scan screens, the Plate
  screen's block, the tool and its record.
- **D6 Plain text.** The words are a tool's and a path in them is the stand's: a plain-text pane
  (FM-139), the run folder scrubbed as every outcome is (FM-50).

### 22.3 Interface

```python
# smc/ui/controller.py
@dataclass(frozen=True, slots=True)
class PageView:
    ...
    calibration_failed: str | None = None  # new, the last field (D2, D3)


# D3: the words of a failed record; the path's version loads the record, then calls it
def _failed_words(record: StageRecord | None) -> str | None: ...
def _failed_calibration_words(path: Path) -> str | None: ...


# smc/ui/guide.py: D1, calibration_failed's line with a capital
def stand_calibration_failed(text: str) -> str: ...
```

`PlatePageView._draw_stand` draws `calibrate_failed` from the view and the status, in the same
pass that sets `calibrate_box.visible` (FM-145: no device is read there).

### 22.4 Tests and failure modes

`tests/unit/test_plate_page_stand_plate_view.py` (the real tool over `fake_microscope`, the way
§22.1 was measured) and `tests/unit/test_plate_page_controller.py` (the view's field):
`test_a_failed_calibration_from_the_stand_screen_stays_on_the_screen_in_the_warning_colour` (click,
join, tick: the whole text, the colour, the strip's own line unchanged; then *Refresh*: the strip
is empty and the line stays), `test_a_calibration_that_ends_done_takes_the_failed_line_away`,
`test_a_routed_click_reads_the_failure_of_the_position_document_not_the_run_document`,
`test_the_failed_line_is_plain_text_and_bounded`, `test_a_record_that_cannot_be_read_gives_no_failed_line`.
Failure modes: FM-145, FM-139, FM-98, FM-50, FM-45 (every text whole), FM-169 (the line is a courtesy,
the controller's refusals stay), and a new one named by its text: *a failure that only the strip says*.

### 22.5 What this does not do

- It does not colour the strip's failures, or keep it past the next activity: a header line shared
  by every tool, and the owner has not asked.
- It does not offer the reuse of a calibration on the screen: the refusal's own text does
  (m3 §4.4), and the Stand screen's route refuses a typed `from_run_doc` (D19).
- It does not add a `/ui-check` state: a one-off session with a failing calibration is cited in
  the Report and not committed (§17.8's way).

**Not verified (for the owner)**: the line in a real browser at 1280 x 620, with the Stand screen's
text at the stand PC's font size; a refused calibration at the stand after the build.

## 23. The Stand screen says a calibration's numbers, and a click on the map under Live says why the stage did not move (#627)

Fixed by #627's plan (2026-11-25). At the Ti2-E (session 6) the owner pressed *Calibrate the camera*
and read `Camera calibration done in 2.5 s` and no number (F7; he pressed it three times), and
clicked a well on the map while Live ran and nothing moved (F1). This section adds one pane to the
Stand screen, one text to the refusal of a drive click while Live runs, and changes one log level.
It adds no plugin, slot, command or guard, and changes none of the Stand screen's other texts.
**The third item of the issue, a larger image view (F12), is #631's.** **Merging this section
decides it.**

### 23.1 What was measured (2026-11-25, planning #627)

Throwaway scripts, not committed, on `main` at `6f5dc4b`, Python 3.13.0, Panel 1.11.0,
`demo-sample` turned as §18.6.1 (camera 30° and mirrored, plate 1.2°), registered under the 10X from
its walls, over the real `camera-calibration` and `goto-well`, the page's own handlers:

- **After the Stand screen's click at the 40X** (routed into `calibrations/position-1.json`, D19 of
  §18.6): the strip reads `Camera calibration done in 0.2 s`; the known block still reads `Camera:
  calibrated at Nikon 10X S Fluor on <date>, not at Nikon 40X Plan Fluor ELWD` (it speaks of the run
  document's calibration, as D19 left it); the note says where the document goes and `A new
  calibration replaces the one of <date>` (the new document's date); the expert view's card is the
  run document's own, of the 10X. The document's numbers (`pixel_size_um` 0.249966, `rotation_deg`
  29.9891, `mirrored` true, `residual_um` 0.0437417, `step_um` 32.0) were **on no screen**; the Plate
  screen's list says `Nikon 40X Plan Fluor ELWD: calibrated on 2026-11-25`. The strip's line is gone
  at the next activity or at *Refresh*.
- **Into the run document** (the plate's own objective, or a plate not registered from its walls):
  the expert view's generic card lists, after `image_shape_px: 2 items` and `matrix_um_per_px: 2
  items`, `pixel_size_um`, `rotation_deg`, `mirrored`, `residual_um` and `response`, then `… 3
  more`: the numbers are there, in the expert view, as `%g` and with no unit, and only for that
  document. It is unchanged here.
- **A drive click under Live** (Drive armed, a well under the click): `message` reads `live is
  running`, `drive_text` is emptied, the toggle is off (the click spent it), `status().goto` is `''`
  and the stage did not move. The Plate screen's rows draw `GOTO_NOT_DURING_LIVE` (§17.2 D11) and
  their *Go to* is disabled, so the map is the one place with a bare refusal. Live went on.
- **The INFO line.** `goto-well` before a registration logs `goto-well: not using plate: the run
  document has no plate; smc run --list shows which plugin provides it` at INFO on every drive:
  `runner._reads_of` logs every optional slot that is not usable, whether **nothing provides it**
  or a provider **exists and cannot be used** (failed, stale, another stand, a dry run).
- **Not measured**: any of this at the Ti2-E; the pane in a browser at 1280 x 620.

### 23.2 Decisions

- **D1 Which calibration the Stand screen gives the numbers of.** The calibration **of the
  objective in place** that the page itself would use, in this order (`stand_calibration`, pure):
  1. the objective is not known (a closed stand, a turret that does not answer): the run document's
     calibration, which is what the known block's `Camera:` line speaks of;
  2. no registration from the plate's walls (no offer, §18.2 D2), or the objective in place is the
     plate's: the run document's calibration, **when its objective is the one in place or is not
     recorded**; the calibration of another objective is not shown as this one's (FM-216);
  3. otherwise (an offer, and an objective that is not the plate's): the document held at the
     turret position of the objective (`turret_position`, §18.6 D11), **when it is usable and is
     the position's** (`calibration_at_its_position` is `True`, D21 of §18.6). A document with a
     problem, one of another objective, a position the page cannot name: nothing.

  Nothing is shown when none holds. It is a rule of the pane and **does not replace** the decisions
  of §18.6 D19 (where a click writes) and D24 (which document `scan-plan` is given), which stay as
  they are; the three read the same position and the same D21 check.
- **D2 The pane.** `calibration_numbers`, a plain-text pane (`_wrapped_text`) on the Stand screen
  **directly under the known block and outside `calibrate_box`**, which hides itself when the
  objective in place needs no calibration: the numbers are wanted most right after the click that
  made that so. It takes no height while empty (`_say`). It is drawn in `_draw_stand` (the tick's
  pass) from the last `PlateView`, the status and the page's copy of the turret's labels: no device
  is read there (FM-145), and every tab draws what the controller holds (FM-151). It is in the Stand
  screen's list only: the expert view, the Plate and the Wells screens are unchanged.
- **D3 The text** (`calibration_numbers_text(note)`, `guide.py`, pure), three lines and then the
  tool's own words:

  ```text
  Camera calibration at <objective>, measured <when>.
  Pixel size <p> µm, rotation <r>°, <mirrored | not mirrored>, residual <e> µm, probe step <s> µm.
  Written to <where>.
  assumed: <one line of the calibration's own assumed lines>      (each, as the card prints them)
  ```

  `<objective>` is the document's (`Camera calibration (objective not recorded), measured <when>.`
  when it records none); `<when>` is the PC's time to the minute (`CalibrationNote.when_local`),
  `<when_utc> UTC` when there is none, as the known block says it; `<p>` has four decimals (`:.4f`),
  `<r>` one (`:.1f`, a negative zero shown as `0.0`), `<e>` two (`:.2f`), `<s>` as `:g`; `<where>`
  is the file as the page spells it, never resolved (FM-24): the run document's path, or the
  position's document's (`calibrations/position-<n>.json` under the run document's folder); with
  no `where` the third line is left out. On the demo it reads: `Camera calibration at Nikon 40X
  Plan Fluor ELWD, measured 2026-11-25 12:05.`, `Pixel size 0.2500 µm, rotation 30.0°, mirrored,
  residual 0.04 µm, probe step 32 µm.`, `Written to <run folder>/calibrations/position-1.json.`
  The words are the issue's (pixel size, rotation, residual, the objective, where it was written);
  `mirrored` is part of the orientation, and the probe step is what the residual is read against
  (the tool's own `assumed` line says so when the residual exceeds 5 % of it, m3 §4.1). `response`,
  `return_error_um` and `image_shape_px` stay in the document.
- **D4 The data.** `CalibrationNote` (the type of `PlateView.camera_calibration`) gains `numbers:
  CalibrationNumbers | None = None`, `notes: tuple[str, ...] = ()` and `where: str = ""`, so that
  **no `PlateView` field is added**; `known_text` reads the three fields it read and is unchanged.
  `CalibrationRead` gains `numbers: CalibrationNumbers | None = None` (the last field), filled by
  `_read_calibration` from the `CameraCalibration` that `calibration_from` already returns.
  `view()` fills the run document's note from the usable slot it already holds and `self._run_doc`.
  A document's time is read from `CalibrationRead.measured`, which is `calibration_from`'s ISO text
  or `at an unknown time` (the unknown-time placeholder, never an exception).
- **D5 Plain, bounded, and the tool's words.** The pane is text, never markup (FM-139): an
  objective's label, a path and a note are the stand's and the document's. A document is data
  (FM-125): a value no one wrote (`pixel_size_um` 1e300 in a hand-edited file) must not give an
  unbounded line, so **each line is cut at `CALIBRATION_LINE_CHARS = 600`** (the card's bound for a
  sentence, `_CARD_TEXT_CHARS`, which a test pins it equal to), and a note is already cut and
  counted as D15 of §18.6 says (`_read_calibration`'s `notes`; the run document's note takes them
  from the same helper). The fixed text is shorter than the bound, so it is never cut (FM-205).
- **D6 A drive click under Live says why, and what to press** (this decides the issue's second
  item). `PlatePage.goto` refuses when `is_live` with `GOTO_REFUSED_DURING_LIVE`, a `RuntimeError`,
  before `_refuse_if_busy`:

  `live is running, so the stage did not move: press End live, switch Drive on and click the well
  again. The arrows work during Live.`

  It is the text of `message` (the view's own place for a refusal, `_try`), under the strip's
  lines, and the click spends Drive as before (the view's rule since #514: an armed stage that stays
  armed after a click is the danger): the text says to switch it on again. `is_live` is read **at the
  call**, never from the label a tab drew (FM-177): a Live that ended meanwhile lets the click go.
  Every other activity keeps `<name> is running`; every other caller of `goto` (the Plate screen's
  rows, whose *Go to* is disabled during Live and says `GOTO_NOT_DURING_LIVE`) gets the same text
  if a stale click arrives; `goto` leaves `status().goto` as it was for a refusal of a busy page
  (#444), and Live is never ended for the click (§5.2).
- **D7 Why not drive under Live** (the owner's expectation in F1; §17.2 D11 had decided the other
  way on 2026-11-11, from the first walk). Driving under Live would run `goto-well` on the live
  worker between two frames, as a drive action does (§6.3). A jog is **one capability call that
  returns a text**; `goto-well` is a **plugin run**: the runner's record write in the run document,
  its progress, the page's `_goto` and `_goto_end` bookkeeping, a STOP that must end the move and
  the live view together, and §6.3's rule that what a drive action does is not an activity (so no
  tab redraws) against a run that changes the run document. Each is a new path in the code that
  handles STOP (FM-70, FM-88). The gain is small: the frames while the stage crosses a plate are a
  blur, `goto-well` switches an engaged PFS off before it moves (m3 §5.6 D1) under the operator's
  eyes, and the arrows already drive during Live. The cost of D6 is two more clicks per well. Not
  decided against for good: if the owner still wants it, it is its own design (a change of §5.2 and
  of D11, with the live worker running a plugin), filed as a decision, not this issue's.
- **D8 The INFO line.** `runner._reads_of` logs an optional slot that nothing provides at **DEBUG**,
  and an optional slot whose provider exists and cannot be used at INFO, as before. The decision is
  a field (`doc.provider(slot, excluding=plugin.name) is None`), never a comparison of the reason's
  text (FM-155). An optional slot that was never produced is the normal state of a stand before its
  first registration or calibration, and the plugin's own `assumed` says what it did without; a
  provider that is stale, failed, of another stand or a dry run is something the operator can fix,
  and it stays a notice. The reason's words are `RunDocument.unusable`'s and are not changed (a
  required slot raises the same text to the operator).
- **D9 What does not change.** The strip's outcome, the known block, `calibrate_box` and its note
  and #625's failed line (§22), the expert view's card, the Plate screen's list of documents and
  their lines, `calibrate_camera`'s routing and refusals, `plan_calibration` and the Wells screen's
  note, the tool, its record and its documents, the Live and drive controllers (§5, §6.3), the
  Plate screen's *Go to* and its note.

### 23.3 Interface

```python
# smc/ui/guide.py
CALIBRATION_LINE_CHARS = 600
GOTO_REFUSED_DURING_LIVE = (
    f"live is running, so the stage did not move: press {END_LIVE_LABEL}, switch Drive on "
    "and click the well again. The arrows work during Live."
)


@dataclass(frozen=True, slots=True)
class CalibrationNumbers:
    pixel_size_um: float
    rotation_deg: float
    mirrored: bool
    residual_um: float
    step_um: float


@dataclass(frozen=True, slots=True)
class CalibrationNote:
    objective: str | None
    when_utc: str
    when_local: str = ""
    numbers: CalibrationNumbers | None = None  # new (D4)
    notes: tuple[str, ...] = ()  # new
    where: str = ""  # new


# "" when note.numbers is None
def calibration_numbers_text(note: CalibrationNote) -> str: ...
```

```python
# smc/ui/controller.py
@dataclass(frozen=True, slots=True)
class CalibrationRead:
    ...
    numbers: CalibrationNumbers | None = None  # new, the last field (D4)


def stand_calibration(
    *,
    objective: str | None,
    plate_objective: str | None,
    run_calibration: CalibrationNote | None,
    labels: Sequence[str],
    documents: Sequence[HeldCalibration],
) -> CalibrationNote | None: ...
```

`stand_calibration`'s note for a document carries the read's `numbers` and `notes` and `where=read.path`
(D1, D4). `PlatePage.goto` begins with the `is_live` refusal of D6. `PlatePageView.calibration_numbers` is a
`_wrapped_text()` pane built beside `known_block`, listed after it in the Stand screen, drawn by
`_draw_stand` with `_say(self.calibration_numbers, ...)`; `_draw_stand` passes `view.offsets`'s
`plate_objective` (`None` with no offer), `view.camera_calibration`, `self._objective_labels` and
`view.calibrations`. `runner._reads_of` takes D8.

### 23.4 Tests and failure modes

`tests/unit/test_plate_page_calibration_card.py` (pure: the text and the rule),
`tests/unit/test_plate_page_calibration_card_view.py` (the pane, over seeded documents),
`tests/test_plate_page_calibration_card_demo.py` (the real tool on `demo-sample`, as the plan names),
`tests/unit/test_plate_page_controller.py` and `tests/unit/test_plate_page.py` (the refusal),
`tests/unit/test_plugin_runner.py` (the level). Failure modes: FM-145, FM-151, FM-139, FM-125,
FM-205, FM-98, FM-45, FM-24, FM-216 (the numbers of one objective are never shown as another's),
FM-177 (the refusal is decided at the call), FM-70 and FM-88 (nothing in the drive path changes), and
a new one named by its text: *a result the page says only as its status*.

### 23.5 What this does not do

- It does not put the numbers on the Plate screen's list, the Wells screen or the strip, and does
  not change the expert view's card; the document holds `response`, `return_error_um` and the frame.
- It does not judge the numbers (no good or bad): the page knows no threshold of its own, and the
  tool's `assumed` line, which the pane repeats, is the judge.
- It does not make the known block's `Camera:` line speak of the position's document: D19 left it on
  the run document's, and the pane under it names the document it reads.
- It does not drive under Live (D7), does not disable the *Drive* toggle while Live runs and does not
  say anything when Drive is armed under Live before the click: the refusal says it at the click.
- It does not add a `/ui-check` state. The develop session's acceptance is a **one-off session** of
  the kind §18.6 D18 describes (`demo-sample` without `--dry-run`, a scratch folder with the 10X's
  calibration and `plate-walls`, the Stand screen at 1280 x 620 before and after the click at the
  40X, then Live with a tap on a well), cited in its Report and not committed.

**Not verified (for the owner)**: the pane in a real browser at 1280 x 620 with the stand PC's font
size and the Ti2-E's long Windows paths; a calibration at the stand after the build, read on the
screen against `calibrations/position-<n>.json`; the refusal under Live at the stand.

## 24. The image and the plate at working size (#631, #679, #680)

Fixed by #631's plan with the owner (2026-11-25). The owner, after the Ti2-E session 6: "Actuellement
l'image des cellules est minuscule, la fenêtre live/snap est très peu adaptée. Il faudrait pouvoir
simplement zoomer sur la plate pour voir les FOV et matérialiser le chemin et les puits sélectionnés.
Peut-on avoir un smoothing quand on fait le live pour éviter de voir des pixels de bruit changer sans
cesse ?" (2026-11-24), and the design requirement of the same day: the image and the plate are
**components of their own**, which the page embeds and a notebook shows as they are (#632 decides
whether a notebook becomes a front of smc; this section keeps that door open and decides nothing of it).

Three issues, one per part, each its own PR: **#631 the image view** (§24.3), which #677 of the analysis
track waits for (`analysis.md` §2.8); **#679 smoothing in Live** (§24.4); **#680 the plate map as a
component** (§24.5), whose interface its own plan fixes here. The mock-up the owner decided on is
[`mockups/m5-working-views.html`](mockups/m5-working-views.html) (static; nothing in it talks to a stand).

### 24.1 What was measured (2026-11-25, planning #631)

Throwaway scripts, not committed; the page's code at `1559560`; Panel 1.11.1 / Bokeh 3.10.2 and
headless Chromium (Playwright 1.65.2) for the browser, Panel 1.10.0 / Bokeh 3.10.1 for the server-side
costs.

- **The size today.** `FIGURE_HEIGHT_PX = 360` (§17.12 D15's floor), the map and the image side by side
  in the centre, about 440 px each at a 1280 px width. The cameras' frames are square (the Prime 95B's
  1200 x 1200, an ORCA's 2048 x 2048), so a frame is never shown larger than its figure is high, axes
  and title taken out: about 300 px today. At 1280 x 800 the page is 623 px high (§17.2 D12), so
  **no layout inside the page shows a square frame at half the page's width** (640 px): the frame
  has to cover the page to be larger than the figure's height.
- **An enlarged view by a CSS class, the figure never moved.** A `pn.Column` holding the figure,
  whose `css_classes` gains a class whose stylesheet makes it `position: fixed` over the whole window
  (`top: 0; left: 0; right: 0; height: 100vh !important; width: auto !important; z-index: 1000`), with
  the figure's own box `flex: 1 1 auto; height: auto !important; min-height: 0` under that class, and
  the figure `sizing_mode="stretch_both"`: the canvas goes from 440 x 360 to **1280 x 540** at
  1280 x 623 (a bar of buttons above it and a drive bar of twelve buttons under it) and to **1920 x 867**
  at 1920 x 950; the class taken away gives back exactly 440 x 360; no console error. The figure is
  never re-parented, so FM-174 (a view destroyed and rebuilt) does not arise. A height left `auto`
  without the flex rule collapsed the canvas to 35 px; a fixed `top` below the header cannot be
  written in CSS, because the header's height changes with its outcome lines.
- **Row 0 on top without flipping the array.** `figure.y_range.flipped = True` and the `image` glyph at
  `x=0, y=0, dw=W, dh=H`: a frame whose first 40 rows are white shows them at the top, and a box from
  `(row0, col0) = (100, 200)` to `(150, 260)` falls on those pixels (read on the PNG).
- **The scale bar.** Bokeh's `ScaleBar(range=figure.x_range, unit="µm", dimensional=MetricLength(),
  location="bottom_right", bar_length=0.2)` over a figure whose coordinates are micrometres reads
  `50 µm` at 440 px, `150 µm` and `100 µm` enlarged, and follows the zoom. It needs the coordinates in
  µm: it has no factor of its own from pixels.
- **Zoom under new frames.** A wheel zoom (x from −202…402 to 60…139) is kept through 20 frames that
  the server pushes into the image's source, 100 ms apart.
- **Boxes and their text.** A `quad` glyph with `fill_alpha=0` and a `LabelSet` at each box's top left,
  over the same source, follow the zoom and the enlarged view.
- **Costs** (`display_image`, uint16, the main venv): 1200² to 1024 px 4.6 ms, 1200² at full size
  11.0 ms, 2048² to 1024 px 9.2 ms, 2048² at full size 41.6 ms; the mean of 8 frames 5.8 ms at 1200²
  and 16.6 ms at 2048². Nothing here limits Live's 5.9 frames a second at the Ti2-E (session 2).
- **The interface prototype** (§24.3) builds `get_root()` with no server, as a notebook does, and is
  clean under `mypy --strict` and `ruff` (bar the prototype's missing docstrings).
- **Not measured**: a notebook (no Jupyter in the venv); the enlarged view on the stand PC's screen and
  over RDP; Panel 1.9.4 / Bokeh 3.9 in a browser (`ScaleBar` and `flipped` exist since Bokeh 3.4).

### 24.2 Decisions

- **D1 Components, not regions of the page** (owner). `smc/ui/image_view.py` holds `ImageView`, the
  frame with its zoom, scale bar and boxes; #680's `smc/ui/plate_map.py` holds the map. Each imports, of
  smc, nothing but `smc.ui.frames` (numpy only) and its own pure model, so `smc.analysis` may import
  it (`analysis.md` §1.1): no `smc.hardware`, no `smc.ui.controller`, no `smc.ui.plate_page`, no
  `smc.ui.guide` (which loads the plugin registry), no `smc.data`. `plate_page.py` builds one of each
  and feeds it from the controller; a notebook feeds it from a run folder.
- **D2 The image in the page** (owner). The image's figure loses its axes and grid, so the frame takes
  the whole figure; its toolbar stays (pan, wheel zoom, box zoom, reset, save). The map and the image
  keep their place and `FIGURE_HEIGHT_PX` (§17.3, §17.12 D15).
- **D3 Enlarge** (owner). A toggle *Enlarge* on the image's bar puts the image column over the whole
  window: its bar (a **second instance of STOP**, *Snap*, *Live*, then *Reduce*), the figure and the
  drive bar under it, so that the arrows, Z and the light work while enlarged. *Reduce* (the same
  toggle, relabelled) gives the page back as it was. The second STOP is a button like the strip's,
  through the same `_handler` and the same controller call (§17.2 D5 allows several instances of a
  button); it is visible only while the view is enlarged, because the strip is under the overlay. The
  enlarged state belongs to the browser tab (§17.2 D6); a Snap, a run's end or a tick never changes it.
  No key closes it (Panel has no key event for a button; Escape is not promised).
- **D4 Micrometres when the pixel size is known.** The view's coordinates are µm (`dw = width ×
  pixel_size_um`), so the scale bar reads the zoom; boxes are given in the frame's pixels and scaled by
  the view. A pixel size of 0 or not finite (unknown, as a plugin's frame says, m3 §25.5) gives pixel
  coordinates and **no scale bar**, and the title says so (`; no scale bar: pixel size unknown`):
  unknown beats guessed.
- **D5 How many pixels reach the browser.** A frame of Live is strided to `LIVE_MAX_SIDE_PX = 1024`, as
  today (§5.3); a still frame (a snap, a plugin's frame, a scanned field) to `STILL_MAX_SIDE_PX = 2048`,
  so that a zoom into a snap shows the camera's pixels on every camera smc drives. The stride never
  changes the coordinates (FM-136): `dw` and `dh` are the frame's own.
- **D6 Boxes.** A box is `(row0, col0, row1, col1)` in the frame's pixels, as `Cell.box_px` is: the
  edges, a pixel `(r, c)` covering `[c, c + 1) × [r, r + 1)`. It has a colour (a CSS colour) and a text,
  drawn at its top left in its colour, cut at `BOX_TEXT_CHARS = 60`. Text is drawn on the canvas, never
  as markup (FM-139). A box with a corner that is not finite, or with `row1 <= row0` or `col1 <= col0`,
  is not drawn, and the title says how many were not (`; <n> boxes not drawn`): a cells file is data
  (FM-125), and one bad cell must not hide a field.
- **D7 Smoothing** (owner, #679). A select on the image's bar, per tab, whose options carry its name:
  `Smoothing: off`, `Smoothing: 2 frames`, `Smoothing: 4 frames`, `Smoothing: 8 frames` (no label above
  it, §24.4), **off by default**. On, the view shows the mean of the last N frames of Live's
  **series** (§24.4): a series starts with each Live and after every drive action the live
  worker runs (an arrow, Z, the objective, the light), so a move is shown sharp at once. A snap and a
  plugin's frame are shown alone. The title says it (`<summary>; mean of <k> frames`, k the frames in
  the mean, up to N). It never changes `PlatePage.frame()`, a snap, a scan or what a tool reads: the
  mean is the view's, per tab. A focus turned by hand at the stand is not seen by the page: the
  operator turns smoothing off to focus by hand (the page's docs say it).
- **D8 The plate at a well** (owner, #680). A double-click on a well frames that well; a *Whole plate*
  button frames the plate again (the frame of §17.12 D16 otherwise); the wheel zoom stays. At any zoom
  the scanned fields are drawn at their real footprint (the camera's matrix, `footprint`), the chosen
  fields (the route's stops) with their order, the route as a line in its order, the selected wells
  outlined. A click on a field with Drive off shows that field's frame, with its cells' boxes, in the
  image view; with Drive armed a click drives as today (§6).
- **D9 A notebook shows the same objects.** `pn.extension()`, then `ImageView(...).panel()` (and #680's
  map) in a cell, fed from `smc.data.load_scan` with no stand. The example is a page of `docs/ui/`
  whose code a test runs on a seeded scan, so that it cannot rot.

### 24.3 The image view (#631)

```python
# smc/ui/frames.py (numpy only, unchanged otherwise)
@dataclass(frozen=True, slots=True)
class Box:
    """A box over a frame, in its pixels' edges (D6)."""

    row0: float
    col0: float
    row1: float
    col1: float
    colour: str
    text: str = ""
```

```python
# smc/ui/image_view.py (new; Panel and Bokeh; of smc, imports smc.ui.frames only)
__all__ = [
    "BOX_TEXT_CHARS",
    "LIVE_MAX_SIDE_PX",
    "STILL_MAX_SIDE_PX",
    "Box",
    "ImageView",
]

LIVE_MAX_SIDE_PX = 1024
STILL_MAX_SIDE_PX = 2048
BOX_TEXT_CHARS = 60
ENLARGE_LABEL = "Enlarge"
REDUCE_LABEL = "Reduce"
NO_SCALE_TEXT = "no scale bar: pixel size unknown"


class ImageView:
    figure: Any  # bokeh figure: y flipped, no axes, ScaleBar bottom right
    source: Any  # ColumnDataSource {"image", "dw", "dh"}
    boxes_source: Any  # {"left", "right", "top", "bottom", "colour", "text"}
    scale_bar: Any
    enlarge_toggle: pn.widgets.Toggle  # visible only when enlargeable

    def __init__(
        self, *, height_px: int = 360, enlargeable: bool = False, title: str = ""
    ) -> None: ...
    def show(
        self,
        image: npt.NDArray[np.uint8] | npt.NDArray[np.uint16],
        *,
        bit_depth: int,
        pixel_size_um: float,
        boxes: Sequence[Box] = (),
        title: str = "",
        max_side_px: int = STILL_MAX_SIDE_PX,
    ) -> None: ...
    def clear(self, title: str) -> None: ...
    def on_enlarge(self, callback: Callable[[bool], None]) -> None: ...
    def panel(
        self, *, toolbar: Sequence[Viewable] = (), below: Sequence[Viewable] = ()
    ) -> pn.viewable.Viewable: ...
```

- `show` draws through `display_image` (unchanged) with the given `max_side_px`; it raises its
  `ValueError` for a frame that is not 2-D `uint8` or `uint16`. `bit_depth` 0 is "unknown", as `Frame`
  says. The title is the figure's own (`figure.title.text`), canvas text.
- `panel` is built once and returned again on later calls (one root per view: a second call with other
  widgets is a programming error the docstring names). It is `pn.Column(pn.Row(*toolbar,
  enlarge_toggle), <the figure's box, height=height_px, css_classes=["smc-image-box"]>, *below,
  stylesheets=[<D3's CSS>])`.
- `on_enlarge` callbacks run on the toggle's change, after the class is set; the page shows its second
  STOP from one.
- `smc.ui.image_view` re-exports `Box`, so that a caller imports one module.

**The page** (`plate_page.py`): `PlatePageView.image_view = ImageView(height_px=FIGURE_HEIGHT_PX,
enlargeable=True, title=NO_FRAME_TEXT)`; `image_figure` and `image_source` stay as the view's
`figure` and `source` (the tests and `/ui-check` read them); `_draw_image(frame)` calls `show(frame.image,
bit_depth=frame.bit_depth, pixel_size_um=frame.pixel_size_um, title=frame.summary, max_side_px=LIVE_MAX_SIDE_PX
if self.page.is_live else STILL_MAX_SIDE_PX)`, with no flip; the image column is `image_view.panel(toolbar=[
self.image_stop_button, self.snap_button, self.live_button, self.snap_note], below=[self._drive_bar()])`
(§24.4 moves `snap_note` from the toolbar to the head of `below`, and adds *Smoothing* to the toolbar).
`image_stop_button` (new, label `STOP`, `color="danger"`) goes through `_handler(self.on_stop)`, as
`stop_button` does, and is visible only while enlarged. No box is drawn on the page in #631: a snap has
no cells, and a scanned field's frame comes with #680.

**The notebook** (`docs/ui/views-in-a-notebook.md`, new): `pn.extension()`, `load_scan(RUN_DOC)`, the
first frame of the first well, its cells as boxes in `smc.data.draw.CLASS_COLOURS` with
`f"{cell.label} {cell.score:.2f}"`, `ImageView().panel()`. Its first code block is `from pathlib import Path` and
`RUN_DOC = Path("runs/2026-11-24/run.json")  # your run document`, whose `RUN_DOC` line the test replaces.

### 24.4 Smoothing (#679)

```python
# smc/ui/frames.py
@dataclass(frozen=True, slots=True)
class Frame:
    ...
    series: int | None = None  # new, the last field


SMOOTHING_FRAMES = (2, 4, 8)


class FrameMean:
    """The mean of the last frames of one series, for the screen only (D7)."""

    def __init__(self, frames: int) -> None: ...
    @property
    def count(self) -> int: ...
    def add(self, frame: Frame) -> npt.NDArray[np.uint8] | npt.NDArray[np.uint16]: ...
```

- `series` is `None` for a snap and for a plugin's frame; Live's frames carry the controller's series
  number. `PlatePage` keeps `_series: int` (from 0) and takes the next number when `_live_frames`
  starts and after every `_run_handed` in its loop; `_take_frame(series=...)` puts it in the `Frame`.
- `FrameMean.add` keeps up to `frames` images of one series, shape and dtype; a frame of another
  series, shape or dtype, or with `series=None`, starts again from that frame. It returns the mean
  rounded to the frame's dtype (`np.rint`), so that `display_image` takes it as it is; `count` is the
  number of frames in it.
- The view (`plate_page.py`): `smoothing_select` (`pn.widgets.Select` with no label, options
  `Smoothing: off` (value `0`) and `Smoothing: <n> frames` (value `n`) for each of `SMOOTHING_FRAMES`,
  value `0`), on the image's bar after *Live*; a change makes a new `FrameMean` (or none) for this tab
  and has the next tick draw the frame it holds again, so that *off* shows the camera's frame at once and
  the title stops saying `mean of` with it. `_draw_image` shows `mean.add(frame)` when smoothing is on,
  and the title is `frame.summary` then `; mean of <count> frames` when `count > 1`. `frame_hint` (the
  saturation note) reads the camera's frame, as before.
- The enlarged bar carries the select too (it is in the image's toolbar).

**Decided at #679's plan (2026-11-30)**, each measured with a throwaway prototype on Panel 1.11.1 /
Bokeh 3.10.2 / numpy 2.5.5 (Python 3.13) and headless Chromium at 1280 x 800 and 1280 x 620:

- **The frame note leaves the bar** (it changes where §17.12 D22 draws the hint, *beside* Snap and Live).
  *Smoothing* takes 150 px of the 440 px bar: a labelled select of 110 px left the wrapped dark-frame
  note (`The frame is dark: ...`, 70 characters) a column about 60 px wide and about twelve lines high,
  and pushed the figure down by about 150 px. The note is the first of the image view's `below`
  (`below=[self.snap_note, self._drive_bar()]`, toolbar `[image_stop_button, snap_button, live_button,
  smoothing_select]`), under the figure and above the arrows, wrapped at the column's width (two lines
  at 440 px), and it is an outcome line (`_outcome_line`, `_hide_when_empty`): an empty pane under the
  figure took 27 px (the enlarged canvas went from 253 px to 226 at 1280 x 620), and hidden while empty
  it takes none (253 px and 433 px, as before, at 620 and at 800).
- **The mean is not a measurement, and costs little.** The mean of 8 uint16 frames in uint32 sums, then
  `np.rint` of the quotient: 4.8 ms at 1200 x 1200 and 13.7 ms at 2048 x 2048 (warm, 30 runs), once per
  frame drawn and per tab, on the loop (6 frames a second at the Ti2-E). The mean then the stride equals
  the stride then the mean (`np.array_equal`, both sizes), so `display_image` strides the mean as it
  strides a frame. `np.rint` rounds half to even (the mean of 1 and 2 is 2, of 2 and 3 is 2): the tests
  say it, with the one place it matters. The view keeps up to N references to the controller's read-only
  frames, no copy: 67 MB for 8 frames at 2048 x 2048, per tab with smoothing on, freed with *off* or the
  tab.
- **Series are the controller's and never repeat** (`PlatePage._series`, under `_lock`), so that two
  Lives with nothing between them never share one. A frame the tab did not draw (a slow tab) is not in
  its mean: the mean is of the last N frames the tab drew, and `count` says how many.
- **The scale bar's box is translucent** (#631's follow-up): `SCALE_BAR_BACKGROUND_ALPHA = 0.6`
  (Bokeh's own box is nearly opaque white, about 110 x 45 px in the frame's bottom-right corner: a third
  of the frame's width and about 5 % of its area at the page's size). Read over the demo's noise it keeps the
  figures legible and the frame shows through; the owner judges it on a real frame, where one constant
  changes it.
- **Enlarge in a short window** (#631's second follow-up) is **not** decided here: measured at
  1280 x 800 the frame drawn is 374 px against 308 in the page, and at 1280 x 620 **210 px**, smaller
  than in the page (the drive bar under the figure is 326 px high). It changes D3's layout, so it is the
  owner's: #719 has the numbers and three options.

### 24.5 The plate map as a component (#680)

Decided here (D8); #680's plan fixes the interface in this subsection, with what it measures, before
any code. The constraints:

- `smc/ui/plate_map.py` holds `PlateMap`, built from a pure drawing model (wells with their outline and
  value, the scanned fields as footprints, the route's stops in order, the selected wells, the stage's
  cross) in a module that imports neither the controller nor the hardware; `plate_page.py` builds it
  from `PlatePage.view()`, and a function builds it from a `Scan` (`smc.data`), for the notebook.
- The frame of §17.12 D16 (the invisible glyph the ranges follow) stays the one way the map is framed;
  a double-click sets it to the well under the click, *Whole plate* sets it back.
- A click on a field asks for the field's frame through a callback the page gives; the page reads it
  from the run folder (`load_frame`), never from the camera, and shows it with `STILL_MAX_SIDE_PX` and
  its cells' boxes.
- Every map-drawing behaviour of §14 to §21 is kept (the density, the cross, the sides, the names, the
  hover); FM-145 (no O(wells) rebuild at a tick) and FM-174 hold.

**Fixed by #680's plan (2026-11-30)**, each measured with a throwaway prototype on Panel 1.11.1 /
Bokeh 3.10.2 / numpy 2.5.5 (Python 3.13) and headless Chromium 1255 (Playwright 1.65.2):

- **A double-click is a click first.** A `dblclick` on a figure that listens to `Tap` and `DoubleTap`
  delivers **one `Tap`, then one `DoubleTap`**, 1 to 2 ms apart, both at the same data point (a single
  click delivers one `Tap`). So a double-click on a well in select mode toggles that well before the
  map is framed, and with *Drive* armed the first click drives. D10 below undoes the toggle and keeps
  the drive.
- **A changed frame does not reframe after the operator's wheel zoom** (D16's "accepted" case,
  measured again): after five wheel steps the ranges stayed where the wheel left them through two
  changes of the frame's data. Setting `start` and `end` reframes and drops `match_aspect` (D16). A
  `CustomJS` on the frame source's `data` that calls `plot.reset.emit()` reframes on the new frame
  and keeps the aspect (`40000, 52000, 29526, 40474` for a frame of `40000..52000, 30000..40000`),
  after a wheel zoom in or out. Made conditional on a third column of the frame source (`ask`,
  `if (cb_obj.data.ask[0] > 0)`), a frame written with `ask = 0` (a change of screen) leaves an
  operator's zoom as it is, as D16 does, and a frame written with an increasing `ask` reframes
  even when its two points are the ones already drawn (*Whole plate* twice).
- **Where a data point is on the screen.** With the figure named (`name="smc-plate-map"`),
  `Bokeh.documents[0].get_model_by_name(name)`, `Bokeh.index.get_one(model)`, the canvas element's
  `getBoundingClientRect()` and `view.frame.x_scale.compute(x)` (and `y_scale`) give the page
  coordinates of a stage point; a Playwright `dblclick` there arrived as `Tap` and `DoubleTap` at
  exactly `(70000, 20000)`. `/ui-check` (§24.6) clicks the map this way.
- **A field is a turned rectangle, not a polygon.** 5000 fields (`MAP_FIELDS_UP_TO`) as `rect` with
  `x, y, w, h` serialise to 274 kB, as `patches` with four corners each to 1022 kB (`json_item`):
  a layer is redrawn at every refresh, and the plan and the scan are two layers. Every field of a
  layer has one camera, so its shape is one `(width, height, angle)`: `width = W·|M·(1, 0)|`,
  `height = H·|M·(0, 1)|`, `angle = atan2(m10, m00)` (the image's x axis in stage axes), drawn with
  `rect(..., angle=...)`. It is exact for a rotation, a mirror and a scale (what the frame of
  `geometry.footprint` is when the matrix's two columns are orthogonal); a calibration's shear, a
  fraction of a percent, moves a corner by about a micrometre at the 40x and is not drawn. Today's
  layers draw the footprint's bounding box (`fov_um`), which is larger than the frame for a turned
  camera; with a rotation of 0 the two are the same rectangle.

```python
# smc/ui/plate_drawing.py (new; pure: of the standard library only, no numpy, nothing of smc)
@dataclass(frozen=True, slots=True)
class FieldShape:
    """One camera's frame on the stage: a rectangle turned by angle_deg (the image's x axis)."""

    width_um: float
    height_um: float
    angle_deg: float


def field_shape(
    matrix_um_per_px: tuple[tuple[float, float], tuple[float, float]],
    image_shape_px: tuple[int, int],
) -> FieldShape | None: ...  # None when a side is not finite and positive


@dataclass(frozen=True, slots=True)
class MapWell:
    name: str
    center_um: tuple[float, float]
    size_um: tuple[float, float]
    circular: bool
    rotation_deg: float
    selected: bool = False
    value: float = math.nan  # the density of the class drawn, per mm²; nan is unknown
    tip: str = ""

    # (x0, y0, x1, y1), as the page's _outline
    def outline(self) -> tuple[float, float, float, float]: ...
    # WellGeometry.contains with a margin of 0: the edge is in
    def contains(self, x_um: float, y_um: float) -> bool: ...


@dataclass(frozen=True, slots=True)
class MapField:
    x_um: float
    y_um: float
    shape: FieldShape
    well: str = ""
    name: str = ""
    frame: int | None = None  # index in ScanResult.frames; None for a planned field

    # the turned rectangle, the edge in
    def contains(self, x_um: float, y_um: float) -> bool: ...


@dataclass(frozen=True, slots=True)
class MapStop:
    order: int
    well: str
    x_um: float
    y_um: float
    tip: str = ""


@dataclass(frozen=True, slots=True)
class MapSide:
    x_um: float
    y_um: float
    text: str
    angle_deg: float


@dataclass(frozen=True, slots=True)
class PlateDrawing:
    """Everything the map draws but the cross, which moves ten times a second."""

    wells: tuple[MapWell, ...]
    pitch_um: float  # the plate's larger well spacing; <= 0 for a plate with none
    fields: tuple[MapField, ...] = ()  # the plan's, orange
    imaged: tuple[MapField, ...] = ()  # the scan's, green
    route: tuple[MapStop, ...] = ()
    sides: tuple[MapSide, ...] = ()
    # the wells D16 frames; () or none of them on the plate: all
    frame_wells: tuple[str, ...] = ()
    title: str = ""
    colour_title: str = ""
    names_visible: bool = True


# moved here from smc.ui.guide, which re-exports it
def map_frame(outlines, pitch_um): ...
def well_frame(well: MapWell) -> tuple[tuple[float, float], tuple[float, float]]: ...


WELL_FRAME_MARGIN = 0.1  # of the well's larger side, on each side
```

```python
# smc/ui/plate_map.py (new; Panel and Bokeh; of smc, imports smc.ui.plate_drawing only)
MAP_FIGURE_NAME = "smc-plate-map"
WHOLE_PLATE_LABEL = "Whole plate"


class PlateMap:
    figure: Any  # name=MAP_FIGURE_NAME; axes, toolbar and active wheel zoom as today
    frame_source: Any  # {"x", "y", "ask"}; the reset CustomJS on its data (D16, above)
    frame_renderer: Any
    wells_source: Any  # the page's columns, unchanged
    wells_renderer: Any  # a circle or a rect, swapped with the plate's wells
    fields_source: Any  # {"x", "y", "w", "h", "angle"}
    # {"x", "y", "w", "h", "angle", "frame", "well", "name"}; a frame of -1 is none
    imaged_source: Any
    route_source: Any  # {"x", "y", "order", "well", "tip"}
    route_points: Any
    stage_source: Any  # {"x", "y", "text"}
    side_source: Any
    a1_source: Any
    names: Any  # LabelSet
    cross_label: Any  # LabelSet
    mapper: Any
    colour_bar: Any
    hover: Any  # renderers: the wells' and the route's points, as today
    whole_plate_button: pn.widgets.Button

    def __init__(self, *, height_px: int = 360, title_visible: bool = True) -> None: ...
    def draw(self, drawing: PlateDrawing) -> None: ...
    # the green layer alone (a scan's progress)
    def draw_imaged(self, fields: Sequence[MapField]) -> None: ...
    def draw_cross(
        self, xy_um: tuple[float, float] | None, label: str = ""
    ) -> None: ...
    def set_frame_wells(self, wells: Sequence[str]) -> None: ...  # D16's, ask 0
    # the operator's; None is D16's frame
    def frame_well(self, well: str | None) -> None: ...
    @property
    def framed_well(self) -> str | None: ...
    def well_at(self, x_um: float, y_um: float) -> MapWell | None: ...
    def field_at(self, x_um: float, y_um: float) -> MapField | None: ...
    def on_tap(self, callback: Callable[[Any], None]) -> None: ...  # the Bokeh event
    # called after the map framed the well
    def on_double_tap(self, callback: Callable[[Any], None]) -> None: ...
    def panel(
        self, *, toolbar: Sequence[Viewable] = (), above: Sequence[Viewable] = ()
    ) -> pn.viewable.Viewable: ...
```

```python
# smc/ui/scan_drawing.py (new; smc.data and smc.ui.plate_drawing: what a notebook and the page share)
def scan_drawing(scan: Scan) -> PlateDrawing: ...
def cell_boxes(cells: Sequence[Cell], classes: Sequence[str]) -> tuple[Box, ...]: ...
```

```python
# smc/ui/controller.py
@dataclass(frozen=True, slots=True)
class ImagedFrame:
    index: int  # in ScanResult.frames, as Cell.frame
    well: str
    name: str
    x_um: float  # the readback, where the frame was taken
    y_um: float


# PlanLayer gains, each defaulted:
#     field_shape: FieldShape | None = None   # the plan's camera
#     frames: tuple[ImagedFrame, ...] = ()    # the usable scan's; () past MAP_FIELDS_UP_TO
#     frame_shape: FieldShape | None = None   # the scan's camera (FM-124: not the plan's copy)


@dataclass(frozen=True, slots=True)
class FieldFrame:
    image: npt.NDArray[Any] | None  # None with a problem
    pixel_size_um: float
    title: str
    boxes: tuple[Box, ...] = ()
    problem: str | None = None


class PlatePage:
    def field_frame(self, well: str, name: str, index: int) -> FieldFrame: ...
    def restore_selection(
        self, selection: Sequence[str], current: str | None
    ) -> None: ...
```

- **D10 The double-click.** `PlateMap` handles `DoubleTap` itself: it frames the well under the
  point (`frame_well(well_at(x, y).name)`; on no well it frames nothing and calls nothing), then
  calls the `on_double_tap` callbacks. The page's `on_tap` keeps, for a select-mode tap that changed
  the selection, the selection and `current` from before it (`_tap_undo`), and `None` for every
  other tap (a drive, a tap on a field, a tap on no well, a refusal); its `on_double_tap` gives them
  back with `restore_selection` when `_tap_undo` is set, then empties it. No clock: every
  `DoubleTap` comes after its own `Tap` (measured), so `_tap_undo` is always that tap's. With *Drive*
  armed the first click drives as one click does, disarms, and the map frames the well: a drive is
  never undone, and the double-click never drives a second time.
- **D11 A click on a field.** With *Drive* off, a tap on a field of the green layer that has a frame
  (`field_at`: among the imaged fields with `frame` set whose rectangle holds the point, the one whose
  centre is nearest; a tie is the later one, drawn on top; a planned field and a field drawn from
  the progress are never one) shows that frame in the image view and **selects nothing**; a tap
  elsewhere selects as before. The page calls `field_frame(field.well, field.name, field.frame)`:
  it reads the run document again, takes the usable `scan`, and answers a `problem` (never an
  exception) when the index is out of range or its frame is not that well and name (`the scan has
  changed since the map was drawn: press Refresh`, FM-177), when the file cannot be read
  (`load_frame`'s `OSError` and `ValueError`, `tifffile`'s `TiffFileError`, which is not a
  `ValueError` in every release: FM-125), or when the frame is not 2-D `uint8` or `uint16`. Its
  cells are the usable `cells` record's with `cell.frame == index`, as boxes by `cell_boxes`
  (`smc.data.draw.CLASS_COLOURS` by the record's `classes` order, `f"{label} {score:.2f}"`); its
  title is `<well> <name>; <n> cells`, or `; no cells record`, or `; cells not read: <why>`. The
  page shows it with `bit_depth=0` (the record does not say it), `STILL_MAX_SIDE_PX` and the scan's
  pixel size; a problem is `image_view.clear("<well> <name>: <problem>")`. The camera's next frame
  (Live, a snap) replaces it, as it replaces a snap; smoothing's mean is not touched.
- **D12 The framed well stays** across refreshes, ticks and changes of screen, until *Whole plate*,
  another double-click, or a drawing in which that well is not (another plate): then the frame is
  D16's again. *Whole plate* (`whole_plate_button`, always shown, left of the map's row) is
  `frame_well(None)`: D16's frame with a reset, so that it also undoes an operator's wheel zoom.
  The framed well belongs to the browser tab (§17.2 D6). The frame of a well is its outline grown by
  `WELL_FRAME_MARGIN` of its larger side on each side; the cross's label is aligned on the frame
  drawn, the well's or D16's.
- **D13 The layers' places.** The orange layer is the plan's fields at their positions with the
  plan's `field_shape`; the green layer is, from the record, the scan's frames at their readbacks
  with the scan's `frame_shape` and their index, and, while a scan runs, the plan's first `done`
  fields with the plan's shape and no index (§17.10.2, unchanged otherwise). A layer whose shape is
  `None` falls back to today's `fov_um` rectangle with an angle of 0.
- **D14 The page keeps its names.** `PlatePageView.plate_map = PlateMap(height_px=FIGURE_HEIGHT_PX,
  title_visible=False)`, and `figure`, `frame_source`, `frame_renderer`, `wells_source`,
  `fields_source`, `imaged_source`, `route_source`, `route_points`, `stage_source`, `side_source`,
  `a1_source`, `names`, `cross_label`, `mapper`, `colour_bar` and `hover` stay as the map's own
  (the tests and `/ui-check` read them); `wells_renderer` is read through the map. The map column is
  `plate_map.panel(toolbar=[label_select, refresh_button], above=[map_title_text])`. The page builds
  the drawing with one function, `plate_drawing(view, *, label, frame_wells) -> PlateDrawing`
  (`plate_page.py`), from the view and the select, with `_tip`, `stop_tip`, `map_title`, `plan_title`
  and `colour_bar_title` as today; D16's wells per screen are the page's (`_frame_outlines`'s rule),
  given to `set_frame_wells` on a change of screen. The cross's label is `stage_label`'s, computed by
  the page as today.
- **D15 The notebook's map.** `scan_drawing(scan)` draws the scan's wells (the plan's, each
  outlined as selected, no density), the plan's fields, the scan's frames, the route's stops when
  `smc.data.draw.route_of(scan)` finds a usable one (nothing otherwise), the plan's wells as the
  frame, and no side and no cross. The second section of `docs/ui/views-in-a-notebook.md` draws it
  beside an `ImageView` and shows a clicked field's frame with `cell_boxes`; its test runs the code
  on the seeded scan and calls the tap callback at a frame's centre.

### 24.6 `/ui-check`

#631 adds the state **`enlarged`** after `snap` (both stands): the *Enlarge* toggle, a wait for its
`bk-active` class, the photograph at 1280 x 800, then *Reduce*. `summary.txt` says the canvas's box,
whether it spans the page's width, whether the second STOP is inside the page, and the canvas's box
after *Reduce* against the one before. #680 adds the state **`well-framed`** after `results-all`
(`demo-sample`): the scan record's first frame read from the chain's run document, a double-click at
its readback (placed through BokehJS, §24.5), a wait for the map's x range to narrow, the photograph
at 1280 x 800, then a click at the same point, a wait for the image's title to name that frame
(the image figure is named `smc-image-view`), and *Whole plate*. `summary.txt` says the map's
ranges before, framed (and whether they hold the well's outline) and after *Whole plate* (`same
ranges as before`: `yes`, `NO` or `?`), and the image's title after the click.

### 24.7 Tests and failure modes

#631: `tests/unit/test_image_view.py` (the component with no server: coordinates in µm and in pixels,
boxes scaled and skipped, the scale bar's visibility, the stride per `max_side_px`, the enlarged class
and its callback, `get_root()` with no document); `tests/unit/test_plate_page.py` (the page's use: no
flip, the second STOP's handler and visibility); `tests/unit/test_image_view_notebook_example.py` (the
docs page's code on a seeded scan). `test_kit_imports.py`'s list forbids all of `smc.ui`, so the
component's guard is its own, in `test_image_view.py`: an AST walk finds no import of smc in
`image_view.py` but `smc.ui.frames`, and a subprocess that imports `smc.ui.image_view` finds none of
`smc.hardware`, `smc.plugins`, `smc.data`, `smc.ui.controller`, `smc.ui.guide`, `smc.ui.plate_page`,
`pymmcore_plus` in `sys.modules` (measured: `smc.ui.frames` with Panel and Bokeh loads `smc`,
`smc.plates`, `smc.ui` and itself). #679: `tests/unit/test_frame_mean.py` and the controller's series. Failure modes: FM-136 (the
frame's own size), FM-139 (canvas text), FM-125 (a cells file is data), FM-145 and FM-151 (the frame
tick draws what the controller holds, nothing else), FM-174 (the figure never moved), FM-177 (the
second STOP reads nothing from the label), and a new one named by its text: *a display transform that
reaches what a tool reads* (#679). #680: `tests/unit/test_plate_drawing.py` (the shapes, the
containment against `WellGeometry.contains`, the frames), `tests/unit/test_plate_map.py` (the
component with no server, its import guard as `test_image_view.py`'s), `tests/unit/test_scan_drawing.py`,
`tests/unit/test_plate_page_map_view.py` (the page's taps, double-click and *Whole plate*), the
controller's in `tests/unit/test_plate_page_scan_status.py`, and the notebook's
`test_image_view_notebook_example.py`. Failure modes: FM-145, FM-174, FM-177 (a field read against
what the map drew), FM-125 (a frame file is data), FM-245's kin and a new one named by its text: *a
double-click whose first click acts* (#680).

### 24.8 What this does not do

- It does not change the map in #631, nor the image's place beside it, nor `FIGURE_HEIGHT_PX`.
- It does not draw cells on a snap (no detector runs on it), nor run a detector from the page.
- It does not decide #632 (a notebook as a front of smc): it only makes the views display there.
- It does not make the view a second live client: a notebook shows a run folder; a live stand is the
  page's (one process holds a stand, #632).
- It does not smooth what a tool, a snap or a scan reads or saves, and it does not see a focus turned by
  hand at the stand (D7); and it does not decide the enlarged layout of a short window (#719).
- It promises no key to close the enlarged view, and no browser full screen (the strip's STOP would be
  hidden).
- The map (#680) keeps its axes as they are (#547 decided: §26 draws it as the operator faces the
  plate, by flipping the component's ranges); it gives a field no hover; it draws no
  boxes from cells detected on the fly (#635's store), only the `cells` record's; and it does not
  draw a calibration's shear (§24.5).

**Not verified (for the owner)**: the enlarged view and the smoothing on the stand PC's screen and over
RDP, Live at full frame on the Ti2-E with smoothing at 8 frames, and the notebook example opened in
Jupyter by the collaborator.

## 25. A 40× scan from the page, end to end (#634)

Fixed by #634's plan (design session, 2026-11-26, run in a lane: the decisions below are proposed, and
the owner's merge of this section accepts them). The owner, after the Ti2-E session 6: "La prochaine
étape pour nous est de pouvoir faire un scan en 40× depuis l'UI, de faire la détection on the fly, et
de pouvoir configurer et lancer l'algorithme qui va choisir les positions" (2026-11-24). In session 6
the 40× half was done from the console: two whole wells of 1544 fields, PFS off, then `cells`,
`select_fields.py` and `nis-export`. This section says what the page still lacks for that walk and
fixes the small build that closes it. Detection on the fly is #635's (after #685), the plate map at
working size #680's, the channel #633's: none of them is here.

### 25.1 What was measured (2026-11-26, planning #634)

Two throwaway scripts on `demo-sample`, not committed, at `2f2fab4`, driving `PlatePage` and
`PlatePageView` through the view's own handlers (a click is `button.clicks += 1`, as the demo tests
do), on a stand that is **not** in dry run, the demo stage's `Velocity` raised to 100 mm/s.

- **The walk without the map, from the page alone: nothing refuses.** *Calibrate the camera* at the
  10× (0.2 s); *Register the plate* from the sample's references; the drive bar's objective select,
  its button and its confirmation turn the turret to `Nikon 40X Plan Fluor ELWD`; *Calibrate the
  camera* at the 40× (0.2 s, into `calibrations/position-1.json`, §18.6); *Wells* `B2`, `coverage`
  1.0, *Lay out the fields*: **2544 fields in 1 well** at the 40× (the plan's `objective` the 40×,
  its `plate_objective` the 10×, the 40×'s calibration used, one `assumed` line: the offset between
  the two objectives is not measured, the profile's `[objectives]`), `Time: not known (no timing
  measured yet)`; *Start the scan*: `done` in **80.5 s** (2544 frames written); *Run all that are
  left*: `cells` (`blobs`, 2544 frames, 4.5 ms a frame), `density`, `route` (10 stops at the 40×),
  `report` and `nis-export` all `done` in 13.6 s. The route row's selector list holds one name,
  `most-cells`: it is the only selector installed (`pyproject.toml`'s `smc.selectors`).
- **The walk with the map works on the demo only through the expert view and a copy made by hand.**
  The page's *Autofocus on* locks the demo's autofocus; a 10× scan of B2 (coverage 0.4, 36 fields)
  records `focus: locked` on all 36 frames; the run document was then copied by the script (the
  console's step 1 of `docs/plugins/scan.md`); *Autofocus off*, the turn to the 40×, its
  calibration, a plan; then `cell_focus=map`, `focus_map=<the copy>`, `autofocus=off` and
  `map_check_every=25` typed in the expert view's `scan` fields, and *Start the scan*: `done` in
  3.9 s, `B2: anchored 0.08 µm from the map by 3 peaks of 3 sweeps near its centre`. The guided
  screens show none of `cell_focus`, `focus_map` or `map_check_every`, and the page makes no copy.
- **What the page can know and does not say.** A stopped or failed scan's record holds its `params`
  from the start of the run (`runner.py` writes them in the `running` record), so the page can tell a
  map scan's checkpoint from another. What a map scan costs is in no estimate: `scan-plan` reads no
  `cell_focus` (none in `scan_plan/` or `guide.py`).
- **Not measured**: the page in a browser at the 40× (a `/ui-check` page is served in dry run, and a
  dry-run facade does not turn the turret: #667 decides how `/ui-check` reaches the 40×); 2544 field
  rectangles on the map in a browser; anything at the Ti2-E.

### 25.2 Decisions

- **D1 The page keeps the focus map by itself.** When a run of `scan` into the page's own document
  ends `done` (not a dry run) and at least one of its frames was taken `locked`, the page copies the
  run document, as it is at that moment, to **`<run document's stem>.focus-map.json`** beside it
  (`run.json` gives `run.focus-map.json`), through `smc.run.files.write_atomically` (FM-38, FM-24).
  One file: the next such scan replaces it. The copy is taken before anything else can run on the
  page, so it is never one whose plan a 40× `scan-plan` has replaced (#682's review; `scan.md`'s step
  1). A copy that cannot be written never fails the scan: the scan's outcome gains `; the focus map
  was not kept: <one line>` and the log names the error's type. A scan with no `locked` frame (the
  40× with the map, a dry run, a stand with no autofocus) leaves the kept file as it is. *Why
  automatic*: an operator who forgets the copy finds out at the 40×, with the 10× plan gone; and the
  scan's own checks (the registration, 4 locked frames a well, the stage near a mapped frame) decide,
  at the click, whether the copy can be used.
- **D2 The Scan screen says how the scan focuses.** Above *Start the scan*, new, in this order: the
  words `How the scan focuses on the cells` (`CELL_FOCUS_WORDS`), `scan`'s own `cell_focus` field (the
  one instance, §17.2 D5) and its *from …* line (§17.2 D7, the page's `_field_line`); then, only while
  the field reads `map`, the **focus map line** and the **anchor line** (D3). `focus_map` and
  `map_check_every` stay under *Advanced* in the expert view: the page fills the first (D3), and the
  second keeps the tool's default, 0 (a profile suggestion would reach the 10× scan too, which the
  tool refuses: `map_check_every is read only with cell_focus=map`).
- **D3 What the page gives a map scan.** When the typed `cell_focus` is `map` and the `focus_map` field
  is empty, the page adds `focus_map=<the kept file, absolute>` to the pairs **before they are
  parsed** (the tool's validator refuses `map` without `focus_map`), in the one place every run of the
  page's own `scan` goes through, beside `scan-plan`'s `calibration=` (§18.6 D24): the click, the
  wait under *Start the scan* and the command under its *Command* read the same decision (FM-169,
  FM-247). With no kept file nothing is added, and the tool's own refusal is the wait. The lines:
  - kept: `Focus map: the scan of <wells> at <objective>, <YYYY-MM-DD HH:MM> UTC, kept by the page in
    <file name>.` (`<objective>` reads `objective not recorded` when the copy's plan has none);
  - typed in `focus_map`: `Focus map: <the typed text>, typed on this page.`;
  - none: `FOCUS_MAP_NONE`;
  - a kept file that cannot be read: `The kept focus map <file name> cannot be read (<one line>).`;
  - the anchor line: `Before you start: with Live, focus by eye on the cells near the centre of
    <well>. That focus is the scan's starting point; each well is then anchored near its centre.`,
    `<well>` the first well of the plan's visiting order (`the first well` with no plan).

  The file is read on a redraw, never on a tick (FM-145); its date and wells come from its `scan`
  record and its plan, and every word of it is plain text (FM-139).
- **D4 Continue or start again, for a map scan** (#682's review; the owner's option 1 of #623). When
  the scan record that *Continue the scan* and *Start again* are offered for has `params.cell_focus`
  `map`, one line under them: `SCAN_MAP_RESUME_NOTE`. The expert view's reason for the scan
  (`SCAN_CHECKPOINT_KEPT`) is unchanged.
- **D5 The time line says what it does not count.** `time_line(plan, autofocus, cell_focus="")`: when
  the stripped `cell_focus` is neither empty nor `off`, the line gains `; the focus on the cells
  (cell_focus=<mode>) is not counted`, after every form of today's line, `Time: not known` included.
  The figures stay the plan's; a map scan's cost is measured at the next visit (`scan.md`), and no
  number is guessed (FM-170).
- **D6 `fields_from` stays in the expert view.** #637 (PR #697) lists `scan-plan`'s `fields_from` under
  *Advanced*, as it lists `calibration`. The guided Wells screen does not offer it here: a selection
  worth planning the 40× from is #636's work, and the Wells screen's choice between the whole wells
  and a selection's fields is #699, filed with this plan.
- **D7 The walk is a test, and a page at the stand.** `tests/test_plate_page_forty_walk_demo.py` walks
  §25.1's first item through the view's handlers, not in dry run, with a throwaway selector registered
  in place of the installed ones (as `test_plate_page_algorithms_demo.py` does) and one of its
  parameters changed, to the exported list; and §25.1's second item with D1 to D3 instead of the hand
  copy. A whole well at the 40× is 2544 fields and 80 s on the demo, so the test lays out the whole
  well once (its count is the claim) and scans a plan of `coverage` 0.2. `docs/ui/plate-page.md` gains
  *A 40× scan, end to end*: the walk as the operator does it, which a `/hardware-session` checklist
  takes as a step at the Ti2-E.

### 25.3 Interface

`smc/ui/guide.py` (pure):

```python
CELL_FOCUS_WORDS = "How the scan focuses on the cells"
FOCUS_MAP_NONE = (
    "No focus map kept yet: scan the wells with the autofocus locked first; "
    "the page keeps that scan as the map."
)
SCAN_MAP_RESUME_NOTE = (
    "Continue the scan keeps the focus this scan started with: focusing again now "
    "changes nothing. Start again takes the focus as it is now."
)


def focus_map_file(run_doc: Path) -> Path:
    """``<stem>.focus-map.json`` beside the run document (D1)."""


def focus_map_lines(
    *, cell_focus: str, typed_map: str, kept: KeptMap | None, first_well: str | None
) -> tuple[str, ...]:
    """D3's focus map line and anchor line, or ``()`` when ``cell_focus`` is not ``map``."""


def time_line(plan: PlanLayer, autofocus: str, cell_focus: str = "") -> str:
    """Today's line, and D5's tail."""
```

```python
@dataclass(frozen=True, slots=True)
class KeptMap:
    """What the Scan screen says of the kept focus map (guide.py): read on a redraw, never on a tick."""

    file: str  # the file's name, not its path
    wells: tuple[str, ...]
    objective: str | None
    scanned_utc: datetime | None
    problem: str | None  # one line when the file cannot be read; then the rest is empty
```

```python
class PlatePage:  # smc/ui/controller.py
    @property
    def focus_map_path(self) -> Path:
        """``focus_map_file(self.run_doc)``."""

    def kept_focus_map(self) -> KeptMap | None:
        """The kept file, read once; ``None`` when there is none (D3)."""
```

The copy (D1) is made in `PlatePage._run_plugin`, after `_run_plugin_once` and for `doc_path is
None` only; the pairs (D3) are added where `scan-plan`'s `calibration=` is added, before the parse.
The public names above are fixed; a private helper's name is the executor's.

### 25.4 Tests and failure modes

`tests/unit/test_ui_guide.py` (D3's lines in each case, D4's note, D5 on every form of the time line,
`focus_map_file`); a new `tests/test_plate_page_focus_map_demo.py` (the copy kept, replaced, not kept
without a `locked` frame, for a dry run or for another document; a copy that cannot be written leaves
the scan `done` with the tail; the pairs added and not added); `tests/test_plate_page_forty_walk_demo.py`
(D7). Failure modes: FM-38 and FM-24 (the copy), FM-98 (a note of the end never costs the run its
outcome), FM-139 (the copy's words are data), FM-145 (no read on the tick), FM-161 (the handlers
through the view; the browser is #667's), FM-169 and FM-247 (one decision for the click, the wait and
the command), FM-170 (no guessed time), FM-182 (a dry-run page keeps nothing), FM-216 (one kept file
whatever the objective: the tool's checks decide).

### 25.5 What this does not do

- It does not run detection while the scan goes (#635), draw 2544 fields at working size (#680),
  choose the channel (#633) or a condenser (#628), or measure the offset between the objectives (#548).
- It does not lay out the 40× from a selection on the guided screens (D6, #699), nor time a map scan
  (D5).
- It does not decide #667: until then `/ui-check` photographs the new Scan-screen lines at the 10×
  (`cell_focus` typed `map` on a dry-run page: `FOCUS_MAP_NONE`), not the 40×.
- It keeps one focus map: a 10× scan of other wells replaces the map of the first, and the scan's
  check 3 says so at the 40×.

**Not verified (for the owner)**: the walk at the Ti2-E (a `/hardware-session` step: PFS locked at the
10×, the page's kept map, the 40× with PFS off, focus by eye, a whole well, then the Results screen and
the list loaded in NIS-Elements); the Scan screen at the 40× in a browser (#667).

## 26. The map is drawn as the operator faces the plate (#547)

Fixed by #547's plan (design session, 2026-12-02, run in a lane: the decisions below are proposed, and the
owner's merge of this section accepts them, **#613's included: D4**). The owner, after the Ti2-E session 6,
where the map's title read `A1 at the bottom right of this map` over a plate that lay with A1 at the back
left and C2 was captured for C3 (#620): "We have to decide that the panel's view and reality are the same,
otherwise it is confusing" (2026-11-24); and after session 7: "The page draws the plate the other way round
from how it lies on the stand, and this is very disturbing. Fix it" (2026-12-02). The map of §24.5 kept its
axes until this section (§24.8: "#547 decides"); this one decides. It amends §16 D3 and D8 (the choice's
words, the estimate's title) and §13.4 and §24.8 (the map is no longer always the stage's drawing); the rest
of §16 stands. **Merging this section decides it.**

### 26.1 What was measured (2026-12-02, planning #547)

Throwaway scripts, not committed; the code at `710d3f4`; Panel 1.11.1 / Bokeh 3.10.2 and headless Chromium
1255 (Playwright 1.65.2); the pure functions of §26.3 checked with `ruff` and `mypy --strict` in the main
`.venv` (Panel 1.10.0 / Bokeh 3.10.1).

- **The Ti2-E's map is the operator's view turned by 180°, not a mirror.** With `back = "-Y"` and
  `right = "-X"`, the map's right and top are the stage's `-X` and `-Y`: a determinant of +1, a turn. The demo
  sample's `+Y`, `+X` is the identity; a pair with one minus sign (`back = "+Y"`, `right = "-X"`) is a
  mirror. `a1_corner` already words every pair (§16 D3); the drawing was the one part still in the stage's
  axes (`_A1_MAP_CORNER`, `guide.py`).
- **The Ti2-E's 10× image is already the operator's view.** §13.2's table has, for the Ti2-E at the 10×,
  image top = stage `-Y` and image left = stage `+X`: with the back at `-Y` and the operator's right at
  `-X`, the back is at the image's top and the operator's left at its left. Live is drawn as the operator
  faces the plate; the map, in stage terms, was turned from both Live and the plate.
- **Flipping the two ranges draws the map as asked, and nothing else moves.** On a figure built like the
  map's (an invisible frame glyph that both `DataRange1d.renderers` follow, `match_aspect`, a 3 x 2 grid of
  circles with A1 at stage `(+15000, -6000)`, `rect`s and `LabelSet`s), `x_range.flipped = True` and
  `y_range.flipped = True` draw A1 at the canvas's top left (page point `(116, 114)` of a 600 x 400 canvas,
  against `(505, 269)`, the bottom right, unflipped), the ranges read `20000, -20000, 14374, -14374` and the
  aspect holds; a wheel zoom and the toolbar's reset (the call the frame's `CustomJS` makes, §24.5) work and
  go back to the flipped frame; no console error.
- **A click carries the stage's µm, flipped or not.** A mouse click at the page point of B2 (from
  `view.frame.x_scale.compute`, as `/ui-check` places its clicks, §24.5) arrived as `Tap` at `(0, 6000)`
  within 0.001 µm on the unflipped figure, on both flipped, and on either one: `event.x` and `event.y` are
  data coordinates. A flipped map needs **no mapping back**, and every reader of the map (`on_tap`,
  `well_at`, `field_at`, the double-click, the hover, the cross, the frame) keeps working in stage µm.
- **`flipped` set after the page rendered works.** Set from the browser on a rendered map (what a Python
  write sends as a patch), A1 went from `(505, 269)` to `(116, 114)`; the frame source's data was then set
  to `x 11000..19000, y -10000..-2000` and the ranges followed it, flipped, with the aspect kept
  (`20566..9434`, `-2000..-10000`).
- **Angles are the screen's.** A `rect`'s `angle` and a `LabelSet`'s `angle` turn on the screen, not in the
  data: a rectangle of +30° is drawn the same way ("/") with no flip, with both and with X alone. After both
  flips the picture is right (a rectangle turned by 180° is itself); after one flip it needs `-angle`
  (checked: -30° on the X-flipped figure draws "\", the mirror image of the "/" that stage +30° is when X
  runs to the left). Text stays upright. A side label's `angle` of 90 at stage `+X` therefore lands on the
  screen's right when X is flipped, and reads the wrong way.
- **Not measured**: the page in a browser with the Ti2-E's pair (the `/ui-check` stand is `+Y`/`+X`; the
  build probes it, §26.4); Firefox; Panel 1.9 / Bokeh 3.7 (`flipped` is old API of `DataRange1d`).

### 26.2 Decisions

- **D1 The map is the plate as the operator faces it** (owner). When the profile names its sides (`[holder]
  back` and `right`, §16 D1), the map's top is the back of the stand and its right is the operator's right:
  the plate seen from above by someone standing at the front. A plate that lies with A1 at the back left
  has A1 at the top left of the map, on every stand. **How, and the click-to-stage mapping: the ranges are
  flipped, the data are not.** `PlateDrawing` gains `flips: MapFlips`, and `PlateMap.draw` sets
  `figure.x_range.flipped` and `figure.y_range.flipped` from it. Every source stays in stage µm, so there is
  **no mapping back**: a tap's `x` and `y` are the stage's (§26.1), a drive by click goes to the stage's well
  under the point (`B2` of the drawing is the stage's `B2`), and the cross, the captures, the plan's fields,
  the scan's frames, the route, the frame (§17.12 D16) and the hover are the code they were. The axes keep
  their stage numbers and their titles (`stage X (µm)`); on the Ti2-E they run right to left and top to
  bottom, which is what "stage" says. The Plate screen's far corners are named by wells (§19), so they
  follow the map by their names.
- **D2 Which pairs flip.** `operator_flips(back, right)`: `x = (right == "-X")` and `y = (back == "-Y")`,
  for a pair with `back` on Y and `right` on X; the rest keep the stage's axes.

  | the profile's pair | `MapFlips` | the map |
  | --- | --- | --- |
  | `back = "+Y"`, `right = "+X"` (the demo sample) | none | the stage's drawing, as today |
  | `back = "-Y"`, `right = "-X"` (the Ti2-E, #540) | `x` and `y` | the stage's drawing turned by 180° |
  | `back = "+Y"`, `right = "-X"`, or `back = "-Y"`, `right = "+X"` (a mirrored stage) | one | a mirror of it: the angle of a turned well and of a field is **negated** (§26.1) |
  | `back` on X and `right` on Y | none | the stage's axes; the sides are labelled where they are, and the note under the menu says the map stays in the stage's axes (`SIDES_ON_OTHER_AXES`): a quarter turn is not drawn |
  | no sides | none | the stage's axes, as today; the note says it (`ORIENTATION_IN_STAGE_TERMS`, extended) |

- **D3 What *Turned 180°* becomes: the corner alone.** With the sides known, the *Plate lies* choices are
  `A1 at the back left` and `A1 at the front right` on every stand (the word *Turned* and *Not turned* are
  gone from them), the usual one first. *Turned* is a word of the stage's frame: on the Ti2-E the plate the
  operator calls upright, A1 at the back left, is `turned-180`, and a label that said *Turned 180°* for it,
  or *Not turned* for the other, would repeat the confusion of the drawing. The stored `PlateOrientation`,
  `ORIENTATION_DEG`, the tools' `orientation=` (`not-turned`, `turned-180`) and what a record or a card
  quotes are unchanged (m3 §24 D1); the select names where A1 is. Without the sides the labels are as today
  (`Not turned: A1 at stage -X +Y`, `Turned 180°: A1 at stage +X -Y`), where the stage's terms are the
  only ones there are.
- **D4 The page starts on the usual pose: #613's answer.** The pose of a plate that is read has A1 at the back
  left, and every session of the Ti2-E that laid a plate down laid it so (3, 5, 6 and 7); the page started
  on the other choice every time (#613: a click on C5 drove to B2). With the sides known, the page starts on
  `usual_orientation(back, right)`: the first of `ORIENTATION_DEG` whose `a1_corner` is `the back left`,
  else `not-turned` (a mirrored pair has none: neither turn lays A1 at the back left). It is the select's
  first option and its value at the start (`PlatePage._orientation`, from `_read_orientation`); a registered
  plate keeps its own, and `choose_plate` keeps what the operator chose (§16 D4); a stand with no sides
  starts `not-turned`, as before. **No `[holder] plate_lies` key** (#613's (b)): the sides are measured, and
  the usual pose follows from them; a holder that takes a plate only with A1 elsewhere is the day to add it.
  The tools' own default stays `not-turned`, the stage's term: a terminal says its orientation
  (`smc run plate-registration --param orientation=...`), and the page always does. The merge of this
  section answers #613 with this option; `/point` closes the issue.
- **D5 The title.** The estimate's title in the operator's view says the declared corner and no more:
  `24-well: estimated from the stand's holder, not registered: centred at stage (400, -325) µm, declared A1 at
  the back left` (the words `declared` stay: the estimate measured nothing, FM-217). In the stage's axes it is
  today's, `declared not turned, A1 at the top left of this map`, since there the map's corner is the
  information. A registered plate's and a seed's titles are unchanged (`…, A1 at the back left`).
  `MapPose` gains `facing`, true when the map is drawn in the operator's view (`operator_flips` found flips,
  including none: the demo's).
- **D6 Labels follow the screen.** A side label stays at the side of the wells its stage direction faces
  (`PlateView.sides`, unchanged), and its **turn** is found from where it is drawn: 90° on the map's left,
  -90° on its right, 0 above and below (`+X` is on the right unless X is flipped). The cross's label sits
  away from the frame's nearer edge **on the screen**: `near_right` and `near_top` are the stage comparisons
  negated for a flipped axis. Names, A1's label and the hover are text and stay upright.
- **D7 The pad stays in the stage's axes** (§13.4; the owner's note of 2026-11-03: keep the arrows, they say
  what a move does to the image, §13.2). On the Ti2-E `↑` is `+Y`, towards the front, and the cross goes
  **down** the map while the 10× image moves up, as the note under the pad says: the cross goes against the
  arrow because the stage moves and the field goes the other way, the microscope standard, and the map now
  agrees with the image and the plate, which it did not. Whether the pad should follow the map is a
  decision for the owner after the next walk, not here (§26.7).
- **D8 What stays in stage terms.** Every record, command and tool; `smc stage`; the image view; the
  notebook's map (`scan_drawing` leaves `flips` at its default: a scan carries no sides); `smc.data.draw`
  and the report's picture (`src/smc/data/draw.py`, X right and Y up, A1 at the top left when row A has the
  larger Y: the analysis track's if it wants the sides, never an edit from the stand track).

### 26.3 The interface

```python
# smc/ui/plate_drawing.py (pure: standard library only)
@dataclass(frozen=True, slots=True)
class MapFlips:
    """Which of the stage's axes the map draws backwards (§26 D1)."""

    x: bool = False  # stage X grows towards the left of the map
    y: bool = False  # stage Y grows downwards on the map

    @property
    def mirrored(self) -> bool: ...  # exactly one of the two: a mirror, not a turn


def operator_flips(back: str | None, right: str | None) -> MapFlips | None: ...


# ("+Y", "+X") -> MapFlips(False, False); ("-Y", "-X") -> MapFlips(True, True);
# ("+Y", "-X") -> MapFlips(True, False); ("-Y", "+X") -> MapFlips(False, True);
# ("+X", "+Y"), (None, None) and a pair with one None -> None


# PlateDrawing gains, last:
#     flips: MapFlips = MapFlips()
```

```python
# smc/ui/guide.py (pure)
SIDES_ON_OTHER_AXES = (
    "this stand's back is on the stage's X axis and its right on Y, which the map does not draw: it "
    "stays in the stage's axes (X to the right, Y up), and its side labels say which side is which"
)
ORIENTATION_IN_STAGE_TERMS = (  # now
    "this stand does not say which side of it is the back, so the corners are named in stage terms "
    "and the map is drawn in the stage's axes (X to the right, Y up): its profile's [holder] back and "
    "right would name them and draw the map as you face the stand"
)


def usual_orientation(back: str | None, right: str | None) -> PlateOrientation: ...
def orientation_order(
    back: str | None, right: str | None
) -> tuple[PlateOrientation, ...]: ...  # the usual first
def orientation_note(back: str | None, right: str | None) -> str: ...
def orientation_label(  # D3's words
    orientation: PlateOrientation, back: str | None, right: str | None
) -> str: ...
```

`usual_orientation("-Y", "-X") == "turned-180"`, `("+Y", "+X") == "not-turned"`, a mirrored pair
(`("+Y", "-X")`) and `(None, None)` give `"not-turned"`, `("+X", "+Y") == "turned-180"` (a quarter-turn pair
that has one); `orientation_order("-Y", "-X") == ("turned-180", "not-turned")`; `orientation_label("turned-180",
"-Y", "-X") == "A1 at the back left"`, `("not-turned", "-Y", "-X") == "A1 at the front right"`,
`("turned-180", None, None) == "Turned 180°: A1 at stage +X -Y"` (unchanged); `orientation_note` is `""`
when `operator_flips` finds flips, `SIDES_ON_OTHER_AXES` when the sides are named and it finds none, and
`ORIENTATION_IN_STAGE_TERMS` when they are not. `map_title` has D5's two forms for `kind == "estimated"`;
`_A1_MAP_CORNER` stays for the stage's axes.

```python
# smc/ui/controller.py
@dataclass(frozen=True, slots=True)
class MapPose:  # gains, last
    facing: bool = False  # D5


# PlateView gains, last:
#     facing: MapFlips | None = None  # None: the map is in the stage's axes
```

`PlateView.facing` is `operator_flips(holder.back, holder.right)`, filled by `view()` beside `sides`;
`MapPose.facing` is `facing is not None`, set where the pose is built (`_registered_geometries`);
`_sides` finds each label's `angle_deg` from the screen side of D6 with `facing or MapFlips()`;
`_read_orientation` returns `usual_orientation(holder.back, holder.right)` when no registered plate names the
page's plate. In `plate_page.py`, `plate_drawing(view, ...)` passes `flips=view.facing or MapFlips()`;
`PlatePageView.orientation_select`'s options are built in `orientation_order` with `orientation_label`, and
`orientation_note`'s text and visibility come from `guide.orientation_note`.

```python
# smc/ui/plate_map.py: no new public name
#   draw(drawing)         sets x_range.flipped, y_range.flipped from drawing.flips, keeps it in self._flips
#   _field_columns(...)   and the wells' "angle" column: radians of -angle when self._flips.mirrored
#   draw_imaged(fields)   uses the flips of the last draw (a progress redraw has no drawing of its own)
#   _align_cross_label()  near_right / near_top negated per axis flipped (D6)
```

### 26.4 `/ui-check`

No new state. The `turned` state selects the *second* option of *Plate lies*, whatever its words (D3
removed the word it looked for), and `_declare_upright` the *first* (the usual pose is first on every stand,
D4; on the demo sample, `+Y`/`+X`, the first is `not-turned` as before); the skill's `turned` row says so.
The demo sample is `+Y`/`+X`, whose map is not flipped, so the Ti2-E's pair is probed once by the build:
a copy of `demo-sample.toml` in the scratchpad with `back = "-Y"` and `right = "-X"` (its `config` is `""`),
served with `smc ui plate -p <copy> --run-doc <tmp> --dry-run`, the estimated map photographed at 1280 x 800
and the page points of A1, A2 and B1 read through BokehJS the way `_MAP_PROBE_JS` does: with the page
started on the usual pose (D4), A1 is at the map's top left, A2 to its right and B1 below it, and the side
labels read `back of the stand` above the wells and `operator's left` on their left. The probe is reported in
the PR and not committed: `ui_snap.py` serves the repository's two demo stands only (its guard, #268).

### 26.5 Docs

`docs/ui/plate-page.md`: the map paragraph (the plate as you face it, the stage's axes only without sides),
the sides paragraph (the back is at the top on every stand; the "bottom of the map" sentence for the Ti2-E
goes), *Which way the plate lies* (the two choices by their corners, the starting pose), the estimate's
title, the pad paragraph ("as the map" goes: D7's sentence goes in); `profiles/README.md` (the last bullet
of `[holder] back, right`); `profiles/nikon-ti2.toml` (the comment above `back`, **comment only**: the
values are the owner's measured ones); `.claude/skills/ui-check/SKILL.md` (the `turned` row);
`docs/design/failure-modes.md` (D1's new entry, §26.6). `docs/hardware/*` are the sessions' records and stay
as they were written.

### 26.6 Tests and failure modes

- `tests/unit/test_plate_drawing.py`: `operator_flips` for the four signed pairs and the rest of the table of
  D2 (each axis tested on its own: a swap of X and Y or a lost sign fails: FM-73), `MapFlips.mirrored`.
- `tests/unit/test_ui_guide.py`: `usual_orientation`, `orientation_order`, `orientation_label` (both stands
  and the stage's terms), `orientation_note` (its three cases), `map_title`'s two estimate forms; the tests
  that pinned `Turned 180°: A1 at the front right` and `declared turned 180°, A1 at the bottom right of this
  map` follow D3 and D5.
- `tests/unit/test_plate_map.py`: the ranges' `flipped` for each `MapFlips`, a redraw with other flips, the
  angle column negated for a mirror only (a 384-well plate turned by 5°, a field of 30°), `draw_imaged` after
  a mirrored `draw`, the cross label's side on a flipped frame, `well_at` and `field_at` in stage µm on a
  flipped map.
- `tests/unit/test_plate_page_orientation_view.py` and `tests/unit/test_plate_page_orientation.py`: on the
  shipped Ti2-E's pair (read from `profiles/nikon-ti2.toml`, as the existing test does) the map's ranges are
  flipped on both axes, A1 is at the screen's top left, the first option is `A1 at the back left` and the
  select starts on it, the title says `declared A1 at the back left`, the side labels' turns are 90 on the
  left and -90 on the right; on a mirrored pair one axis is flipped; without sides the stage's axes and the
  note; on sides on the other axes the stage's axes and `SIDES_ON_OTHER_AXES`; `choose_plate` keeps the
  operator's choice, and a registered plate's orientation wins over the usual one.
- `tests/test_plate_page_facing_demo.py` (new; `demo_microscope` with the Ti2-E's pair in its `[holder]`, a
  24-well, 4 x 6: FM-73): a drive click at the stage's `B2` of the estimated plate, started on the usual pose,
  lands on `useq`'s `B2` of the turned plan within 1 µm; the same after a registration.
- `tests/test_dev_ui_snap.py`: `turned` and `_declare_upright` on the new options.

**Failure modes**: FM-73 (every flip tested alone; a non-square plate), FM-145 (the flips are written at a
draw, never at the frame tick), FM-151 (a second tab draws the same flips: they come from the view),
FM-174 (the figure is never moved: `flipped` is a property of its ranges), FM-217 (the title says declared
or registered), FM-139 (plain text), FM-171 (the draw is the page's, under its `_handler`), and a new entry,
named by its text: *a display transform that reaches only part of the drawing* (the flip reached the ranges,
and a glyph's angle, a label's turn and a label's alignment are the screen's: #547).

### 26.7 What this does not do

- It does not change the pad, Z or the image (D7), nor the stage's numbers on the axes.
- It does not draw a quarter turn (D2) or a plate mirrored in its holder: with a mirrored pair, neither of the
  two turns lays A1 at the back left (m3 §24), and the labels say where A1 is.
- It does not add `[holder] plate_lies` (D4), a 90° choice, or a warning that the cross and the plate disagree
  (§16 D9).
- It does not change the notebook's map, `smc.data.draw` or the report (D8).

**Not verified (for the owner)**: the Ti2-E's map in a browser on the stand PC, read against the plate on the
stage: A1 at the top left of the map when the plate lies with A1 at the back left, the cross over a well you
can see; that a first drive on an estimate, with the page started on the usual pose, reaches the well that
was clicked; and the pad against the map (D7: `↑` takes the cross down the Ti2-E's map).

## 27. The cells counted as the scan goes (#716)

Fixed by #716's plan (design session, 2026-12-02, run in a lane: the decisions below are proposed, and the
owner's merge of this section accepts them). #635 built the worker beside the scan (`LiveCells`,
inference.md §10) and left the page to this issue (§10.2 D8, §10.7). The owner, 2026-12-02: detection is
asynchronous and served by imaging-server-kit, on the stand's own PC first and on the rack later; while the
scan goes he wants to see the frames in a large window, where the stage is in the well, and the cells found.
The first two are already on the page (the scan's frames in the image view and its *Enlarge*, m3 §25 and
§24.3; the stage's cross on the map, §15); this section adds the third, and the counts beside it.

### 27.1 What was measured (2026-12-02, planning #716)

Throwaway scripts in the worktree's ignored `local/`, not committed; the code at `8cec422`, run with the main
`.venv` (Python 3.13.0, Panel 1.10.0 / Bokeh 3.10.1, macOS arm64).

- **The page's scan feeds a worker with nothing of the scan changed.** `demo-sample` through `PlatePage`
  (not in dry run): the next steps to the scan (registration, `scan-plan` of B2 and B3, **72 fields** of
  512 x 512), then `LiveCells(run_doc.parent, plan, parse_params(CellsParams, ["detector=blobs"])).start()`,
  the page's `_shown` replaced by a holder whose `put` calls `_LatestShown.put` then `LiveCells.put`, each in
  its own `try`, and `page.run("scan", ())`. The scan: `done` in 10.5 s; a poll of `snapshot()` every 50 ms
  read `running` from the first poll and `71 of 71` detected with nothing waiting at the last poll before the
  end (the blob detector keeps up on the demo). `finish(timeout_s=120.0, stop=Event())` returned in 4 ms:
  `finished`, 72 handed, 72 detected, 25 cells, nothing missed, `blobs` on `local:cpu`.
- **`cells` after it is the stage of a scan followed by `cells`.** `page.run("cells", ["detector=blobs"])`:
  done in 0.0 s, the line `72 of 72 frames were detected during the scan, as they were written (local:cpu:
  0.01 s a frame on average, the first 0.09 s); this stage detected none`. The store removed and `cells` run
  again: done in 0.3 s, and every field of the two results is equal (`model`, `model_identity`, `classes`,
  `score_threshold`, `frames`, `counts`, `merged`) except `file` (a new token) and the lines and times.
- **`cells_since(0)`** gave the 25 cells in stage µm (`B3`, `x_um = -32362.7`, `y_um = 23764.5`, ...), in the
  order they were detected.
- **The imports.** `import smc.ui.controller` takes 0.64 s; `smc.plugins.cells.live` adds 0.08 s, and
  **torch is not imported** (the model is loaded on the worker's thread, inference §10.5).
- **A layer of cells on the map** (Bokeh `scatter` of `x`, `y` given as lists, `json_item`): 5000 points
  197 kB, **20000 points 774 kB** (28 ms), 50000 points 1929 kB. `ColumnDataSource.stream` of 50 points, 100
  times: 1.3 ms in all.
- **The pace at the stand** (session 7, #737, on the Ti2-E's CPU with `cell-classes-v2`): 0.84 s a frame at
  the 40x against 0.35 s a field, 0.74 s for a whole well's 1201 frames. A Prime 95B frame is 1412 x 1412
  `uint16`, 3.99 MB, so `LIVE_MAX_BACKLOG_BYTES` (256 MiB) holds **64 frames**. Worked from these numbers,
  not measured together: the backlog grows by 0.58 frame a field and is full after about 110 fields (40 s);
  from then on about 4 frames in 10 are detected as they come and the others are missed `full`; at the end
  at most 64 frames wait, **54 s** of work. A whole 40x well on that CPU: about 580 of 1201 frames detected
  during the scan and the finish, the other 620 by `cells` after it.
- **Not measured**: the page in a browser during a counting scan (a `/ui-check` page is a dry run, which
  takes no frame: §27.6); 20000 points in a browser; `load_cells` of a file of 100000 cells; a served model
  over the network (#686); anything at the Ti2-E.

### 27.2 Decisions

- **D1 A check on the Scan screen, on by default.** `Count the cells as the scan goes` (`COUNT_CELLS_LABEL`),
  a `Checkbox` under *Start the scan* and its wait line (the first action stays where §25 left it, which
  `/ui-check` reads), checked when the view is built; under it one line, `count_cells_note`, redrawn with the
  screen (never on a tick): `With the cells settings of the Results screen: <pairs>.` (`the tool's
  defaults` with none). In a dry run the check is disabled and unchecked, and the line is
  `COUNT_CELLS_DRY`: a dry run takes no frame. *Why on*: the owner asks for the cells while the scan goes;
  a worker that cannot keep up costs the scan nothing (inference §10.1: 2 %), and every frame it does not
  reach is detected by `cells` afterwards. *Why not "when a model resolves"*: resolving the trained model
  loads torch and its weights, seconds the click must not wait for, and a served model's check is a network
  call; the worker resolves it on its own thread and says what it found (D5).
- **D2 One set of parameters, read at the click.** Each run of `scan` that the view starts (*Start the
  scan*, *Continue the scan*, the second click of *Start again*, a `scan` run from the expert view) passes,
  while the check is on, the pairs *Run all that are left* would give `cells` now:
  `[*page.page_params("cells"), *view._typed("cells")]`. The page parses them once, at the click, with
  `parse_params(CellsParams, pairs)`, and the **same pairs** go to the `cells` stage after the scan (D3), so
  the worker's lines carry the identity and threshold the stage compares (inference §10.2 D3). Pairs that do
  not parse are not a refusal of the scan: it runs without counting, and `live_off` says why (D5). A later
  change of the cells fields costs time only: the stage finds no line of its threshold and detects again.
- **D3 One activity: the scan, the finish, then `cells`.** With counting on (not a dry run, the pairs
  parsed), `PlatePage.run` reads the plan at the click (`_scan_plan_of(doc.provider("scan-plan"))`) and
  starts one activity whose body, on the worker thread:
  1. builds `LiveCells(self.run_doc.parent, plan, params).start()` and keeps it as the page's latest worker
     (D5), with a generation one above the last;
  2. runs the scan as today through `_run_plugin`, with `on_frame` a **`_FrameListeners`** of
     `self._shown.put` and `live.put` (D6) instead of `self._shown.put`; the focus map is kept after it as
     §25 D1 says;
  3. in a `finally` around step 2, whatever the scan did: `self._begin_tool("cells", event)` (the strip and
     a STOP now name the counting, not the scan: a STOP during the finish is not a scan stopped, `_work`'s
     `_stopped_activity`), then `live.finish(timeout_s=LIVE_FINISH_TIMEOUT_S, stop=event)`;
  4. only when the scan ended `done` and `event` is not set: `self._prepare("cells", pairs)` and
     `self._run_plugin("cells", ...)` with the scan's preset. A refusal there (a `cells` checkpoint the page
     will not start afresh over, a document that changed) is said, never raised.

  `LIVE_FINISH_TIMEOUT_S = 120.0` (`controller.py`), **chosen**: the backlog holds at most 64 Prime 95B
  frames, 54 s on the Ti2-E's CPU (§27.1); the bound covers a call held longer than `DETECT_TIMEOUT_S` until
  #711 gives the served call a deadline. A frame it cuts off is detected by `cells`, so the bound costs no
  cell. *No close() on `LiveCells`* (#635's deferred follow-up): the page owns the worker's whole life in
  this one body, and step 3's `finally` is where its store is closed.
- **D4 The outcome.** The activity's outcome is the scan's, then, when step 4 ran, a semicolon and the
  `cells` outcome (a refusal included); when the scan was `done` and STOP ended the finish: `; the cells were not
  counted to the end (STOP): run Count the cells on the Results screen`. A scan stopped or failed has its
  outcome of today, and its record is what STOP leaves today (#716's second criterion): the worker's misses
  are said by the counts (D5), and `cells` runs from the Results screen as it does today, reading the store.
  Nothing else of the chain is run (`density`, `route` stay *Run all that are left*'s).
- **D5 The counts, on the Scan screen.** `PageStatus` gains `live: LiveCount | None`, the latest worker's
  snapshot read on the tick, and `live_off: str`, why the latest run of `scan` counted nothing (`""` when it
  counted, or before any). `status()` takes the worker's reference under `_lock` and calls `snapshot()`
  **outside it** (never one lock inside the other). The worker is kept after its activity, so its counts stay
  under the scan; a later run of `scan` replaces it (counting) or drops it (not counting), and *Refresh*
  (`clear_outcome()`, while no activity goes; never the view's `refresh()`, which the end of every run
  calls) drops it (FM-244: the account goes with the record it counted). The Scan screen's `live_cells_text`
  (a `TextPane` under the progress lines) says `live_cells_lines(live.snapshot, scanning=live.scanning,
  finish_timeout_s=LIVE_FINISH_TIMEOUT_S)`, or `live_off`, or nothing (hidden). The lines (plain text,
  FM-139; a model's message is data):
  - by state: `starting`: `Cells as the scan goes: getting the model ready; <handed> frames wait in
    memory.`; `running`: `Cells as the scan goes: <detected> of <handed> frames detected, <cells> cells so far
    (<model> on <runs_on>, <s:.2f> s a frame).`, the parenthesis without its time before the first frame,
    and absent while `model` is `None`; `stopped` and `failed`: the `running` line, then the snapshot's
    `message` as its own line (#716's third criterion: the page says the detection stopped and why);
    `finished`: `Cells as the scan goes: <detected> of <handed> frames detected, <cells> cells; the cells tool
    detects the other <n>.` (`none is left for the cells tool` when `n` is 0), then the message of a worker
    that had stopped or failed;
  - while frames wait: during the scan `<waiting> frames waiting: the detector is behind the scan.`; after it
    (`scanning` false, the state not `finished`) `The scan has ended: the <waiting> frames waiting are detected
    now (at most <t:g> s); the cells tool detects any left after that.`;
  - with misses: `Missed <m> frames: <count> <words>, ...; the cells tool detects them after the scan. The
    first: <frame>, <message>.`, the kinds by count, most first, ties in `LiveMissKind`'s order, each in
    `LIVE_MISS_WORDS` (§27.3);
  - over `MAP_CELLS_UP_TO` cells: `The map shows the first <MAP_CELLS_UP_TO> cells found.`
- **D6 One failing listener does not drop the other.** `_FrameListeners` (private, `controller.py`,
  `__slots__`) holds the two bound methods; its `put` calls each in its own `try`; a listener that raises an
  `Exception` is dropped for the rest of the run and logged once at WARNING by its text (FM-98), `a frame
  listener failed (<Type>: <message>); it gets no more frames in this run`, and the other goes on. It is not
  a method of the page, and neither listener holds the stand (FM-92). `take`, `clear` and `first_drop` stay
  `_LatestShown`'s: only `on_frame` changes.
- **D7 The cells on the map.** A layer of dots on `PlateMap`, above the fields and below the route and the
  cross, one colour (`CELLS_COLOR`), no hover. **During and after a counting scan** the view streams
  `PlatePage.live_cells_since(generation, index)` on the tick, the new cells only (FM-145: O(new), never a
  rebuild), up to `MAP_CELLS_UP_TO = 20000` (**chosen**: 774 kB once, §27.1); a new generation clears the
  layer first. These are the worker's cells, **not merged across fields** (inference §10.5). **When `cells`
  is usable** and ended after the latest worker started (or there is none), the view's redraw replaces the
  layer once with `PlatePage.map_cells()`: the cells file's merged cells, thinned to every `k`-th when there
  are more than `MAP_CELLS_UP_TO` (`k = ceil(n / MAP_CELLS_UP_TO)`), read once per record by the page and
  shared by every session (FM-151), never on a tick; the map's title gains `cells_title(n, k)` when
  `k > 1`. A redraw that finds neither clears the layer. Each session keeps its own generation and index.
- **D8 Nothing else changes.** The scan, its record, its checkpoint, `LiveCells`, the store and `cells` are
  inference §10's. No command of `smc` counts while it scans (§10.7). The simple page of #733 takes the pure
  parts (`live_cells_lines`, `MapCell`, `PlateMap.draw_cells`) and calls `PlatePage.run(..., count_cells=)`.

### 27.3 Interface

`smc/ui/guide.py` (pure; `LiveSnapshot` imported under `TYPE_CHECKING` only):

```python
COUNT_CELLS_LABEL = "Count the cells as the scan goes"
COUNT_CELLS_DRY = "In a dry run the scan takes no frame: no cells are counted."
COUNT_CELLS_UNPARSED = (
    "Cells are not counted as the scan goes: the cells settings do not parse ({error})."
)
LIVE_MISS_WORDS: Mapping[str, str]  # one entry per LiveMissKind, below


def count_cells_note(pairs: Sequence[str]) -> str:
    """D1's line under the check: the pairs joined by spaces, or the tool's defaults."""


def live_cells_lines(
    live: LiveSnapshot, *, scanning: bool, finish_timeout_s: float
) -> tuple[str, ...]:
    """D5's lines, in the order D5 gives them."""
```

`LIVE_MISS_WORDS`: `unreachable` "the model server did not answer", `timeout` "a call timed out", `error` "the
model failed", `identity` "the served model changed", `malformed` "the answer could not be read", `failed`
"the detector failed", `label` "a class the model does not declare", `no-model` "no model", `stopped`
"after the detection stopped", `full` "the detector was behind the scan", `store` "the store could not be
written", `unfinished` "not reached when the scan ended". A test checks it has every `LiveMissKind`.

`smc/ui/plate_drawing.py` (pure, standard library only):

```python
MAP_CELLS_UP_TO = 20000


@dataclass(frozen=True, slots=True)
class MapCell:
    x_um: float
    y_um: float


def thin_cells(cells: Sequence[MapCell], up_to: int) -> tuple[tuple[MapCell, ...], int]:
    """Every k-th cell, k = ceil(n / up_to) (1 when n <= up_to), and k."""


def cells_title(total: int, every: int) -> str:
    """'' when every is 1, else ', 1 in <every> of the <total> cells drawn'."""
```

`smc/ui/plate_map.py`:

```python
class PlateMap:
    def draw_cells(self, cells: Sequence[MapCell], *, replace: bool = False) -> None:
        """Replace the layer's data (replace) or stream the new cells onto it."""
```

`smc/ui/controller.py`:

```python
LIVE_FINISH_TIMEOUT_S = 120.0  # chosen, D3


@dataclass(frozen=True, slots=True)
class LiveCount:
    """The latest counting worker of the page, as a tick reads it (D5)."""

    generation: int  # 1 for the page's first counting scan, then one more for each
    started_utc: datetime
    scanning: bool  # the scan's stage has not ended yet
    snapshot: LiveSnapshot


@dataclass(frozen=True, slots=True)
class MapCells:
    """The cells file's cells for the map, thinned (D7)."""

    cells: tuple[MapCell, ...]
    every: int
    total: int
    ended_utc: datetime  # the cells record's end
```

```python
class PlatePage:
    def run(
        self,
        plugin: str,
        params: Sequence[str],
        *,
        resume: bool = False,
        afresh: bool = False,
        count_cells: Sequence[str] | None = None,
    ) -> None:
        """As today; with ``count_cells`` (the pairs of D2) a run of ``scan`` counts as it goes (D3).

        Raises:
            ValueError: ``count_cells`` for a plugin that is not ``scan``, as for
                ``resume`` with ``afresh``: before anything is read or started.
        """

    def live_cells_since(
        self, generation: int, index: int
    ) -> tuple[tuple[Cell, ...], int]:
        """``LiveCells.cells_since(index)`` of the worker of ``generation``; ``((), index)`` for another."""

    def map_cells(self) -> MapCells | None:
        """D7: ``None`` when ``cells`` is not usable; read once per record, for a redraw."""
```

`PageStatus` gains `live: LiveCount | None` and `live_off: str` (D5), with defaults that keep every test that
builds one. `_run_plugin` and `_run_plugin_once` gain a keyword `on_frame: Callable[[ShownFrame], None] |
None = None` (`self._shown.put` when `None`, as today). The view gains `count_cells_check`,
`count_cells_note` and `live_cells_text`. The public names above are fixed; a private helper's name is the
executor's.

### 27.4 Docs

`docs/ui/plate-page.md` gains *Cells as the scan goes*: the check, what the lines say, what happens at the
end, that at the 40x on the stand's CPU about half the frames are left for `cells` (§27.1), and that STOP
during the finish leaves `cells` to the Results screen. `docs/plugins/cells.md` says in one line that the
page counts as the scan goes.

### 27.5 Tests and failure modes

- `tests/unit/test_ui_guide.py`: `live_cells_lines` in each state, while waiting during and after the scan,
  with misses of several kinds (the order, the first named), over `MAP_CELLS_UP_TO`; `count_cells_note`
  with and without pairs; `LIVE_MISS_WORDS` has every `LiveMissKind`.
- `tests/unit/test_plate_drawing.py`: `thin_cells` at, under and over the bound; `cells_title`.
- `tests/unit/test_plate_map.py`: `draw_cells` replaces and streams; the layer's place among the renderers;
  the module still imports nothing of `smc` but `plate_drawing`.
- `tests/unit/test_plate_page_run_frames.py`: `_FrameListeners` drops a failing listener only, logs once,
  and the other gets every frame; neither member is a method of the page.
- `tests/test_plate_page_live_cells_demo.py` (new, `demo-sample` not in dry run, the scan started by the
  view's handler, `button.clicks += 1`, ticks between joins; the model replaced through
  `plugin_mod.load_model` where a test needs one that fails or waits, as `tests/test_cells_live_demo.py`
  does): the cells record of a counting scan equals that of `cells` run again with the store removed (all
  but `file`, the lines and the times) and the stage called no detector; `live_cells_text` said detected
  frames while the scan was running; STOP during the scan leaves the record of today, the misses named, no
  `cells` record, and `cells` run afterwards is `done`; STOP during the finish (a detector held on an event)
  leaves the scan `done`, the misses `unfinished` with `: stopped`, no `cells` record, the D4 outcome, and
  `cells` afterwards `done`; a detector that raises `ServedError("unreachable", ...)` on its first three
  calls leaves the scan `done`, the lines say the stop and its message, and `cells` after it is `done`; a
  dry-run page counts nothing (`live_off` is `COUNT_CELLS_DRY`, no `cells/live`); pairs that do not parse
  scan without counting and say `COUNT_CELLS_UNPARSED`; the map's layer gets the worker's cells, then the
  file's after `cells`.

**Failure modes**: FM-44 (threads meet on events, every wait bounded), FM-70 (no lock held across the
worker's), FM-92 (the listeners hold no page), FM-98 (a listener's failure kept by its text), FM-139 (the
model's messages are plain text), FM-145 (the tick streams new cells only; the file is read on a redraw),
FM-151 (one worker, one file read, every session draws them), FM-161 (the demo test drives the handlers),
FM-182 (the dry-run page and the stand's page walked both), FM-226 (STOP between the scan and `cells` is
looked at), FM-244 (the counts go with *Refresh* and the next scan).

### 27.6 `/ui-check`

The `scanned` state is a dry run: it reads the check disabled and the line `COUNT_CELLS_DRY` under *Start the
scan*, and `summary.txt` says `count cells:` with both, and whether *Start the scan* is still wholly inside
the 800 px page. A counting scan in motion is the skill's one-off session served without `--dry-run`, which
the develop session runs once and photographs mid-scan and after `cells` (the Report gives the PNGs' lines).

### 27.7 What this does not do

- It does not make the worker keep up (#686, a GPU), nor change what it drops when it falls behind (`full`,
  inference §10.2 D2).
- It does not run `density`, `route` or the export after `cells`, nor count during any tool but `scan`.
- It does not colour the dots by class, give them a hover, or show a field's live cells in the image view.
- It does not add a command that counts as it scans, nor remove old stores.

**Not verified (for the owner)**: a counting scan at the Ti2-E from the page, with the trained model on the
stand's CPU and then served: the counts and the misses `full` at the 40x, the backlog's finish and its time,
the dots on the map in a browser over RDP, and the scan's duration with and without the check.

## 28. The recipe from the plate to the NIS list, run from the bench (#772)

Fixed by #772's plan (design session with the owner, 2026-12-04). ADR-0012 (#769) decides a guided
recipe, "data in a pure module, tested without a browser and run end to end on the demo stand", and the
brief of #733 (form B) builds it first as a **skeleton**: today's plugins, chained in the order session 7
proved (#737), run from one temporary *Run the recipe* button on the bench, and recording its own timeline
so that the Ti2-E's next visit takes the **baseline** that #773 to #779 are measured against. The tool's
page (#782) replaces the button; the stand session (#780) takes `run_recipe` out of `PlatePage` with the
rest. This section fixes the recipe's shape, the first recipe, its timeline in the run document, the
profile's `[recipe]` section and the controller's entry point. It changes no plugin.

### 28.1 What is known (2026-12-04, planning #772)

On `main` `16dfa78` (#773 and #776 merged), read in the code and measured with the main `.venv` on the
worktree's `src`:

- **The demo-sample stand's turret** reads `Nikon 40X Plan Fluor ELWD`, `Nikon 10X S Fluor`, `Objective-2`,
  `Nikon 20X Plan Fluor ELWD`, `Objective-4`, `Objective-5`, with the 10X in place; `Profile.demo()` the same.
  Its plate is `96-well`, centred on the stage origin, which is `[holder] plate_centre_xy_um`.
- **What each step of session 7 needs from the operator today** (the plugins' own `Params`):
  `camera-calibration` measures where the stage stands, or reuses: `from_kept=true` (m3 §30) reads the
  stand's kept calibration of the objective in place, checks it on the plate with two probes and a return,
  and refuses with one next action (`an expert runs camera-calibration there, on a field with cells`) when
  none is kept, it is too old or the check fails; a measurement that succeeds is kept. `plate-walls` takes
  2 to 6 `refs` (a well and a stage XY each); session 7 recorded them at the holder's estimates without
  centring (registered centres 110 to 190 µm away), and `holder_estimate(plate, centre, orientation)`
  (`slots/plate.py`) gives those XY. `scan-plan` needs `wells`. Nothing else asks for a choice.
- **What smc cannot do for the operator yet**: focus at the 10× on a plate just put down, and find the 40×'s
  plane of cells (23 to 130 µm under the 10×'s focus, m3 §29.1; the turn lands about 47 µm under it, m2 §15).
  `focus-on-cells` sweeps ±10 µm. These are #777's (and the registration's, #775).
- **The page's pieces the recipe reuses**: `run_chain` holds one activity across tools and looks at STOP
  between them (§17.11.2), but passes no `count_cells`, `resume` or `doc_path`; `_count_as_it_scans` is the
  counting scan's body (§27); `_calibrate_into` runs `camera-calibration` into
  `calibrations/position-<n>.json`, but sends `CALIBRATE_FIELDS` only (`step_um`, `settle_ms`: a
  `from_kept` would be dropped) and `calibrate_wait` refuses it in a dry run; `objective()` builds
  `turn_ceiling` and calls `drive.set_objective(..., confirm=, ceiling=)` (m2 §15.7); `_goto_params(well,
  side)` is what a click on the map sends `goto-well`. Live is an activity: a run is refused while it goes
  and it is never ended for one (§5.2).
- **A dry run**: `plate-walls` refuses it; `plate-registration` from `refs` is the same computation in a dry
  run; a dry-run scan writes no frame, so `cells` refuses it (the page's next steps end at the scan, #310).
  `from_kept=true` in a dry run reads the kept calibration and skips the check (m3 §30.5 step 4).
- **The run document** is `extra="forbid"` with no free section; `StageRecord.preset` was added without a
  schema bump by leaving it out of the dump when unset. `write_stage` re-reads the file and copies it with
  its stages replaced, so a declared top-level field survives it. `parse_params` refuses a key given twice.
- **The texts' length.** With the Ti2-E's labels the longest ask (the first) is 188 characters with its
  `Run the recipe: ` prefix.

### 28.2 Decisions

- **D1. The recipe is a module of `smc.recipes`, of one shape.** `smc.recipes.shape` holds the shape (28.3);
  `smc.recipes.plate_to_nis` the first recipe, `PLATE_TO_NIS`. Both are pure: they import `smc.run`,
  `smc.plugins.slots` and `useq`, never `smc.hardware`'s backends, `smc.ui` or Panel. A step is its key,
  its title, its actions, the check that closes it and what it reuses. An action is one of five: `Connect`,
  `Ask` (the operator acts), `GoTo` (to the first well clicked, as a click on the map), `Turn` (to the
  recipe's registration or scan objective) and `Run` (a plugin, with its pairs). A second recipe is a second
  module of the same shape (ADR-0012); nothing here reads a recipe from a file.
- **D2. The first recipe is session 7's chain, with three stops** (the owner, 2026-12-04): the plate on the
  stage and the wells clicked; the focus by eye at the 10×; the focus by eye at the 40×. After the third, it
  runs to the NIS file without stopping. Each stop is counted in the timeline; #775 and #777 remove the
  focus stops by making their steps good.
- **D3. The wells clicked are the wells scanned and the registration's references** (the owner, 2026-12-04).
  `plate-walls` gets the first six wells of the page's selection, in click order, at the holder's
  estimates; one well clicked gets the reachable far corner farthest from it as a second reference. #775
  replaces this with smc's own choice in a real run (m3 §33: `plate-walls` with no `refs` chooses
  the wells, and the wells clicked are the wells scanned only); a dry run keeps this rule.
- **D4. The calibrations are the stand's kept ones** (`from_kept=true`, m3 §30.6), at both objectives: the
  10×'s into the run document, the 40×'s into the objective's own document (`calibrations/position-<n>.json`,
  §18.6), where `scan-plan` finds it. One missing, too old or failing its check stops the recipe with the
  plugin's own words, which name the expert.
- **D5. The two objectives are the stand's, in its profile**: `[recipe] register_objective` and
  `scan_objective` (the owner, 2026-12-04). A profile that names neither cannot run the recipe; the first
  step says so. The first ask names both turns, and the operator's answer to it is the confirmation of both
  (`confirm=True` at the `Turn`, FM-14): the call site that reads as deliberate is the recipe's.
- **D6. Progress is the timeline's, and a run resumes where it stopped.** `Run the recipe` starts at the
  first step that has not ended `done`. A step that ended otherwise is run again from its first action that
  is not an `Ask`: the answers it was given stand (the plate is on, the focus was made). A `scan` left
  `stopped` or `failed` with a reachable checkpoint is resumed (`resume=True`), as *Continue the scan* does.
  A step's check is read once, at its end, on facts read then; a step that ended `done` is not checked again
  (a change made on the bench since is the expert's; the plugins' own checks still refuse what is stale).
- **D7. An ask ends the activity.** The recipe writes the ask, sets the outcome to it and lets the stand go,
  so that the operator can use Live, the Z buttons and the map. The next *Run the recipe* writes the answer
  with the **click's** time, then goes on. Live is not ended for it (§5.2): the ask says to end it.
- **D8. One activity from the click to the next ask or the end**, as a chain: the worker names the action
  going (the strip, STOP), STOP is looked at before every action, and a STOP inside one ends that action
  `stopped`. A failed or refused action ends its step and the recipe, with the action's own outcome.
- **D9. A dry run runs what a dry run can**: the registration is `plate-registration` from the same `refs`
  (the holder's estimate, measured by nothing, as its own line says), the scan counts no cells, and the
  recipe ends after the scan with a line that says why. Its calibrations are the kept ones, unchecked.
- **D10. The timeline is a section of the run document**, `RunDocument.recipe`, left out of the file when
  there is none, so that a run document without a recipe is byte-identical and `SCHEMA_VERSION` stays 1
  (`StageRecord.preset`'s rule). An older smc refuses a document that holds one (`extra="forbid"`), which is
  the version's purpose. Only the recipe's worker writes it, between plugin runs, through
  `append_recipe_event`, which re-reads the document as `write_stage` does.
- **D11. The button is temporary and in the sticky header**, beside the strip, so that it and its line stay
  on screen whichever guided screen or the expert view the operator is on (the plate is chosen on the Plate
  screen, the wells on the map, the focus with the drive bar). #782 removes it.

### 28.3 Interface

`smc/recipes/shape.py` (pure):

```python
ObjectiveRole = Literal["register", "scan"]
RecipeEnd = Literal["done", "failed", "stopped", "refused"]


@dataclass(frozen=True, slots=True)
class RecipeFacts:
    connected: bool
    dry_run: bool
    document: RunDocument
    plate: str | None  # the page's plate once chosen, else None
    orientation: PlateOrientation
    wells: tuple[str, ...]  # the page's selection, in click order
    holder_centre_um: tuple[float, float] | None
    # guide.suggested_centres(...) of the page's plate
    reachable_corners: tuple[str, ...]
    objective: str | None  # the turret, read once for these facts
    register_objective: str | None
    scan_objective: str | None
    # None: the scan objective's document is usable
    scan_calibration_problem: str | None


@dataclass(frozen=True, slots=True)
class Connect: ...


@dataclass(frozen=True, slots=True)
class Ask:
    key: str
    text: Callable[[RecipeFacts], str]


@dataclass(frozen=True, slots=True)
class GoTo: ...


@dataclass(frozen=True, slots=True)
class Turn:
    to: ObjectiveRole


@dataclass(frozen=True, slots=True)
class Run:
    plugin: str
    pairs: Callable[[RecipeFacts], tuple[str, ...] | str] = no_pairs  # a str refuses
    into: Literal["run-doc", "objective-doc"] = "run-doc"
    count_cells: bool = False
    in_dry_run: str | None = None  # the plugin run instead in a dry run


Action = Connect | Ask | GoTo | Turn | Run


@dataclass(frozen=True, slots=True)
class Step:
    key: str
    title: Callable[[RecipeFacts], str]
    actions: tuple[Action, ...]
    closed: Callable[[RecipeFacts], str | None]  # None: closed; a text: why not
    reuses: str = ""


@dataclass(frozen=True, slots=True)
class Recipe:
    name: str
    version: int
    title: str
    steps: tuple[Step, ...]
    dry_run_ends_after: str | None = None  # a step key


@dataclass(frozen=True, slots=True)
class Position:
    step: int
    action: int


@dataclass(frozen=True, slots=True)
class StepTime:
    step: str
    minutes: float  # its started-to-ended intervals, summed
    operator_minutes: float  # its asked-to-answered intervals, summed
    ends: tuple[RecipeEnd, ...]


@dataclass(frozen=True, slots=True)
class TimelineSummary:
    steps: tuple[StepTime, ...]
    # the first event to the last step's "ended done"; None before
    total_minutes: float | None
    operator_actions: int  # the "answered" events


def action_name(action: Action) -> str: ...
def merge_pairs(*layers: Sequence[str]) -> list[str]: ...
def next_position(
    recipe: Recipe, timeline: RecipeTimeline | None
) -> Position | None: ...
def pending_ask(recipe: Recipe, timeline: RecipeTimeline | None) -> Ask | None: ...
def timeline_summary(timeline: RecipeTimeline) -> TimelineSummary: ...
```

- **`action_name`**: `connect`, `ask <key>`, `goto-well`, `turn <role>`, the plugin's name. It is what the
  timeline's `action` holds and what the strip names.
- **`merge_pairs`**: the layers in order; an item whose key (its text before the first `=`) a later layer
  gives is dropped; the order of what is kept is kept. A malformed item passes as it is (`parse_params` names
  it).
- **`next_position`**: `None` when every step has an `ended` event with `how="done"` and no action. Else the
  first such step, and in it the first action that is not done, where an `Ask` is done once the step's
  history holds an `answered` for its key, and any other action is done when an `ended`, `done` for it
  follows the step's latest `started`. A recipe or version other than the timeline's is the caller's
  refusal, not this function's.
- **`pending_ask`**: the `Ask` at `next_position` when the timeline's last event is its `asked`; else `None`.
- **`timeline_summary`**: minutes from the stamps; an interval with no end is not counted.

`smc/recipes/plate_to_nis.py` (pure): `PLATE_TO_NIS = Recipe("plate-to-nis", 1, "From the plate to the NIS
list", steps, dry_run_ends_after="scan")`, the asks' texts as constants, and
`registration_refs(facts) -> tuple[WellRef, ...] | str`. `<register>`, `<scan>` are the profile's labels,
`<well>` the first well clicked.

| # | key | title | actions | closed when |
|---|---|---|---|---|
| 1 | `stand` | The stand | `Connect` | connected; both `[recipe]` objectives named and among the turret's labels (`the profile names no [recipe] objectives: an expert adds register_objective and scan_objective`) |
| 2 | `plate-on` | The plate and the wells | `Ask("plate-on")` | a plate chosen (`choose the plate on the Plate screen`); a well clicked (`click the wells to scan on the map`) |
| 3 | `register-objective` | `<register>` in place | `Turn("register")` | the turret reads `<register>` |
| 4 | `focus-register` | The focus at `<register>` | `GoTo`, `Ask("focus-register")` | always |
| 5 | `calibrate-register` | The camera at `<register>` | `Run("camera-calibration", from_kept=true)` | the run document's `camera-calibration` is usable and of `<register>` |
| 6 | `register` | The plate registered | `Run("plate-walls", plate, orientation, refs; in_dry_run="plate-registration")` | the `plate` slot is usable |
| 7 | `scan-objective` | `<scan>` in place | `Turn("scan")` | the turret reads `<scan>` |
| 8 | `focus-scan` | The focus at `<scan>` | `GoTo`, `Ask("focus-scan")` | always |
| 9 | `calibrate-scan` | The camera at `<scan>` | `Run("camera-calibration", from_kept=true, into="objective-doc")` | `scan_calibration_problem` is `None` |
| 10 | `lay-out` | The fields | `Run("scan-plan", wells, objective=<scan>)` | `scan-plan` usable |
| 11 | `scan` | The scan, the cells counted as it goes | `Run("scan", count_cells=True)` | `scan` usable, and `cells` usable unless a dry run |
| 12 | `results` | The density, the route and the report | `Run("density")`, `Run("route")`, `Run("report")` | `report` usable |
| 13 | `export` | The list for NIS-Elements | `Run("nis-export")` | `nis-export` usable |

"Usable" is `RunDocument.unusable(slot, profile=, dry_run=) is None`. The asks (each under 200 characters
with `Run the recipe: ` and the Ti2-E's labels):

- `plate-on`: `Choose the plate, put it on the stage with A1 at the back left and click the wells to scan; the
  recipe then turns to <register> and later to <scan>.`
- `focus-register`: `Focus on the cells in <well> at <register> with Live and the Z buttons, end Live, then
  press Run the recipe.`
- `focus-scan`: `At <scan>, focus up from below to the first sharp plane of cells in <well>, end Live, then
  press Run the recipe.`

`registration_refs`: the plate's wells at `holder_estimate(plate, holder_centre_um, orientation)`; the first
six of `wells`; with one well, the well of `reachable_corners` whose estimated centre is farthest from it,
when it is another well. Its refusals: `the profile has no [holder] plate_centre_xy_um: an expert registers
the plate on the bench`; `choose the plate on the Plate screen`. The pairs are `plate=`, `orientation=` and
`refs=` as the page's `_walls_pairs` dumps them.

`smc/run/document.py`:

```python
class RecipeEvent(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    utc: AwareDatetime
    kind: Literal["started", "ended", "asked", "answered"]
    step: str = Field(min_length=1)
    action: str | None = None  # None: the step itself
    # set on "ended" only
    how: Literal["done", "failed", "stopped", "refused"] | None = None
    text: str = ""  # the ask, or the end's outcome; one line, at most 600 characters


class RecipeTimeline(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    recipe: str = Field(min_length=1)
    version: int = Field(ge=1)
    events: tuple[RecipeEvent, ...] = ()


class RunDocument(BaseModel):
    ...
    recipe: RecipeTimeline | None = None  # left out of the dump when None


def append_recipe_event(
    path: Path, *, recipe: str, version: int, event: RecipeEvent
) -> RunDocument: ...
```

- A `how` on another kind than `ended`, or none on `ended`, is a `ValidationError`; so is a naive `utc`
  (FM-125). `text` is cut to 600 characters by the writer, never refused: a longer one keeps its first
  characters and its last words with ` … ` between them (§28.11, #822; until then the cut was at its end).
- `append_recipe_event` loads the document (`load_or_new`), refuses a timeline of another recipe or version
  with `RunDocumentError(path, "this run document holds the timeline of <recipe> v<version>")`, appends, and
  writes as `write_stage` does (atomically, FM-38). It returns what it wrote.
- `smc.data.scrub.scrub_document` walks `recipe.events[*].text` too, with the pointers
  `/recipe/events/<i>/text` after the stages'.

`smc/hardware/profile.py`: `RecipeSection(_Section)` with `register_objective: str | None = None` and
`scan_objective: str | None = None`, both or neither, not blank, not the same; `Profile.recipe`.
`profiles/nikon-ti2.toml`: `2-Plan Fluor 10x` and `3-Plan Apo LmbdD0.25 40x`, the labels of session 7.
`profiles/demo-sample.toml`: `Nikon 10X S Fluor` and `Nikon 40X Plan Fluor ELWD`.

`smc/ui/controller.py` (`PlatePage`):

```python
RUN_THE_RECIPE = "Run the recipe"  # in guide.py, beside RUN_ALL_LABEL


@dataclass(frozen=True, slots=True)
class RecipeLine:
    recipe: str
    step: int  # 1-based
    steps: int
    title: str
    text: str  # what the line under the button says
    asking: bool


class PlatePage:
    def run_recipe(self, recipe: Recipe = PLATE_TO_NIS) -> None: ...
```

- **`PageStatus.recipe: RecipeLine | None = None`** (last field), published by the worker under `_lock` at
  each event and kept after the activity ends, so that every tab draws it (FM-151).
- **`run_recipe`** stamps the click (`datetime.now(timezone.utc)`), calls `_refuse_if_busy` (Live included:
  `live is running`), reads the preset once, and starts one activity whose worker:
  1. reads the document; a timeline of another recipe or version is the outcome, and nothing is written.
     `next_position` `None`: `Run the recipe: done: <the nis-export file>; a new plate needs a new run
     document`. In a dry run, a position after `dry_run_ends_after`: D9's line.
  2. With a `pending_ask`, writes its `answered` stamped at the click.
  3. For each step from the position: `started`, unless the step's last event of its own (no `action`) is
     a `started` with no `ended` after it (the recipe waited at its ask, or the process ended inside it):
     then it resumes inside the step. Then each action left:
     STOP looked at first; `started`; the action on this worker; `ended` with its `how` and outcome.
     - `Connect` is the body `connect()` starts, when the stand is closed; done when it is open.
     - `Ask`: `asked` with its text, the outcome `Run the recipe: <text>`, and the activity ends.
     - `GoTo`: `_goto_params(facts.wells[0], "centre")`, then `_prepare` and `_run_plugin` of `goto-well`.
     - `Turn`: done with `already in place` when the turret reads the label; else the body `objective()`
       runs, with `turn_ceiling` and `confirm=True` (D5).
     - `Run`: `merge_pairs(<[suggest.<plugin>] pairs>, <the preset's pairs for it>, <the action's pairs>)`,
       `_prepare` (a `str` is `refused`), then `_run_plugin`, or for `scan` with `count_cells` and not a dry
       run the body of `_count_as_it_scans` with the merged `cells` pairs, or for `into="objective-doc"`
       the body of `_calibrate_into` with every pair (not `CALIBRATE_FIELDS`) and in a dry run too (a reuse
       moves nothing). A `scan` resumes as D6 says.
  4. At the step's end, its `closed` on facts read now: `None` writes `ended`, `done`; a text writes `ended`,
     `failed` with it.
- **Outcomes** (the strip's): `Run the recipe: <ask>`; `Run the recipe stopped at <title>: <outcome>`;
  `Run the recipe stopped before <action>: STOP was pressed`; `Run the recipe: done in <m:.1f> min, <n>
  operator actions: <file>`; D9's `Run the recipe: a dry run ends after the scan: it takes no frame, so the
  cells, the route and the list need the stand`; anything the recipe's own code raises is `Run the recipe:
  <Type>: <message>`, its text and never the exception (FM-98). `_lock` is never held across a run, a write
  or a device call (FM-70).

`smc/ui/plate_page.py`: `recipe_button` (`RUN_THE_RECIPE`) and `recipe_text` in a row of `self.header`
after `strip`; the click is `self._try(self.page.run_recipe)` then `tick()`; the button is disabled while an
activity goes and its handler still refuses (FM-169); `tick` draws `status.recipe.text`.

`scripts/dev/recipe_times.py <run.json>`: `timeline_summary` as a table (step, minutes, operator minutes,
ends), the total and the count of operator actions: what the hardware session reports (ADR-0012 *The time
budget*). Under the `map` and `scan` rows it prints the scan's `timing_line()` (m3 §31.5, #815).

### 28.4 Docs

`docs/ui/plate-page.md` gains *Run the recipe*: what it runs, its three stops and what to do at each, that a
failure names its next action and a second click resumes from that step, the dry run's end, the kept
calibrations it needs (an expert keeps them on the bench), `[recipe]` in the profile, and `recipe_times.py`.
`docs/architecture.md` names `smc.recipes` in one line.

### 28.5 Tests and failure modes

- `tests/unit/test_recipe_shape.py`: `merge_pairs`; `next_position` on no timeline, an ask pending, an
  answered ask, a failed step (restarts at its first action that is not an ask), all done; `pending_ask`;
  `timeline_summary` on stamps written by hand.
- `tests/unit/test_recipe_plate_to_nis.py`: the thirteen keys in order; `registration_refs` with two wells,
  one well (the farthest reachable corner), seven (six), no holder, no plate; each `closed`; the asks under
  200 characters with the Ti2-E's labels; the module imports nothing of `smc.ui`, `smc.hardware`'s backends
  or Panel.
- `tests/unit/test_recipe_plate_to_nis.py`: the map's `scan` is the
  one `Run` with `mosaic=True`. The session builds a `WellMosaics` for it, none for the 40× scan and none in a dry run.
- `tests/unit/test_run_document.py`: a document without a timeline dumps byte-identical; a timeline round
  trip; `write_stage` keeps it; another recipe refused; `how` rules; a naive stamp refused.
- `tests/unit/test_profile_recipe.py`: `[recipe]` loads; one without the other, blank or equal refused; the
  Ti2-E's and demo-sample's load.
- The scrub's test module: the timeline's texts are walked.
- `tests/unit/test_plate_page_recipe.py` (FakeCore, stub plugins, as `test_plate_page_run_chain.py`): an
  ask ends the activity and its answer carries the click's stamp; STOP between actions; a refusal and a
  failure stop the recipe with the action's outcome and the next click resumes at that step without
  re-asking; Live refuses the click; a timeline of another recipe refused; `PageStatus.recipe` published.
- `tests/unit/test_plate_page_recipe_view.py`: the button calls `run_recipe`, is disabled while busy, and the
  line draws `status.recipe` (`handler_failures`).
- `tests/test_recipe_demo.py` (`demo-sample`, not in dry run, both calibrations kept first by measuring
  them): from Connect to the NIS file with three answers, the XML decoded; thirteen steps `done`; the
  summary counts three operator actions. The 40×'s kept file taken away: the recipe stops at
  `calibrate-scan` with the plugin's words; put back, the next click resumes there and `plate-walls` has
  one record. The dry-run twin ends after the scan with D9's line.

**Failure modes**: FM-14 (the turns confirmed by the first ask), FM-38 (the timeline written atomically),
FM-64 (a halt during a step is not a refusal: the plugin's), FM-70, FM-98, FM-125, FM-151, FM-169, FM-172
(a click never discards a scan: a stopped scan resumes), FM-205 (the asks' length), FM-236 (the recipe runs
no `ok` tool again).

### 28.6 `/ui-check`

The header has one row more on every state; the skill's states are unchanged. The tool's states are #782's.

### 28.7 What this does not do

- It does not choose the wells for the registration (#775), find a field for the calibration (#774), focus
  at either objective (#777), lay the fields in a ring (#779) or scan several wells in focus (#777).
- It does not start a new run document for the next plate, nor go back to redo a step (#782).
- It does not offer the recipe as a command: the plate on the stage needs the operator (ADR-0012).

**Not verified (for the owner)**: the recipe at the Ti2-E, the baseline: one whole well at the 40×, from the
plate on the stage to the list loaded in NIS, `recipe_times.py` on its run document.

### 28.8 Several wells at the scan objective in one scan, each in its own focus (#777)

Fixed by #777's plan (design session with the owner, 2026-12-04). Version 1 of the recipe scans every well
clicked at the 40× at the Z of the operator's focus in the first one: the bottom differs by up to 31 µm
between the wells of one plate (m3 §29.1), and the 40×'s depth of field is about 1 µm, so only the first well
is in focus. Version 2 takes a **focus map** at the registration's objective with the autofocus locked, and
scans the 40× with `cell_focus=map` (m3 §21.12): each well's Z is the map's plus that well's anchor, which
smc measures by sweeps near the well's centre. The operator still focuses the 40× once, in the first well
clicked (the start anchor, m3 §21.12 D18); #760 removes that stop once the stand's stacks say how to find
the first sharp plane from below. One scan covers the wells, so one `cells`, one `route` and one `nis-export`
give one list over all of them, as they already do for one scan of several wells (read in the code: `route`
takes each stop's Z from the nearest frame of its own well, `nis-export` writes each stop's own Z).

#### 28.8.1 What is known (2026-12-04, planning #777)

On `main` `6b3f00c`, read in the code and measured with the main `.venv` on this branch's `src`:

- **The 40× at the Ti2-E has no lock** (#539, #621): a 40× scan runs with the autofocus off. Without a lock
  and without `cell_focus`, `scan` takes every frame at the Z read when it started; with `per-well` or
  `per-field`, every sweep of every well is centred on that one Z (m3 §21.2 D2), at most 50 µm wide.
- **The 10× locks**, and a 10× scan under the lock relocks at each well (m3 §8, #416): session 6's
  `run-10x.json` holds 436 frames of four wells, all `locked`, taken in 268 s (0.61 s a field, about 67 s a
  24-well well at the 10×). Its map met B4's 40× sweeps within 0.87 µm (m3 §21.12.1).
- **The 40× − 10× difference** was −23 to −130 µm across visits and moved by 48 µm between two wells of one
  plate (m3 §21.12.1, §29.1): it is measured in each well (the anchor), never carried (FM-207).
- **The page keeps the map by itself** (§25 D1): a `done` scan of the page's own document with locked frames
  is copied to `run.focus-map.json` beside it (`focus_map_file`), and a `map` scan with no `focus_map` is
  given that file before its pairs are parsed (§25 D3, `_with_kept_focus_map` in `_prepare`). The recipe's
  `Run` goes through `_prepare` and `_run_plugin`, so both happen for the recipe's runs as they are.
  `kept_focus_map()` reads the copy and returns its plan's wells and objective, or a `problem`.
- **The layer engages only at an offset it has seen locked** with the objective in place since the
  `Microscope` was opened (m2 §12.2 D1): the first lock of a session is the operator's (the floor's procedure
  of m2 §12.10, or the stand's own). After it, `drive.engage_autofocus` locks again at that offset.
- **The demo-sample stand, measured**: the autofocus is off at Connect; `drive.engage_autofocus` reads back
  `reached=True`, `autofocus locked`, Z unchanged; a turn to the 40× switches it off (the layer's turret
  says so in the log) and it reads `engaged False`; back at the 10×, an engage locks again. Its sample is
  sharp at Z = 0 at every objective, and `Profile.demo()`/`demo-sample.toml` name no `[focus_plane]`.
- **`_made_by_step`** takes a record for a step's own only when it started after the step's first
  `started`: the map step's `scan-plan` and `scan` are never taken for the 40× steps' (read in the code).
- **`goto-well` switches the autofocus off** before every move (m3 §5.6): a `GoTo` after a lock unlocks.

#### 28.8.2 Decisions

- **D12. Version 2 of `PLATE_TO_NIS`**: two steps after `register`, and the scan's pairs.
  - `lock-register`, *The autofocus at `<register>`*: `GoTo`, then **`Engage`**, a sixth action: the layer's
    engage at the offset the operator locked at `focus-register` (`drive.engage_autofocus`). `plate-walls`
    switches the autofocus off for the walls (m3 §5.7, FM-223) and leaves it off; this step locks it again
    in the first well, with no operator action. Closed when the autofocus reads locked (a dry run: always).
  - `map`, *The focus map at `<register>`*: `Run("scan-plan", wells=<clicked>, objective=<register>)`,
    `Run("scan", autofocus=required)`. It does not count cells. The page keeps the scan as the map (§25 D1).
    Closed when the kept map is readable and its plan's objective is `<register>` (a dry run: when `scan`
    is usable).
  - `scan`: `Run("scan", ("cell_focus=map", "autofocus=off"), count_cells=True)`. The page gives it
    `focus_map=<the kept file>` (§25 D3). `autofocus=off` makes the scan refuse an autofocus left on, in the
    scan's own words, rather than `map`'s D21 refusal after its checks.
  - `ASK_FOCUS_REGISTER` asks for the lock: `Focus on the cells in <well> at <register> with Live and the Z
    buttons, lock the autofocus there, end Live, then press Run the recipe.` `ASK_FOCUS_SCAN` says the
    others are smc's: `At <scan>, focus up from below to the first sharp plane of cells in <well>, end Live,
    then press Run the recipe; smc focuses the other wells.` Both under 200 characters with the `Run the
    recipe: ` prefix and the Ti2-E's labels (FM-205), which a test checks.
  - The operator's actions stay three; what changes is that the third is made in one well, not one a well.
  - Not chosen: *the operator locks after the registration* (an `Ask` in `lock-register`): a fourth action
    for a lock the layer can make again (the owner, 2026-12-04: the operator locks at the 10×'s stop).
  - Not chosen: *the lock's check closing `focus-register`*: a step restarts from its first action that is
    not an `Ask` (D6), which is its `GoTo`, and `goto-well` switches the autofocus off: the check would fail
    again at every click.
  - Not chosen: *a wide sweep in each well with no map*: the difference spans more than 100 µm (28.8.1), a
    sweep at most 100 µm, and the plane above the glass lies within reach (m3 §29.1).
  - Not chosen now: *the 40× fields chosen by the cells found in the map's 10× frames* (m3 §28, the
    `low-mag-survey` selector): the map's document is that survey, so it is the next round's (#785), once the
    baseline of a whole well at the 40× is measured.
- **D13. `Engage` fails with one next action and the layer's words.** A lock that is refused (no offset seen
  at `<register>`: the operator did not lock, or the stand was connected again since) or that does not lock
  (`reached=False`) ends the step `failed`: `autofocus engage: lock the autofocus on the cells in <well>
  at <register> by hand, then press Run the recipe; the stand said: <the drive's text>`. The next click runs
  the step again from its `GoTo` (D6), then engages at the offset the operator's lock made seen. A halt
  passes as at a `Turn` (FM-64); a `HardwareError` is `failed` with its text. In a dry run the engage is the
  drive's commanded outcome. **The one thing to do goes first** (#813): the timeline cuts an event's text at
  its end (600 characters, §28.3) and the Ti2-E's refusal of an engage at an unseen offset is about 598
  characters, so with the thing to do after it the cut kept the refusal and lost the thing to do; first, the
  cut drops the middle of the stand's words (§28.11 D25: the cut keeps both ends, so the layer's own advice
  at the end of a long text survives too), and the strip, which is not cut, loses nothing. Not chosen: *a
  higher cut for an `ended` event* (a second bound beside the page's card bound of §2.4), and *the refusal's
  first sentence only* (it drops the layer's own advice from the strip, and splits free text on a full stop).
- **D14. A dry run ends after the map** (`dry_run_ends_after="map"`): a dry-run scan writes no frame, so no
  map is kept and the 40× scan's `map` would refuse. D9's line becomes `Run the recipe: a dry run ends after
  the focus map: it takes no frame, so the map, the 40x scan, the cells, the route and the list need the
  stand`, with `<scan>`'s label in place of `the 40x`.
- **D15. A timeline of version 1 is another recipe's** (§28.3 step 1's rule): a run document whose recipe
  stopped in version 1 is finished on the bench, or the recipe starts again in a new run document.

#### 28.8.3 Interface

`smc/recipes/shape.py`:

```python
@dataclass(frozen=True, slots=True)
class Engage:
    """Lock the autofocus again at the offset the operator's lock made seen (m5 §28.8 D12)."""


Action: TypeAlias = Connect | Ask | GoTo | Turn | Engage | Run


@dataclass(frozen=True, slots=True)
class RecipeFacts:  # gains, last
    # The autofocus reads locked; False without one, or on a read that failed.
    autofocus_locked: bool = False
    # None: the page's kept map is readable and was scanned at <register>.
    focus_map_problem: str | None = None
```

`smc/recipes/plate_to_nis.py`: `version=2`, the fifteen steps in this order: `stand`, `plate-on`,
`register-objective`, `focus-register`, `calibrate-register`, `register`, **`lock-register`**, **`map`**,
`scan-objective`, `focus-scan`, `calibrate-scan`, `lay-out`, `scan`, `results`, `export`;
`dry_run_ends_after="map"`; `NO_LOCK = "the autofocus is not locked at <register>"` (the `closed` text of
`lock-register`); `_map_pairs(facts)` (`wells=`, `objective=<register>`; the refusals of `_layout_pairs`).

The recipe's worker, in `smc/ui/session.py`'s `StandSession` (§29 moves it there from `PlatePage`):

- `_recipe_facts`: `autofocus_locked` from one read of the autofocus's lock under `_reading()` (a read that
  raises, or no autofocus, is `False`, logged at WARNING once per streak as `_labels_of` does);
  `focus_map_problem` from the session's `kept_focus_map()`: `None` gives `FOCUS_MAP_NONE`, a `problem` gives
  `the kept focus map <file> cannot be read (<problem>)`, an objective other than `register_objective`
  gives `the kept focus map <file> was scanned at <objective>, not at <register>`, else `None`.
- `_recipe_action`: `Engage` runs `_recipe_engage(facts, event)`: `_begin_tool("autofocus", event)`, then
  `drive.engage_autofocus(self._stand())` with D13's endings. `_lock` is never held across it (FM-70).

#### 28.8.4 Tests

- `tests/unit/test_recipe_plate_to_nis.py` (edit): the fifteen keys in order; `version == 2`;
  `dry_run_ends_after == "map"`; `lock-register`'s actions are `GoTo`, `Engage` and its `closed` reads
  `autofocus_locked` (`NO_LOCK`; `None` in a dry run); `map`'s pairs and `closed` (the problem's text, `None`;
  a dry run reads `scan`); the scan's pairs hold `cell_focus=map` and `autofocus=off`; the asks under 200
  characters.
- `tests/unit/test_recipe_shape.py` (edit): `Engage` is an `Action`; the new facts' defaults.
- `tests/test_recipe_demo.py` (edit): from Connect to the NIS file with three answers on B2 and B3 (the
  operator's lock is the test's `drive.engage_autofocus` before the second answer, as the drive bar's
  *Autofocus on*); fifteen steps `done`; `run.focus-map.json` kept, its plan at the 10X over B2 and B3, every
  frame `locked`; the 40× `scan` record's `params` hold `cell_focus=map` and `focus_map` the kept file; its
  `focus_map` result has an anchor for B2 and for B3; the route has stops in both wells and the NIS list
  holds them. The dry-run twin ends after `map` with D14's line. The demo's autofocus engages at any offset
  (measured: it locked at Connect with no lock before), so D13's refusal is shown with an autofocus put in
  by `Microscope.override(Autofocus, …)` whose `engage` raises `SafetyRefusedError` until the test locks by
  hand: the recipe stops at `lock-register` with D13's text, and the next click goes on past it.

**Failure modes**: FM-12 (a turn switches the autofocus off: the 40× scan's `autofocus=off`), FM-64, FM-70,
FM-118 (the engage drives Z to the operator's offset's plane, in the first well, where it was locked),
FM-154 (only locked frames make the map: the 10× scan is `autofocus=required`), FM-172, FM-205, FM-207 (the
40× − 10× difference is anchored in each well), FM-223 (no lock is carried across a wall: `plate-walls` and
`goto-well` switch it off, the scan relocks per well), FM-236.

**Not verified (for the owner)**: at the Ti2-E, the map step's minutes per well, the anchors' spread from
well to well with the scan's default `focus_range_um` (10 µm: a well whose anchor lies farther from the start
anchor finds no peak and is not scanned, m3 §21.12 D23, and the profile's `[suggest.scan]` can widen it), and
the frames of the second well in focus.

### 28.9 A well the scan objective's scan could not anchor, asked of the operator (#804)

Fixed by #804's plan (design session, 2026-12-07), at the owner's request of 2026-12-04: smc should not leave a
well out of the scan when it could ask one question instead. Version 2 leaves a well whose anchor sweeps found
no peak out of the 40× scan (m3 §21.12 D23) and names it on its last line. Version 3 runs that scan with
`unanchored=ask` (m3 §21.12.8): the scan anchors every well before its first field and, when one has no
anchor, ends asking for it; the recipe drives to that well's centre and asks the operator to focus there; the
next click continues the scan, which reads the operator's focus as that well's anchor (m3 §21.12.8 D25) and
asks for the next such well, or scans.

#### 28.9.1 What is known (2026-12-07, planning #804)

On `main` `969be81`, read in the code and measured with `python3` on the texts:

- **An ask is fixed when the recipe is written**: an `Ask(key, text)` among a step's actions; `next_position`
  holds it done once its key is answered in the step's history, and a step that waits at an ask stays open
  (its own last event `started`). Which wells the scan cannot anchor is known only at the stand.
- **The `scan` step's `Run` resumes a scan left `failed` with a reachable checkpoint** (D6), with the same
  pairs: `check_ready`'s comparison passes because the operator's answer is read from the stage, not passed
  as a parameter. A `failed` record keeps its checkpoint, whose `focus_map.asked_well` names the well the scan
  waits for (m3 §21.12.8 D24).
- **The question's length**: `Run the recipe: ` and the ask below with the Ti2-E's `3-Plan Apo LmbdD0.25 40x`
  is 176 characters for `C5`, 178 for `C12` (measured), under the 200 of §28.3.
- **The counting scan runs `cells` only after a scan that ended `done`** (`_count_as_it_scans`): a scan that
  ends asking, before any field, has counted nothing.

#### 28.9.2 Decisions

- **D16. Version 3 of `PLATE_TO_NIS`**: the `scan` step's `Run` gains the pair `unanchored=ask` and the
  question of D17 (`asks=AskFor("focus-well", asked_well, ASK_FOCUS_LEFT_OUT)`). Every other step is
  version 2's. A timeline of version 1 or 2 is another recipe's (D15): a document whose recipe stopped in
  version 2 is finished on the bench, or the recipe starts again in a new run document.
- **D17. A `Run` may end with a question about one well.** `AskFor(key, subject, text)`: when the `Run` ends
  `failed` and `subject(facts)`, on facts read after the run, names a well that this step's history has no
  answer for, the worker writes the action's `ended`, `failed`, with its outcome, looks at STOP, drives to
  that well's centre (`goto-well` with the parameters a click on the map sends, its `started` and `ended`
  events named `goto-well`), writes `asked` with the action `ask <key> <well>` and the question, and ends the
  activity with the step left open, as at an `Ask` (D7). The next click writes `answered` for it, stamped at
  the click, and the step goes on at its `Run`, which resumes (D6). Each answer is one operator action in
  `timeline_summary`.
  - **A well answered already in this step is not asked again** (D6: the answers stand). The run's failure is
    then the scan's refusal of the answer (the stage in another well, a plane above the glass), and the recipe
    stops at the step with the scan's own words, the thing to do first (m3 §21.12.8 D25); the next click
    resumes the scan again.
  - A drive that does not reach the well ends the step as any failed action does (D8); the next click resumes
    the scan, which refuses the stage's place with nothing moved, and the question is asked again after a
    drive.
  - Not chosen: *a step per well*: a recipe is data written before the plate is on the stage (D1).
  - Not chosen: *no question: the scan's failure stops the step and the next click resumes*: the same moves,
    but the operator's action is not counted, the step carries `failed` ends, and the line reads as a fault.
  - Not chosen: *the question before the scan starts, from a tool of its own*: m3 §21.12.8 D24's second
    alternative.
- **D18. The question names the well, the objective and the plane**, as the 40×'s first focus does (§28.8
  D12): `ASK_FOCUS_LEFT_OUT = "smc did not find the cells in {well}: at {scan}, focus up from below to the
  first sharp plane of cells in {well}, end Live, then press Run the recipe."` The drive to the well's centre
  comes first, so Live shows the well; the operator may move within it to find cells (the scan takes the
  well of the map's nearest locked frame, m3 §21.12.8 D25).
- **D19. The last line still names a well left out** (§28.8's `left out of the list`): with `ask` the scan
  ends `done` only when every well had an anchor, so the line is empty on this recipe's runs, and stays for a
  document a version-2 scan wrote.

#### 28.9.3 Interface

`smc/recipes/shape.py`:

```python
@dataclass(frozen=True, slots=True)
class AskFor:
    """The question a ``Run`` ends with when its plugin waits for the operator in one well (m5 §28.9 D17)."""

    key: str
    subject: Callable[[RecipeFacts], str | None]  # the well waited for; None: none
    text: Callable[[RecipeFacts, str], str]  # the question, for that well
```

```python
@dataclass(frozen=True, slots=True)
class Run:  # gains, last
    asks: AskFor | None = None
```

```python
def asked_for(asks: AskFor, subject: str) -> Ask: ...
def ask_after(
    step: Step, action: Run, subject: str | None, timeline: RecipeTimeline | None
) -> Ask | None: ...
```

- **`asked_for`**: `Ask(f"{asks.key} {subject}", <the text of asks for subject>)`, so that `action_name` gives
  `ask <key> <subject>`, the action of its `asked` and `answered` events.
- **`ask_after`**: `None` when `action.asks` is `None` or `subject` is `None`, or when the step's events hold
  an `answered` whose action is `action_name(asked_for(action.asks, subject))`; else that `Ask`.
- **`pending_ask`** also returns, when the action at `next_position` is a `Run` with `asks` and the
  timeline's last event is an `asked` of that step whose action is `ask <asks.key> <subject>`,
  `asked_for(asks, subject)`. `next_position` and `_first_action_left` are unchanged: the `Run` ended
  `failed`, so it is the action left.
- `AskFor`, `asked_for` and `ask_after` are exported.

`smc/recipes/plate_to_nis.py`: `version=3`; `ASK_FOCUS_LEFT_OUT`; `_scan_pairs` adds `unanchored=ask`;
`asked_well(document: RunDocument) -> str | None`, pure: the `scan` record's `focus_map.asked_well` when the
record is `failed` and holds a checkpoint whose `focus_map` validates as a `FocusMapUse`, else `None` (a
checkpoint this smc does not read is no question).

The recipe's worker, `smc/ui/session.py`'s `StandSession`:

- `_recipe_steps`: after an action that ended `failed`, when it is a `Run` with `asks`, the facts are read
  again and `ask_after(step, action, action.asks.subject(facts), timeline)`; an `Ask` runs D17's drive and
  question, else the step stops as before (`_recipe_stopped`).
- `_recipe_goto(facts, event, well=None)`: `well` in place of `facts.wells[0]` when given.

#### 28.9.4 Tests

- `tests/unit/test_recipe_shape.py` (edit): `asked_for`'s key and text; `ask_after` with no `asks`, no subject,
  a subject answered (`None`) and one not; `pending_ask` returns the `Run`'s question after its `asked`, and
  `None` once answered or when the last event is another; `next_position` stays at the `Run`;
  `timeline_summary` counts each answer.
- `tests/unit/test_recipe_plate_to_nis.py` (edit): `version == 3`; the scan's pairs hold `unanchored=ask`; its
  `asks`; `asked_well` on a `failed` record that names one, on a `done` record, on no checkpoint and on a
  checkpoint that does not validate; the question under 200 characters with the Ti2-E's labels.
- `tests/unit/test_plate_page_recipe.py` (edit, stub plugins): a `Run` with `asks` whose plugin fails with a
  subject drives to that well and asks, the step open; the next click writes `answered` with the click's
  stamp and runs the plugin again; a second failure with the same subject stops the step with the plugin's
  words; STOP before the drive stops; a drive refused stops the step.
- `tests/test_recipe_demo.py` (edit): on B2 and B3 with B3's anchor `none` on the first attempt, the recipe
  stops with the question naming B3, the stage driven to B3; after the operator's focus and a click, the
  recipe runs to the list with four operator actions, B3's anchor `operator`, its frames at the map plus that
  anchor, and the route and the list hold stops in B2 and B3.

**Failure modes**: FM-14, FM-64, FM-70, FM-98, FM-141, FM-172 (a click never discards the scan: it resumes),
FM-205 (the question's length, and the scan's refusal with the thing to do first), FM-236.

#### 28.9.5 What this does not do

- It has no answer that leaves the well out: the recipe has one button (D11). A well with no cells at all is
  focused on its bottom's plane by eye (debris, a scratch) and scanned, and the list has no stop there; the
  tool's page (#782) may add the answer.
- It does not ask in a dry run: a dry run ends after the map (D14), and a dry-run scan never anchors.

**Not verified (for the owner)**: at the Ti2-E, a sparse well at the 40×: the question, the drive to the well,
the operator's focus, and the well's frames in focus.

### 28.10 A restart of the focus map's step (#814)

Fixed by #814's plan (design session, 2026-12-07). Two ways a restart of version 3's `map` step left the operator
with no way through the recipe's button: a 10× scan that ended `done` and kept no map, and a 10× scan stopped by
STOP. Version 4 locks the autofocus at the head of `map` (so the `lock-register` step goes into it), and lets a
`Run` that the step's own check refused run again on the next click. The same rule ends the first item of #800
(`calibrate-register` refused by its check on a record the step made).

#### 28.10.1 What is known (2026-12-07, planning #814)

On `main` `3746026`, read in the code and measured on `demo-sample` with a throwaway test beside
`tests/test_recipe_demo.py` (B2 and B3 clicked, the operator's lock at the 10×, the version-3 recipe):

- **A `done` map scan with no kept copy blocks every click** (measured). With `write_atomically` refusing the
  copy (`PermissionError`, FM-296), the step ends `failed` on `No focus map kept yet: …`; the cause taken away, the
  next click answers `Field layout: already done`, `Scan: already done` and fails on the same words: `_made_by_step`
  takes the step's own `done` records (FM-236) and the check refuses the same facts again. The way out was a scan
  from the bench. A scan with no `locked` frame (FM-154) is the same: `_keep_focus_map` keeps nothing and says
  nothing, and the step's text told the operator to scan from the bench.
- **A map scan stopped by STOP leaves the autofocus off** (measured: `engaged False, locked False` after STOP;
  `Microscope.stop()` switches it off before the stages, m2 §13). The record is `stopped` with a checkpoint. A
  click before *Resume* is refused with `Scan: Press Resume (top right) first: the stand is halted.`; after
  *Resume*, the resumed scan refuses: `autofocus=required, and the autofocus is off: engage PFS on the stand and
  let it lock on the sample before the scan`. A lock by hand then lets the next click continue the scan.
- **A STOP does not forget the offsets seen locked** (read in the code: the backend's `_seen` grows on a lock read
  and drops only an offset that drove Z out of bounds; `stop()` and `resume()` do not touch it). So the layer's
  engage after a STOP and a *Resume* is accepted at the offset the operator locked at `focus-register`, with no
  operator action.
- **A resumed scan switches the autofocus off before its first well too** (read in the code: `_switch_off_at_wall`
  runs at the head of every well group, the first group of a resume included): a lock made in the first well clicked
  never crosses a wall into the well the scan continues in (FM-223).
- **Every other step's check is its slot's usability**, which `_made_by_step` already requires of a record it
  takes, except three: `calibrate-register` (the objective), `map` (the kept copy) and `scan` (the cells, which
  run again on their own path when they did not end; the 40× scan is not run again for them).
- **The prototype, measured** (version 4 as below, the flag read in `_recipe_scan` only): the stopped map scan
  continues on the click after *Resume* with no lock by hand, and the click before *Resume* stops at `map` on
  `Go to failed: the microscope was stopped; press Resume to continue`; the scan whose copy was refused is scanned
  again on the next click, a new attempt, and the recipe goes on to the ask at the 40×. Of the recipe's tests
  (`test_recipe_*.py`, `test_plate_page_recipe*.py`), the eight that failed name `lock-register`, the fifteen
  steps (`Step 1 of 15` included), `map`'s two actions or `asks` as `Run`'s last field; ruff and mypy passed.

#### 28.10.2 Decisions

- **D20. Version 4 of `PLATE_TO_NIS`: `map` locks before it scans.** `map`'s actions are `GoTo()`, `Engage()`,
  `Run("scan-plan", _map_pairs)`, `Run("scan", _map_scan_pairs, rerun_unless_closed=True)`; the `lock-register`
  step goes. Fourteen steps: `stand`, `plate-on`, `register-objective`, `focus-register`, `calibrate-register`,
  `register`, `map`, `scan-objective`, `focus-scan`, `calibrate-scan`, `lay-out`, `scan`, `results`, `export`. A
  restart of `map` runs again from its `GoTo` (D6): the stage goes to the first well clicked and the layer locks
  there at the offset the operator's lock made seen, whatever left the autofocus off (a STOP, a failed check, a
  lock lost in the wells); a scan the step had begun then resumes under that lock (FM-172), and the scan switches
  it off before its first well (FM-223). An engage refused or not locked ends `map` with D13's words, unchanged;
  the step's title is `map`'s. `NO_LOCK` and `_locked` go; `RecipeFacts.autofocus_locked` stays (a recipe's check
  may read it; none does in version 4).
  - Not chosen: *keep `lock-register` and add `GoTo`, `Engage` to `map` as well*: two locks in a row on every
    run, and two steps that end on the same lock.
  - Not chosen: *run `lock-register` again when `map` restarts after a STOP*: a restart that reaches back into the
    step before is not D6's (a step restarts from its own first action), and the recipe stays data (D1).
  - Not chosen: *an `Engage` with no `GoTo`*: after a STOP the stage stands where the scan stopped, between two
    wells as likely as in one, and a lock over a wall follows its reference to another plane (FM-223).
  - Not chosen: *the scan engages on a resume by itself*: `autofocus=required` is the operator's promise that the
    lock is on, checked before the first move (m3 §5.7); the recipe holds the place where the lock was made.
- **D21. A `Run` may run again when its step's own check refuses what it made.** `Run.rerun_unless_closed`
  (default `False`): a record the step made (`_made_by_step`) is taken only when `step.closed` passes on the facts
  read before the action; otherwise the plugin runs again, a new attempt (a `done` record has no checkpoint, so
  nothing is resumed and nothing reachable is discarded, FM-172). It is set on two `Run`s: `map`'s scan, and
  `calibrate-register`'s `camera-calibration` (#800, item 1: a calibration of another objective than
  `<register>`, after the turret was turned during the 10×'s focus, is measured again once the turret is back).
  The checkpoint guard (`_recipe_drops_a_checkpoint`, FM-236) applies the same rule as the run: a `Run` that will
  run again is the tool the recipe goes on with (FM-297).
  - A check that passes at the restart takes the record and runs nothing: a copy of the map put in place by hand
    (the temporary beside the file, renamed as the scan's line says) closes the step on the next click.
  - Not chosen: *every `Run` runs again after a failed check*: the 40× scan's check fails on `cells`, and a
    restart would scan the wells again for a count. Every other step's check is its slot's usability (28.10.1),
    which a record taken already passes, so the flag would change nothing there.
  - Not chosen: *keep the map again from the run document* (a second copy, with no scan): it does nothing for a
    scan with no locked frame, and the copy would be of a document the timeline has written to since.
- **D22. The `map` step's failure says what the next click does.** The facts' `focus_map_problem`, when the run
  document's last scan is `done` at `<register>` and the kept copy is not that scan (none, or an older one):
  `MAP_NO_LOCKED_FRAME` when the scan holds no frame that names the plate's bottom (`_holds_a_locked_frame`,
  FM-154), else `MAP_NOT_COPIED` (FM-296); they replace version 3's `older scan` text and, in these two cases,
  `FOCUS_MAP_NONE` (whose words send the operator to the bench). The step's `closed` (`_mapped`, not a dry run)
  ends every problem with `MAP_AGAIN`. Measured with the Ti2-E's `2-Plan Fluor 10x` and `B12`: at most 189
  characters, 250 with the strip's prefix (`Run the recipe stopped at The focus map at 2-Plan Fluor 10x:` and a
  space), under the timeline's cut of 600 (§28.3).
- **D23. A click on a halted stand** is unchanged in kind: `map` stops at its `GoTo` with the layer's words in the
  page's (`Go to failed: the microscope was stopped; press Resume to continue`, measured), and the click after
  *Resume* runs the step again from its `GoTo`.
- **D24. A timeline of version 1, 2 or 3 is another recipe's** (D15): a document whose recipe stopped in version 3
  is finished on the bench, or the recipe starts again in a new run document.

#### 28.10.3 Interface

`smc/recipes/shape.py`:

```python
@dataclass(frozen=True, slots=True)
class Run:  # gains, last
    # m5 §28.10 D21: a record the step made is taken only when the step's check passes
    rerun_unless_closed: bool = False
```

`smc/recipes/plate_to_nis.py`: `version=4`; the fourteen steps of D20; `calibrate-register`'s
`Run("camera-calibration", _from_kept, rerun_unless_closed=True)`; `NO_LOCK` and `_locked` removed;

```python
MAP_AGAIN = (
    "press Run the recipe to lock the autofocus in {well} and scan the wells again"
)
```

and `_mapped(facts)`: in a dry run `facts.unusable("scan")` (unchanged); else `None` when
`facts.focus_map_problem` is `None`, otherwise the problem without a final full stop, a semicolon, a space and
`MAP_AGAIN.format(well=_well(facts))`.

`smc/ui/guide.py`, beside `FOCUS_MAP_NONE`:

```python
MAP_NO_LOCKED_FRAME = "the scan at {register} took no frame with the autofocus locked, so it is no focus map"
MAP_NOT_COPIED = (
    "the scan at {register} could not be kept as {file}: close any program that holds "
    "that file open"
)
```

`smc/ui/session.py`'s `StandSession`:

- `_focus_map_problem(register, doc)`, in this order: `last = doc.provider("scan")`, `ours` when `last` is
  `done` and its result's `objective` is `register`; `ours` and not `_holds_a_locked_frame(last)` gives
  `MAP_NO_LOCKED_FRAME`; no kept copy gives `MAP_NOT_COPIED` when `ours`, else `FOCUS_MAP_NONE`; a copy with a
  `problem`, or of another objective, gives version 3's texts; `ours` and a copy whose `scanned_utc` is not
  `last.finished_utc` gives `MAP_NOT_COPIED`; else `None`. `{register}` is `register` or `the registration
  objective`, `{file}` is `self.focus_map_path.name`.
- `_keeps_what_it_made(plugin, step, action, facts, timeline) -> bool`: `_made_by_step(plugin, step.key,
  timeline)`, and, for an `action` with `rerun_unless_closed`, `facts` is not `None` and `step.closed(facts)` is
  `None`. `_recipe_run` asks it in place of `_made_by_step` for the plugin; `_recipe_scan` (which now takes the
  `facts`) for the scan, `cells` keeping `_made_by_step`; `_recipe_drops_a_checkpoint` for each `Run`'s plugin of
  the start step, with the facts read once (`_recipe_facts()`, a `str` read as `None`: the tool will run) and only
  when that step holds a `Run` with the flag.

#### 28.10.4 Tests

- `tests/unit/test_recipe_plate_to_nis.py` (edit): `version == 4`; the fourteen keys in order; `map`'s actions
  (`GoTo`, `Engage`, the two `Run`s, only the scan flagged); the two flagged `Run`s of the whole recipe;
  `_mapped` ends a problem with `MAP_AGAIN` for the first well clicked and reads `scan` in a dry run; the lengths of
  D22.
- `tests/unit/test_recipe_shape.py` (edit): `rerun_unless_closed` is `Run`'s last field and `False` by default.
- `tests/unit/test_plate_page_recipe.py` (edit, stub plugins): a flagged `Run` the step made is run again when the
  step's check still refuses it, and taken when the check passes at the restart; an unflagged one is taken; a
  flagged scan runs again afresh (`resume=False`); the checkpoint guard refuses a click whose flagged `Run` will run
  again over a stage it would put out of date, and lets it pass when the check passes; the facts' texts of D22.
- `tests/unit/test_plate_page_recipe_view.py` (edit): `Step 1 of 14`.
- `tests/test_recipe_demo.py` (edit): version 4 and fourteen steps in the walk; the operator who did not lock
  stops at `map`; the dry run's steps; a map scan whose copy is refused, then allowed: the next click scans again
  (a new attempt) and reaches the ask at the 40×, with the kept map that attempt's; a STOP in the map scan's second
  well: the click before *Resume* says to press it, the click after it continues the scan with no lock by hand and
  reaches the ask at the 40×, every frame of the kept map `locked`.

**Failure modes**: FM-12, FM-64, FM-70, FM-118 (the engage in the first well, where the operator locked), FM-154,
FM-172, FM-205, FM-223, FM-236, FM-296, FM-297, and a new entry for the shape both issues share: a restart that
takes what the step made when the step's own check refused it.

#### 28.10.5 What this does not do

- It does not decide whether a restart that runs a `Run` again asks first: the next click is the operator's.
- It does not word `calibrate-register`'s check (#800), make the button wait for *Resume*, or keep the cause of a
  copy not written in the run document (the scan's line holds it, the timeline's `ended` of the scan too).

**Not verified (for the owner)**: at the Ti2-E, a STOP in the map's 10× scan, *Resume* and the next click: the lock
in the first well clicked at the operator's offset, and the scan continued under it.

### 28.11 The timeline's cut keeps both ends of a long text (#822)

Fixed by #822's plan (`/feature` session, 2026-12-07). #820 put the engage's own next action first, so the
timeline's cut at the end of a text (§28.3) no longer loses it. A text that is the layer's own and ends with its
one thing to do cannot be put first by the page, and the cut dropped exactly that.

#### 28.11.1 What is known (2026-12-07, on `main` `c88d660`)

- **The engage check's `HardwareError` loses its advice** (measured with the layer's own template, `mm.py`'s
  `autofocus <label>: not engaged: <reason>; it was on and searching, and it could not be switched off
  (<cause>); it may still move Z: stop() and check the stand, then resume()`, the Ti2-E's reason for an
  offset not seen locked of 440 characters, `_one_line`, and `_recipe_engage`'s prefix
  `autofocus engage: HardwareError:` in front): 536 characters with no cause, 596 with a cause of 60,
  **636 with a cause of 100** (a Micro-Manager timeout), 696 with 160. The page says its tail
  `; it may still move Z: press STOP and check the stand, then press Resume`; the old cut kept the first 599
  characters and dropped it from the run document, while the strip, which is not cut, showed it. The longest
  advice that `page_words` says is 95 characters (`_LAYER_PHRASES`).
- **Nothing reads an event's `text` but people and the scrub** (read in `src/smc/recipes`, `src/smc/ui`,
  `src/smc/data`, `scripts/dev`): `recipe_times.py` reads stamps, kinds, steps and `how`. A hardware session
  reads the texts in the run document.
- **The scrub finds a path only where it starts** (`smc.data.scrub`, FM-259): `_INSIDE` takes a POSIX path at a
  `/` that does not follow a word character, so `ab/alice/run1/x.json` is left alone. An end cut keeps a prefix,
  which always starts a path where the path started; a tail that opens inside a path component would not.

#### 28.11.2 Decisions

- **D25. The cut keeps both ends.** A text of at most `RECIPE_TEXT_CHARS` (600) is kept as it is. A longer
  one is cut to `<head> … <tail>`:
  - `tail` is the last `RECIPE_TEXT_TAIL_CHARS` (200) characters **from the first word that starts in them**:
    the fragment of a word that the window opens in is left out (a path that starts in the removed middle and
    continues in the tail would otherwise open with a piece the scrub does not find, and leave an account name in
    a run document that goes to the lab's share and a collaborator's laptop);
  - `head` is the first `RECIPE_TEXT_CHARS - 3 - RECIPE_TEXT_TAIL_CHARS` (397) characters, the blank at its
    end taken off; the marker is a blank, an ellipsis and a blank, so that the head's last word and the tail's
    first never join into one token;
  - the whole is at most 600 characters. A text with no blank in its last 200 characters (one long path) has no
    tail worth keeping: it is cut at its end, `text[:599] + "…"`, as before.
  - 200 for the tail because the longest advice is 95 characters and the cause it follows about 100; 397 for
    the head because it holds the one thing to do that D13 puts first (about 130 characters) and the start of
    the layer's words. The marker is the cut's only visible trace in the run document, and the strip is not cut.
  - Not chosen: *a second bound for `ended` events* (D13's reason, and every text a plugin writes would grow the
    run document that the share and the scrub carry), *a tail of the last sentence* (it splits free text on a full
    stop), and *the page putting the advice first* (it cannot: the text is the layer's own).
- **No `SCHEMA_VERSION` bump**: no field changes, and a document written with the old cut loads as it did.

#### 28.11.3 Interface

`smc/run/document.py` (and `smc.run`, which exports the constant):

```python
RECIPE_TEXT_TAIL_CHARS = 200


def _cut_text(text: str) -> str: ...
```

`append_recipe_event` puts the event's text on one line and passes it through `_cut_text`; nothing else of §28.3
changes.

#### 28.11.4 Tests

- `tests/unit/test_run_document.py` (edit): a text over the bound keeps its first 397 characters and its last
  words, holds ` … `, and is at most 600 (601, 700 and 5000 characters); one of exactly 600 is not cut; the tail
  starts at a word; a text with no blank in its last 200 is cut at its end.
- `tests/unit/test_dataset_scrub.py` (edit): a path that the tail's window starts inside leaves no account name
  after `append_recipe_event` and `scrub_document`.
- `tests/unit/test_plate_page_recipe.py` (edit): the engage's `HardwareError` with a cause of 100 characters
  keeps `check the stand, then press Resume` in the event of the action and in the step's, and the strip is whole.
- `tests/test_dev_recipe_times.py` (edit): a timeline with a cut text is read as before.

**Failure modes**: FM-205 (its *Open* line is closed here), FM-38, FM-107, FM-259.

#### 28.11.5 What this does not do

- It does not change the card's, the strip's or any plugin's bound, or the order of the engage's words (D13).
- It does not read a run document of a real stand: the cut was checked on the layer's template, not on a text a
  stand wrote.

### 28.12 The plate registered at the stand's lowest-magnification objective (#846)

Fixed by #846's plan (design session, 2026-12-07). The owner (2026-12-07): the Ti2-E has a 4×, so the plate could
be registered there, faster and with a longer arc of each wall in a frame; but the procedure must work on any
stand, and not every stand has a 4×. Version 5 registers at **the lowest-magnification objective on the turret that
has a pixel size and a usable kept camera calibration**, unless the profile names one; the map and the operator's
focus and lock stay at the objective they are at today. Nothing in the recipe names a magnification. `plate-walls`
needs no change for it (m3 §17.10).

#### 28.12.1 What is known (2026-12-07, planning #846)

On `main` `a136aea`, read in the code, and measured on `demo-sample` where it says so:

- **Version 4 ties three things to `register_objective`**: the turn and the operator's focus and lock
  (`focus-register`), the run document's camera calibration (`calibrate-register`, checked by
  `_calibrated_at_register`) and the map (`_map_pairs`, `_focus_map_problem`'s "was scanned at X, not at Y",
  `_recipe_engage`'s "the turret reads X, not Y"). A registration at another objective than the map's moves only
  the first two.
- **`plate-walls` reads the objective in place and the run document's `camera-calibration`** and refuses a
  calibration of another objective (`check_calibration`); it touches no Z, switches the autofocus off when it is
  on and records `PlateResult.focus_z_um` only when it did not (m3 §17.9, §29.4). Measured on `demo-sample`, the
  demo turret's `Objective-2` given 2.5 µm in `[camera.pixel_size_um]` (the 10× reads 1.0 µm, the demo
  configuration's own size): `camera-calibration` there measured 2.500 µm and kept it, `from_kept=true` reused it,
  and `plate-walls` from the holder's estimate registered the plate in 24 frames, 0.89 s (m3 §17.10.1).
- **A turn keeps the operator's plane** (m2 §15 D3): Z goes back to the Z before the turn plus the stand's own
  step, +8.7 µm from the Ti2-E's 10× to its 4× (session 3, without a plate). A turn switches the autofocus off
  (FM-12). The layer remembers the offsets seen locked **per objective** for the session (`_seen`, keyed by the
  objective): measured on `demo-sample`, a lock at the 10×, a turn to `Objective-2` and back, and the layer's
  engage locks again with no operator action.
- **The map's `scan-plan` at another objective than the plate's looks for that objective's own calibration**:
  `plan_calibration` (controller.py) offers `calibrations/position-<n>.json` when `objective != plate.objective`
  (`calibration_goes_to_a_document`, guide.py), for a plate registered from walls. Without that document the tool
  falls back to the profile's pixel size, rotation 0, and says so in `assumed` (read in the code): on the Ti2-E,
  whose camera is turned 178°, every field of the map would be placed wrong. So a registration at another
  objective needs the map's calibration in that document, as `calibrate-scan` makes the 40×'s.
- **The plate's positions at another objective are its own, unshifted, when the offsets are not measured**
  (`plate_for_objective`, m3 §18): a line in `assumed`, never a refusal. The Ti2-E has no `[objectives]` entry
  today; version 4 already uses the 10×'s plate at the 40× so.
- **The 40×'s turn ceiling is inert in the recipe already** (`turn_ceiling`, m2 §15 D7): version 4's plate holds
  no `focus_z_um` (the operator's lock was on when `plate-walls` ran), and a plate of the 4× is not the 40×'s
  `[focus_plane]` reference. The 40×'s start is checked against the map (`start_plane_on_map`, m3 §21).
- **The Ti2-E's profile** has a measured pixel size for `1-Plan Fluor 4x` (2.739 µm, session 3), no condenser
  position for it (a turn there leaves the condenser where it is), no offsets, no `[focus_plane]` entry, and no
  kept calibration at the 4× (session 8 kept the 10×'s and the 40×'s).
- **The demo turret has no 4×**: `Nikon 40X Plan Fluor ELWD`, `Nikon 10X S Fluor`, `Objective-2`,
  `Nikon 20X Plan Fluor ELWD`, `Objective-4`, `Objective-5`; `demo-sample.toml` gives sizes to the 10× and the 40×
  only.

#### 28.12.2 Decisions

- **D26. Three roles: `register`, `map`, `scan`.** The operator's focus and lock, the map and the map's calibration
  are the **map objective**'s (today's `register_objective`); the walls are the **registration objective**'s; the
  scan is the scan objective's. On a stand where the two first are the same objective, version 5 runs the plugins,
  the turns and the operator's stops of version 4, in the same order.
- **D27. The registration objective is chosen by a rule, and a profile may name it.** `[recipe]
  register_objective`, when named, is used as it is ("the profile's [recipe] register_objective"). Otherwise
  `choose_register_objective` (pure, 28.12.3) takes, among the turret's labels other than the scan objective's
  whose profile pixel size is **larger** than the map objective's (a lower magnification, by the measured sizes of
  `[camera.pixel_size_um]`, never by a name), those that are **eligible**, and of them the one whose kept
  calibration's measured pixel size is the largest (ties: the turret's order). None eligible, or the map objective
  with no pixel size in the profile: the map objective. Eligible:
  - a **usable kept camera calibration** at that label (D28);
  - a field that does not hold a whole well of the plate chosen: `max(fov_of(kept matrix, kept shape))` under the
    well's diameter (`useq.WellPlate.from_str(plate).well_size[0] × 1000`), `check_frame`'s own test, so that the
    rule never chooses an objective `plate-walls` would refuse. No plate chosen yet: not tested.
  - Not chosen: *the lowest magnification by the label's name* ("4x"): the owner's "nothing names a
    magnification"; a label is a turret's text, the pixel size a measurement.
  - Not chosen: *any objective with a pixel size, the calibration measured by the recipe*: a measurement at the 4×
    needs a field an expert chooses (m3 §30), and a stand whose 4× was never calibrated would stop at the first run.
    The kept calibration is the gate: until an expert keeps one at the 4×, the Ti2-E registers at the 10×.
- **D28. "Usable" is what `from_kept` would accept before its check on the plate** (m3 §30.5 steps 1 to 3): the
  record reads (`read_kept`, no `KeptError`), validates as a `CameraCalibration` of that objective, is of the
  camera's frame shape and is no older than `[kept] camera_calibration_max_age_days`. Each refusal is a short
  reason the choice names (D30). The check on the plate is not run here: it moves the stage.
- **D29. The profile.** `[recipe]` gains `map_objective`; `register_objective` becomes the override. A profile
  written before version 5 (`register_objective` and `scan_objective`, no `map_objective`) runs as version 4: its
  map objective is its `register_objective`, and naming it is an override. `nikon-ti2.toml` and `demo-sample.toml`
  name `map_objective` and `scan_objective` and no `register_objective`. Validation: no blank label;
  `scan_objective` named if and only if one of the two others is; the scan objective differs from both;
  `register_objective` equal to `map_objective` is allowed (an expert's way to keep version 4's registration).
- **D30. The choice is said where the turret turns for it.** The `Turn("register")`'s outcome line ends with the
  choice's `why`: `the lowest magnification with a usable kept camera calibration (2.739 µm per pixel)`; `the
  map's objective: 1-Plan Fluor 4x: no camera calibration is kept there`; `the profile's [recipe]
  register_objective`. The register step's title names the objective: `The plate registered at <register>`.
- **D31. Version 5 of `PLATE_TO_NIS`, sixteen steps**: `stand`, `plate-on`, `map-objective` (`Turn("map")`),
  `focus-map` (`GoTo`, the ask), `calibrate-map` (`camera-calibration` from kept into the objective's document,
  skipped when the registration objective is the map's), `register-objective` (`Turn("register")`),
  `calibrate-register` (unchanged: from kept into the run document, `rerun_unless_closed`), `register`
  (`plate-walls`), `map` (`Turn("map")`, `GoTo`, `Engage`, the `scan-plan` at the map objective, the scan),
  `scan-objective`, `focus-scan`, `calibrate-scan`, `lay-out`, `scan`, `results`, `export`.
  - The map's calibration is made **before** the turn to the registration objective, at the operator's focus in
    the first well clicked, where `calibrate-register` checks today's on the plate.
  - `map` turns back first: a restart of `map` (D20) after anything that left another objective in place turns to
    the map objective, then goes to the first well and locks. A turn in place does nothing (§28.3).
  - The first ask confirms every turn (FM-14) and names them: `the recipe then turns to <map> and later to <scan>`
    when the two first are one objective (version 4's words), `the recipe then turns to <map>, to <register> to
    register the plate, back to <map> and later to <scan>` otherwise.
  - Not chosen: *register first, then the focus at the map objective*: the walls need a focus, so the operator
    would focus twice, once at each objective; and the turn carries the operator's plane to the registration
    objective (28.12.1), whose depth of field is the larger.
- **D32. A `Run` may be skipped by the facts.** `Run.skip_when: Callable[[RecipeFacts], str | None] | None`: a
  text, and the action ends `done` with `<tool title>: not needed: <text>`, nothing run, nothing prepared; `None`,
  and it runs. Only `calibrate-map`'s `Run` has one: `not needed: the plate is registered at <map>, whose
  calibration the registration measures`. `calibrate-map`'s check is `None` when the two objectives are one, else
  the map objective's document as `calibrate-scan`'s check reads the scan objective's.
  - Not chosen: *a step-level condition*: `next_position` and the timeline's summary would have a step with no
    events to read; an action that ends `done` is what every reader already reads.
  - Not chosen: *a second recipe for stands with a lower objective*: the choice is the stand's state (a kept
    calibration), not its kind, and a profile would have to say which recipe runs.
- **D33. The registration objective and the autofocus.** No autofocus is used there: the turn switched it off
  (FM-12), and `plate-walls` finds it off, so the plate records its Z (`focus_z_um`) under the registration
  objective. The operator's lock is the map objective's, taken again by `map`'s `Engage` at the offset the layer
  saw locked there (28.12.1). Whether a stand's autofocus works at its lowest objective is not asked.
- **D34. A dry run registers at the map objective.** A dry run turns no turret (§28.10's `_in_place`), and
  `plate-registration` measures nothing; the facts' registration objective is the map's, and the turn's line says
  `a dry run registers at the map's objective: it turns no turret`. The dry run ends after `map`, as before.
- **D35. What a stand needs before its lower objective is used** (the issue's last criterion). The rule waits for
  the first; the others are said here and checked at the stand:
  1. **A camera calibration at that objective, kept**: `smc run camera-calibration` there, on a field with cells
     or texture an expert chooses (m3 §30); the Ti2-E's 4× was measured at a 900 µm step in session 3 (residual
     0.894 µm) and not kept since. Without it, D27 chooses the map objective.
  2. **A pixel size in `[camera.pixel_size_um]`**: the Ti2-E has the 4×'s (2.739 µm).
  3. **The condenser's position for it** in `[condenser] for_objective`: the Ti2-E names none for the 4×, so a turn
     there leaves the condenser at the 10×'s `2-Ph1`. Not a gate of the rule (a stand may have no condenser); the
     owner reads the 4×'s position at the stand and writes it before the first registration there.
  4. **The offsets to the map and the scan objectives** (`objective-offsets`, m3 §20): not measured; without them
     the map's and the scan's positions are the registration's, with the `assumed` line (as the 10×'s are at the
     40× today). The map's fields at the 10× are 1.3 mm wide; an offset of tens of µm moves them by that.
  5. **The autofocus**: not used at that objective (D33). The walls are imaged at the plane the turn carries from
     the operator's focus at the map objective; whether they are found there is the stand's measure (the 4×'s
     depth of field, about 33 µm by λ/NA² at NA 0.13, is nominal, not measured).
- **D36. A timeline of version 4 is another recipe's** (D15, D24).

#### 28.12.3 Interface

`smc/hardware/profile.py`:

```python
class RecipeSection(_Section):
    register_objective: str | None = None  # the override (D27, D29)
    map_objective: str | None = None
    scan_objective: str | None = None

    @property
    def map_label(self) -> str | None:
        """``map_objective``, else ``register_objective`` (D29)."""
```

`smc/recipes/register_objective.py` (new, pure: `smc.plugins.slots`, `smc.plugins.geometry`, the standard
library):

```python
@dataclass(frozen=True, slots=True)
class ObjectiveCandidate:
    label: str
    profile_pixel_size_um: float | None  # [camera.pixel_size_um]; None: no entry
    kept: CameraCalibration | None  # the usable kept calibration there (D28), else None
    kept_problem: str | None  # why none is usable; None when ``kept`` is set


@dataclass(frozen=True, slots=True)
class RegisterChoice:
    label: str
    why: str  # D30's words


def choose_register_objective(
    candidates: Sequence[ObjectiveCandidate],  # turret order, no scan objective
    *,
    map_objective: str,
    override: str | None,
    well_diameter_um: float | None,  # None: no plate chosen
) -> RegisterChoice: ...
```

`smc/recipes/shape.py`: `ObjectiveRole = Literal["register", "map", "scan"]`; `RecipeFacts` gains
`map_objective: str | None`, `register_why: str = ""` and `map_calibration_problem: str | None = None`
(`register_objective` is the chosen one); `Run` gains, last, `skip_when: Callable[[RecipeFacts], str | None] |
None = None`.

`smc/recipes/plate_to_nis.py`: `version=5`, D31's steps; `ASK_FOCUS_MAP` (version 4's `ASK_FOCUS_REGISTER`, its
`{register}` now `{map}`) replaces `ASK_FOCUS_REGISTER`; `ASK_PLATE_ON` takes `{turns}` (D31);
`NO_RECIPE_OBJECTIVES` names `map_objective and scan_objective`; `_map_pairs` uses the map objective.

`smc/ui/session.py`: `_recipe_facts` builds the candidates (D28) when the stand is connected and not in dry run
(otherwise the override or the map objective, D34) and calls `choose_register_objective`; `_recipe_turn` takes the
`map` role and ends the register turn's line with the `why`; `_recipe_engage` and `_focus_map_problem` read the map
objective; `_scan_calibration_problem` becomes `_objective_calibration_problem(label)`, for the map and the scan;
`_recipe_run` honours `skip_when` before anything else.

#### 28.12.4 Tests

- `tests/unit/test_register_objective.py` (new): each branch of D27 and D30 on candidates built by hand.
- `tests/unit/test_profile_recipe.py` (edit): D29's validation and `map_label`.
- `tests/unit/test_recipe_plate_to_nis.py`, `tests/unit/test_recipe_shape.py`, `tests/unit/test_plate_page_recipe.py`
  (edit): version 5, the sixteen keys, `skip_when`, the facts.
- `tests/test_recipe_demo.py` (edit): the walk on `demo-sample` as it is (no lower objective: version 4's plugins,
  turns and stops), and a walk with `Objective-2` at 2.5 µm and its kept calibration (registered there, mapped and
  scanned at the 10× and the 40×).
- `tests/test_plate_walls_magnification_demo.py` (new): m3 §17.10.3.

**Failure modes**: FM-12, FM-14, FM-118, FM-124, FM-154, FM-207 (no offset is inferred from the registration's Z),
FM-223, FM-236.

#### 28.12.5 What this does not do

- It does not measure, keep or check a calibration at the lower objective by itself (D27), name the 4×'s condenser
  position, or measure the offsets (D35).
- It does not focus at the registration objective or move Z for the walls (m3 §17.9 D2).
- It does not change the 40×'s focus or its first plane (#760, #840).

**Not verified (for the owner)**: at the Ti2-E, once a 4× calibration is kept and its condenser position written:
the registration's time and residual at the 4× against the 10× on the same plate, whether the 4×'s walls are found
at the plane the turn carries from the operator's focus, and the map's fields at the 10× from a plate of the 4×.

### 28.13 The operator's lock, required where the recipe relies on it (#1045)

Fixed by #1045's plan (design session, 2026-12-16), from the Ti2-E visit of 2026-12-09 (docs/hardware/nikon-ti2.md,
*"the plate moved", and it had not*). Amends D12 and D13 (§28.8.2) and D33 (§28.12.2); m2 §12.15 and m3 §27.10
are its two other halves.

#### 28.13.1 What is known (`main` `2e838fb`)

- **The operator went on without a lock.** At *Focus on the cells in B2 at 2-Plan Fluor 10x with Live and the Z
  buttons, lock the autofocus there, then go on* (`ASK_FOCUS_MAP`), the press stamped the answer: `focus-map`'s
  check is `lambda f: None`, and nothing reads the lock at the answer. The registration then recorded `focus_z_um
  = 4251.62`, which `plate-walls` writes only when it finds the autofocus off (m3 §17.9).
- **The map's `Engage` took a first lock from the floor.** With no offset of the operator's to repeat, the offset
  at its floor and PFS off, `engage()` took a first lock (m2 §12.10 D4): Z about 3065, 1.19 mm under the cells, and
  the step said `autofocus engage: autofocus locked`. The plate check then refused three times, naming the plate
  (m3 §27.10). Reproduced on a `FakeCore` stand (m2 §12.15.1).
- **The facts already read the lock.** `RecipeFacts.autofocus_locked` is `StandSession._autofocus_locked()`: one
  `is_locked()` read, `False` with no autofocus or on a failed read. On a stand that declares
  `engage_drives_z_to_offset` that read makes the offset in place a seen one (m2 §12.2 D1): the operator's lock,
  however it was made (the tool's *Lock the autofocus*, the stand's button, NIS-Elements), becomes the offset the
  map's `Engage` may repeat.
- **Measured on the demo** (`Microscope.open(Profile.demo(), dry_run=...)`): in a dry run `engage()` answers `True`
  and `is_locked()` then reads `False`; not in a dry run, `True` and then `True`. A dry run never shows a lock.
- **A refusal before the stamp is already said on the screen that asks**: the tool's `_report_a_refusal` says the
  recipe's line when a press wrote no stamp (the halted stand's refusal, §17.12 D17, D20), and the bench's strip
  says the outcome.
- **The other questions.** `well-plane <well>` (§30.13 D63) is answered under `well-planes`' own lock, at offsets
  it saw locked, and the plugin refuses an answer given with Z moved and the autofocus off (`Z_MOVED_UNLOCKED`,
  D64). `plate-on`, `focus-scan` (no lock, #539), the choice and the marks rely on no lock.

#### 28.13.2 Decisions

- **D85. An `Ask` may refuse its answer.** `Ask` gains `refuse_when: Callable[[RecipeFacts], str | None] | None =
  None` (last field). At a click that answers a question (`pending_ask`), after the halted stand's refusal and
  before the `answered` stamp, `_recipe_steps` reads the facts once and calls it; a text ends the click with
  `Run the recipe: <text>` (`_recipe_end`): **nothing is stamped, nothing moves, and the question stays asked**, so
  the next press answers it again. A document that cannot be read ends the click with its words, as at every
  step. The tool's focus screen says the text (`_report_a_refusal`), and the bench's strip too.
  - Not chosen: *the lock as `focus-map`'s check* (D12's own *Not chosen*): a step restarts from its `GoTo`, and
    `goto-well` switches the autofocus off, so the check would fail at every click. A refusal before the stamp
    leaves the timeline at the question.
  - Not chosen: *a lock read by the tool only, before it calls the recipe*: the bench's *Run the recipe* and a
    second tab would pass by it; the state is read on the server (FM-169).
- **D86. `focus-map` refuses an answer without the operator's lock at the map objective.** `ASK_FOCUS_MAP`'s `Ask`
  takes `refuse_when=_not_locked` (`plate_to_nis.py`), which answers, on the facts, the first that holds:
  1. a dry run: `None` (the demo cannot lock there, measured);
  2. the stand not connected: `NOT_LOCKED` with `why` = `the stand is not connected`;
  3. a stand whose autofocus cannot hold focus (`autofocus_can_engage` `False`: none, or one that holds focus one
     shot at a time): `None`, and `Engage`'s own refusal follows there, as before;
  4. the turret not at the map objective (`map_objective` named): `why` = `the turret reads <label, or no
     objective>, not <map>`;
  5. `autofocus_locked` false: `why` = `the autofocus does not read locked`;
  6. otherwise `None`.

  Each text is `NOT_LOCKED.format(why=..., well=_well(f), map=_map(f))`.

  `NOT_LOCKED: Final = "{why}: lock the autofocus on the cells in {well} at {map}, then go on; smc locks it again
  only where you locked it"`. With the Ti2-E's labels the longest, the turret's, is 195 characters with the
  prefix; it is never stamped, so the timeline's cut (§28.11) does not apply. `RecipeFacts` gains
  `autofocus_can_engage: bool = False`, read with `autofocus_locked` (`Autofocus.can_engage()`, which reads no
  device and never raises; `False` with no autofocus or no stand): it is `False` for a stand that is not
  connected too, which is why item 2 comes before item 3. The timelapse recipe takes the same step object (timelapse §4 D29), so it refuses the same answer. **No other
  question refuses its answer**: `well-planes` guards its own (D64).
- **D87. The map's `Engage` repeats the operator's lock, and takes no first lock.** `_recipe_engage` calls
  `drive.engage_autofocus(stand, first_lock=False)` (m2 §12.15 D27): an offset at or below the floor, seen or not,
  and an offset never seen locked at the map objective are refused before anything is sent. The refusal ends the
  step `failed` in D13's words, unchanged: `autofocus engage: lock the autofocus on the cells in <well> at <map> by
  hand, then press Try again; the stand said: <...>`. With D86 the case of 2026-12-09 cannot recur: the answer
  needs a lock read at the map objective, and the relock refuses anything but an offset seen locked above the
  floor.
- **D88. The recipe's version stays 10.** No step, key or order changes, so a timeline of version 10 continues.
  One whose `focus-map` was answered without a lock before this change meets D87's refusal at the map, whose
  words say what to do.

#### 28.13.3 Interface

- `recipes/shape.py`: `Ask.refuse_when` (D85); `RecipeFacts.autofocus_can_engage: bool = False` (D86).
- `recipes/plate_to_nis.py`: `NOT_LOCKED` (exported), `_not_locked(facts) -> str | None`, and `refuse_when` on
  `focus-map`'s `Ask`.
- `ui/session.py`: the refusal in `_recipe_steps` (D85); `autofocus_can_engage` in `_recipe_facts`;
  `first_lock=False` in `_recipe_engage` (D87).
- `smc.hardware` and `drive.py`: m2 §12.15.3. `plate_check` and `scan`: m3 §27.10.
- No change to the tool's screens: the refusal is said where a refused press already is.

#### 28.13.4 Tests

Named in #1045's plan: the refusal on pure facts (`test_recipe_plate_to_nis.py`, `test_recipe_plate_to_timelapse.py`),
the click that writes no stamp and moves nothing (`test_plate_page_recipe.py`), the screen that says it
(`test_tool_page.py`), and the relock on a `FakeCore` stand with the Ti2-E's keys, Z 4251.62 and the offset at 0,
which leaves Z where it is (`test_plate_page_recipe.py`), where today's code drops it to the floor's plane.

**Failure modes**: FM-12, FM-19, FM-64, FM-98, FM-118, FM-155, FM-169, FM-223, FM-353 (the question stops while
its answer can still be undone).

**Not verified (for the owner)**: at the Ti2-E, the operator's tool at the focus question without a lock (the
refusal, then *Lock the autofocus* and *go on*), and the map's relock after it.

## 29. The stand session out of the page's controller (#780)

Fixed by #780's plan (design session, 2026-12-04). ADR-0012 (*One process, one stand session*) takes the
stand out of `PlatePage`: one framework-free object holds the facade between Connect and Disconnect, runs
one activity at a time, and owns STOP, Live and its frames, the run document, and the plugin runs, chains
and recipe. The bench's controller is built on it, and so are the operator's tool (#781, #782) and a
notebook that drives a stand (#632). The extraction **changes no behaviour of the bench**: its tests pass
with their assertions as they are, and `/ui-check`'s PNGs read as `main`'s. This section fixes where the
session lives, what it holds and what the page keeps, the hooks through which a page lends a run what only
the page knows, the session's interface, and what a test may change.

### 29.1 What is known (2026-12-04, planning #780)

On `main` `4f2defb` (#772 merged). The counts come from AST scans of `src/`, `scripts/` and `tests/`. The
demo stand was measured with the main `.venv` on the worktree's `src`.

- **The controller**: `smc/ui/controller.py` is 9 269 lines. `PlatePage` has 206 methods, 17 properties
  and 68 attributes. `_setup` makes all of them, and both constructors call it.
- **Who holds a page**: in production, `smc/cli.py` builds one page per `smc ui` process
  (`PlatePage.closed(profile, path, dry_run=)`). It then calls `close()` and `release(exc)`, and reads
  `close_lines` and `close_ended`. `plate_page.serve` builds one `PlatePageView` per browser session over
  that page, and reads 75 of its public members. No module outside `controller.py` reads a private member
  of a page.
- **`PageStatus`** holds the stand and the activity only (26 fields). The view's state (plate,
  selection, captures, orientation, preset) is read from the page's attributes.
- **The seam is narrow.** The code that holds the stand reads view state only here:
  - `_prepare`: the plate gate; the refusals of `plate-walls`, `timing`, `objective-offsets` and
    `plate-registration`; the choice of a `scan-plan`'s calibration.
  - `_run_plugin_once`: the orientation before a `plate-orientation`, and the plate's follow-up after a
    `plate` provider (`_follow_plate`, which renames the captures).
  - `_turn_body`: the page's registered plate, for the turn's ceiling.
  - `jog_xy`: the wells' geometry, and whether the map places the plate, read at the click.
  - `_recipe_facts` (plate, orientation, selection, the corners) and `_recipe_goto` (`_goto_params`).
  - `_layered_pairs`: the profile's suggestions.
  - Every click reads the preset.

  The drive's answer (`_goto`, `_goto_answer`) is written by both sides; `_work` writes it at the end of a
  `goto-well`.
- **One lock** (`_lock`) guards the activity's state and part of the view's (`_preset`, `_map_cells`,
  `_offsets_written`, the drive's answer).
- **The tests**:
  - A page is built at 160 places in 62 files, with no shared factory.
  - 58 private members of a page are reached in 27 files: 184 uses (63 reads, 44 calls, 43 patches,
    18 writes, 16 references kept to wrap).
  - About twenty names of the module `smc.ui.controller` are patched: `time` 11 times (a fake clock),
    the four waits (`_CLOSE_WAIT_S`, `_READS_WAIT_S`, `_RELEASE_WAIT_S`, `_STAND_READ_LATE_S`) 18 times,
    then `run_plugin`, `datetime`, `LiveCells`, `_read_calibration` and others.
  - `tests/test_cli_ui.py` subclasses the page: `_SpyPage` overrides `_setup`, `stop` and `close`;
    `Interrupted` overrides `stop` and `join`; `LateCtrlC` overrides `close`. It also replaces
    `PlatePage.release` at class level, and that replacement assigns `close_lines` and `close_ended`.
  - `tests/conftest.py` joins every thread named `smc-stand-read`.
  - `caplog` listens on the logger `smc.ui`, never on `smc.ui.controller`.
- **The demo stand** is a test bed for the session without a plate:
  - A page made with `closed(Profile.demo(), ...)` connects in 0.04 s (`connect: demo connected, 13
    devices`).
  - A snap is 512 × 512 `uint16`.
  - `stage-report` runs in under 0.1 s (`Stage report done in 0.0 s`).
- **No Panel**: `smc.ui.guide` and `smc.ui.frames` import none. `test_the_controller_imports_without_panel`
  imports the controller, which imports both, with `panel` and `bokeh` barred.

### 29.2 Decisions

- **D1. The session is `smc.ui.session.StandSession`**, framework-free.
  - **What it imports**: no Panel and no Bokeh. Of `smc.ui`, only `smc.ui.guide`, `smc.ui.frames` and the
    pure drawing models (`plate_drawing`, `scan_drawing`); never `smc.ui.controller`,
    `smc.ui.plate_page`, `smc.ui.image_view` or `smc.ui.plate_map`.
  - **Why in `smc.ui`**: its words are `smc.ui.guide`'s and its frame is `smc.ui.frames`'. A package
    beside `smc.ui` would import upwards. A notebook imports it as it imports `smc.ui.image_view`.
  - `PlatePage` keeps its name and module (§0).
- **D2. What the session holds and what the page keeps.**
  - **The session holds**:
    - the stand: the facade between Connect and Disconnect, its opener, the profile and the dry run;
    - the run document's path, the registry and the profile's checked suggestions;
    - the activity: the one activity and its worker, STOP, the outcome, the progress and the clock;
    - what each tool's latest activity left (`_reported`, `_stopped_activity`, `_attempts`), and the
      chain's and the recipe's lines;
    - the stand's reads for the status, Live and its frames, the drive actions and the drive's answer;
    - the counting scan's worker, and the focus map the session keeps;
    - `close_lines` and `close_ended`.
  - **The page keeps**:
    - the plate and whether it was chosen, the orientation, the selection and `current`;
    - the captures (`refs`, `walls` and their objectives), and the preset loaded;
    - its caches (geometry, names, the map's cells, the tools' and the algorithms' forms) and the offsets
      block's state;
    - every method that reads them.
  - **The rule for any other member**: what reads only the stand, the run document, the registry, the
    profile or the activity's state goes to the session; what reads view state stays with the page.
  - **A pure helper that both use** (the card's assumed lines, `_read_calibration`, `_one_line`, ...) lives
    in the session module, and `controller.py` imports it.
- **D3. A page gives each activity what only the page knows, through `PageHooks`.**
  - It is passed with the call (`page=`). The session never keeps it after the activity ends.
  - It goes with each call, not once per session, because two pages (the bench and the tool, ADR-0012)
    start activities on one session, each with its own plate and wells.
  - There are six hooks, one per seam of 29.1 (29.3).
  - `NO_PAGE` is a page with no plate: it refuses nothing and follows nothing, and its registered plate is
    the run document's.
  - The bench's hooks are `_BenchHooks`, a small class in `controller.py`. It calls the page's private
    methods at call time, so that a test that patches one of them on the page still reaches the run.
- **D4. One lock each.**
  - The session's `_lock` guards the session's state, under today's rules: it is never held across a
    device call, a run or a write, and `stop()` takes none (FM-70).
  - The page gets a `_lock` of its own for its view state.
  - The session never calls a hook while it holds its lock. The page never holds its lock across a call
    into the session. So the two locks are never taken in opposite orders, and cannot deadlock.
  - `choose_plate` and `_note_plate_attempt` write view state and the drive's answer under one lock today.
    Each becomes the page's own section, then a call to `say_goto` (29.3). A tab may draw once between the
    two sections, as it may between two ticks.
- **D5. The page delegates to the session and keeps its interface.**
  - Every public member of `PlatePage` keeps its name, its signature and its behaviour. Those whose state
    moved delegate to `self.session`.
  - The page's own code calls the page's public members where they exist (`self.objective_labels()`,
    `self.run(...)`, `self.preset`), as today. A test that replaces one of them on the page then still
    reaches its callers on the page.
  - For the rest, the page calls the session's public members only: no `session._x` in `controller.py`
    or `plate_page.py`.
  - A private member that moved leaves **no alias** on the page. A test that patches the old name then
    fails with `AttributeError` (`monkeypatch.setattr` raises on a missing attribute), instead of
    patching nothing.
  - `close_lines` and `close_ended` are properties with setters that read and write the session's values:
    the replaced `release` of `test_cli_ui.py` assigns them on the page.
  - `_setup` keeps its signature (`_SpyPage` overrides it). It builds the session, then the view
    (`_attach`).
  - `PlatePage.session` is the session. `PlatePage.over(session)` builds a page over a session made
    elsewhere: the server of #782, and the test of two pages.
- **D6. Names and the module's namespace.**
  - The moved types keep their names (`RunClock`, `ChainEnd`, `ChainStatus`, `LiveCount`, `RecipeLine`,
    `LoadedPreset`, `PlanCalibration`, `ScanEnd`, `CheckItem`). The one exception is `PageStatus`, named
    `StandStatus` in the session; `smc.ui.controller` keeps `PageStatus = StandStatus`.
  - `smc.ui.controller` re-exports every moved **type and public function** that its `__all__` names or
    that `plate_page.py` and `guide.py` import. Those two modules and the tests' imports then do not change.
  - It re-exports **no moved constant and no moved private name**. `controller_module.LIVE_PERIOD_S` then
    raises, and a test that patched it is re-pointed instead of patching nothing.
  - `__all__` loses the constants that moved (`LIVE_FINISH_TIMEOUT_S`, `LIVE_PERIOD_S`,
    `JOG_WALL_MARGIN_UM`). `plate_page.py`'s one change is to read `LIVE_FINISH_TIMEOUT_S` from
    `smc.ui.session`.
  - A module name that a test patches (`time`, the waits, `run_plugin`, ...) is patched where the code
    that reads it now lives.
- **D7. Nothing the operator or the log reads changes.**
  - Every text stays as it is, the session's refusals included (`the page is closed`, `<name> is
    running`, `NOT_CONNECTED`). The tool's words are #782's.
  - The worker threads keep their names (`smc-ui-<activity>`, `smc-stand-read`).
  - The session logs to `smc.ui.session`. That is under the logger `smc.ui`, which `smc ui` raises to
    INFO (`_log_ui_at_info`) and the tests' `caplog` listens on.
  - `smc ui` still builds `PlatePage.closed(...)` and calls `close()` and `release()` on it. The server of
    the two pages is #782's.
- **D8. What "unchanged" means for the bench's tests.**
  - No assertion, expected value, scenario or stand of a test changes.
  - A test may change in two ways only:
    - **(a) a moved name**: the path or the name of a member, or of a module name, that moved
      (`page._lock` → `page.session._lock`; `page._document()` → `page.session.document()`;
      `monkeypatch.setattr(controller_module, "time", ...)` → `monkeypatch.setattr(session_module,
      "time", ...)`);
    - **(b) a moved spy**: a spy on a page method whose caller moved into the session (`Interrupted.join`
      and `_SpyPage.stop`, which `close()` called on the page) moves to the session's method of the same
      name, with its assertion as it is.
  - The PR lists every test file it edits, with the kind of edit, (a) or (b). Any other edit of an
    existing test is a `## Plan deviation`.
  - `/ui-check`'s seventeen states are read against `main`'s.

### 29.3 Interface

`smc/ui/session.py`:

```python
@dataclass(frozen=True, slots=True)
class RecipeView:
    """What the recipe's facts take from the page that runs it (m5 §28.3)."""

    plate: str | None  # the page's plate once chosen, else None
    orientation: PlateOrientation
    wells: tuple[str, ...]  # the page's selection, in click order
    reachable_corners: tuple[str, ...]


class PageHooks(Protocol):
    def refusal(self, plugin: str, params: Sequence[str]) -> str | None: ...

    def plan_calibration(
        self, doc: RunDocument, parsed: ScanPlanParams
    ) -> PlanCalibration: ...

    def follow(self, plugin: str) -> Callable[[StageRecord], str]: ...

    def registered_plate(self, doc: RunDocument) -> PlateResult | None: ...

    def recipe_view(self, doc: RunDocument) -> RecipeView | None: ...

    def goto_params(self, well: str, side: str) -> tuple[str, list[str], str, bool]: ...


NO_PAGE: Final[PageHooks]
```

| Hook | Called | The bench (`_BenchHooks`) | `NO_PAGE` |
|---|---|---|---|
| `refusal` | by `_prepare`, after the stand's and the halt's checks, before the kept focus map and the parameters | the page's refusals as today and in today's order: the plate not chosen (`_needs_plate`), `_walls_refusal`, `_timing_refusal`, `_offsets_refusal`, `_registration_objective_refusal`; the whole outcome line, as `_prepare` writes it today | `None` |
| `plan_calibration` | by `_prepare`, for `scan-plan` into the session's own document, once the parameters parse | `_plan_calibration_for(doc, parsed)` | `PlanCalibration()`: the plan runs with the parameters it was given |
| `follow` | on the worker, before a run into the session's own document (`doc_path` `None`); what it returns is called after a `done` record | it reads the orientation before a `plate-orientation`; after a record that provides `plate`, it calls `_follow_plate`; its text is the outcome's tail, as today | a follow-up that returns `""` |
| `registered_plate` | by a turn (`objective()`, the recipe's `Turn`), for `turn_ceiling` | `_registered_plate(doc)` | the usable `plate` slot as `PlateResult`, whatever plate it names |
| `recipe_view` | by the recipe's facts, on the worker, with the document they read | `_registered_plate(doc)`, then the plate if chosen, `orientation`, `selection`, `suggested_centres()` (`()` on `ValueError`) | `None`: no plate, no wells, no corners, the profile's usual orientation |
| `goto_params` | by the recipe's `GoTo` | `_goto_params(well, side)` | raises `ValueError("no page places the plate")` |

```python
class StandSession:
    def __init__(
        self,
        microscope: Microscope,
        run_doc: Path,
        *,
        opener: Callable[[], Microscope] | None = None,
        entry_points: Iterable[EntryPoint] | None = None,
    ) -> None: ...

    @classmethod
    def closed(
        cls,
        profile: Profile,
        run_doc: Path,
        *,
        dry_run: bool = False,
        opener: Callable[[], Microscope] | None = None,
        entry_points: Iterable[EntryPoint] | None = None,
    ) -> StandSession: ...
```

The two constructors are the page's, with its parameters and its defaults (`opener` is
`Microscope.open(profile, dry_run=)`, looked up at Connect). The public members below keep today's
`PlatePage` behaviour and docstring, unless the entry says otherwise:

- **The stand and the run**:
  - read: `profile`, `dry_run`, `run_doc` (absolute), `connected`, `closed` (whether `close()` ran),
    `running` (the activity's name or `None`, read without the lock, as `_refuse_if_busy` reads it),
    `activities_ended`, `close_lines`, `close_ended`;
  - calls: `connect()`, `disconnect()`, `close()`, `release(unwinding=None)`,
    `join(timeout_s=None) -> bool`.
- **STOP and the strip**: `stop()`, `resume()`, `status() -> StandStatus`, `clear_outcome()`,
  `say(outcome: str)` (today's `_set_outcome`), `refuse_if_busy()`, `refuse_if_moving()`.
- **Live, the drive and the stand's reads**:
  - `live(on)`, `is_live`, `snap()`, `frame() -> Frame | None`;
  - `jog_xy(dx_um, dy_um, *, wells: Sequence[WellGeometry] = (), placed: bool = False)`: the page passes
    the values its `jog_xy` reads at the click today;
  - `jog_z(dz_um)`, `objective(label, *, confirm, page=NO_PAGE)`, `autofocus(on)`, `light(on)`;
  - `lacks(capability)`, `light_lacks()`, `objective_labels()`, `jog_limits_um()`;
  - `reading()`: the context manager of a read that a Disconnect waits for, yielding the facade or `None`;
  - `turret_reading()`, `turret_label()`, `halted()`.
- **The runs**:
  - `run(plugin, params, *, resume=False, afresh=False, count_cells=None, preset: LoadedPreset | None =
    None, page=NO_PAGE)`;
  - `run_chain(plugins, params, *, label=RUN_ALL_LABEL, preset=None, page=NO_PAGE)`;
  - `run_recipe(recipe=PLATE_TO_NIS, *, preset=None, page=NO_PAGE)`;
  - `calibrate_into(path, expected, pairs, *, preset=None, page=NO_PAGE)`: today's `_calibrate_into`.
  - `preset` is what the page read at the click (`PlatePage.preset`), as today. The refusals are today's,
    `RuntimeError` included.
- **The run document and the registry**: `document() -> tuple[RunDocument, str | None]`,
  `registry() -> Registry`, `unusable(doc, slot, reader=None)`, `slot(doc, slot, model, problems)`,
  `checklist(doc)`, `scan_end(doc) -> ScanEnd | None`, `checkpoint_feeders(doc, *, running=())`,
  `end_word(stage, status, doc)`, `suggested`, `suggest_problems`, `calibrations_folder`,
  `focus_map_path`, `kept_focus_map()`, `live_cells_since(...)`, `drop_another_scans_worker(doc)`.
- **The drive's answer**:
  - `goto_answer -> GotoAnswer | None`.
  - `say_goto(text: str, answer: GotoAnswer | None) -> int` replaces the drive's line and the row's answer
    together, under the lock. It returns `activities_ended` read in the same section: what `goto()`
    compares after its `run`.
  - `settle_goto(ended: int, well: str, estimated: bool, going: str) -> None` is `goto()`'s section after
    its `run`. When no activity runs and none has ended since `ended`, the run was refused before a
    thread started, and its outcome is the answer.

The bench may need a member that this list does not name. It is then added to the session, public, and
named in the PR's Report; it is the bench's, not part of the interface the tool and a notebook are
promised. `controller.py` and `plate_page.py` never read a private member of the session.

`smc/ui/controller.py`:

- `PlatePage.__init__` and `closed` are unchanged.
- `_setup(microscope, profile, dry_run, run_doc, *, opener, entry_points)` builds the `StandSession` (from
  `microscope` when one is given, else with `closed`), then calls `_attach(session)`. `_attach` makes the
  page's `_lock`, `_hooks = _BenchHooks(self)`, and today's view state from the document.
- `over(cls, session: StandSession) -> PlatePage` and the `session` property are new.
- Each delegated member passes `page=self._hooks` and `preset=self.preset` where the session takes them.
- `PageStatus = StandStatus`.

### 29.4 Tests

- `tests/unit/test_stand_session.py` uses FakeCore through `fake_microscope`, and stub plugins by
  `entry_points` (as `test_plate_page_run_chain.py` does). It imports nothing of `smc.ui.controller`. It
  proves:
  - the session imports with `panel` and `bokeh` barred, and loads neither `smc.ui.controller` nor
    `smc.ui.plate_page` (in a subprocess, as `test_the_controller_imports_without_panel` does);
  - a second activity is refused while one goes;
  - STOP during a run ends it, and the status says so;
  - STOP between two tools of a chain starts no second tool;
  - Live hands frames, and a jog runs between two of them;
  - a run writes its record into the run document;
  - with `NO_PAGE`, the session does not refuse a tool that the bench gates on the plate;
  - a hook's refusal is the outcome, and nothing is written;
  - a hook's follow-up is the outcome's tail of a `done` run, and is not called for a `failed` one;
  - the recipe runs on the session, with the test's own page (a plate and wells), to its first ask, and
    `status().recipe` says it is asking.
- `tests/unit/test_plate_page_over_session.py` builds two pages over one session (`PlatePage.over`):
  - a run on one makes the other refuse (`<name> is running`);
  - STOP on the second ends the run the first started;
  - both read one `activities_ended`, and each keeps its own selection;
  - a page holds no attribute that the session holds (`vars(page)` against the names of the session's
    state).
- `tests/test_stand_session_demo.py` runs on `demo_microscope`'s stand, opened by the session's opener:
  Connect, a snap of the camera's size, Live with a Z jog between two frames, `stage-report` run into the
  run document, and Disconnect. Then a chain of `stage-report` and a slow stub, ended by STOP in the stub.
- Every existing test passes, changed only as D8 allows.

### 29.5 Docs

- `docs/architecture.md`: the `ui/` line names `session.py`, which holds the stand between Connect and
  Disconnect, imports no Panel, and is what the bench and the tool are built on.
- The docstring of `smc/ui/__init__.py` names the module.
- `docs/design/failure-modes.md` gains the entry of a patch of a name in the module the code moved out of
  (29.6).

### 29.6 Failure modes

- FM-70: the stop path takes no lock, and no hook is called under one.
- FM-71 and FM-83: `close()` and `join()` work as today.
- FM-92: no hook, closure or frame listener keeps the facade.
- FM-98: no exception is kept.
- FM-146: the session belongs to the server, never to a tab.
- FM-151: there is one session, and every tab and both pages see one state.
- FM-169 and FM-172: the refusals stay where they are.
- FM-43: every test that the extraction re-points can still fail.
- **New**: a test patches a name in the module that the code moved out of. The old module still binds the
  name, but the moved code reads its own binding, so the test passes, or fails for another reason. Every
  `monkeypatch.setattr(controller_module, …)` is therefore either re-pointed or shown to reach the code
  under test.

### 29.7 `/ui-check`

No state changes. The PNGs taken on the branch are read against `main`'s, state by state.

### 29.8 What this does not do

- It serves no second route and no tool: `/` and `/bench` are #782's. `smc ui` builds the bench as today.
- It moves none of the page's tool-specific logic into the session. The calibrations' and the offsets'
  blocks, the captures, `goto()`'s checks and the choice of a plan's calibration stay the bench's, and
  the session reaches them through hooks.
- It changes no text, no plugin and no run document.
- It does not decide how the tool follows a plate that another page turned (#782; §30 D2: the tool and the bench
  share one page model).
- It does not change how `run_recipe` behaves; #800's fixes come after it, in the session.

## 30. The operator's tool at `/` (#782)

Fixed by #782's plan (design session with the owner, 2026-12-08). ADR-0012 gives the operator one page with one
path: the recipe's steps in order, each asking one thing, from the plate on the stage to the list for NIS, with
the bench beside it in the same process. After Ti2-E session 8 the owner asked for **the smallest tool first**:
"a simple page dedicated to this procedure, scan and NIS export, so that users can start without my help, and
what they use works every time; then we make it more and more complex" (#836, translated). This section fixes
the framework, the server of the two routes, the tool's screens and their one button, what the bench loses, the
next plate (#858) and the tool's `/ui-check` states (#859). The stitched wells, the cells by class, the route's
controls and *Back* come after the tool has served at a stand.

### 30.1 What is known (2026-12-08, planning #782)

On `main` `59e3d35`, read in the code and measured with the main `.venv` (Panel 1.10.0, Bokeh 3.10.1).

- **The spike (#781, merged as #824)** built the plate and registration screens in Panel and in NiceGUI 4.1.0
  over `PlatePage.over(StandSession)`. Live: 9.7 frames per s and 17 % process CPU in Panel, 9.8 and 22 % in
  NiceGUI. Panel reuses `PlateMap` and `ImageView` (double-click framing, *Whole plate*, zoom, scale bar) and
  adds nothing over `smc[ui]`; NiceGUI rewrote the map and the image in 123 lines without those, adds 38
  distributions and needs Python 3.11 or later. Composing a screen took about as many lines in both
  (`ToolView` 145 and 137). NiceGUI looked cleaner unstyled; Panel's look came from the spike's choices
  (`pn.pane.Str` text, the bench's map with its toolbar and empty colour bar).
- **Two routes in one Panel server**, measured: `pn.serve({"": a, "bench": b}, address="localhost",
  threaded=True, ...)` answers 200 at `/` and at `/bench`, each with its own Bokeh document. Mounting the
  Panel bench beside a NiceGUI server in one process was not measured by the spike.
- **Two page models over one session**, measured: with `bench, tool = PlatePage.over(s), PlatePage.over(s)`,
  `tool.choose_plate(...)` cleared the drive answer that the bench had said (`say_goto("", None)` in
  `choose_plate`), and the two pages held two plates (`96-well` and `384-well`). The review of #810 found the
  same, and that a turn renames the captures of the page that started it only (`_BenchHooks.follow`).
- **The server**: `plate_page.serve(page, *, port)` calls `pn.serve({"": lambda: build(page)}, ...,
  extra_patterns=[(r"/run-files/(.*)", RunFileHandler, {"page": page})])` and prints `serving the plate page
  on http://localhost:{port}/ — Ctrl-C stops it`. `scripts/dev/ui_snap.py` waits for the substring
  `serving the plate page` (`SERVING_LINE`) and opens `http://localhost:{port}/` (its line 2080);
  `tests/unit/test_plate_page_ctrl_c.py` pulls a session from `/`.
- **The bench's temporary button** (§28 D11): `PlatePageView.recipe_button` and `recipe_text`
  (`plate_page.py` near 1310), `on_run_recipe`, and `_draw_recipe`, which disables the button while anything
  runs and draws `status().recipe.text`. Only `tests/unit/test_plate_page_recipe_view.py` touches the widgets.
- **The asks' words**: `ASK_FOCUS_REGISTER`, `ASK_FOCUS_SCAN` and `ASK_FOCUS_LEFT_OUT` end with "end Live,
  then press Run the recipe"; once the bench's button is gone, no button of that name exists.
- **Live is an activity** named `live`: a recipe's click is refused while it goes (§5.2), and its end is not
  immediate (`LIVE_FINISH_TIMEOUT_S` is 120 s, the bound of a Live that will not end).
- **One run document per process**: `smc ui --run-doc` is required, and the service note changes it with
  `nssm set` and a restart. The recipe resumes from the document's timeline, so a finished document runs
  nothing (`done: <file>; a new plate needs a new run document`).
- **A dry run** ends the recipe after `map` (`PLATE_TO_NIS.dry_run_ends_after`), with a line that says why.
- **Where the recipe stands** is pure: `next_position(recipe, timeline)` and `pending_ask(recipe, timeline)`
  (`smc.recipes.shape`); a step's end is a `RecipeEvent` with `kind="ended"`, `action=None` and its `how`.

### 30.2 Decisions

- **D1. Panel** (the owner, 2026-12-08, from #781's Report). One framework, no new dependency, the bench's
  map and image reused; the tool's look is its own (D9). ADR-0006's *Technology* is unchanged. The tool's view
  is `smc.ui.tool_page`, and its pure part, tested without Panel, is `smc.ui.tool`. `spikes/tool/` and its
  per-file-ignores line in `pyproject.toml` are deleted by #782.
- **D2. One page model for both routes** (the owner, 2026-12-08). The tool at `/` and the bench at `/bench`
  are two views of **the same `PlatePage`**: one plate, one selection, one orientation, one set of captures and
  one preset. The bench opened after a failure on the tool shows the tool's plate and wells, over the same run
  document, so the expert rescues without clicking anything again; an expert's clicks at the bench change
  what the tool's next press reads, which is what the bench is for. This replaces, for the tool, §29 D3's "each
  with its own plate and wells"; `PageHooks` stays a per-call argument for a notebook (#632). Because one model
  is served, the review notes of #810 on two models (a turn followed by the other page, the drive line cleared
  by the other page) do not arise. They are decided when a second model is served over one session, and so are
  `NO_PAGE`'s orientation, the session's `the page is closed` and a raising `follow` hook (#632's).
- **D3. The server keeps its signature.** `serve(page, *, port)` serves `{"": tool_page.build(page),
  "bench": build(page)}` and `/run-files/` as today. It imports `smc.ui.tool_page` inside the function, as the
  CLI imports `smc.ui.plate_page`, because `tool_page` imports `plate_page`. It prints `serving the plate page
  on http://localhost:{port}/bench and the operator's tool on http://localhost:{port}/ — Ctrl-C stops it`:
  the substring that `ui_snap.py` waits for is kept. `smc ui`, its options and its shutdown are unchanged.
- **D4. Five screens, chosen from where the recipe stands**, by the pure `tool_state` (30.3), in this order:
  1. `going`: the recipe runs (`status().running == "Run the recipe"`, the activity's name `RUN_THE_RECIPE`).
  2. `done`: `next_position` is `None`, or in a dry run the step `dry_run_ends_after` has ended `done`.
  3. `ended`: the next step's last step event (`action=None`) is an `ended` whose `how` is not `done`, or
     it is a `started` and nothing runs (a process that ended in the middle of the step), and there is no
     pending ask.
  4. `plate`: the next step is `stand` or `plate-on`.
  5. `focus`: a pending ask other than `plate-on` (`focus-register`, `focus-scan`, `focus-well`).

  Any other position is `ended`: a step after an ask that did not start yet happens only between a click and
  the worker's first stamp, and then `going` holds. The tool never offers a step that is not next (ADR-0012,
  skip not); *Back* is not in this version (the owner, 2026-12-08). What each screen shows:

  | Screen | Shows |
  |---|---|
  | `plate` | the ask (or, stand closed, one line `Connect the stand to begin`); the plate (`Select` of `useq`'s registry, the page's plate first); the map, large, a tap toggles a well; the wells line; *Clear the wells*; the button |
  | `focus` | two halves (§30.8, #888). Left: the ask; the button; the line that says how to see single pixels; the whole plate with the stage's cross; the zoom on the well the stage is over. Right: the live frame, as high as the window allows (`ImageView`, its box `calc(100vh - 170px)`, at least 360 px), with *Enlarge*; under it *Live*, *End Live*; *Z +10*, *Z +1*, *Z -1*, *Z -10*; *Lock the autofocus* at `focus-map` only (its ask names the lock) |
  | `going` | two halves (§30.8, #888). Left: the recipe's line (`status().recipe.text`); the progress line; the whole plate with the cross; the zoom on the well the stage is over, the fields marked as the scan images them. Right: the frames as the stand takes them, with *Enlarge*; no Z row, no button (STOP is the header's) |
  | `ended` | the step's title; the outcome (`status().outcome`, the action's own words, which name the next action); the button; the link *Open the bench* to `/bench`, in a new tab |
  | `done` | the recipe's done line; the NIS file as a `/run-files/` link when it lies in the run folder (`files_html`'s rule); #858 adds *Start a new plate* |

- **D5. One button, its label from the screen**: the stand closed: `Connect the stand`; `plate`: `The plate
  is on: go on`; `focus`: `In focus: go on`; `ended`: `Try again`; `going` and `done`: no button. Every press
  is `page.run_recipe()`: the recipe's own `Connect` connects, an answer is stamped at the press (§28 D7), and
  `Try again` resumes the step from its first action that is not an `Ask` (§28 D6), a scan from its checkpoint.
  Another activity running disables it with the line `<name> is running`, except Live on `focus` (D6). The
  handler reads the state again on the server before it acts (FM-169).
- **D6. The tool ends Live for the operator.** A press on `focus` while Live goes calls `page.live(False)`,
  shows `Ending Live, then going on`, and the view runs the recipe at the first tick at which
  `status().running` is `None`, once (a second press while it waits does nothing more). The asks lose "end
  Live, then" and say "then go on" for "then press Run the recipe" (`ASK_FOCUS_REGISTER`, `ASK_FOCUS_SCAN`,
  `ASK_FOCUS_LEFT_OUT`); the recipe's version is unchanged (the steps and actions are).
- **D7. The bench loses its button and keeps the line.** `recipe_button`, `on_run_recipe` and the button's half
  of `_draw_recipe` go; `recipe_text` stays in the bench's header, where the expert sees where the tool's recipe
  stands. `RUN_THE_RECIPE` stays: it is the activity's name and the strip's prefix. `docs/ui/plate-page.md`'s
  *Run the recipe* section says the recipe runs from the tool at `/`.
- **D8. The tool's header**, always on screen (ADR-0006 principle 4): the strip (`plate_page.status_line`),
  STOP, and a link `Bench (experts)` to `/bench` in a new tab. The strip and STOP are the bench's: STOP is
  `page.stop()`.
- **D9. The tool's look**: text in `pn.pane.Markdown` (the page's font), never `pn.pane.Str`; the one button
  `button_type="primary"` and wide; the map without Bokeh's toolbar and colour bar, through a new
  `PlateMap(..., tools_visible=False)` (the bench's default `True` changes nothing of the bench). The frame keeps
  its title, scale bar and zoom: they serve the focus. #888 takes the axes off the tool's maps too (§30.8 D19).
- **D10. The next plate (#858).** `next_run_doc(current, today)` names `<runs>/plate-<YYYY-MM-DD>-<n>/run.json`,
  where `<runs>` is the folder of `current`, or its parent when `current`'s folder is itself a `plate-...`
  folder, and `<n>` the smallest from 1 whose folder does not exist. `StandSession.new_run(run_doc)` switches
  the session to it with the stand still connected and the activity's per-document state cleared, and is
  refused while an activity runs or when the path exists. `PlatePage.new_plate()` calls it, then re-reads its
  view state from the new document as `_attach` does, keeping the plate and the declared orientation (§16 D4:
  the next plate is likely put down the way the last one was). The done screen gets *Start a new plate*; the
  session's done line says `start a new plate on the operator's tool` for `a new plate needs a new run
  document`. #858's plan fixes the rest (what "per-document state" lists, `/run-files/` read at request time).
- **D11. `/ui-check`.** #782 re-points the bench's seventeen states to `/bench` (`ui_snap.py`'s URL, the
  skill's Chrome note). The tool's states are #859's: `tool-closed`, `tool-wells` (B5 and C5 clicked),
  `tool-focus` (Live on at `focus-register`) and `tool-dry-end` (the dry run's end after `map`) at 1280 × 800,
  and `tool-closed-short` at 1280 × 620. #888 adds two before them, `tool-focus-enlarged` and
  `tool-going-scan`, on a server that is not in dry run (§30.8 D22). The states are `ui_snap.STATE_NAMES`; this
  record does not repeat their count (it drifted: nineteen when #888 was built, twenty-five once #859, #909 and
  #911 had added theirs, §30.9 D27).
- **D12. The stand's failures of session 8 do not hold the build** (the owner, 2026-12-08). #838, #839, #840
  and #829 live in the plugins, the hardware layer and the recipe; the page is built and tested on the demo
  stand now. The tool's first walk at the Ti2-E (#733's second round) waits for those the owner decides to
  fix; one left unfixed stays an ask that the operator does by hand, in the ask's words.

### 30.3 Interface

`smc/ui/tool.py` (pure: no Panel, no Bokeh; imports `smc.recipes.shape`, `smc.run.document` and
`smc.ui.guide`'s `RUN_THE_RECIPE`, the activity's name):

```python
ToolScreen = Literal["plate", "focus", "going", "ended", "done"]

LABEL_CONNECT: Final = "Connect the stand"
LABEL_PLATE_ON: Final = "The plate is on: go on"
LABEL_FOCUSED: Final = "In focus: go on"
LABEL_TRY_AGAIN: Final = "Try again"
ENDING_LIVE: Final = "Ending Live, then going on"
CONNECT_FIRST: Final = "Connect the stand to begin"
BENCH_LINK: Final = "Bench (experts)"
OPEN_THE_BENCH: Final = "Open the bench"


@dataclass(frozen=True, slots=True)
class ToolState:
    screen: ToolScreen
    step: str | None  # the next step's key; None when done
    ask: str | None  # the pending ask's key, else None
    label: str | None  # the one button's label; None: no button
    blocked: str = ""  # why the button is disabled now; "" when it is not


def tool_state(
    recipe: Recipe,
    timeline: RecipeTimeline | None,
    *,
    connected: bool,
    dry_run: bool,
    running: str | None,  # status().running
) -> ToolState: ...
```

`blocked` is `f"{running} is running"` when an activity other than the recipe runs, and `""` for `live` on
`focus` (D6). `tool_state` reads only its arguments; the view reads the timeline from `page.session.document()`.

`smc/ui/tool_page.py` (Panel; imports `smc.ui.plate_page` for `status_line`, `TICK_MS` and `FRAME_TICK_MS`,
`smc.ui.plate_map` and `smc.ui.image_view`):

```python
class ToolView:
    """One browser session's view of the operator's tool over the server's one page (D2)."""

    layout: pn.viewable.Viewable

    def __init__(self, page: PlatePage) -> None: ...

    # TICK_MS: the header, the screen, the button, the lines, the cross; the press held for Live (D6)
    def tick(self) -> None: ...

    # FRAME_TICK_MS: the live frame on `focus`
    def frame_tick(self) -> None: ...

    def on_button(self) -> None: ...

    # the large map: toggles the well under the tap
    def on_tap(self, event: Any) -> None: ...


# one ToolView and two periodic callbacks, as plate_page.build
def build(page: PlatePage) -> pn.viewable.Viewable: ...
```

`smc/ui/plate_map.py`: `PlateMap.__init__(self, *, height_px: int = 360, title_visible: bool = True,
tools_visible: bool = True)`; `False` sets the figure's `toolbar_location` to `None` and hides the colour bar.

`smc/ui/plate_page.py`: `serve(page, *, port)` as D3; `PlatePageView` without `recipe_button` and
`on_run_recipe` (D7).

#858's interface (D10):

```python
# smc/run/next_plate.py (pure)
def next_run_doc(current: Path, today: date) -> Path: ...


# smc/ui/session.py
class StandSession:
    # RuntimeError while an activity runs; ValueError when the path exists
    def new_run(self, run_doc: Path) -> None: ...


# smc/ui/controller.py
class PlatePage:
    # returns the new run document
    def new_plate(self) -> Path: ...
```

### 30.4 Tests

- `tests/unit/test_tool_state.py`: each rule of D4 and D5 on timelines built by hand (no stand), the order of
  the rules included (`going` over an `ended` step; `done` in a dry run after `map`; a `started` step with
  nothing running is `ended`), `blocked` for another activity and not for Live on `focus`, and the module
  imports with `panel` and `bokeh` barred (subprocess).
- `tests/unit/test_tool_page.py` (Panel, the `demo_microscope` stand by the session's opener, as
  `spikes/tool/test_spike_panel.py`): a tap toggles a well; the first press connects and shows the plate's
  ask; Live draws a frame; a press on `focus` with Live on ends Live and runs the recipe once; a refused step
  shows `ended` with its outcome, `Try again` and the bench link; a second `ToolView` draws the first's
  selection (FM-151); a well clicked on the tool is selected on the bench's view of the same page (D2); a
  disabled button's handler does nothing (FM-169).
- `tests/test_tool_demo.py` (`demo-sample`, as `tests/test_recipe_demo.py`): the recipe from the tool's
  button to `done`; a STOP during the scan step shows `ended` with `stopped`, and `Try again` continues the scan
  from its checkpoint (the scan's record is not started again) and reaches `done`; the tool's run reaches the
  same records as `test_recipe_demo.py`'s.
- Changed by #782, each as a deliberate change of behaviour: `tests/unit/test_plate_page.py`'s serve tests (the
  two routes, the line), `tests/unit/test_plate_page_ctrl_c.py` (`/bench`),
  `tests/unit/test_plate_page_recipe_view.py` (no button, the line kept), `tests/unit/test_recipe_plate_to_nis.py`
  (the asks' words), `tests/test_dev_ui_snap.py` if a fixture names the URL.

### 30.5 Docs

- `docs/ui/tool.md` (new): the operator's page, written for a user at the stand: open the address, the five
  screens, the button, STOP, what to do when a step ends (`Try again`, then the bench, then the expert).
- `docs/ui/service.md`: the two addresses. `docs/ui/plate-page.md`: the bench is at `/bench`; the *Run the
  recipe* section (D7).

### 30.6 Failure modes

- FM-151: one model for every tab and both routes; a second `ToolView` draws what the first changed.
- FM-146: the session and the page are the server's; a tab closed ends nothing.
- FM-169: every handler reads the state on the server before it acts.
- FM-14: the turns stay the recipe's, confirmed by the first ask (§28 D5); the tool adds no turn.
- FM-98: the view's handlers turn an exception into the line, keeping its text only.

### 30.7 What this does not do

- No stitched wells (until §30.11: the map's scan only), cells by class, route controls (until §34: the band along
  the wall only) or *Back*; no second recipe.
  §30.12 keeps it so: the 10x end of the recipe is its version 6, which replaces the 40x end; the tool offers
  no choice of recipe, and the 40x scan by smc stays on the bench. `docs/design/timelapse.md` §4 (#861) changes
  this line: a second recipe, `plate-to-timelapse`, and the choice of recipe on the tool's first screen.
- No second page model over one session (D2), and no `smc tool` process.
- No change of a plugin or of the recipe's steps; the asks' words only (D6). §30.12 changes the steps.
- The bench's guided screens stay until the tool has served at a hardware session (ADR-0012).

### 30.8 The screen in two halves, and the scan as it goes (#888, #885)

Fixed by #888's plan (design session, 2026-12-08). After Ti2-E session 9 (#884) the owner asked: "During the
scan we do not see the images; it should zoom on the well in question. The scanned tiles do not appear as
done during the scan, only at the end. The screen should be split in two: the whole well plate and a zoom on
the well being imaged on the left, and the live image on the right, large. And the axes of the plots go"
(translated). #885 (taken into #888) adds that the 10× lock was set about 18 µm above the cells on a frame
too small to judge a focus. This section amends D4's `focus` and `going` rows and says how a scan shows its
progress in the tool, which D4 did not.

#### 30.8.1 What is known (measured 2026-12-08 on `main` `93a6891`)

With the worktree's `.venv` (Panel 1.11.2, Bokeh 3.10.2, Playwright's Chromium), on `demo-sample` with the
stage's `Velocity` at 100000 as `tests/test_tool_demo.py` has it, unless said.

- **While the recipe scans, the activity is the action's**: `status().running` is `scan` during the map's
  scan and the 40× scan, and `status().progress` is `Progress("scan", done, total, message)` with the plan's
  numbering, as on the bench. `message` is the field's name (`B3_0000` at `done` 1), and before the first
  field the scan's own words (`checking the plate: A1 +X`, `anchoring B3 (1 of 8)`, `done` 0).
- **The page's plan is the step's**: `page.view().plan` is the map's (72 fields at the 10×, wells `B3, B2`
  in visiting order) during `map`, and the lay-out's (1058 fields at the 40×) during `scan`.
- **Frames**: the scan hands each field's frame to the page (`page.frame()`, its `summary` `scan B3_0005:
  512x512 uint16, ...`). No frame is handed during the walls, the calibrations or the anchoring sweeps: at the
  start of the 40× scan the latest frame was still the map's last field (`B2_0035`).
- **The stage's cross during a scan**: `stage_label` named the field's well at every sample but one (the
  first `B2` field read `over B3`, the readback a field behind), and `A1`, `H12` while the scan checked the
  plate before its first field.
- **The display does not slow the scan**: the recipe's 40× scan of B2 and B3 (1058 fields) took 50.5 s with
  no view and 50.5 s with a `ToolView` whose image drew every new frame at 20 Hz (736 frames drawn). The run's
  thread hands a reference only (m3 §25.2 D2); the copy and the drawing are the server loop's.
  `ImageView.show` of a 1412 × 1412 uint16 frame (the Prime 95B's) costs 4.6 ms strided to 1024 px a side
  (706 × 706 sent) and 19.6 ms unstrided (1412 × 1412 sent).
- **A dry run's scan takes no frame and reports nothing**: the map step of a dry run returned at once (0.0 s)
  with no progress and no frame. A photograph of a scan in progress needs a server that is not in dry run.
- **The map step at the demo's own stage speed** (no `Velocity` raised, as `smc ui` serves it): 64 s from the
  press at `focus-map` to the ask at the 40×, the walls included.
- **Two halves in Panel** (a mock of the layout, measured in Chromium): a `pn.Row` of two `stretch_width`
  columns gives 640 + 640 px at a 1280 px width; hiding the right column gives the left the whole 1280 px, and
  showing it again gives back the halves. The image's box follows the window with a rule in the
  `ImageView`'s root stylesheet, under a class of the root: `:host(.smc-image-fit:not(.smc-image-enlarged))
  .smc-image-box { flex: 0 0 auto; height: calc(100vh - 170px) !important; min-height: 360px; }` (without
  `flex: 0 0 auto` the rule did not take). Sizes, with a one-line header, *Enlarge* above the figure and the
  Z row under it:

  | window | image canvas | frame drawn (*) | Z row's bottom | enlarged canvas | enlarged Z row's bottom |
  |---|---|---|---|---|---|
  | 1280 × 800 | 640 × 630 | about 545 px square | 758 px | 1280 × 718 | 795 px |
  | 1280 × 620 | 640 × 450 | about 400 px square | 578 px | 1280 × 538 | 615 px |
  | 1920 × 1080 | 960 × 910 | about 850 px square | 1038 px | 1920 × 998 | 1075 px |

  (*) Read on the PNG at 1280 × 800; at the two others, estimated from the canvas's inner frame. Today's
  520 px box drew the frame about 445 px square at 1280 × 800.
- **One camera pixel to a screen pixel**: Live is strided to 1024 px a side (`LIVE_MAX_SIDE_PX`): a 1412 px
  frame is sent 706 px wide, half its pixels, which no zoom gives back. Enlarged at 1280 × 800 the frame is
  drawn about 690 px for its 1412 px, so a wheel zoom of about two reaches one camera pixel a screen pixel,
  and only on an unstrided frame.

#### 30.8.2 Decisions

- **D13. Two halves on `focus` and `going` only.** The tool's body under the header and the warning line is a
  `pn.Row` of a left and a right column, both `stretch_width`. The right one holds the image and is shown on
  `focus` and `going`; on `plate`, `ended` and `done` it is hidden and the left one takes the width (the plate
  screen's map is tapped and wants it; the other two are words). The lead, the button and the note are the
  left column's first rows on every screen (on `focus`, the focus line of D20 between the button and the
  note).
- **D14. The sizes.** Left, on `focus` and `going`: the whole plate (`PLATE_MAP_PX = 240` high, no title) and,
  under it, the zoom on one well (`WELL_MAP_PX = 300` high, no title), both `stretch_width`. Right: the image's
  bar (*Enlarge*, and the image's STOP while enlarged), the figure, whose box is
  `calc(100vh - FRAME_BELOW_PX)` high with `FRAME_BELOW_PX = 170` and at least `FRAME_MIN_PX = 360`, then the
  Z row on `focus`. At 1280 × 800 the frame is drawn about 545 px square (today's about 445) and the Z row
  ends at 758 px; on the stand's page of 1280 × 620 (§17.2 D12) the frame is about 400 px and the Z row ends
  in the window at 578 px, and the left column's zoom is expected to end below the fold (estimated, not
  measured: about 190 px of lead, button and note above 240 + 300 px of maps; the button, the line and the
  whole plate are above it); at 1920 × 1080 about 850 px (30.8.1). The large map of `plate` keeps
  `BIG_MAP_PX = 440`.
- **D15. The frames on `going`.** The frame tick draws on `focus` and on `going`. On `going`, as on `focus`, the
  frame that was the latest when the screen appeared is not drawn (it is the operator's last Live frame or the
  last step's last field): the view is cleared with `The frames appear here as the stand takes them` and draws
  the first frame handed after it, and each new one. It sends them at `LIVE_MAX_SIDE_PX`: the operator follows
  the scan, the zoom of D20 is the focus's. The frame tick reads no status and no document (FM-145).
- **D16. The scan is not slowed by the display.** Nothing of the scan's thread changes: the frames are the
  ones the page already keeps (m3 §25), drawn by the server's loop. The check is a measurement, not a test (a
  bound on a simulated stage's duration would fail on a loaded runner, #889): the develop session runs the
  recipe's 40× scan on `demo-sample` with and without a view that draws every frame and reports the two
  durations (30.8.1: 50.5 s and 50.5 s); at the stand, the scan's time per field in session 10 against
  session 9's.
- **D17. The fields as they are imaged: the bench's rule, shared.** The bench's `_draw_imaged` (§17.10.2)
  becomes a pure function of `plate_page.py`, `progress_imaged(plan, status)`: `None` while no scan runs
  (the drawing's own layer, the record's frames, stands), else the plan's first `done` fields with the plan's
  camera, `()` in a dry run, before the first report and for a plan whose fields are not drawn (past
  `MAP_FIELDS_UP_TO`, FM-140). The bench's view keeps its own `_imaged_drawn` and calls it; the tool keeps
  its own and draws the result on the whole plate and on the zoom, at its tick, only when the count changed,
  and a redraw of the maps during a scan keeps it (as the bench's `_draw_wells` does). After a resume the
  page's `done` counts the checkpoint's fields (`StandSession._on_progress`), so the marks start from them.
- **D18. The zoom follows the stage.** The zoom frames the well the stage is over: `well_under(wells, pose,
  xy_um)`, a pure function of `guide.py` that `stage_label` uses for its name, read at each tick from
  `status().xy_um`; the map is framed again (`frame_well`, a reset) only when that well changed. Off every well
  (between two wells, on a wall, an unplaced map, a closed stand) the well framed stays; before the first, the
  page's first selected well; with none, the whole plate. During a scan's fields this is the field's well
  (30.8.1); during the scan's check of the plate and the registration's walls it is the well they image, which
  is what the stand does. The whole plate shows the cross with its label (`over B3`): which well that is.
- **D19. No axes on the tool's maps.** `PlateMap(..., axes_visible=False)` hides both axes and both grids;
  the bench's default `True` keeps its own. The tool's three maps pass it. The image already shows none.
- **D20. The focus by eye (#885).** The tool's `ImageView` offers *Enlarge* (`enlargeable=True`); the Z row
  is the view's `below`, so it is in the enlarged view (30.8.1). While the view is enlarged, Live is sent
  unstrided (`STILL_MAX_SIDE_PX`); reduced, at `LIVE_MAX_SIDE_PX`, as today. On `focus` the left column says
  `FOCUS_HINT` under the button (in the image's bar it would wrap and push the Z row out of an 800 px window):
  "Enlarge fills the window: turn the mouse wheel over the cells until single pixels show, focus with the Z
  buttons under the frame, then Reduce and go on." While enlarged the bar shows a STOP (`page.stop()`,
  ADR-0006 principle 4, as the bench's §24.2 D3). The frame tick draws Live whether the view is enlarged or
  not (the figure is the same). Whether a wheel zoom is kept across new frames is not measured here:
  `/ui-check` reads it (D22), and the stand's walk judges it.
- **D21. A new screen is never under the overlay.** At every change of screen the view is reduced
  (`enlarge_toggle.value = False`): an ended screen after a STOP, or a screen another tab moved to, is drawn
  in the page, not behind the enlarged frame.
- **D22. `/ui-check` photographs the two screens** (D11). `ui_snap.py` serves a second `smc ui` on
  `demo-sample` **without `--dry-run`** (a dry run's scan takes no frame, 30.8.1), on the repository's profile
  (the guard is unchanged), with its run document and its stand data in `<work>/tool/`, and a camera
  calibration kept there by the chain's `camera-calibration` (the demo opens at the 10×, measured). It runs
  after the bench's seventeen states, on its own server, so that `stand-failed-620`'s record touches nothing
  of it. It walks the tool by its own controls: *Connect the stand*, `96-well` in the list, B2 and B3 tapped
  on the large map (each well's page point from the map's `wells_source` through BokehJS), *The plate is on:
  go on*, *Live*, a frame, *Enlarge*, a wheel zoom over the frame's middle, then the photograph
  **`tool-focus-enlarged`** at 1280 × 800. Then *Reduce*, *Lock the autofocus*, *In focus: go on*, and, once
  the note reads `scan: n/72` with `n` at least 10 and the image's title begins with the word `scan`, the
  photograph **`tool-going-scan`**; then the tool's STOP. `summary.txt` says, for `tool-focus-enlarged`, the
  canvas's box, whether *Z +1* and *Lock the autofocus* lie inside the viewport, and the screen pixels per
  camera pixel (the canvas's inner width over the x range's width in the sent frame's pixels) before and
  after two new frames (the zoom kept or not); for `tool-going-scan`, the note, the image's title and the
  zoom map's ranges. A wait has its own bound, `TOOL_SCAN_TIMEOUT_S = 240` (the map step took 64 s at the
  demo's speed). On `demo` both are "not reached" (no sample to register from). Nineteen states in all when
  #888 was built; the count is `len(ui_snap.STATE_NAMES)` (twenty-five after #859, #909 and #911, §30.9 D27) and
  is not repeated here.

#### 30.8.3 Interface

`smc/ui/plate_map.py`:

```python
class PlateMap:
    def __init__(
        self,
        *,
        height_px: int = 360,
        title_visible: bool = True,
        tools_visible: bool = True,
        axes_visible: bool = True,  # False: no axis, tick, axis label or grid (D19)
        name: str = MAP_FIGURE_NAME,  # the figure's name, by which a browser script finds it
    ) -> None: ...
```

`smc/ui/image_view.py`:

```python
class ImageView:
    def __init__(
        self,
        *,
        height_px: int = 360,  # the box's height; with fit_window_below_px, its least height
        enlargeable: bool = False,
        title: str = "",
        # the box is calc(100vh - this) high (D14)
        fit_window_below_px: int | None = None,
    ) -> None: ...
```

With `fit_window_below_px` the root carries the class `smc-image-fit` and the stylesheet the rule of 30.8.1;
*Enlarge* adds and *Reduce* takes away `smc-image-enlarged` only, keeping `smc-image-fit`.

`smc/ui/guide.py`:

```python
# the well whose outline holds the point, by stage_label's rule (unplaced: None)
def well_under(
    wells: Sequence[WellView], pose: MapPose, xy_um: tuple[float, float] | None
) -> str | None: ...
```

`smc/ui/plate_page.py`:

```python
# the bench's rule of §17.10.2: None while no scan runs, else the plan's first `done` fields
def progress_imaged(
    plan: PlanLayer | None, status: PageStatus
) -> tuple[MapField, ...] | None: ...
```

`smc/ui/tool_page.py`: `small_map` becomes `plate_map` (`smc-tool-plate`), a new `well_map` (`smc-tool-well`),
the large map is named `smc-tool-big-map`; `image_stop_button`; the constants `PLATE_MAP_PX`, `WELL_MAP_PX`,
`FRAME_BELOW_PX`, `FRAME_MIN_PX`, `FOCUS_HINT`, `GOING_NO_FRAME`; `SMALL_MAP_PX`, `FRAME_PX` and
`SIDE_WIDTH_PX` go. `ToolView`'s public methods are unchanged.

#### 30.8.4 Tests

- `tests/unit/test_tool_page.py`: the halves (the right column on `focus` and `going` only); a frame drawn on
  `going`, and not the one that was the latest when it appeared; no frame read on `plate`, `ended` and `done`
  (the rewrite of `test_no_frame_is_drawn_while_another_screen_is_shown`); the imaged marks on both maps
  from a progress, none in a dry run, redrawn from the start for a lower `done`, kept by a redraw; the zoom on
  the well under the stage, kept between wells, framed again only on a change; no axis or grid on the three
  maps; Live sent whole while enlarged and strided reduced (a 1412 px frame); reduced at a change of screen;
  the image's STOP; `FOCUS_HINT` on `focus` only.
- `tests/test_tool_demo.py`: during the map's scan and the 40× scan, frames drawn on `going` with titles
  beginning with the word `scan`, the imaged count on the zoom growing with the progress, and the zoom's
  wells in the scan's order (`B3` then `B2`); after the STOP in the map's scan and *Try again*, the first
  count drawn is at least the checkpoint's well's fields.
- `tests/unit/test_plate_map.py`, `tests/unit/test_image_view.py`, `tests/unit/test_ui_guide.py`,
  `tests/unit/test_plate_page_wells_scan_view.py` (the bench's marks unchanged), `tests/test_dev_ui_snap.py`
  (the two states' plan, the server without `--dry-run`, the facts).

#### 30.8.5 Docs and failure modes

`docs/ui/tool.md`: the two halves, the frames during the scan, *Enlarge* and the wheel for the focus, and the
recipe's version 5 (the focus at the map objective before the registration). `.claude/skills/ui-check/SKILL.md`:
the states of `ui_snap.STATE_NAMES` (nineteen then). Failure modes: FM-145 (the tick: `well_under` once, the marks only on a change), FM-151 (per
view: the frame seen, the marks drawn, the well framed), FM-171 and FM-174 (each figure one root, the image's
classes changed under the lock, nothing re-parented), FM-140 (no marks past `MAP_FIELDS_UP_TO`), FM-146 and
FM-169 (the image's STOP is `page.stop()`, a tab closed ends nothing).

### 30.9 After the first build: the two halves as photographed, the dry run's end, the zoom's first fields (#911)

Written by the `/feature` session of #911 (planned and built in one session, so the owner reads it as a design change
and approves it with the PR). After #888 and #859 the photographs of the tool showed what the first sizes did not
foresee, and the owner's walk of 2026-12-09 is the next measure. This section amends D14's sizes and D18's rule and
fixes the follow-ups; nothing else of §30.8 changes.

- **D23. `PlateMap(whole_plate=True)`.** One more keyword, additive: `False` leaves the *Whole plate* button out of
  `panel()`'s root (and the row that held it, when no toolbar is given either). The bench and the notebook pass nothing
  and keep one on each map. The button's handler stays on the object; whoever builds the layout owns the button it
  draws.
- **D24. The whole plate and the zoom side by side, one *Whole plate*.** On `focus` and `going` the left half holds the
  words and the button, then one *Whole plate* button, then the two maps in a row, each half of the left half wide and
  `PLATE_MAP_PX = WELL_MAP_PX = 270` high (D14's 240 and 300, one above the other, ended 15 px below an 800 px window
  and 195 px below the stand's 620 px one: measured in `tool-focus`, #859). The button is the tool's own
  (`ToolView.whole_plate_button`, `on_whole_plate`) and frames both maps on the whole plate (the zoom shows the whole
  plate, as `docs/ui/tool.md` says, and the overview's wheel zoom is undone); the zoom goes back to its well when the
  stage or the scan changes wells. The plate screen keeps its large map's own *Whole plate*: a screen draws one. The left
  column's height above the maps is `LEFT_ABOVE_MAPS_PX = 245` at the stand's window width (238 measured, one more line
  of the question allowed), and a test pins `LEFT_ABOVE_MAPS_PX + 270` under the window's 620.
- **D25. The zoom from the scan's first field.** During a scan that is not a dry run, once it has reported a field
  (`done >= 1`), the zoom frames the well of **the last field reported** (`plate_page.progress_field`, the plan's
  numbering, `well_under` of its centre), not the stage's read, which `status()` serves from the last stored read and
  is one or two ticks old. Before the first report, in a dry run (it reports no frame), for a plan whose fields are not
  drawn (FM-140) and in every other step it frames the stage's well as D18 says. The cross and its label stay the
  stage's read. A resumed scan's `done` counts the checkpoint's fields (D17), so its first zoom is the checkpoint's
  last well. **Measured (#911):** the reading of the zoom's ranges that `/ui-check` could not explain (the zoom on `C5`
  when the scan was in `B3`) was traced over four runs of the scan states, with a log at every tick of `framed_well`
  and the stage's read. In each the zoom sat on a well the stage crossed on its way (`E7` three times, `C5` once) until
  the tick that first reported ten fields, which frames `B3` in the same tick that draws the note: a probe that reads
  BokehJS's ranges just after the note can see the previous framing. The browser itself showed that previous framing in
  none of the four runs (all four read `B3`'s ranges), so the misread is not reproduced; the lag on the server is,
  four times in four. D25 removes the lag, and the probe rests `TOOL_SHORT_SETTLE_MS` before it reads.
- **D26. The dry run's done screen** is a finished screen: its sentence (the recipe's own words) ends with a full stop,
  and the button is the real done screen's, *Start a new plate* (#909's). A test pins both.
- **D27. `/ui-check`.** The browser's warnings are counted by kind (a warning's first line, its numbers folded to `N`,
  cut at 100 characters) and the summary names the eight most frequent with their counts and the number of kinds left
  out; the total counts them all. One state more, at 1280 x 620: `tool-focus-short` (the dry-run server, after
  `tool-focus`, the viewport put back after it): twenty-five states in all. The going screen at 620 is **read**, not
  photographed (the map's scan lasts about seven seconds on the demo and cannot be photographed twice):
  `tool-going-scan` reads every part's box at 1280 x 620 before the tool's STOP. The *Whole plate* button, *Enlarge*
  and the figures drawn are parts of the focus and going states, and the summary says how many *Whole plate* buttons
  the screen draws; the dry run's end also reads *Start a new plate*.
- **D28. The sizes.** `FRAME_BELOW_PX = 150`: the frame's box is `calc(100vh - 150px)` high, the chrome above and below
  it being 128 px measured (the header row and the *Enlarge* bar 82, the Z row 46) and one more line of the strip being
  allowed for. They are the numbers of this build's photographs (no owner's note of the header's height exists),
  measured on macOS in headless Chromium: the stand PC's fonts may give other line heights, which only the owner's walk
  there, or `/ui-check` run on it (read `tool-focus-short`), tells. The owner's walk may change them, and `FRAME_BELOW_PX`, `PLATE_MAP_PX`, `WELL_MAP_PX` and `LEFT_ABOVE_MAPS_PX` are the
  constants to change.

### 30.10 After the first build: a stand held before the recipe, a restart, a profile with no recipe (#892)

Fixed by #892's plan (design session, 2026-12-09). The build of #782 (PR #872) and its review left five items; none
stopped the owner's walk of session 9 (#884). This section measures them and fixes each; nothing else of §30
changes. The service's restart that serves the first plate's document, not the newest, needs the owner's choice and
is #920.

#### 30.10.1 What was measured (2026-12-09, `main` `28aa08d`, the worktree's `.venv`, Panel 1.10.0)

- **A stand held by the bench's *Connect* and a fresh run document** (`demo-sample`, dry run): the tool draws `plate`
  at step `stand` with *The plate is on: go on*, the lead *Choose the plate and click the wells to scan.* and
  `status().recipe` `None`. Press 1 (one well tapped) ends on `plate`, `plate-on`, ask `plate-on`; the next press
  would answer it. Calling #858's `_post_the_question` from that press would change nothing, since the press already
  runs the recipe's own *Run*, whose first stop is the question: what is wrong is what the button **says**.
- **A restart at the `focus-map` question** (a page rebuilt over the same run document): the plate is `96-well`, the
  profile's `[sample]` (not the document's), the selection is `()`, the screen is `focus` with the question's words
  from the stamp (`Focus on the cells in B2 ...`); the press connects, the next goes on, and `register` ends with
  `Registration: click the wells to scan on the map` and only *Try again*. The run document holds neither the plate
  nor the wells until `scan-plan` has run: the page restores the wells from `scan-plan`'s `wells` pair and the plate
  from the registration, else the profile's sample, else the placeholder.
- **A restart in the middle of a step** (last stamp `started`) with Live started on the bench: `going`, no button,
  `running` `live`, `status().recipe` `None`. The recipe's worker is inferred from the activity's name
  (`_the_worker_is_mid_recipe`), which the worker's actions and the expert's tools share.
- **The tick that runs the recipe for a press that waited for Live**, in a process whose earlier press left a recipe
  line: `_report_a_refusal` reads the status the tick began with. With a worker that refuses and has ended before
  `run_recipe` returns, the warning line says the **earlier** line and the press is forgotten, so the refusal's own
  words are never said. The review of #872 called it cosmetic; the words shown are wrong.
- **The bench with a run document it cannot read** (the file holds `{ not json`): `refresh` draws an empty view and
  puts `run document: <path>: is not valid JSON ...` in its problems. Once the file is readable again a tick does not
  read it (FM-145): the line and the empty view stay until a shared state changes (a click on a well, the end of a
  run). It says so, and it does not heal.
- **A profile with no `[recipe]`** (the demo's, `nikon-tie`, `zeiss-observer7`): the first press connects and the
  `stand` step ends `failed` with `the profile names no [recipe] objectives: an expert adds map_objective and
  scan_objective` and *Try again*, which fails the same way: the profile does not change while the service runs.

#### 30.10.2 Decisions

- **D29. A stand held before the recipe says *Begin*.** `tool_state` gives `LABEL_BEGIN` (`Begin`), not `LABEL_PLATE_ON`,
  when the screen is `plate`, the stand is held, no question waits (`ask` is `None`) and the timeline holds no stamp;
  the lead is `BEGIN_FIRST`. The press calls `ToolView._post_the_question`, #858's helper and the one place that
  posts a question, and answers nothing: the operator reads the turns the question names first (FM-14). It checks
  nothing of the plate and the wells: the question asks for them, and *The plate is on: go on* checks them. It is
  not a tick's work: a tick that posted would stamp a run document with no press, the expert's bench session
  included, whenever a tool tab is open beside it (FM-145, FM-146). A closed stand's first press stays *Connect the
  stand*, and after *Start a new plate* the question is posted already (D10). Amends D4's `plate` row and D5.
- **D30. `going` is inferred only for a process that ran the recipe.** `tool_state(..., recipe_pressed=True)`; the
  view passes `status.recipe is not None` (`StandStatus.recipe` is `None` until the process's first *Run the
  recipe* and after a new plate), and `_the_worker_is_mid_recipe` answers `False` when it is `False`. A process
  that never ran the recipe has no worker: an activity that goes is the operator's (Live, a bench tool), the screen
  is the one the stamps draw (`ended` after a step that began) and the button is blocked by `<activity> is running`.
  After the process's first press nothing changes. An activity's name is shared by the worker's actions and the
  expert's tools, so it is no evidence of the worker (FM-321).
- **D31. A refusal's line is read at the next tick.** `_follow_live` says whether it ran the recipe and `tick` does
  not call `_report_a_refusal` in that tick: its status is from before the run. The press stays recorded, and the
  next tick, with a fresh status, says the recipe's line once.
- **D32. A profile with no `[recipe]` ends on a screen with no button.** `tool_state(..., recipe_named=True)`; the
  view passes `profile.recipe.map_label is not None`. On `ended` at step `stand`, with `recipe_named` `False`, there
  is no button (`label` `None`): *Try again* would fail the same way. The lead is `PROFILE_INCOMPLETE`, the outcome
  keeps the recipe's own words (`NO_RECIPE_OBJECTIVES`, one source for them) and the bench link stays. The first
  press still connects the stand; no other `ended` step loses its button.
- **D33. A restart keeps the plate and the wells in the run document.** The worker stamps them on the `answered`
  event: `RecipeEvent.plate` and `RecipeEvent.wells`, from the page's `recipe_view` (the plate once chosen, the
  selection) at the click, on an `answered` event only and left out of the file when empty, so that every other event
  and every document written before this change are byte-identical. The other way the issue allowed, the map on the
  `focus` and `ended` screens, is not chosen: the document holds the wells nowhere before `scan-plan` ran (measured),
  so a map drawn from it shows none, and a map the operator may tap after the plate was confirmed changes the wells
  that the registration, the map and the scan read after the turns were confirmed (D4: no control of a step not
  reached). `SCHEMA_VERSION` stays 1 (§28.2 D10's rule): an older smc refuses a timeline that holds the fields
  (`extra="forbid"`, FM-107), as it refuses any timeline.
- **D34. The page reads them at its start.** `_read_document(keep_plate=False)`: the plate is, in order, the
  registered plate's (as before), the latest answer's (it counts as chosen), the profile's `[sample]`, the
  placeholder; the wells are `scan-plan`'s (as before), else the latest answer's when its plate is the page's and
  each name is a well of it (else none and one log line, as for `scan-plan`'s). A new plate (`keep_plate=True`)
  reads none of it: its document is empty.
- **D35. The bench heals a run document it could not read.** `PlateView.unreadable: str | None = None` is the reason
  the view's read gave; the bench keeps it from each `refresh`, and its `tick` reads the run document (not the view)
  while it is set, and calls `refresh()` when the document reads. Nothing else of the tick reads a file (FM-145).
- **D36. The tests' toy recipes say the recipe's words.** `ASK` and `ASK_WELL` of `test_plate_page_recipe.py` are
  built from `ASK_PLATE_ON` and `ASK_FOCUS_LEFT_OUT`, not copies that said *then press Run the recipe* after the
  recipe's asks changed (D6).

#### 30.10.3 Interface

```python
# smc/ui/tool.py
LABEL_BEGIN: Final = "Begin"


def tool_state(
    recipe: Recipe,
    timeline: RecipeTimeline | None,
    *,
    connected: bool,
    dry_run: bool,
    running: str | None,
    recipe_pressed: bool = True,  # status.recipe is not None (D30)
    recipe_named: bool = True,  # the profile names [recipe] objectives (D32)
) -> ToolState: ...


# smc/run/document.py
class RecipeEvent(BaseModel):
    ...
    plate: str | None = None  # an "answered" event only (D33)
    wells: tuple[str, ...] = ()  # needs plate; left out of the file when empty


# smc/ui/controller.py
@dataclass(frozen=True)
class PlateView:
    ...
    unreadable: str | None = None  # why the run document could not be read (D35)
```

`smc/ui/tool_page.py`: `BEGIN_FIRST` and `PROFILE_INCOMPLETE` (the lead's two new lines); `ToolView._follow_live` returns
a `bool`. `StandSession._recipe_event` takes `plate` and `wells` (the worker passes them for an answer, from
`self._activity_page.recipe_view`).

#### 30.10.4 Tests

`tests/unit/test_tool_state.py` (the label, the two keywords), `tests/unit/test_tool_page.py` (the press, the lead, the
refusal's line, the ended screen with no button), `tests/unit/test_run_document.py` (the event's fields),
`tests/unit/test_plate_page_recipe.py` (the answer carries the choice; the toy asks),
`tests/unit/test_plate_page_restart.py` (new: the page after a restart),
`tests/unit/test_plate_page_unreadable_view.py` (new: the bench's D35), and `tests/test_tool_demo.py` (a restart at
`focus-map` on `demo-sample` reaches the dry run's end with no `click the wells`).

#### 30.10.5 Docs and failure modes

`docs/ui/tool.md` (the table's *Begin*, the paragraph on a restart, what the profile needs), `docs/ui/service.md`
(the restart paragraph names #920). Failure modes: FM-14 (the question is posted and never answered), FM-24
(nothing resolves the run document's path), FM-38 (the answer's stamp is written as every stamp is), FM-107 (an
older smc refuses the new fields: said in the docs), FM-145 (the tick reads a file only while the bench says it
could not), FM-151 (the restored plate and wells are the page's, read before any tab), FM-169 (the handlers read
the state again), FM-229 (an unreadable document is not an empty one), FM-321 (the worker is not inferred from a
name two kinds of activity share); a new entry for the one finding of this section that no entry names: a line
drawn from a status read before the call that changed it (D31).

#### 30.10.6 What this does not do

- No map on the `focus` or `ended` screens, no *Back*, no second recipe.
- No choice of the run document a restart serves: #920.
- No change of the recipe's steps, of a plugin or of the hardware layer.

### 30.11 The scanned well's mosaic, built during the 10x scan (#927)

Fixed by #927's plan (design session, 2026-12-09). Idea #912 decided with the owner (2026-12-09): "the well's mosaic is
built during the scan and shown large in the tool (not a file opened apart, not a zoomable pyramid yet); images are
placed and corrected by the calibration's rotation and the plate's". Until this section the only mosaic was offline
(`smc dataset draw`, `smc.data.draw`), and §30.7 said "no stitched wells"; this section changes that line for the map's
scan only. Nothing else of §30 changes. **Merging this section decides it.**

#### 30.11.1 What was measured (2026-12-09, `main` `92bac48`, the main `.venv`)

- **`smc.data.draw.Mosaic` already places a frame by the camera's matrix, rotation and mirror included.** A throwaway
  script ran `camera-calibration`, `plate-registration` (the sample's references), `scan-plan wells=B2 coverage=0.4`
  and `scan` on `demo-sample` with the stage's `Velocity` at 100000, then `Mosaic`, and compared each isolated simulated
  cell (`scatter_cells`, no doublet, at least 20 px inside its frame) with the centroid of the mosaic's raw pixels at
  `canvas.px_of` of its true position:

  | `[sample] camera_rotation_deg` | `mirrored` | `[sample] rotation_deg` (the plate) | cells | median error | largest |
  |---|---|---|---|---|---|
  | 0 | no | 0 | 16 | 0.36 px | 0.61 px |
  | 30 | no | 0 | 6 | 0.18 px | 0.43 px |
  | 178 | no | 0 | 17 | 0.34 px | 0.66 px |
  | 30 | yes | 1.2 | 6 | 0.17 px | 0.37 px |
  | -90 | no | 0 | 16 | 0.36 px | 0.61 px |

  (canvas pixels of a 96-well well at `max_px` 1600: 4.08 µm a pixel, a reduction of 4). An identity matrix at 30° puts
  them tens of pixels off, so such a test fails on a matrix that is not used. The plate's turn is already in the stage
  positions the frames are taken at: no frame is turned by it. The simulator offers both knobs (`[sample]
  camera_rotation_deg` in [-180, 180], `mirrored`, and the plate's `rotation_deg` in [-45, 45]); the truth is
  `scatter_cells(section)` (`smc.testing.sample_stand`), in stage µm.
- **The cost.** A Prime 95B frame (1412 × 1412 `uint16`, 1.1 µm, turned -0.93°) into the canvas of a 24-well well
  (15.54 mm) at 2000 px: 7.9 µm a canvas pixel, a reduction of 7, **2.4 ms** a frame (`Mosaic.add`, median of 20),
  `grey()` 17.6 ms, a PNG of 2000 × 2000 written 51 to 71 ms (3.9 MB of noise, the worst case). `ImageView.show` of the
  2000 px `uint8` picture: 33 ms at `STILL_MAX_SIDE_PX` (2000 px sent), 7 ms at `LIVE_MAX_SIDE_PX` (1000 px sent, a
  stride of 2). A 24-well well of 109 fields costs 0.26 s of `add` against about 110 s of scan at the stand.
- **The page keeps the latest frame only.** The map's scan hands each field to the page's `_LatestShown`, one slot in
  which the newest frame wins (`session.py`); the tool's frame tick reads it at 10 Hz and misses fields. Only the 40×
  counting scan has a second listener (`_FrameListeners(self._shown.put, live.put)`, §27.2 D6). A mosaic is therefore
  built by a listener of every frame, not from `page.frame()`.
- **What a shown frame carries.** `ShownFrame(plugin, image, xy_um, label, taken_utc)`: the snap's own array, the
  stage's readback and the field's name (`B3_0005`); no well, no file. The scan writes the TIFF and appends its
  `ScanFrame` (whose `file` is `scan/<token>/<well>/<name>.tif`, relative, POSIX) **before** it hands the frame. A field
  that fails (a move, a snap, the autofocus) is a `FailedField`, reported by `progress` and never shown. A dry run shows
  no frame at all.
- **Where the map's records go.** The run document holds one record per plugin: the 40× `scan` replaces the map's, and
  only the focus map's copy (`<stem>.focus-map.json`, §25 D1) keeps it. The checkpoint of a stopped scan is written at
  each well's end, and a resumed scan scans the interrupted well again from its first field. `scan-plan`'s record (the
  wells, `plate_plan`, the camera's matrix, pixel size and shape, the fields) is written `done` before the scan starts.
- **The right half at 1280 × 800** is 640 px wide and draws a frame about 545 px square (§30.8.1); enlarged, the canvas
  is 1280 × 718, and a round well, drawn with its aspect, about 718 px. No layout of an 800 px window draws a round well
  1000 screen pixels wide.

#### 30.11.2 Decisions

- **D37. Built by a listener of every frame, on the scan's thread, for the recipe's map only.** `smc.ui.well_mosaic`
  (new, no Panel) holds `WellMosaics`, built by the stand session from the document's `scan-plan` record when a recipe
  `Run` with `mosaic=True` runs `scan` and the session is not in a dry run, and handed as a second listener:
  `_FrameListeners(self._shown.put, mosaics.put)`. `put` reduces and places the frame under the object's lock, on the
  scan's thread: 2.4 ms a frame (30.11.1), no thread to start or join, no file held. A listener that raises is dropped
  by `_FrameListeners` for the rest of the run and never ends the scan (§27.2 D6). The recipe's `map` step's `scan` is
  the one `Run` with `mosaic=True`; the 40× scan and the bench's scans draw none (a mosaic of the 40× is out, #912).
- **D38. The frame's file comes with it.** `ShownFrame` gains `file: str = ""` (last, defaulted: every construction
  stays valid) and `RunContext.show_frame` the keyword `file: str = ""`; the scan passes its `ScanFrame.file`. Additive:
  a plugin that does not pass it hands `""`. A frame with no file is placed and cannot be opened by a click (D43).
- **D39. The picture: the well in stage axes, as the operator faces the plate.** One canvas a well, `canvas_of(well,
  MOSAIC_MAX_PX)` with `MOSAIC_MAX_PX = 2000` (the idea's ~2000 px; the reduction follows, about 7 for the Prime 95B
  at the 10×), cut to the **registered** well (`well_geometry(plan.plate_plan, well)`), each frame placed by
  `Mosaic.add` at its readback with the plan's camera matrix: the camera's rotation and mirror through the matrix, the
  plate's rotation through the stage positions and the well's centre (30.11.1). The canvas is **not** turned by the
  plate's angle: it is the stage's axes, the axes of every map of the tool, so that a field green on the zoom and the
  same field on the mosaic are where each other says; on the screen it is drawn **as the operator faces the plate**,
  flipped as the maps are (`MapFlips` of the profile's sides, §26 D1: `x` flips the columns, `y` the rows). The PNG on
  disk is the canvas unflipped (`Canvas`'s rule: +X to the right, +Y up), as `smc dataset draw` writes it, so that a
  reader needs only the record's numbers (D42).
- **D40. A finished well is kept as 8 bits.** The well being imaged is the one `float32` canvas held (16 MB at 2000
  px); when the first frame of another well arrives, the last is stretched once (`stretch_to_uint8`) and kept as its
  `uint8` picture (4 MB). A well is **finished** when a frame of another well has arrived or the run ended `done`. A
  frame whose label is not a field of the plan, whose shape is not the plan's or which is not 2-D is dropped and
  counted (`dropped`), its field then missing; a frame of a well already finished is dropped and counted too (the scan
  visits each well once).
- **D41. A missing field is a hole that says so.** The canvas starts unplaced (`nan`, drawn `UNPLACED_GREY`), and the
  scan's fields only cover what the plan covers (a map's `coverage` leaves the well's rim unplaced, which is not a
  hole). The **missing** fields of a finished well are the plan's fields of that well that never arrived (failed,
  dropped, or not reached when a STOP ended the run). The view draws each as a red box (`MISSING_COLOUR = "#ff4040"`)
  around its footprint (the axis-aligned box of `footprint`, in the picture's pixels after the flips) with its index as
  text, and the title counts them: `B3: 107 of 109 fields; 2 missing, outlined in red`. No neighbour is stretched
  over it: frames are placed at their stage positions, never moved to close a gap.
- **D42. Written at the run's end, recorded in the run document.** `WellMosaics.finish(ended)` runs on the activity's
  thread after `_run_plugin` returns, on every path (in a `finally`). For a run that ended `done` it writes every well
  that received a frame; for one stopped or failed, the finished wells only (the interrupted one is scanned again by the
  resume, 30.11.1). Each well is `scan/<token>/mosaic/<well>.png` (the scan's folder, the `<token>` of its frames'
  `file`), the `uint8` canvas as Pillow's PNG, written through `write_atomically` (`smc.run.files`), and a
  `WellMosaicRecord` in the run document's new top-level `mosaics` (D44), written by `write_mosaic`, which reads the
  document fresh and replaces the well's record (FM-38). A file or document that cannot be written is said in the
  step's outcome (`the mosaic of B3 was not written: <the system's words>`) and never fails the step: the frames are
  the data, the mosaic is a view of them.
- **D43. A click on a field opens its frame.** `ImageView.on_tap(callback)` (new) calls `callback(x, y)` with a
  click's data coordinates (a Bokeh `Tap` on the figure, as `PlateMap`'s; the image's data are its pixels times the
  `pixel_size_um` given to `show`, row 0 on top). The tool shows the mosaic with `pixel_size_um` set to the canvas's
  `um_per_px`, so a click's `(x, y)` is a picture pixel `(x / s, y / s)`; the flips are undone, the canvas pixel is
  turned into a stage point, and the field is the **last placed** whose frame holds that point (`pixel_of_stage` within
  `[-0.5, W - 0.5)` and `[-0.5, H - 0.5)`, the order of placement, as the picture shows the later frame over the
  earlier). Its file is read (`resolve_in_run`, `tifffile`, as `load_frame` reads) on the server's loop and shown at
  `STILL_MAX_SIDE_PX` (a 1412 px frame is sent whole), titled `B3_0012 at full resolution: 1412 x 1412 uint16; Back to
  the well returns`. A click off every field, on a field with no file, or one whose file cannot be read changes nothing
  of the picture and says why in the title (`no field under the click`; `B3_0012: <the system's words>`, its paths
  scrubbed, FM-50).
- **D44. The record.** `smc.run.document` gains `WellMosaicRecord` (frozen, `extra="forbid"`) and `RunDocument.mosaics:
  tuple[WellMosaicRecord, ...] = ()`, left out of the dump when empty (the rule of `recipe`, §28.2 D10:
  `SCHEMA_VERSION` stays 1, and a document with mosaics is refused by an older smc, FM-107). `write_stage` keeps it, as
  it keeps `recipe`. A new plate's document (`next_plate`) starts with none. The FOV tool (#928) and a notebook read the
  PNG through the record; the map's frames themselves stay where the focus map's copy has them.
- **D45. The right half's views.** On `focus` and `going`, when the document has a mosaic or the session builds one,
  the image's bar gains a two-choice `pn.widgets.RadioButtonGroup` (`RIGHT_VIEWS = ("Frames", "Well")`, name
  `smc-tool-right-view`) and, in *Well* with two wells or more, a `pn.widgets.Select` of the wells in the scan's order
  (`smc-tool-mosaic-well`), the one being imaged named `B2 (imaging)`. *Frames* is today's view (§30.8 D15, D20).
  *Well* draws the chosen well's picture and its red boxes; while the well is imaged it is drawn again at the view's
  1 s tick when its count of placed fields changed, at `LIVE_MAX_SIDE_PX` (1000 px sent, 7 ms), and once finished at
  `STILL_MAX_SIDE_PX` (2000 px sent, 33 ms), once. A click in *Well* opens a field (D43) and shows *Back to the well*
  (`smc-tool-mosaic-back`) in the bar, which draws the well again. The select follows the well being imaged until the
  operator chooses one; the choice holds until the next scan. *Enlarge* and the wheel zoom work on every view. With no
  mosaic the bar is today's.
- **D46. At the end of the map's scan the tool shows the well.** Once per run of the builder (`WellMosaics.run_id`), the
  first tick that finds it ended `done` switches the view to *Well* on the zoom's well when it has a picture, else the
  first scanned well, and draws it: the picture is in memory, so it is shown at the next tick after the scan returns, a
  second or two after the last frame (D42's writes are not waited for). During the scan the view stays on what the
  operator chose (*Frames* first: the owner's #888 asked to see the frames as they come). Pressing *Live* switches to
  *Frames*. The switch does not move the screen: the recipe's next screens are the turn to the scan objective
  (`going`) and the 40× focus (`focus`), and the well stays on the right until the operator chooses *Frames* or presses
  *Live*. A view opened later (a second tab, a reload) shows *Frames* and offers *Well*.
- **D47. "At least 1000 px wide" is the picture's width.** The criterion of #927 reads as the picture sent: 2000 px
  once the well is finished, 1000 px while it is imaged. On the screen the right half draws it about 545 px at
  1280 × 800 and *Enlarge* about 718 px (30.11.1); the wheel zoom reaches one picture pixel a screen pixel.
- **D48. After a STOP and a resume, or a restart.** The resumed map scan builds a new `WellMosaics`; the wells
  recorded by the stopped run are its pictures from the start (their PNG read back, D42), and the wells it images are
  built again. A view on a service restarted after the map has no builder: the session makes one from the document's
  records alone (read once per document and per record's `made_utc`), so *Well* is offered there too. Each view forgets
  its mosaic state with the document (`_forget_the_document`).
- **D49. `/ui-check` photographs the mosaic.** One state more, `tool-well-mosaic` at 1280 × 800, on the server of the
  scan states (not in dry run), after `tool-going-scan`: that state's STOP leaves the tool on `ended`; this one presses
  *Try again* (the map's scan resumes, so the photograph covers D48), waits for *In focus: go on* and the right view
  reading *Well* (bound `TOOL_SCAN_TIMEOUT_S`), and takes the photograph. `summary.txt` says the image's title, the
  width of the picture sent, the select's options, and, after a click at the picture's centre, the title (a field at
  full resolution) and, after *Back to the well*, the title again; then the tool's STOP.

#### 30.11.3 Interface

```python
# smc/plugins/api.py (additive)
@dataclass(frozen=True, slots=True)
class ShownFrame:
    plugin: str
    image: npt.NDArray[Any]
    xy_um: tuple[float, float] | None
    label: str
    taken_utc: datetime
    # the frame's file, relative to the run folder, POSIX; "" when not given (D38)
    file: str = ""


class RunContext:
    def show_frame(
        self,
        image: npt.NDArray[Any],
        *,
        xy_um: tuple[float, float] | None = None,
        label: str = "",
        file: str = "",
    ) -> None: ...
```

```python
# smc/recipes/shape.py (additive)
class Run:
    ...
    # a scan that builds the wells' mosaics as it goes (D37)
    mosaic: bool = False
```

```python
# smc/run/document.py (additive); both models frozen, extra="forbid"
class MosaicField(BaseModel):
    name: str
    x_um: float
    y_um: float
    # "" when the scan did not say
    file: str


class WellMosaicRecord(BaseModel):
    well: str
    objective: str | None
    # scan/<token>/mosaic/<well>.png, relative, POSIX
    file: str
    # the Canvas: pixel (c, r) is centred at x_min + (c + 0.5) s, y_max - (r + 0.5) s
    x_min_um: float
    y_max_um: float
    um_per_px: float
    width_px: int
    height_px: int
    reduction: int
    # the camera's matrix and the frame's (height, width)
    matrix_um_per_px: tuple[tuple[float, float], tuple[float, float]]
    image_shape_px: tuple[int, int]
    # in the order they were placed
    fields: tuple[MosaicField, ...]
    # the plan's fields of the well that are not on it
    missing: tuple[str, ...]
    made_utc: AwareDatetime


class RunDocument(BaseModel):
    ...
    # left out of the dump when empty
    mosaics: tuple[WellMosaicRecord, ...] = ()


# the well's record replaced, on a fresh read
def write_mosaic(path: Path, record: WellMosaicRecord) -> RunDocument: ...
```

```python
# smc/ui/well_mosaic.py (new); numpy, Pillow, smc.data.draw, smc.plugins, smc.run; no Panel
MOSAIC_MAX_PX: Final = 2000
MISSING_COLOUR: Final = "#ff4040"


@dataclass(frozen=True, slots=True)
class WellPicture:
    well: str
    # the canvas, unflipped (Canvas's rule)
    grey: npt.NDArray[np.uint8]
    canvas: Canvas
    placed: int
    planned: int
    # the plan's positions of the fields not on it; empty while the well is imaged
    missing: tuple[MosaicField, ...]
    imaging: bool
    # the camera's, for the missing fields' footprints
    matrix_um_per_px: Matrix2
    image_shape_px: tuple[int, int]


class WellMosaics:
    # a new number for each object (D46)
    run_id: int

    def __init__(
        self, run_dir: Path, plan: ScanPlanResult, *, max_px: int = MOSAIC_MAX_PX
    ) -> None: ...

    @classmethod
    def from_records(
        cls, run_dir: Path, records: Sequence[WellMosaicRecord]
    ) -> WellMosaics: ...

    # a resume's recorded wells (D48); wait=False makes one attempt at each PNG and no wait,
    # as the restart's first read on the server's loop does (#960)
    def seed(
        self, records: Sequence[WellMosaicRecord], *, wait: bool = True
    ) -> None: ...

    # the wells whose recorded PNG could not be read back yet, in the records' order (#960)
    def unread(self) -> tuple[str, ...]: ...

    # one more attempt at each PNG refused before, no wait, no log; the wells that read now
    # (FM-24; StandSession.mosaics calls it at each tick, #960)
    def read_again(self) -> tuple[str, ...]: ...

    # the wells the scan's checkpoint lists, taken as finished whatever their placed count, so
    # that a well whose last field failed is written; called before finish (D42, D48, #960)
    def mark_checkpointed(self, wells: Iterable[str]) -> None: ...

    # the on_frame listener, on the scan's thread
    def put(self, shown: ShownFrame) -> None: ...

    # the scan's order, recorded wells first
    def wells(self) -> tuple[str, ...]: ...

    def imaging(self) -> str | None: ...

    def ended(self) -> Literal["running", "done", "stopped", "failed"]: ...

    # a copy taken under the lock
    def picture(self, well: str) -> WellPicture | None: ...

    # the last placed field whose frame holds the point (D43)
    def field_at(self, well: str, x_um: float, y_um: float) -> MosaicField | None: ...

    # writes (D42); returns the sentences of what could not be written
    def finish(
        self, ended: Literal["done", "stopped", "failed"], doc_path: Path
    ) -> tuple[str, ...]: ...


# a click's data point on the drawn picture -> the stage point (D43)
def picture_point(
    canvas: Canvas, flips: MapFlips, x: float, y: float
) -> tuple[float, float]: ...


# the picture as drawn: the grey flipped as the maps are (D39)
def drawn_grey(picture: WellPicture, flips: MapFlips) -> npt.NDArray[np.uint8]: ...


# the red boxes of D41, in the drawn picture's pixels
def missing_boxes(picture: WellPicture, flips: MapFlips) -> tuple[Box, ...]: ...
```

```python
# smc/ui/image_view.py (additive)
class ImageView:
    # a click's data x, y (D43)
    def on_tap(self, callback: Callable[[float, float], None]) -> None: ...
```

`StandSession` (and `PlatePage`, which forwards it): `mosaics() -> WellMosaics | None` (the builder of the run in hand,
else one from the document's records, else `None`). `ToolView`: `right_view` (the radio), `mosaic_well` (the select),
`mosaic_back` (the button), `on_mosaic_tap(x, y)`; the constants `RIGHT_VIEWS`, `MOSAIC_TITLE`; its public methods are
otherwise unchanged.

#### 30.11.4 Tests

- `tests/unit/test_well_mosaic.py`: frames handed in order make one picture a well, the first frame of the next well
  finishes the last (8 bits kept, the float canvas dropped); a dropped frame (a label not in the plan, a wrong shape, a
  3-D array) is counted and its field missing; the missing fields of a finished well, none while it is imaged; `field_at`
  takes the last placed of two overlapping fields and `None` off every field; `picture_point` round-trips a stage point
  under the four `MapFlips`; `finish("done")` writes every well and its record, `finish("stopped")` the finished wells
  only, a PNG that cannot be written is a sentence and the others are written; `from_records` and `seed` give the
  recorded wells back from their PNGs; a listener that raises inside `put` is dropped by `_FrameListeners` and the scan
  goes on.
- `tests/unit/test_run_document.py`: `mosaics` left out of the dump when empty; `write_mosaic` replaces one well's record
  and keeps the stages and the timeline; `write_stage` keeps `mosaics`.
- `tests/unit/test_tool_page.py`: the radio and the select on `focus` and `going` only when a mosaic exists; *Well*
  draws the picture with its red boxes; the switch at the map's end once per run, the zoom's well first; *Live* switches
  to *Frames*; a click opens the field at `STILL_MAX_SIDE_PX` and *Back to the well* draws the well again; a click off
  every field and an unreadable file change no picture; the state forgotten with the document.
- `tests/test_well_mosaic_demo.py` (`demo-sample`, camera turned 30° and mirrored, plate turned 1.2°): the recipe's
  map scan through the session builds the well's picture, and each isolated simulated cell is within 2 canvas pixels of
  its true position (the measurement of 30.11.1, as a test); the record and the PNG are written, the PNG's pixels
  equal to the picture's. A field that fails cannot be made on a served stand: the unit tests take it.
- `tests/test_tool_demo.py`: after the map's scan the tool shows *Well*; after a STOP in the map's scan and *Try
  again*, the first well's picture is whole and the record count is the wells'.
- `tests/test_dev_ui_snap.py`: the new state's plan and facts.

#### 30.11.5 Docs and failure modes

`docs/ui/tool.md`: the well on the right half (*Frames* / *Well*, the select, a click, *Back to the well*, the red
boxes), and the line "Not in this version: stitched wells" goes. `.claude/skills/ui-check/SKILL.md`: the new state.
Failure modes: FM-38 (the record written on a fresh read), FM-50 (no path in a title), FM-74 and FM-75 (a canvas's
numbers bounded before they are integers: `canvas_of`, `place_frame`), FM-98 (a listener's failure logged by its text),
FM-107 (an older smc refuses `mosaics`), FM-136 (the canvas cut to the well, never to the frames), FM-145 (the tick
draws a well only when its count changed), FM-151 (per view: the view chosen, the well chosen, the switch done), FM-24
(the PNG written atomically, the frame read with the retry on `PermissionError`).

#### 30.11.6 What this does not do

- No mosaic of the 40× scan, of the bench's scans or of a dry run (a dry run takes no frame); no zoomable pyramid.
- No turn of the canvas by the plate's angle (D39); no seam blending: a later frame covers an earlier.
- No mosaic on the `plate`, `ended` and `done` screens (§30.8 D13): the right half is shown on `focus` and `going` only.

### 30.12 The recipe's 10x end: the objects, the 40x fields and their route, the list (#946)

Fixed by #946's plan (design session, 2026-12-09). After the walk at the Ti2-E with the collaborator, the owner
asked for the recipe to go on from the 10x map to the NIS-Elements list with no console and no notebook: the
dark objects found on the 10x frames, the 40x fields chosen from them and their route, with the algorithm's
own defaults, and the list corrected by the plate's 10x-to-40x offset. The collaborator keeps working on the
algorithm without that getting in the way (ADR-0010, `docs/design/algorithms.md` §7.2).

#### 30.12.1 What is known (2026-12-09, `main` `a5ee8c8`)

- **The run document keeps one record per plugin**, the latest start being the provider. After `map` (step 9
  of version 5) the live document holds the 10x `scan-plan` and `scan`; the page's copy of the map is
  `<stem>.focus-map.json`. `cells` reads the latest `scan` provider and runs offline (`reads=("scan",)`,
  `offline=True`), so a `Run("cells", ...)` after `map` reads the map's frames; it does not skip `unlocked`
  frames today (#931 decides, FM-154). The map scan is `autofocus=required`.
- **`route`'s field is its `objective` parameter's**: unset, the scan's (here the 10x); another label, the
  scan's matrix scaled by the pixel sizes of the turret (or, offline, the profile's `[camera]`). For another
  objective than the scan's, every stop has `z_um` and `pfs_offset` `None` and `assumed` says that no offset
  between the objectives is applied. `nis-export` then writes `z_mode` `none` (one flag for the list).
- **`route` records the selector's name in its stage record's `params` only**, as typed (`selector_params={}`
  for the defaults), and in one `assumed` sentence; its result names neither the selector nor its resolved
  parameters, so two records with `{}` made under two releases of the algorithm cannot be told apart.
- **A recipe's `Run` merges three layers**: `merge_pairs(<profile's [suggest.<plugin>]>, <preset's>,
  <recipe's>)` (`StandSession._recipe_run`). `demo-sample.toml` suggests `detector=blobs` for `cells`; a
  preset saved at the bench may carry `model_path`, `fields_per_well` or `selector_params`.
- **A well with no stop** leaves `route` `done` when another well has one; no stop at all is `route`'s
  refusal (`_no_route`). Version 5's done line appends the wells its 40x scan left out
  (`_left_out_of_the_list`); the tool's done screen shows the minutes and the actions, not that line.
- **The demo sample's cells are bright** (`sample_stand.CELL_INTENSITY = +3000`). Measured with
  `smc.selection.dark_objects` at low-mag-survey's defaults on 10x frames (0.65 µm/px, 512 × 512) centred on
  ten cells of B2: bright cells, 0 of 10 found; `CELL_INTENSITY = -2500`, 10 of 10, 7.0 µm across at half
  depth (under low-mag-survey's `cell_min_diameter_um` 8); `-2500` with `cell_radius_um = 6`, 9 of 10, 8.1 µm.
- **The objective shift's convention** is `smc.plugins.objectives.objective_shift_um`: what to add to a
  position found with `origin` to have it with `target` is `target - origin` (m2 §13.2). The demo camera
  centres a feature at its position plus its objective's `[sample] objective_shift_um`.

#### 30.12.2 Decisions

- **D50. Version 6 replaces the 40x end** (the owner, 2026-12-09). One recipe, `plate-to-nis`, one path on
  the tool; no choice of recipe on any screen, and §30.7's "no second recipe" holds. Its steps are version 5's
  as `main` holds them when #946 is built (after #924), with three changes, in this order:
  1. `lay-out`, `scan` and `results` are removed;
  2. each of `scan-objective`, `focus-scan` and `calibrate-scan` is removed unless a step of #924's reads
     what it makes (#924's plan names which; its steps sit between `map` and `lay-out`, see D55);
  3. `objects` and `fields` (D51) go immediately before `export`, which is unchanged.

  The 40x scan by smc stays the bench's (*Lay out the fields*, *Scan*, the cells, `density`, `route`,
  `report`, `nis-export`). `version` is the live version plus one; a timeline of an older version is another
  recipe's, as before (§28.12 D36): the next plate starts a new run document (§30 D10). `dry_run_ends_after`
  stays `"map"`. The first ask's `_turns` names only the turns version 6 makes (FM-14): "and later to
  {scan}" only when a `Turn("scan")` is kept.
- **D51. The two new steps, with no ask:**

  | Key | Title | Action | Closed when |
  |---|---|---|---|
  | `objects` | `The objects on the {map} frames` | `Run("cells", _objects_pairs, own_pairs_only=True)` | `f.unusable("cells")` is `None` |
  | `fields` | `The {scan} fields and their route` | `Run("route", _fields_pairs, own_pairs_only=True)` | `f.unusable("route")` is `None` |

  `_objects_pairs` is `("detector=dark-objects",)`. `_fields_pairs` is `selector=low-mag-survey`,
  `objective=<facts.scan_objective>`, `wall_margin_um=800` and `labels=<the cells record's classes as a
  JSON list>`; no scan objective is `NO_RECIPE_OBJECTIVES`, and no usable `cells` record is refused with
  `the objects were not found on this plate: press Try again`. 800 µm is the wall's exclusion measured on
  the Ti2-E's 10x frames (`docs/algorithms/low-mag-survey.md`, *The wall band*): a stand's number, on `route`,
  which the recipe holds as `WALL_MARGIN_UM`. The labels are read from the record, not named, so that a
  detector registered under `dark-objects` with another class needs no change here.
- **D52. Only the recipe's pairs for those two.** `Run.own_pairs_only: bool = False`; `True` makes
  `_recipe_run` pass the recipe's pairs alone, with neither the profile's `[suggest.<plugin>]` nor the
  preset's: the algorithm runs at its own defaults whatever the bench saved (#946: "the others are the
  algorithm's own defaults"), and a preset's `model_path` cannot meet `dark-objects`' refusal of weights.
- **D53. The algorithm by its registered names.** `plate_to_nis.py` imports nothing of `smc.selection` nor of
  `smc.plugins.cells`; `DETECTOR = "dark-objects"` and `SELECTOR = "low-mag-survey"` are strings, and the
  orderer is `route`'s default. A detector or a selector registered under those names (a stand-in in a test,
  the collaborator's next release) runs with no change of the stand's code.
- **D54. The identity in the run document.** The detector's is the `cells` record's (`model`,
  `model_sha256`, `classes`, its stage record's `params`; #931). The selector's and the orderer's go into
  `RouteResult` as two fields, `selector: AlgorithmUse | None = None` and `orderer: AlgorithmUse | None =
  None`, filled by every `route` run (`most-cells` and `nearest` included), where `AlgorithmUse` holds the
  `name` and `params`, the validated `Params` dumped with every default resolved (`model_dump(mode="json")`).
  A record written before loads, with `None`. Two lists are compared by these and the detector's
  `model_sha256`.
- **D55. The offset: one owner per step.** #924 is built first and owns: the slot that holds the plate's
  offset, the step(s) that measure it (between `map` and `lay-out` in version 5, at the scan objective, so
  that version 6 keeps them where they are), `nis-export` applying it, and `NisExportResult.offset_um:
  tuple[float, float] | None = None`, the `(x, y)` µm added to every route stop, `None` when none was
  applied (with its `assumed` line). The convention is `objective_shift_um`'s: scan objective minus map
  objective, added to the route's positions. #946 owns: those steps kept in version 6 (D50), the done screen's
  line when `offset_um` is `None` (D57), and the walk on `demo-sample` that compares the list with the cells
  (30.12.4).
- **D56. No Z and no autofocus offset in the list** (the owner, 2026-12-09, to be read again after the visit
  of 2026-12-10). `route` at the scan objective from a 10x scan gives none, and `nis-export` writes `z_mode`
  `none`: nothing is built for it. The done screen says what the operator does in NIS-Elements (D57). A
  change after the visit is an edit of this decision and of #946's plan before `/develop`.
- **D57. What the run's end says**, from the pure `done_notes(document, *, map_objective, scan_objective) ->
  tuple[str, ...]` in `plate_to_nis.py`. For each well of the map's `scan-plan` with no stop in the `route`
  record, in the plan's order, the first cause that holds:
  1. none of its frames in the `scan` record is `locked`: `NOT_LOCKED`;
  2. the `cells` record holds no object in it: `NO_OBJECT`;
  3. otherwise: `NO_FIELD`, with the well's count of objects.

  Then `OFFSET_NOT_MEASURED` when the `nis-export` record's `offset_um` is `None`, and `NO_Z` when its
  `z_mode` is `none`. A record that does not validate adds nothing (as `_left_out_of_the_list`). The
  session's done line appends the wells' lines (`; left out of the list: ...`) as version 5 did; the tool's
  done screen draws every note, one line each, under the done line and above the link. The other wells'
  list is written in every case: a well is never a reason to fail `fields` or `export`.
- **D58. A STOP during `objects` or `fields`** ends the step `stopped`; *Try again* runs the step again from
  its first action, `cells` resuming from its partial file (#931) and a `route` that ended `done` kept
  (FM-236).
- **The dry run's line, as version 7 built it** (§28.8 D14 quotes version 2's): `RECIPE_DRY_RUN_END` in
  `smc.ui.guide`, `a dry run ends after the focus map: it takes no frame, so the map, the shift to {scan}, the
  objects, the {scan} fields and the list need the stand`, `{scan}` the profile's `[recipe] scan_objective`. The
  session prefixes it with `Run the recipe: `. Versions 8 and 9 (§34, §30.14) keep it word for word: the choice
  and the focus at the scan objective come after the map, and the line does not list the operator's questions.

The texts (`{well}` the well, `{map}` and `{scan}` the objectives' labels, `{n}` a count, `{selector}`
`SELECTOR`):

- `NOT_LOCKED`: `{well}: the autofocus was not locked on its {map} frames, so its objects were not read and it
  is not in the list; scan it again on a new plate`
- `NO_OBJECT`: `{well}: no object was found on its {map} frames, so it is not in the list; check on the bench
  that the well holds cells and that the map is in focus`
- `NO_FIELD`: `{well}: {n} objects were found on its {map} frames, but {selector} kept no {scan} field there,
  so it is not in the list`
- `OFFSET_NOT_MEASURED`: `The list is not corrected for the shift between {map} and {scan}, which was not
  measured on this plate: in NIS-Elements the cells may lie off the centre of their fields.`
- `NO_Z`: `The list carries no Z and no autofocus offset: in NIS-Elements, focus at {scan} and switch the
  Perfect Focus on before you start the acquisition.`

#### 30.12.3 Interface

```python
# smc/recipes/shape.py
@dataclass(frozen=True, slots=True)
class Run:
    plugin: str
    pairs: Callable[[RecipeFacts], tuple[str, ...] | str] = no_pairs
    into: Literal["run-doc", "objective-doc"] = "run-doc"
    count_cells: bool = False
    in_dry_run: str | None = None
    asks: AskFor | None = None
    rerun_unless_closed: bool = False
    skip_when: Callable[[RecipeFacts], str | None] | None = None
    own_pairs_only: bool = False  # D52
```

```python
# smc/recipes/plate_to_nis.py
DETECTOR: Final = "dark-objects"
SELECTOR: Final = "low-mag-survey"
WALL_MARGIN_UM: Final = 800.0
NOT_LOCKED: Final[str]
NO_OBJECT: Final[str]
NO_FIELD: Final[str]
OFFSET_NOT_MEASURED: Final[str]
NO_Z: Final[str]


def done_notes(
    document: RunDocument, *, map_objective: str | None, scan_objective: str | None
) -> tuple[str, ...]: ...
```

```python
# smc/plugins/slots/route.py
class AlgorithmUse(BaseModel):
    name: str
    params: dict[str, JsonValue]
```

`RouteResult` gains `selector` and `orderer` (D54); `NisExportResult` gains `offset_um` (#924, D55).

#### 30.12.4 Tests

- `tests/unit/test_recipe_plate_to_nis.py`: the step keys of version 6 in order; the pairs of `objects` and
  `fields`, `own_pairs_only` on both; the labels read from a record's classes; the refusals; `_turns` without
  a scan turn; the module imports nothing of `smc.selection` or `smc.plugins.cells` (a subprocess).
- `tests/unit/test_wells_left_out.py`: `done_notes`' three causes and their order, a well with a stop says
  nothing, the offset and Z lines on and off, a record that does not validate adds nothing.
- `tests/unit/test_route_algorithm_identity.py`: `selector` and `orderer` with resolved defaults, for
  `most-cells` and for a stand-in; a record without them loads.
- `tests/test_recipe_ten_x_end_demo.py` (`demo-sample`, through the tool's page as `tests/test_tool_demo.py`):
  the recipe to `done` with a stand-in detector and a stand-in selector under the two names; the list on the
  cells with the real algorithm, dark cells and an objective shift larger than half a 40x field; a STOP in
  `objects` and *Try again*; a well with no object.

#### 30.12.5 What this does not do

- No choice of recipe, of detector or of selector on the tool; no parameter of the algorithm but `route`'s
  `wall_margin_um`, `objective` and `labels`.
- No Z or autofocus offset in the list (D56); no 40x scan by smc on the tool.
- No offset measured here (#924), no point names (#919), no choice on the well's mosaic (#947).

### 30.13 Several wells at their own planes in one 10x map (#926)

Fixed by #926's plan (design session, 2026-12-11; the lead's two choices of that day are D61 and D66). Idea
#912 decided with the owner (2026-12-09): the first well is focused by hand (the two passes, the first lock
seeded as #925 made it), each next well is focused by a sweep of `focus-on-cells`' kind at the map objective
around the first well's plane, the operator sees the result and confirms it or focuses by hand, and each well
is mapped at its own autofocus offset. Today one lock offset maps every well, while under one offset the
cells' Z spans 13.6 µm over C5 alone (#839), and two wells can differ more.

#### 30.13.1 What is known (2026-12-11, `main` `5b37cf8`)

- **The map step** (version 6, #946 makes version 7 and keeps it) is `Turn("map")`, `GoTo()` (the first well
  clicked), `Engage()` (the layer's engage at the offset in place, which the operator's lock at `focus-map` made
  seen), `Run("scan-plan")` over every well clicked, `Run("scan", autofocus=required, mosaic=True)`. The scan
  switches the autofocus off at each well's wall and engages it again at the offset in place (`scan/plugin.py`,
  the wall engage), so every well is mapped at the operator's one offset. Each `ScanFrame` already records its
  `z_um` (the drive's read before the snap), `focus` and `pfs_offset`.
- **The `_seen` gate** (m2 §12.2 D1) refuses `engage()` at an offset not read locked, with the same objective,
  since this `Microscope` was opened; it is active only on a stand that declares
  `engage_drives_z_to_offset` (the Ti2-E). **A locked `focus_by_um(dz)`** moves the offset by `dz ×
  offset_per_um[<objective>]` and relocks; the relock reads the lock at the new offset, which records it seen
  (m2 §3.5, `mm.py` `_focus_by`). `set_offset_native` with the autofocus off is free and moves no Z. The
  Ti2-E's 10x factor is 5.9 units/µm, measured between 5.9 and 10.8 (`nikon-ti2.toml`): a correction can fall
  short by up to 45 %.
- **`focus-on-cells`** (m3 §21) sweeps the drive with the autofocus off around the Z read first, finds the
  peak (`find_peak`: `peak`, `flat`, `at-edge`, `two-peaks`), and relocks at the **unchanged** offset: it never
  turns a sweep into an offset. It takes no well, and its record, keyed by its name, holds one sweep. Its rule
  was measured at the 40x only (session 6); nothing at the 10x.
- **Measured on `demo-sample`'s frames** (512 × 512 at 0.65 µm/px, B3's centre, `find_peak` on Brenner): a
  sweep of ±30 µm at 2 µm (31 planes) finds the plane within 0.1 µm when it lies up to 25 µm from the centre,
  and says `at-edge` at 28 µm and beyond; ±10 µm at 1 µm (the plugin's default) finds it up to 5 µm and says
  `at-edge` from 10 µm. The demo's blur is `|z| / 10` px whatever the objective: these say that the rule runs,
  not what the 10x at the Ti2-E needs.
- **`demo-sample`'s autofocus holds nothing**: `DAutoFocus` locks at once and leaves Z where it is; its offset is
  a stored number; across wells under the lock Z does not change (a two-well map: both wells' frames at the
  one Z). Its cells lie on one plane at Z 0 in every well (`synthetic.py`, `blur_px = min(|z| / 10, 32)`).
- **Measured, a lock that follows the offset on `demo-sample`** (a prototype of D67, `Microscope.override(
  Autofocus, ...)` with a wrapper that is also a `ZInterlock`, the profile given `offset_per_um = 10` for both
  objectives): the facade's `_interlock()` returns the wrapper; `drive.engage_autofocus` at Z 7 with offset 0
  ends at Z 0.0; a locked `focus_by_um(15)` sets the offset to 150 and Z to 15.0; an XY move of 9 mm under the
  lock leaves Z at 15.0; a Z move under the lock is undone by the relock (Z 15.0 again); an engage at offset 50
  from Z −20 ends at Z 5.0.
- **The recipe asks for a well** only through `Run.asks` (`AskFor`, m5 §28.9 D17): a `Run` that ends `failed`
  waiting for one well makes the session drive there (`goto-well`, which switches the autofocus off) and ask
  `ask <key> <well>`; the next click answers and runs the `Run` again. Only `scan` is run again with
  `resume=True` (`_recipe_scan`); the generic `_recipe_run` refuses a plugin whose record holds a reachable
  checkpoint (`_prepare`, FM-172). The answers stand: a run that waits again for a well already answered in
  the step ends the step on the plugin's own words (`ask_after`).
- **The tool** (§30) shows one button per screen; at a question it is `In focus: go on`. *Lock the autofocus*
  shows only when the question is `focus-map` (`_ASK_KEY_LOCK`). Its Z buttons are `drive.jog_z`: under the
  lock on the Ti2-E the relock undoes them, so a focus under the lock is made with the stand's knob.
- **The operator's actions** are the `answered` events (`timeline_summary`). Version 7 asks `plate-on` and
  `focus-map`: two actions for any number of wells.

#### 30.13.2 Decisions

- **D59. One new tool, `well-planes`**, `smc.plugins.well_planes`, slot `well-planes`, `reads=("plate",)`,
  `requires=(XYStage, ZStage, Camera, Autofocus)`. It is not `focus-on-cells` with a well: it moves between
  wells, turns a sweep into an offset, asks, and resumes; `focus-on-cells` stays the tool that sweeps where the
  stage is. It reuses `focus-on-cells`' algorithm and loop (`plan_planes`, `score_frame`, `find_peak`,
  `check_sweep_bounds`, `switch_off_for_sweep`, `sweep`, `move_checked`), never copies them. Its pure part
  (ADR-0004) is `smc/plugins/well_planes/algorithm.py`: `asked_for_peak`, `next_correction` and `source_of`
  (30.13.3). Usable from the bench too, with `wells` typed.
- **D60. What it does, fresh.** Before anything moves it refuses, with what to do: no `wells`; a usable `plate`
  missing; no autofocus, or one that cannot engage (`can_engage()` false, the Definite Focus); the autofocus not
  locked (`lock the autofocus on the cells in {first} first`); the stage not inside the first well (the XY read,
  the plate at the objective in place, `plate_for_objective`); the sweep beyond the jog limit. Then:
  1. **The reference**: the first well's offset and Z, read under the lock where the stage stands (the map
     step's `GoTo` and `Engage` put it there), as a `WellPlane` of source `reference`.
  2. **Each next well**, in the order given: STOP looked at; the autofocus switched off and read back
     (`switch_off_for_sweep`); one XY move to the well's centre in the frame of the objective in place; the
     offset set to the reference's (autofocus off: no Z moves); `engage()` (the `_seen` gate applies; a
     refusal propagates, FM-64). An engage that does not lock is asked by hand (`no-lock`).
  3. **The sweep** around the Z read under that lock, `range_um` and `step_um` (D62), the autofocus off, with
     `focus-on-cells`' bounds and landing checks. The sweep's own frame of its best plane is written to the
     run's folder as `<well>.tif` (FM-285); a plane off its target is left out (§30.13.7, D80 to D83).
  4. **A peak**: `engage()` again at the reference's offset (Z back to the centre's plane), then corrections:
     while `next_correction(best_z_um, z_now_um)` is a number and fewer than `MAX_CORRECTIONS` (3) were made,
     a locked `focus_by_um(dz)`, and Z read again under the lock. Within `PLANE_TOLERANCE_UM` (1.0 µm) of the
     peak: asked `confirm`. Still outside after three: asked `off-target`. The 10x factor's spread (45 %) is why
     there is a loop and not one move; each relock records its offset seen (D1 of m2 §12.2).
  5. **No peak** (`flat`, `at-edge`, `two-peaks`): `engage()` again at the reference's offset, so that Live shows
     the well at the first well's plane, then asked by hand with that outcome.
  6. **Asked**: the checkpoint (`WellPlanesCheckpoint`, the planes so far, the asked well, why, the sweep, the
     offset read after the corrections, the Z left) is saved, and the run ends `failed` with
     `waiting for the operator in {well}: {why}`: the recipe's `AskFor` asks (D63).

  Each well is finished before the next is swept (D61). One well given: the reference only, no move, no ask.
- **D61. One confirmation per well, in the well** (the lead, 2026-12-11, chosen over one confirmation of every
  well at the end on a new screen). The stage stays in the well swept and Live shows it at the plane found, so
  the operator judges the cells themselves; the next well is swept after the answer. Two wells cost one focus
  and one confirmation; *n* wells, one focus and *n* − 1 confirmations, each after a sweep of about 31 planes
  (not timed at the stand).
- **D62. The sweep: ±30 µm at 2 µm** (`WellPlanesParams.range_um = 30.0`, `step_um = 2.0`, 31 planes; the
  bounds are `focus-on-cells`' own, `MAX_RANGE_UM` 50 and `sweep_size_problem`). **Assumed**, not measured at the
  10x: 2 µm is about a third of the 10x's depth of field (NA 0.3: about 6 µm), ±30 µm is twice C5's span under
  one offset (13.6 µm) plus margin, and the demo's frames find a plane up to 25 µm off (30.13.1). The plugin's
  defaults are these; a stand changes them by `[suggest.well-planes]` once a visit has measured them. The recipe
  passes only `wells`. The run's `assumed` says the range and step are not measured at the 10x.
- **D63. The question, by why** (`AskFor("well-plane", ...)`, the key `ask well-plane <well>`). The subject is
  `asked_plane(document)`'s well: the `well-planes` record `failed` with a checkpoint that validates. The text:
  - `confirm`: `CONFIRM_PLANE`;
  - `flat`, `at-edge`, `two-peaks`, `no-lock`, `off-target`: `FOCUS_PLANE_BY_HAND` with the reason's words.

  Each text with the `Run the recipe: ` prefix, the Ti2-E's labels and the worst numbers (`-30.0 µm`) is at most
  200 characters (FM-205). *Lock the autofocus* shows at these questions too (`shows_the_lock(ask)`: `focus-map`,
  or a key that starts `well-plane `).
- **D64. The answer, on resume** (`resume=True`, D65). For the asked well:
  1. the stage not inside it (a *Try again* that went through the step's `GoTo` to the first well): switched
     off, moved to its centre, and `engage()` at the offset in place;
  2. inside it with the autofocus off: Z read; more than `PLANE_TOLERANCE_UM` from the Z the run left is
     refused with `Z_MOVED_UNLOCKED`, nothing engaged, the checkpoint kept (FM-118: a lock now would drive Z to
     the offset's plane, not to where the operator focused); otherwise `engage()` at the offset in place;
  3. inside it and locked: nothing sent.

  Then the offset and Z are read under the lock: the well's plane. Its source is `source_of(asked, offset,
  sweep_offset)`: `sweep` when asked `confirm` and the offset is within `SAME_OFFSET_NATIVE` (0.5 units: the
  Ti2-E's offset holds whole units, FM-119) of the one the corrections left, else `operator`. An engage that
  does not lock: `PluginRunError` with `lock the autofocus on the cells in {well}, then press Try again`, the
  checkpoint kept. The next wells then go on as in D60.
- **D65. The session resumes a `Run` with `asks`**, not only the scan. In `_recipe_run`, for an action with
  `asks`, `resume` is `reachable_checkpoint(plugin, doc, ...) is not None`, passed to `_prepare` and
  `_run_plugin` as `_recipe_scan` does (FM-172: a click never discards a checkpoint). `_keeps_what_it_made`
  still comes first: a `done` record this step made is kept, so a restart of the map after its scan failed or
  was stopped asks nothing again (FM-236).
- **D66. `demo-sample` can place each well's cells at its own Z, and its lock can follow the offset**, both off
  in the shipped profile (the lead, 2026-12-11: commented, with an example; a later issue turns them on). Two
  `[sample]` keys:
  - `well_plane_um: dict[str, float] = {}`: the Z of a well's cells, µm; a well not named is at 0. Keys are wells
    of the sample's plate (normalised, `normalise_well`), values finite and within ±`MAX_WELL_PLANE_UM` (200).
    `StandSampleCamera.snap` renders at `z − plane(well_at(x, y))` (plastic: 0).
  - `lock_follows_offset: bool = False`: D67's lock. True with no `[autofocus] offset_per_um` is a
    `ProfileError` naming both keys.

  `sample_lines` (`smc doctor`) names the planes and the lock when set; m1 §9's "one flat plane at z = 0" holds
  for a profile that sets neither.
- **D67. `SampleLock`** (`smc/testing/sample_stand.py`), installed by `install_sample` when
  `lock_follows_offset` is true, through `Microscope.override(Autofocus, ...)`. It implements `Autofocus` and
  `ZInterlock` by delegating every call to the stand's own autofocus (so the layer's guards and the `_seen` gate
  run as they do), and after each call that ends locked (`engage()` true, `relock`, a locked `focus_by_um`,
  `set_offset_native` or `offset_by_native` while locked) it sets the focus drive through the core to
  `offset_native() / offset_per_um[<objective>]`: every well's bottom at Z 0, as PFS follows the bottom. A locked
  `focus_by_um` returns the Z read after that. No factor for the objective in place: Z is left where it is, with
  a WARNING. A dry run follows nothing. It is the demo's simulation of FM-118's lock, not a model of PFS's
  search, its range or its delay.
- **D68. `ScanParams.well_offsets: dict[str, float] | None = None`**: each well's autofocus offset, native
  units. Refused unless `autofocus` is `required` or `if-engaged`; refused before anything moves when a well of
  the plan has none or a key is no well of the plan. In a well with an offset, every engage the scan makes (the
  wall's, a relock after a lost lock, the first field after a resume) is made at that offset: with the
  autofocus off, the offset read is set to the well's when it differs by more than `SAME_OFFSET_NATIVE`; a lock
  found engaged at another offset at the well's first field is switched off, set, and engaged again. The `_seen`
  gate decides; a refusal ends the scan in the layer's words, as any refused engage does: a well is never
  mapped at an offset the lock has not seen. The frames' `pfs_offset` records it.
- **D69. Version 8 of `plate-to-nis`** (the live version plus one: #946's is 7). The map step becomes `Turn("map")`,
  `GoTo()`, `Engage()`, **`Run("well-planes", _planes_pairs, asks=AskFor("well-plane", ...), skip_when=
  _no_planes_in_a_dry_run)`**, `Run("scan-plan")`, `Run("scan", _map_scan_pairs, ...)`. `_planes_pairs` is
  `wells=<the wells clicked, in click order, as JSON>`. `_map_scan_pairs` adds `well_offsets=<JSON>` from the
  `well-planes` record when it is usable (`done`), and refuses with `PLANES_MISSING` otherwise. A dry run skips
  the step (`not needed: a dry run measures nothing, so the wells are mapped at {first}'s offset`) and passes no
  offsets. The first ask (`ASK_PLATE_ON`) and `_turns` are unchanged: the step turns nothing. The module
  docstring gets a **Version 8** paragraph. A timeline of version 7 is another recipe's (§28.12 D36).
- **D70. What the run records.** The `well-planes` record: each well's `WellPlane` (its source, Z, offset, the
  sweep's curve and difference, why it was asked). The map's frames: each frame's `z_um` and `pfs_offset`. The
  scan's stage record: `well_offsets` in its `params`. Nothing is kept beyond the run document: an offset is
  never carried to another opening of the stand (m2 §12.2 D1, *not chosen*).

The texts (`{well}` the well, `{map}` the map objective's label, `{first}` the first well clicked, `{dz}` the
difference signed with one decimal, `{range}` the half-range):

- `CONFIRM_PLANE`: `smc focused {well} at {map}, {dz} µm from {first}'s plane: check the cells with Live; if they
  are not sharp, lock the autofocus and turn the focus knob, then go on.`
- `FOCUS_PLANE_BY_HAND`: `smc found no sharp plane of cells in {well} at {map} ({why}): lock the autofocus, focus
  on the cells with the focus knob, then go on.`
- `why`: `flat`: `no peak within {range} µm of {first}'s plane`; `at-edge`: `the sharpest plane at the sweep's
  edge`; `two-peaks`: `two planes of cells`; `no-lock`: `the autofocus did not lock there`; `off-target`: `the
  lock did not reach the plane it found`.
- `Z_MOVED_UNLOCKED`: `Z was moved in {well} with the autofocus off, and a lock would leave that plane: lock the
  autofocus there, focus with the focus knob, then press Try again`.
- `PLANES_MISSING`: `the wells' planes were not measured: press Try again`.

#### 30.13.3 Interface

```python
# smc/plugins/slots/well_planes.py
PlaneSource = Literal["reference", "sweep", "operator"]
AskedWhy = Literal["confirm", "flat", "at-edge", "two-peaks", "no-lock", "off-target"]


class WellPlane(BaseModel):
    well: str
    source: PlaneSource
    z_um: float  # read under the lock, after the plane was taken
    pfs_offset: float  # read back, native units
    dz_um: float | None = None  # the sweep's peak minus its centre; None without a peak
    sweep: FocusSweep | None = None
    asked: AskedWhy | None = None


class WellPlanesResult(PluginResult):
    objective: str | None
    reference: str
    planes: tuple[WellPlane, ...]  # in the order of `wells`


class WellPlanesCheckpoint(BaseModel):
    planes: tuple[WellPlane, ...]
    asked_well: str
    asked: AskedWhy
    sweep: FocusSweep | None
    dz_um: float | None
    # the offset the corrections left; None when asked by hand
    sweep_offset: float | None
    left_z_um: float
    range_um: float
    failed_sweep: SweepSoFar | None = None  # §30.13.7 D83
```

```python
# smc/plugins/well_planes/algorithm.py (pure)
PLANE_TOLERANCE_UM: Final = 1.0
MAX_CORRECTIONS: Final = 3
SAME_OFFSET_NATIVE: Final = 0.5


# "confirm" for a peak, else its outcome
def asked_for_peak(peak: Peak) -> AskedWhy: ...


# None within the tolerance
def next_correction(best_z_um: float, z_now_um: float) -> float | None: ...


def source_of(
    asked: AskedWhy, offset: float, sweep_offset: float | None
) -> PlaneSource: ...
```

```python
# smc/plugins/well_planes/plugin.py
class WellPlanesParams(PluginParams):
    wells: list[str]  # at least one, unique, normalised; the first is the reference
    range_um: float = 30.0
    step_um: float = 2.0
    score: ScoreName = "brenner"
```

```python
# smc/recipes/plate_to_nis.py
CONFIRM_PLANE: Final[str]
FOCUS_PLANE_BY_HAND: Final[str]
Z_MOVED_UNLOCKED: Final[str]
PLANES_MISSING: Final[str]


# the asked well, as asked_well reads the scan's
def asked_plane(document: RunDocument) -> str | None: ...
```

```python
# smc/plugins/scan/plugin.py
class ScanParams(PluginParams):
    well_offsets: dict[str, float] | None = None  # D68
```

```python
# smc/hardware/profile.py, SampleSection
well_plane_um: dict[str, float] = Field(default_factory=dict)  # D66
lock_follows_offset: bool = False
```

`smc/testing/sample_stand.py`: `class SampleLock` (D67); `StandSampleCamera(..., well_plane_um=...)`.
`smc/ui/tool_page.py`: `shows_the_lock(ask: str | None) -> bool` replaces the comparison with `_ASK_KEY_LOCK`.

#### 30.13.4 Tests

- Pure: `asked_for_peak` for each outcome; `next_correction` at, inside and outside the tolerance, both signs;
  `source_of` for a confirmation kept, a knob turned, a hand focus.
- `SampleLock` and the planes: a well's cells sharp at its own plane and blurred at the others'; the lock at
  the offset's plane; a locked `focus_by_um` followed; an XY move under the lock keeps Z; a Z move under the lock
  undone; the demo's autofocus unchanged without the key; the two profile refusals.
- A declared `FakeCore` stand (the Ti2-E layout): each well's offset seen by its correction's relock; the scan
  refuses an offset not seen with nothing switched on.
- `well-planes` on `demo-sample` with B2 at 0 and B3 at +15 µm (a written variant of the profile): B3 found within
  `PLANE_TOLERANCE_UM` of +15 and asked `confirm`; the answer kept as `sweep`; a knob turn (a locked
  `focus_by_um`) before the answer kept as `operator`; a well at +45 µm asked by hand (`at-edge`); Z moved with
  the autofocus off refused on resume; a STOP during the second well's sweep resumed without the first measured
  again; a dry run skipped.
- The recipe through the tool on that variant: every map frame of each well within 2 µm of its plane; two
  wells, three answers (`plate-on`, `focus-map`, one `well-plane`); one well, two; the record's planes and
  offsets equal the frames'; a STOP in the map scan and *Try again*: no new question, the planes kept, the scan
  continued at each well's offset; a well focused by hand mapped at the operator's plane.
- `ScanParams.well_offsets`: its refusals; a line in `test_preset_from_document.py` (#731).

#### 30.13.5 Failure modes

FM-12 and FM-223 (the autofocus off before every move between wells), FM-14 (no turn added: the first ask is
unchanged), FM-19 (a lock state that cannot be read is not locked), FM-64 (a halt or a refusal passes), FM-70
(the checkpoint and the planes replaced whole), FM-90 (a correction through the offset keeps Z's guards:
`focus_by_um`'s jog guard and the offset's own), FM-98 (texts, no exception kept), FM-118 (D64's refusal, D67),
FM-119 (`SAME_OFFSET_NATIVE`), FM-154 (only locked frames make the map, unchanged), FM-172 and FM-236 (D65),
FM-205 (D63's bound), FM-207 (each well's plane is measured in that well, never carried from another), FM-285
(the frame of each decision kept).

#### 30.13.6 What this does not do

- No well focused with no operator (#840): every well but the first is confirmed.
- The sweep's range and step are not measured at the 10x (D62); the Ti2-E's visit does that, and the profile
  holds the result.
- No offset carried across an opening of the stand: after a reconnect between `well-planes` and the map's scan,
  the scan refuses the next well's offset (unseen since the opening) in the layer's words, and the plate is
  started again (§30 D10).
- No Z or autofocus offset in the NIS list (§30.12 D56 holds); no 40x focus.
- The tool's Z buttons under the lock still move the drive, which the Ti2-E's relock undoes (#839): the
  questions say *focus knob*.
- `demo-sample`'s planes and lock are off as shipped (D66).

#### 30.13.7 A late Z read in a well's sweep (#1044)

Fixed by #1044's plan (design session, 2026-12-16), from Ti2-E session 10 (2026-12-15, F12, F13): the first
`well-planes` at the stand failed twice in C3 on an 8 µm Z read (#838's misses), once on the move to the peak
after a sweep that had found it, and the run went on with one well.

**What is known** (`main` `f7fc580`):

- **The move that failed was made for a picture.** After the sweep, `_measure` moved Z to the peak with
  `move_checked` only to snap the frame it keeps (D60 step 3); `engage()` then took Z back to the centre's plane,
  and the corrections reach the peak from there (D60 step 4). A `FocusDriveOffTarget` on that move ended the well.
  **Reproduced on a `FakeCore` stand** (`test_well_planes_seen.py`'s rig, B3's cells at +15 µm, the 32nd Z set,
  the one after the 31 planes, read 8 µm off twice): `the focus sweep in B3 ended (FocusDriveOffTarget: Z read
  23.00 µm after a move to 15.00 µm and 23.00 µm 0.3 s later, more than 0.50 µm away)`, the checkpoint's `sweep`
  null, 31 snaps.
- **One plane off its target ends the sweep.** `sweep` raises the first `FocusDriveOffTarget` of a plane
  (m3 §21.4); the sweep scores each plane at its readback, so a plane read off is a point to leave out, not a
  reason to lose the others.
- **On that rig** the lock moves Z on the core's store, not through `setPosition`: the 31 planes and the move
  after them are the only Z sets of a well (32), so a landing made off for the next set only reaches exactly the
  move a test names.
- **Measured, `find_peak` with planes left out** (the rig's curve, a Gaussian of 6 µm in Brenner, 31 planes of
  ±30 µm at 2 µm, the true plane from 10 to 20 µm by 0.1 µm): every plane landed, the peak is within 0.03 µm;
  **one** plane left out among the five planes the peak is made from (the landed planes `best_index - 2` to
  `best_index + 2`: the three of the smoothed best, and the neighbours of its two smoothed neighbours), within
  1.0 µm (half a step); one left out farther away, unchanged. **Two** left out there: 12 and 14 µm gave 17.0 µm,
  16 and 18 µm gave 13.0 µm, both 2 µm from the plane at 15, beyond `PLANE_TOLERANCE_UM`.

**Decisions:**

- **D80. The frame kept is the sweep's own frame of its best plane** (`Peak.best_index`, counted among the planes
  that landed), in every outcome: no move and no snap after the sweep for the picture. `<well>.tif`'s metadata
  `z_um` is that plane's readback, `score` its score. The refined peak lies within half a step (1 µm at the
  default) of that plane, a sixth of the 10x's depth of field (D62). `sweep`'s `on_plane` hands each frame over;
  the tool keeps the frames of the planes that landed until the sweep ends (31 at the defaults, at most
  `MAX_PLANES`). D60 step 3's "at the centre (otherwise)" no longer holds.
- **D81. Z goes back to the centre before the relock, and a miss there is a WARNING.** After the sweep, Z is
  moved to the centre (the plane the lock held) with `move_checked`, so that the relock starts where it held, as
  `focus-on-cells` does before its relock (m3 §21.7). A `FocusDriveOffTarget` on that move is a WARNING naming
  both reads, and the well goes on to `engage()`, its corrections and its question: the relock drives Z itself,
  and the corrections and the answer read Z under the lock. A `HardwareError` on it ends the well (D83).
- **D82. A plane off its target is left out, and the sweep ends only when too few are left where the peak is
  made.** `well-planes` passes `sweep(..., on_off_target=...)` (m3 §21.4): a plane whose readback, read again
  once, is still off its target is neither snapped nor scored, its target is kept as left out with a WARNING, and
  the sweep goes on. After it, in this order (`well_planes/algorithm.py`, pure):
  1. `too_few_landed(landed, planned)`: fewer than `MIN_PLANES` (9) planes landed ends the well (`find_peak`
     needs them to read its noise): `only {landed} of {planned} planes of the sweep landed on their target, fewer
     than 9`.
  2. `find_peak` on the planes that landed.
  3. For a `peak` only, `left_out_near_peak(landed_z_um, left_out_um, best_index)`: the targets left out that lie
     strictly between the landed planes `best_index - 2` and `best_index + 2`. More than `LEFT_OUT_NEAR_PEAK` (1)
     ends the well: `{n} planes next to the peak at {z} µm did not land ({targets} µm): the peak is not
     bracketed`. One is allowed: measured, it moves the peak by at most half a step, and the operator confirms
     the plane in the well (D61).

  Any other outcome (`flat`, `at-edge`, `two-peaks`) stands as it is, with its planes left out: the operator
  focuses by hand. The planes left out are counted in the record: `FocusSweep.left_out_um`, the targets, in the
  order of the sweep. One late read costs that plane; nothing else changes.
- **D83. The curve read so far is in the record on every path that ends a started sweep** (the autofocus
  switched off for it): too few planes, too many next to the peak, a `HardwareError` in the sweep, on the return
  (D81) or in the frame's write, and a halt, a STOP or a layer's refusal. Before the `PluginRunError` is raised,
  or the halt passes, the checkpoint is saved again with `failed_sweep`: the well, the score, the centre, the
  readbacks and scores of the planes that landed (none is allowed), the targets left out, the refined peak when
  `find_peak` had found one, and what ended it (`<Type>: <first line>`, or the tool's own reason for D82's two
  ends). A `RunDocumentError` from that save, before a halt, a STOP or a refusal, is a WARNING and the original
  passes as it is (FM-64). The failure's text gains `; the curve read is kept in the checkpoint ({n} planes,
  peak at {z} µm)` (`, peak at ...` only with one). An `AutofocusStillOn` from the switch-off read nothing and
  saves nothing new. The next save replaces the checkpoint whole (FM-70): a resume that measures the well again
  keeps no `failed_sweep`, and the stage record of the failed attempt is where the curve is read.
- **D84. `focus-on-cells` and the scan's `cell_focus` do not follow here.** `sweep`'s `on_off_target` defaults to
  `None`, which raises as before, so both keep their behaviour and their records: `FocusSweep.left_out_um` is
  left out of a dump when empty, and a scan's `FieldFocus` is written as before (FM-107). The scan loses one
  field to a failed sweep, recorded, and goes on (m3 §21.6): the scan's grain of "one late read costs one plane",
  and its move after the sweep is to the frame's own Z, the measurement itself. `focus-on-cells` has the same
  picture move (to the best plane for `best.tif`, then the relock): #1062, after this.

**Interface:**

```python
# smc/plugins/cell_focus/loop.py (m3 §21.4)
def sweep(
    z: ZStage,
    camera: Camera,
    planes_um: Sequence[float],
    step_um: float,
    score: ScoreName,
    *,
    raise_if_stopped: Callable[[], None],
    wait_s: Callable[[float], None],
    on_plane: Callable[[int, float, npt.NDArray[Any]], None] | None = None,
    # #1044: (k, target_um, reason); the plane is left out and the sweep goes on
    on_off_target: Callable[[int, float, str], None] | None = None,
) -> tuple[tuple[float, ...], tuple[float, ...]]: ...
```

```python
# smc/plugins/slots/cell_focus.py (m3 §21.5): FocusSweep gains, last
left_out_um: tuple[float, ...] = ()  # the targets left out, in the sweep's order
```

```python
# smc/plugins/slots/well_planes.py
class SweepSoFar(SlotValue):
    well: str
    score: ScoreName
    centre_um: float
    z_um: tuple[float, ...]  # the readbacks of the planes that landed, increasing
    scores: tuple[float, ...]  # as long as z_um
    left_out_um: tuple[float, ...]
    best_z_um: float | None  # the refined peak, when find_peak had found one
    error: str  # what ended the sweep, one line
```

```python
# WellPlanesCheckpoint gains, last, left out of a dump when None
failed_sweep: SweepSoFar | None = None
```

```python
# smc/plugins/well_planes/algorithm.py (pure)
LEFT_OUT_NEAR_PEAK: Final = 1


def too_few_landed(landed: int, planned: int) -> str | None: ...


def left_out_near_peak(
    landed_z_um: Sequence[float], left_out_um: Sequence[float], best_index: int
) -> tuple[float, ...]: ...
```

`smc.testing.FakeCore.make_landings_off(label, offset_um, *, reads, sets: int | None = None)` (m2 §16.2 D9):
`sets`, when given (at least 1), is how many next `setPosition(label, ...)` owe the off reads, after which the
device reads its targets again; `None` keeps every set owing them, as before.

**Tests:** on the rig of `test_well_planes_seen.py`, with `make_landings_off("Z", 8.0, reads=2, sets=...)` set
from the camera's frame source after the snap before the move it names: a miss on the move after the sweep (it
fails on the code before this section: the reproduction above), on a middle plane (the centre's), on the plane
next to the peak (14 µm), on the two planes next to it (12 and 14 µm: the well ends, the curve in the record),
and on every plane (`sets=None`: too few landed). A STOP in the sweep keeps the curve in the stopped record. The
pure rules on numbers; the loop's callback on a fake Z; `sets` on `FakeCore`; the dumps unchanged when nothing
is left out.

**Failure modes:** FM-64 (a halt passes, after the save), FM-70 (the checkpoint replaced whole), FM-88 (nothing
put back after a halt: the return of D81 is made only on the path that goes on), FM-98, FM-104 (a NaN read is
off target, so left out), FM-107 (`left_out_um` and `failed_sweep` left out when unset), FM-167 and FM-188
(`move_checked`'s two reads, unchanged), FM-285 (the frame of the decision still kept), and a new entry: *a step
needed only for a picture that loses the measurement*.

**Not done here:** how long a late read takes, and `[safety] z_landing_wait_s` (#838's protocol, the next
visit); #1031's items on `well-planes` (the checkpoint's objective, resume checks, a raw `HardwareError` outside
the sweep).

### 30.14 Version 9: the focus at the scan objective before its check and the shift, and the run's end on a plate with nothing to list (#988)

Fixed by #988's plan (design session, 2026-12-14), from the review of #987 (version 7) and the Report of #947
(version 8). **D71 is the owner's decision to read in this section's PR**: it brings back one operator question.
The alternatives are written under it, so that a merge with "changes requested" can name another one.

#### 30.14.1 What is known (2026-12-14, `main` `23a62fb`)

- **Version 8 turns to the scan objective with no focus there** (16 steps, three answers: `plate-on`, `focus-map`,
  `choice`). Version 7 removed `focus-scan` (§30.12 D50 item 2: no step of #924 read its answer), and with it its
  `GoTo()`. `Turn` moves no XY, so `calibrate-scan` (`camera-calibration from_kept=true`, two probes of the kept
  step and a return, m3 §30.5) checks on the map's last field, wherever the map's scan ended, at the Z the turn
  leaves. `shift` (`objective-shift`) then images the wall edges at that Z too: the plugin sets no Z (m3 §34).
- **Where the turn leaves Z.** A Ti2-E turn from the 10x to the 40x lands about 47.5 µm under the Z before it
  (m2 §15.1: −47.58, −50.02, −47.34 µm at session 7). The 40x's plane of cells lay 23 to 130 µm under the 10x's
  focus at every visit, and it moved by 48 µm between two wells of one plate (m3 §29.1, §21.12.1). The landing is
  therefore anywhere from about 80 µm under the plane to about 25 µm above it. A depth of field at the 40x is
  about 1 µm. Nothing in smc finds that plane (m3 §29.2 D1: a sweep from below is #760, and no stack at the stand
  spans the range).
- **What the check says when it cannot read the field**: `the check could not read this field (its peaks stand
  ... times the next, ... asked): move to a field with cells and run again` (`_check_on_the_plate`). The tool
  has no XY control on its ended screen, only *Try again*, which runs the same check on the same field. The same
  words reach the bench, where an expert can move the stage. `calibrate-map` and `calibrate-register` run the same
  check at the operator's focus, on the field where the operator focused on cells.
- **The blurred wall** (the review of #987): on a synthetic blurred wall, `find_wall` and `fit_two_centres`
  moved the edge outwards by about 1.3 sigma of the blur, with a fit rms under the bound. A shift biased that way
  ends `done` and reads as measured. A real well wall is a vertical surface, and its image may blur far less
  than the synthetic one: only the stand can say. The Point of 2026-12-14 plans that measure at the next visit
  (the shift with the 40x focused by hand, and at the turn's Z, on two wells).
- **An empty plate.** `objects` ends `done` with zero counts in every well (`CellsResult.counts`: every label of
  `classes` present, zeros included). `fields` then runs `route`, which refuses with `_no_route`'s words: `the
  cells stage found no <label> cell: there is nothing to route; choose other labels, or check the scan and the
  cells`. Objects found but no field kept anywhere is the same refusal, worded `selector low-mag-survey chose no
  field in any well (N <label> cells found); check its parameters, or choose another selector`. Neither is
  anything an operator can do on the tool, and *Try again* runs `route` on the same records. `NO_OBJECTS_FOUND`
  (`the objects were not found on this plate: press Try again`) is said when the `cells` record is not usable,
  and *Try again* reads the same record.
- **What `cells` reads**: every frame but an `unlocked` one (`FocusState` is `locked`, `unlocked`, `off`,
  `none`; `cells/plugin.py` skips `frame.focus == "unlocked"` only). `wells_left_out` says `NOT_LOCKED` for a well
  with no `locked` frame, which includes frames `off` or `none` (read) and a well with no frame at all. It reads a
  well with one `locked` frame among many `unlocked` ones as locked, and says `NO_OBJECT` or `NO_FIELD` with no
  word of the frames not read.
- **The profile key** `[recipe] measure_objective_shift` is `true` in every profile of `profiles/` (measured:
  none sets it). With `false`, version 8 still turns to the scan objective and runs `calibrate-scan`, which
  nothing then reads.
- **The registered selectors and orderers** (`low-mag-survey`, `most-cells`; `as-chosen`, `nearest`) each build
  their `Params()` with no argument, and `model_dump(mode="json")` of it goes through `json.dumps` (measured in
  the worktree's `.venv`). `route` dumps the params it calls the algorithm with inside `_guarded` (§30.12 D54): a
  `Params` that cannot be dumped refuses the whole route, in words that name the selector.

#### 30.14.2 Decisions

- **D71. The focus at the scan objective comes back, in the first well clicked, before `calibrate-scan` and
  `shift`.** Version 9 inserts the step `focus-scan`, titled `The focus at {scan}`, between `scan-objective` and
  `calibrate-scan`: `GoTo()`, then `Ask("focus-scan", ASK_FOCUS_SCAN)`, closed with no check (`lambda f: None`),
  as version 6 had it. `ASK_FOCUS_SCAN = "At {scan}, focus up from below to the first sharp plane of cells in
  {well} with Live and the Z buttons, then go on."` (146 characters with `Run the recipe: `, `3-Plan Apo LmbdD0.25
  40x` and `H12`; under FM-205's 200). The tool shows it on its focus screen, with no lock button (`_ASK_KEY_LOCK`
  stays `focus-map`: the 40x's first lock from the floor is #539's). `calibrate-scan` then checks on the field the
  operator focused, among cells, and `shift` images the walls at the operator's plane. `shift`'s `GoTo()` brings
  the stage back to that well at its end, as in version 6. Seventeen steps, four answers: `plate-on`,
  `focus-map`, `focus-scan`, `choice`. `version` is 9. A timeline of version 8 is another recipe's (§28.12 D36):
  the next plate starts a new run document (§30 D10). `_turns` and the first ask are unchanged: the turn to the
  scan objective is version 8's. `dry_run_ends_after` stays `"map"`, and the dry run's line is unchanged (§30.12,
  after D58).
  - Why: one stop answers both of #988's first two items. The check runs where a check is known to read (the
    operator's focus on cells, as at `calibrate-map` and `calibrate-register`), and the shift's edges are imaged
    in a plane the operator chose rather than one 23 to 130 µm off. A shift that ends `done` and biased is worse
    than a question: the list loaded in NIS-Elements is what the recipe delivers, and its error would not be
    said. The operator also leaves smc with the stage in the first well at the scan objective's focus, where
    NIS-Elements' acquisition starts (`NO_Z`'s words stay true: the list carries no Z).
  - The way out, measured beats assumed: once a visit has measured, on two plates, that the check passes and the
    shift agrees within `max_spread_um` at the turn's Z (D73), a later version removes the step. That is one
    deleted step and a version, not a profile key.
  - Not chosen: *a `GoTo()` before `calibrate-scan` and no focus*. The check would run in the first well, but at a
    Z up to 80 µm off its plane, and the shift's edges too. Nothing says either holds, and a check that fails
    loops on *Try again*.
  - Not chosen: *a question only when the check cannot read the field* (a `Run.asks` on `calibrate-scan`, §28.9
    D17). It costs no answer when the check reads. But a blurred field can pass the check and still give the
    shift a biased edge (item 2), and telling the field's refusal from the camera's would mean reading the
    plugin's sentence as data.
  - Not chosen now: *a sweep that finds the plane* (#760): no stack at the stand spans 23 to 130 µm, and a
    sparse field can be flat (m3 §29.2 D1).
  - FM-287: "focus up from below to the first sharp plane" is version 6's wording: the one wrong plane seen lay
    above the right one (m3 §29.1).
- **D72. A failed check of a kept calibration says what to do on the tool.** `Run` gains `failed_words:
  Callable[[RecipeFacts, str], str] | None = None`: when the action ends `failed`, the session writes the action's
  `ended` event with the plugin's own words, as today, and ends the step with `failed_words(facts, words)`, on
  facts read after the run. `None` keeps the plugin's words for both. It is not applied to `stopped` or `refused`,
  nor to a run that ended asking (`asks`, §28.9 D17). `calibrate-map`, `calibrate-register` and `calibrate-scan`
  set `failed_words=_check_failed`, which returns `CHECK_ON_THE_BENCH.format(words=words)`:
  `{words}; on this tool, ask an expert to do that on the bench, then press Try again`. Every refusal of
  `from_kept` ends with what to do (m3 §30.5: run camera-calibration there, redo it, move to a field with cells,
  set `SMC_STAND_DATA`), each an expert's action on the bench. The step's check runs where the stage stands, so
  an expert who moves the stage on the bench to a field with cells, or measures the calibration there, lets *Try
  again* on the tool pass. The timeline's cut keeps both ends (§28.11 D25, FM-205), so the added end survives a
  long refusal.
  - Not chosen: *the plugin's words reworded for the tool*. They are the bench's too, and the plugin knows no
    tool.
- **D73. The shift's blur is measured at the stand, not gated here.** After D71 the wall edges are imaged at the
  operator's plane in the first well, and at that Z in the second well, whose bottom may lie up to 31 µm away
  (m3 §29.1). The visit the Point of 2026-12-14 plans (`/hardware-session nikon-ti2`) measures the plate's shift
  on two wells twice: with the scan objective focused by hand in each well, and as the recipe takes it. If the
  two values differ by more than `objective-shift`'s own `max_spread_um` (5 µm), the hardware session files an
  issue for a focus in each shift well or a sharpness gate in `objective-shift`, with the measured blur; if not,
  the session's report says so, and that is half of D71's way out. #912's measure (a cell chosen at the 10x
  within 20 µm of its 40x field's centre) is read at the same visit.
  - Not chosen now: *a sharpness gate in `objective-shift`*: its threshold would be guessed, since no wall frame
    of the 40x has been measured out of focus.
- **D74. A plate with nothing to list says the wells and what to do, never *press Try again*.**
  1. `fields_pairs` refuses before `route` runs when the `cells` record counts no object in any well:
     `NO_OBJECT_ON_PLATE`, `no object was found on the {map} frames of {wells}, so no {scan} field can be chosen:
     start a new plate, after checking on the bench that the wells hold cells and that the map is in focus`. The
     count is the record's `counts` summed over its `classes`. The step ends `refused` with those words.
  2. `NO_OBJECTS_FOUND` (a `cells` record that is not usable, or that names no class) becomes `the objects found
     on this plate cannot be read: start a new plate, and an expert looks at the cells record on the bench`.
  3. `fields`' `Run` sets `failed_words=_fields_failed` (D72), which returns `NO_FIELD_ON_PLATE`: `no {scan}
     field was chosen on this plate ({n} objects on the {map} frames of {wells}): start a new plate, and an expert
     chooses the fields from this plate's run document on the bench; route said: {words}`. What to do comes
     first (§28.8 D13, #813), and route's words are kept whatever they are.
  - `{wells}` is `wells_named(facts.wells)`: the wells clicked (the map's wells, §28.12), up to six named,
    `B2`, `B2 and B3`, `B2, B3 and B4`; past six, the first five and `and {k} more`, so that a 24-well plate stays
    one line on the screen. `{n}` is the record's total count, `{map}` and `{scan}` the objectives' labels.
  - Not chosen: *the choice screen with no field, to narrow the band there*. It needs a `route` record that ends
    `done` with no stop, which `route` refuses, and an empty list that *Save* must refuse. A later issue, if the
    stand meets it.
- **D75. The run's end names a well's cause from the frames the cells stage read.** `wells_left_out` (§30.12 D57)
  takes, for each well of the plan with no stop in the route, the first cause that holds:
  1. the `scan` record holds no frame of it: `NO_FRAME`, `{well}: the map took no {map} frame in it, so it is not
     in the list; scan it again on a new plate`;
  2. every frame of it is `unlocked`: `NOT_LOCKED`, unchanged;
  3. the `cells` record holds no object in it: `NO_OBJECT`;
  4. otherwise `NO_FIELD`, with its count.

  For 3 and 4, when `k` of its `n` frames are `unlocked` (`0 < k < n`), the line ends with `; ` and
  `UNLOCKED_SHARE`, `{k} of its {n} {map} frames were not read: the autofocus was not locked on them`. Frames
  `off` and `none` count as read, since `cells` reads them. This answers #988's item 4: yes, the share is named,
  and only where it is not the whole well.
- **D76. `measure_objective_shift = false` keeps version 9's turn, focus and check.** No profile sets it, and the
  stand where it would be set is the Zeiss's, whose recipe is #868's. #868's plan carries the skip of
  `scan-objective`, `focus-scan` and `calibrate-scan` with the key (a step-level skip, which `Step` lacks today),
  and the first ask's words without the turn. Until then a profile that sets it pays one turn, one focus and one
  check that nothing reads, which is said in `profiles/README.md`.
- **D77. `/ui-check` answers the new question.** `scripts/dev/ui_snap.py`'s tool states that walk the recipe past
  the map answer `focus-scan` with the focus screen's button. `tool-well-mosaic` waits for that question (the
  well is on the right half then, as before version 7), and `tool-choice` presses the button before it waits for
  the choice. No state is added for the done screen's notes: their words are pinned by
  `tests/unit/test_wells_left_out.py` and drawn as `_prose`, and a ui-check run on `demo-sample` already takes
  about 11 minutes (#947's Friction).
- **D78. Every registered algorithm's default parameters are recorded.** A test iterates
  `registry.selector_names()` and `registry.orderer_names()` and checks that `Params()` dumps through
  `model_dump(mode="json")` and `json.dumps`. A selector registered on the analysis track meets it in CI on its own
  PR. A `Params` with a required field is skipped and named in the test's output (none today). No fallback in
  `route`: a record whose parameters cannot be written is refused, since an identity that is not recorded is
  FM-334's.
- **D79. The done screen's notes of a new plate** start empty when the new plate's document cannot be read
  (`_forget_the_document` clears them, then `refresh` keeps them as they are): one test pins it (#988 item 8).

#### 30.14.3 Interface

```python
# smc/recipes/shape.py
@dataclass(frozen=True, slots=True)
class Run:
    # ... unchanged fields ...
    own_pairs_only: bool = False
    # D72: the step's words for a run that ended failed, from the plugin's own words
    failed_words: Callable[[RecipeFacts, str], str] | None = None
```

```python
# smc/recipes/plate_to_nis.py
ASK_FOCUS_SCAN: Final[str]  # D71
CHECK_ON_THE_BENCH: Final[str]  # D72
NO_OBJECT_ON_PLATE: Final[str]  # D74
NO_FIELD_ON_PLATE: Final[str]  # D74
NO_OBJECTS_FOUND: Final[str]  # D74, reworded
NO_FRAME: Final[str]  # D75
UNLOCKED_SHARE: Final[str]  # D75


def wells_named(wells: Sequence[str]) -> str: ...  # D74
```

`PLATE_TO_NIS.version` is 9 and its steps are version 8's with `focus-scan` after `scan-objective`. The texts, word
for word, are D71's, D72's, D74's and D75's.

#### 30.14.4 Tests

- `tests/unit/test_recipe_plate_to_nis.py`: version 9's keys in order and its version. `focus-scan`'s actions,
  `GoTo` then the `Ask`, and its text with the Ti2-E's labels under 200 characters. The three calibration steps
  carry `_check_failed`, and `fields` carries `_fields_failed`. `NO_OBJECT_ON_PLATE` from a `done` record with
  zero counts, and route's pairs from one with a count. `wells_named` for 1, 2, 3, 6 and 7 wells.
- `tests/unit/test_recipe_failed_words.py` (new): through the session on a `FakeCore` or the demo, a `Run`
  with `failed_words` that fails. The action's `ended` event keeps the plugin's words, and the step's `ended`
  event and the strip have the recipe's. A `stopped` run and a refused one keep their own words. A run with
  `asks` that ends asking asks.
- `tests/unit/test_wells_left_out.py`: D75's four causes in order. The share for 1 of 3 frames unlocked, and none
  for 0 or 3 of 3. Frames `off` and `none` read. A well with no frame.
- `tests/test_recipe_demo.py`, `tests/test_tool_demo.py`, `tests/test_recipe_ten_x_end_demo.py` and the other walks
  of the recipe: the `focus-scan` question answered, `operator_actions` one more, the version 9.
- `tests/unit/test_route_algorithm_identity.py::test_every_registered_algorithms_default_params_are_recorded` (D78).
- `tests/unit/test_tool_page.py`: D79.

#### 30.14.5 Failure modes

FM-14 (no turn added: the first ask names the same turns), FM-205 (the question under 200 characters, and the
added end of D72 kept by the cut that keeps both ends), FM-207 and FM-287 (the plane is the operator's, found from
below, never carried from the 10x), FM-125 (the `cells` and `scan` records read as data in D74 and D75), FM-154 (a
frame `unlocked` is not read, and D75 says how many), FM-334 (D78), FM-236 (a step that ends `failed` keeps its
records; D72 changes words only).

#### 30.14.6 What this does not do

- No focus found by smc at the scan objective (#760); no lock there (#539).
- No sharpness gate in `objective-shift` before the stand has measured the blur (D73).
- No skip of the scan objective's steps with `measure_objective_shift = false` (D76, #868).
- No choice screen for a plate where no field was chosen (D74).
- No Z or autofocus offset in the NIS list (§30.12 D56).

## 31. The condenser on the page (#745)

Fixed by #745's plan (design session, 2026-12-10). The owner asked on 2026-12-02 for the condenser to be
controlled from the page and, after the Ti2-E walks of 2026-12-08 and 2026-12-09, said (translated): "we need a
button in the UI to change the condenser, because we cannot really control it otherwise." m2 §14 put the
condenser under the layer (#628): the role, the capability, the objective turn that sets it, `smc condenser` and
`smc.drive.set_condenser`. Its §14.8 fixed what the page does and left the layout and the words to this section.
This section changes no layer, no plugin and no recipe step. **Merging this section decides it.**

### 31.1 What is known (2026-12-10, planning #745)

On `main` `b0ba3df`, read in the code and measured with the worktree's `.venv` (Panel 1.11.2, Bokeh 3.10.2) and
Playwright's Chromium on macOS. The tool was served on `demo-sample` in dry run from a copy of `src/` that carried
a throwaway prototype of each placement; none of it is committed.

- **The layer on `demo-sample`** (`Microscope.open(profile, dry_run=...)`). After a Connect the objective reads
  `Nikon 10X S Fluor` and the condenser `1-OPEN`, position 0, not the 10×'s `2-Ph1`: only a turn sets the
  condenser (m2 §14.2 D3). `labels()` gives the seven of m2 §14.1; `for_objective` gives `2-Ph1` for the 10×,
  `7-N2` for the 40× and `None` for the 20×.
  - `drive.set_condenser(m, "7-N2")` answers `condenser '7-N2'; the profile's position for objective 'Nikon 10X S
    Fluor' is '2-Ph1'`, `reached`, in 0.1 ms.
  - In dry run it answers `[dry-run] would set the condenser to '7-N2'; it is at '1-OPEN'; the profile's
    position for objective 'Nikon 10X S Fluor' is '2-Ph1'`, and `state().condenser` still reads `1-OPEN`.
  - An unknown label raises `ValueError: condenser 'Condenser' has no position 'nope'; its labels are: ...`.
  - `set_objective(m, <40×>, confirm=True)` answers `objective '<40×>'; the condenser is at '7-N2'`; in dry run
    `[dry-run] would turn to '<40×>' and set the condenser to '7-N2'; the turret is at '<10×>', the condenser at
    '1-OPEN'`.
- **Which demo stands have a condenser** (`Microscope.open(profile, dry_run=True)`): `demo` none; `demo-sample` the
  seven of m2 §14.1, at `1-OPEN`; `demo-zeiss` the fake MTB's own, `none (1)`, `PH1`, `PH2`, `PH3`, `DIC`, `none
  (6)`, at `none (1)`. A test or a state therefore never names a position: it takes one other than the one shown.
- **A stub on the fake stand.** `Microscope.override(Condenser, stub)` on `FakeCore.demo_like()` makes `has` true,
  `state().condenser` the stub's `current()` and `drive.set_condenser` call the stub. A stub whose `current()`
  raises gives `state().condenser` `None` and the `errors` entry `condenser: RuntimeError: did not answer`. The
  demo profile's map is empty, so `set_objective` says nothing of the condenser on it: a test of the turn's words
  needs `demo-sample`.
- **The page carries no condenser.** `StandStatus` and `_StandRead` (`smc/ui/session.py`) have no field for it, and
  `status_line`, the strip that the bench and the tool share, names the objective and not the condenser. A drive
  action's outcome is `<name>: <text>` (§6.3), and it is `status().outcome` also while Live goes (the loop stores
  it after each action).
- **The tool has no objective control**: the recipe turns, and the strip carries the objective. The screens that
  show an image are `focus` (the frame, Live, the Z row) and `going` (the frames as the scan takes them); `plate`
  shows no image and no Live.
- **Where a picker fits on the focus screen** (Live going; boxes in window pixels):

  | Placement | 1280 × 800 | 1280 × 620 |
  |---|---|---|
  | None (today) | maps 234 to 504; Z row 737 to 768 | maps 234 to 504; Z row 557 to 588 |
  | Image's bar, before *Enlarge* (text, select, button) | the bar holds in 31 px; Z row unmoved | the same |
  | The same, with the *Frames / Well* radio and the well select that the map's scan brings (two stand-ins) | the row wraps and grows 26 px, the page scrolls 105 px, the Z row leaves the window | the same |
  | The Z row | no room: it ends at x = 1226 of 1280 with *Lock the autofocus* (the first focus question) and 1079 without it, and a picker is 254 px (the select 150, the button 104) | the same |
  | Left column under the hint, label above the select | maps 292 to 562; Z row unmoved | the same |
  | Left column under the hint, label inline, a two-line outcome under it | maps 319 to 589; *Whole plate* 283 to 314; Z row unmoved | the same: the maps end 31 px above the window's end |

  The left column's row is 31 px with a 10 px margin; the outcome's two lines (a dry run's 150 characters) are
  34 px and a margin. Together 85 px over today's maps (234 to 319).

### 31.2 Decisions

- **D1. The strip names the condenser, after the objective.** `<stand> | XY ... | Z ... | <objective> | condenser
  <label> | <autofocus> | ...`, on the bench and on every screen of the tool (the header is always on screen). The
  part is there when `StandStatus.condenser` is not `None` and absent otherwise: a stand with no `Condenser` shows
  nothing (m2 §14.8), and a read that failed is a line of `problems`, as every read is. The CLI's status line
  (`cli._status_line`) is not changed (m2 §14.6).
- **D2. A select of the condenser's labels and a button *Set condenser*: pick, then press.** Not a select that sets
  on a change. The operator focuses with the mouse wheel over the frame, and a wheel or a stray click on a select
  must not turn the condenser under the frame being focused; a press is deliberate, and a select that sets nothing
  needs no guard against its own programmatic changes. No confirmation (m2 §14.2 D4: a condenser turn drives
  nothing towards the sample). The press is `page.condenser(label)`, the page's `smc condenser set`: one drive
  action named `condenser set` (§6.3), `smc.drive.set_condenser` on the worker, the outcome `condenser set: <the
  drive's text>`.
- **D3. The select follows the stand's reading when the reading changes, never otherwise.** The first reading
  puts the select on the position the condenser is at, and so does every later reading that differs from the last
  one the select followed: an objective turn that set the condenser, a hand turn, another tab's press. The
  operator's pick stays until then. A pick the stand did not honour stays in the select while the strip says where
  the condenser is, as the objective's select does (§6.4); the outcome says why. Because the pick is not a reading
  the select does not snap back to a read that still shows the old label right after a set (FM-188; not measured
  for the Ti2-E's condenser, m2 §14.1). A new list of choices starts the following again. The rule is pure
  (`CondenserFollow`, 31.3).
- **D4. A stand with no condenser shows nothing**: no row, and no line of the bench's `drive_note` (a missing
  `Condenser` is no fault, unlike a missing turret). The choices are `page.condenser_labels()`, `()` with the stand
  closed, without a condenser and when the read fails (logged once per failing streak, §6.3). The bench reads them
  at the build, at a change of connection and again on each tick while there are none on a connected stand, as the
  objective's (§6.4); the tool, at each tick of the focus screen that finds a connected stand with none. The row is
  drawn when there are choices.
- **D5. Disabled, and refused.** Every condenser control is disabled while the stand is closed or while an activity
  other than this page's Live goes (the drive bar's rule) and enabled while Live goes: the action runs on the live
  worker between two frames (§6.3), and one still waiting at STOP or at the end of Live is dropped, never sent. The
  button is a courtesy: a press that gets through is refused by the session with `<name> is running` (FM-169), and
  every handler reads the state again on the server.
- **D6. In the tool: the focus screen only, in the left column.** Under `FOCUS_HINT` and above *Whole plate*: a row
  of the text `Condenser`, the select and *Set condenser*, then one line for the outcome (D7). Not on `plate` (no
  image, no Live), not on `going` (the stand moves and the layer refuses), not on `ended` and `done`. Not in the
  image's bar and not in the Z row: 31.1 measured that the bar wraps once the map's scan brings the well's views,
  which pushes the Z row out of the window, and that the Z row has no room. The enlarged view covers the left
  column: the operator reduces the frame, sets the condenser and enlarges it again; this is said in `docs/ui/tool.md`.
  `CONDENSER_ROW_PX = 85` is the height the row and its line add, and `LEFT_ABOVE_MAPS_PX` becomes `245 +
  CONDENSER_ROW_PX`, 330: the test that pins `LEFT_ABOVE_MAPS_PX + 270` under the stand's 620 px still holds (600).
- **D7. The tool's outcome line.** A line of the page's font under the row (`_say`, no height while empty), plain
  text (FM-139), no colour: the page's `status().outcome` when it begins with `condenser set:` and a space, empty otherwise. It
  is there for what the strip cannot say: a dry run (`[dry-run] would set the condenser to 'X'; it is at 'Y'`), a
  position the stand did not reach and a refusal. It goes when another action's outcome replaces it (a Z jog, the
  end of Live) or when the screen changes. Routing by the documented `<name>: ` prefix is display only; nothing
  about the stand is decided from the text (FM-155): the select follows readings and the strip says where the
  condenser is. A test pins that the session's outcome begins with `CONDENSER_ACTIVITY`, so that renaming either
  fails it.
- **D8. On the bench: a row in the Drive bar, under the objective's confirmation.** `condenser_select` (label
  `Condenser`, 220 px wide, an empty label shown as `(no label)`, FM-125) and `condenser_button` (*Set condenser*,
  aligned to the select's end). The outcome is the strip's `run_text`, as every drive action's.
- **D9. The objective's confirmation names the condenser that follows.** The bench's text (§6.4) is, as today,
  `Turn the turret to '<label>'? A turn can drive an objective into a loaded plate: check that the stage is clear.
  The autofocus is switched off and not engaged again.` and, when `page.condenser_for_objective(label)` names a
  position, the sentence `The condenser is then set to '<position>'.` appended after a space. When it names none (no condenser, an empty map,
  no entry for that objective, a closed stand, a read that fails) the text is today's, byte for byte. The tool has
  no turn button: the recipe's first ask (`_turns`) stays as it is, and each turn's outcome carries the drive's
  condenser clause already (m2 §14.8).
- **D10. A dry-run page sets nothing and says so.** The press is the same call; the layer sends nothing and the
  outcome says `[dry-run] would set the condenser to 'X'; it is at 'Y'`. The select keeps the pick and the strip
  keeps the reading.
- **D11. What the page does not do.** It names no position for any objective (the profile's `[condenser]
  for_objective` does), keeps no preference of the operator, sets no condenser on its own (not at a Connect, not at
  a screen), and adds no control for the channel or the light path (#633).
- **D12. `/ui-check`.** The two demo stands with a condenser (31.1) are photographed with the control: the summary
  reads, in `snap`, whether the bench's condenser row is drawn and its positions (none is expected on `demo`), and
  `tool-focus` and `tool-focus-short` gain
  the select and the button among the parts that must lie in the window. One state is added, **`tool-focus-condenser`**,
  on the tool's dry-run server after `tool-focus-short`, at 1280 × 620: a position other than the one shown is
  chosen, *Set condenser* is pressed, the outcome line is waited for (`condenser set: [dry-run] would set the
  condenser to '<chosen>'`), and the photograph is taken with the strip reading the unchanged condenser. Its facts
  say the select, the button and the line lie in the window and the maps end in it. The count is
  `len(ui_snap.STATE_NAMES)` and is not repeated here.

### 31.3 Interface

```python
# smc/ui/guide.py (pure)
# the drive action's name and its outcome's prefix
CONDENSER_ACTIVITY: Final = "condenser set"
CONDENSER_TITLE: Final = "Condenser"
SET_CONDENSER: Final = "Set condenser"


def condenser_strip_part(condenser: str | None) -> str | None:
    """``condenser <label>``; ``None`` for ``None``. The label as read: an empty one stays empty."""


def objective_turn_confirmation(label: str, condenser_position: str | None) -> str:
    """D9's text; today's, byte for byte, for ``None``."""


def condenser_outcome(outcome: str | None) -> str:
    """``outcome`` when the condenser action wrote it (it begins with its name and a colon), else ``""`` (D7)."""
```

```python
# smc/ui/guide.py (pure)
class CondenserFollow:
    """D3: the label to put on the select now."""

    def follow(self, reading: str | None, options: Collection[str]) -> str | None:
        """``None``: leave the select. A reading is followed when it differs from the last one followed."""

    def reset(self) -> None:
        """A new list of choices: the next reading is followed again."""
```

`follow` returns `None` for a `None` reading and for a reading equal to the last one followed. Otherwise it records
the reading as followed and returns it when it is one of `options`, `None` when it is not (a label the choices lack
is never put on the select, and the next reading is compared with this one).

```python
# smc/ui/session.py
@dataclass(frozen=True, slots=True)
class StandStatus:
    ...
    # the last field: Microscope.state().condenser; None: no condenser, or a failed read
    condenser: str | None = None


class StandSession:
    def condenser(self, label: str) -> None:
        """smc condenser set: _drive(CONDENSER_ACTIVITY, Condenser, lambda: drive.set_condenser(...))."""

    def condenser_labels(self) -> tuple[str, ...]:
        """The condenser's labels in position order; () closed, without one, or on a failed read (logged once)."""

    def condenser_for_objective(self, label: str) -> str | None:
        """Condenser.for_objective(label): the profile only; None closed, without one, or on a failure."""
```

`_StandRead` gains `condenser: str | None = None` (the last field), read from the `state()` the read already makes:
no device call is added to a tick. `PlatePage` gains the same three members, each one line over the session's
(`StandSession.condenser`, `condenser_labels`, `condenser_for_objective`), and keeps its other members as they are.
`status_line` puts `condenser_strip_part(status.condenser)` after the objective when it is not `None`.

```python
# smc/ui/plate_page.py
class PlatePageView:
    condenser_select: pn.widgets.Select
    condenser_button: pn.widgets.Button
    # visible while there are choices
    condenser_row: pn.Row

    # page.condenser(<the select's value>), then tick()
    def on_condenser(self) -> None: ...
```

```python
# smc/ui/tool_page.py
# the select's class, by which /ui-check finds it
CONDENSER_SELECT_NAME = "smc-tool-condenser"
CONDENSER_ROW_PX = 85
LEFT_ABOVE_MAPS_PX = 245 + CONDENSER_ROW_PX


class ToolView:
    condenser_select: pn.widgets.Select
    condenser_button: pn.widgets.Button
    condenser_line: TextPane
    # visible on the focus screen while there are choices
    condenser_row: pn.Row

    # read the state again (FM-169), then page.condenser(<the select's value>)
    def on_condenser(self) -> None: ...
```

### 31.4 Tests

- `tests/unit/test_ui_guide.py`: the strip part, the confirmation (today's text for `None`, the sentence for a
  position), the outcome's routing, and `CondenserFollow` over sequences of readings and options.
- `tests/unit/test_stand_session_condenser.py` (new, `FakeCore` and a stub condenser by `override`, no Panel): the
  status field, a failed read, the drive action's name and outcome prefix, a refusal while another activity goes,
  a press during Live (between two frames, Live goes on), a press waiting at STOP (dropped, never sent), an unknown
  label, no condenser, dry run, a halted stand, the labels and their once-logged failure, `condenser_for_objective`
  on a closed stand.
- `tests/unit/test_plate_page_condenser_view.py` (new) and `tests/unit/test_tool_page_condenser.py` (new): each view
  through the page and the session, as the buttons are clicked; the label picked is the label the stub condenser
  receives, per view. `tests/unit/test_plate_page.py` (`status_line`) and `tests/unit/test_tool_page.py` (the
  layout pin) change where they must.
- `tests/test_condenser_page_demo.py` (new, `demo-sample`): the page sets the condenser, a confirmed turn to the 40×
  leaves it at `7-N2` with the turn's text, a dry-run page sets nothing and says what it would set, and the tool does
  the same on its focus screen.
- `tests/test_dev_ui_snap.py`: the new state's plan, its order, its short height and the facts it reads.

### 31.5 Docs

`docs/ui/tool.md` (the focus screen's row, the enlarged view that covers it), `docs/ui/plate-page.md` (the strip's
parts, the Drive bar's row, the confirmation's added sentence), `.claude/skills/ui-check/SKILL.md` (the new state and
the count). m2 §14.8's last bullet points here.

### 31.6 Failure modes

FM-14 (the turn's confirmation stays, with one sentence more), FM-145 (a tick reads no device but its status; the
labels are read again only while there are none), FM-146 and FM-151 (the session and the page are the server's; each
view follows the readings itself), FM-155 (decisions from fields: the select follows readings; the outcome's prefix is
display only), FM-169 (a disabled control's handler still runs; the state is read again), FM-98 and FM-139 (an
exception is its text only; labels and outcomes are words, never markup), FM-125 (an empty label), FM-62 and FM-148
(one log line per failing streak), FM-171 (widgets are written under the lock), FM-188 (a read right after a set), FM-286
(the follower is shown, so that a condenser left behind is seen), FM-161 (the views are tested through a session, not by
calling the controller). A new one, named by its text: *a select that shows the operator's pick as if it were the
stand's reading*: D3 keeps the strip as the stand's word and the pick as the operator's, and a test fails a rule that
follows the pick or never follows a reading.

### 31.7 What this does not do

- No condenser on the tool's `plate`, `going`, `ended` or `done` screens, and none in the enlarged view.
- No change of the layer, of `smc condenser`, of the recipe's asks or of any plugin; no position for the 4×.
- No channel or light-path control (#633), and no memory of the operator's choice.

**Not verified (for the owner)**: at the Ti2-E, from the tool's focus screen and from the bench, a press on each of
the seven positions: how long the turn takes, whether the strip reads the new label at the next tick or one tick later
(m2 §14.10), and that the row and the maps lie in the stand PC's 1280 × 620 window with its fonts and the recipe's real
question (`/ui-check` photographs the demo stands only).

## 32. The operator's tool started by a double-click (#949)

Fixed by #949's plan (design session, 2026-12-10). The owner asked on 2026-12-09 (translated): "We also need an
executable file that launches the UI with a double-click." Today the tool is started by `smc ui -p <profile>
--run-doc <file> --port 5006` typed in a console, or it runs as the NSSM service of `docs/ui/service.md`; the
repository has no launcher. This section adds **one command (`smc tool`), one small file per PC (the stand file),
one `.bat` that a desktop shortcut points to, and one read-only route of the server**. It changes no layer, no plugin,
no recipe and no screen. **Merging this section decides it.**

### 32.1 What is known (2026-12-10, planning #949)

On `main` `05b791d`, in the worktree's `.venv` (Python 3.13, Panel 1.11.2, Tornado 6.6.2, Typer 0.28.0) on macOS,
with a throwaway prototype outside the repository. **Nothing of Windows was measured** (no Windows here): what
only a PC shows is under *Not verified*.

- **The server answers 5.6 s after the process starts** (`smc ui -p demo`, a cold start, first `GET /` answered
  after 5.6 s). The page is built after the imports of Panel and of the stand's modules, so the operator waits
  several seconds with nothing on screen, and a second click comes before the first server is up. On a PC that
  imports slower, longer.
- **`GET /` is no identity**: the page's title is `Panel Application`, and a path no route names answers 404 (`GET
  /smc-ui.json` today: `404: Not Found`, as `GET /run-files/x`). A second `smc ui` on a held port prints `port 5071
  is in use; choose another with --port` and exits 2: the advice names an option the launcher does not have.
- **A bind that fails after the port check** (two starts a moment apart) shows a thread traceback on stderr and then
  `PageServerError: the plate page's server stopped on its own (is port 5071 taken?)`, 0.03 s after `serve` was
  called (`plate_page.serve` on a held port). Nothing was opened: the stand is closed at start (§7).
- **`cli.ui_command(ctx, None, "demo", <run document>, <port>, False)` can be called from another command's
  body.** In the prototype an interrupt of the main thread ended it with a normal return (the `smc ui` that exits 0),
  the port was free afterwards, and a route added through `extra_patterns` (`GET /smc-ui.json`, with the page
  as `initialize` argument, as `RunFileHandler` has it) answered `{"app": "smc-ui", "stand": "demo", "version": ...}`
  from the first moment the server answered. `Profile.load(name).microscope.name` is what `PlatePage.stand_name`
  returns (§17.6): the stand's name does not depend on how the profile was spelt.
- **A path in a TOML string**: `runs = "C:\smc\runs"` is `Unescaped '\' in a string (at line 2, column 13)`;
  `'C:\smc\runs'` (single quotes, a literal string) reads as written (tomllib, Python 3.13).
- **A QuickEdit selection freezes a Windows console's output until Esc** (the Ti2-E, `docs/hardware/nikon-ti2.md`;
  FM-62, FM-148). The page's own lines (`connect: ...`, STOP's note) are written to the console of the process, on the
  loop that also handles the click on STOP. As a service nobody clicks in that console; in a window an operator
  opened, somebody will.

### 32.2 Decisions

- **D1. The file on the desktop is a shortcut to `scripts\windows\smc-tool.bat`, in the checkout.** The shortcut is
  made in Explorer (*Send to, Desktop (create shortcut)*), so there is no second copy of the script to go stale
  after a `git pull`. A `.bat` and not a `.ps1`: a double-click on a `.ps1` opens an editor and its execution policy
  refuses a script by default. Not an installed entry point (`smc-tool.exe`): its working directory is whatever the shortcut says (by
  default the `Scripts` folder), and the checkout's `profiles\` is on the profile search path only through the
  working directory (`smc.hardware.profile.search_paths`), which `AppDirectory` fixes for the service
  (`docs/ui/service.md`) and the `.bat` fixes here.
  The `.bat` is ASCII, with CRLF line ends (`.gitattributes`), and holds no logic beyond finding Python and holding
  the window: everything the operator reads is said by `smc tool`.
- **D2. The command is `smc tool [--file PATH] [--no-browser]`.** It is `smc ui` with the PC's own arguments, never a
  copy of it: the start path calls `ui_command` (32.1). `--file` names the stand file (D3); `--no-browser` starts or
  finds the tool and opens nothing (a console started from a remote desktop, and the tests). The logic is in
  `smc/launcher.py`, which imports no Panel (`smc` still starts without it).
- **D3. What the PC's installation says is one small TOML file, the stand file.** Where: `--file`, else the
  variable `SMC_STAND_FILE`, else `%PROGRAMDATA%\smc\stand.toml` on Windows (machine-wide, so that the service's
  account, the expert's and the operator's read the same file: the reason `SMC_STAND_DATA` is machine-wide too) and
  `~/.smc/stand.toml` elsewhere. What:

  ```toml
  profile = "nikon-ti2"   # what `smc ui -p` takes: a name on the search paths, or the path of a .toml
  runs = 'C:\smc\runs'    # an absolute folder: the run document is <runs>\run.json, as the service's --run-doc
  port = 5006             # optional, 5006
  ```

  `profile` and `runs` are required, an unknown key is refused by name (a misspelt `prot` is not silently the
  default), `port` is 1 to 65535, `runs` is an absolute path once `~` is expanded (FM-78: a relative one is another
  folder for every process) and **is read, not checked**: that the folder exists is checked by the start (D6), so
  that another reader of the file (#950's default folder for a plate) needs no folder. The profiles and the stand's
  kept measurements come from the machine environment as for a console: `SMC_PROFILES` and `SMC_STAND_DATA`, set
  machine-wide with `setx ... /M` (the PC's setup, "The stand's kept measurements"); a profile that is a file is
  named by its path. **The launcher never defaults the profile to `demo`**: a PC with no stand file says so.
- **D4. The tool names itself: `GET /smc-ui.json`.** A route of `smc.ui.plate_page.serve` through `extra_patterns`,
  beside `/run-files/`: `200`, `application/json`, `Cache-Control: no-store`, the body `{"app": "smc-ui", "stand":
  <the profile's microscope name>, "version": <smc.__version__>}`, nothing else (no path, no account, no host: it
  is read by whoever reaches the port, as the page is). The probe finds the tool by this body and by nothing on `/`:
  a page of another program on the port, or a title that changes, is never taken for it, and the stand it names is
  what is compared with the PC's.
- **D5. A start looks before it starts.** The probe is one `GET /smc-ui.json` on `localhost:<port>`
  (`http.client`, which never reads a proxy setting; 3 s) and has four answers. The action for each:

  | The probe says | The launcher |
  |---|---|
  | **tool**, the stand is the PC's | opens its page (`http://localhost:<port>/`), says it was already running and which stand and version, exits 0. It starts nothing: this is the service's set-up, and the second double-click of the tool's own window. |
  | **tool**, another stand | refuses (exit 2): the port serves another stand, and it names both. |
  | **silent**: a program accepts the connection and does not answer (a server starting, a server whose loop is busy: a tick that takes 6 s has been measured to hold the loop 12 s, `serve`'s docstring) | waits up to 30 s for the answer, then acts on it as above; still silent, it refuses (exit 2) and says that the port is held by a program that does not answer, which can be the tool busy. |
  | **other**: an HTTP answer that is not the tool's, or no HTTP | refuses (exit 2): another program holds the port; the sentence names `port` of the stand file. |
  | **free**: the connection is refused | starts (D6). |

  A second double-click while the first start is still importing is **free** at its probe and then meets the held port
  at `ui_command`'s own check, or, in the one moment between that check and the bind, a server that dies with the
  traceback of 32.1. Both ends are handled the same way: **a start that fails is followed by one more probe**, and when
  the tool of this PC's stand answers now (waiting as for silent) the launcher opens its page and exits 0 instead of
  the failure. The traceback of the second case can stand above that line: it is the tool's own, and the narrow case.
- **D6. The start.** In this order: the stand file is read; `Profile.load(profile)`; the probe (D5); then, on the
  start path only (a PC whose service runs needs no runs folder of its own), `runs` exists as a folder; the banner
  (a few lines), printed **before** the imports of Panel so that the window is not blank for 6 s; QuickEdit off (D8); a thread that polls the probe every 0.25 s for 120 s and opens the page in the
  browser at the first answer of **this PC's stand**, saying so, or, when no browser opens, saying the address (a
  thread of its own, a daemon, told to stop when `ui_command` ends); then `ui_command(ctx, None, profile,
  <runs>\run.json, port, False)`. The stand is **not** connected: the tool starts with it closed, and *Connect the
  stand* on the page opens it (§7, §30). So a vendor's software that still holds the stand does not fail the start: it
  fails the Connect, with the layer's words, on the page. The banner says to close it first; detecting its
  processes would be a guess per stand and is not done.
- **D7. Exit codes: 0, 1, 2 as every command, and 3 for "the tool this window started has ended".** `0`: the page
  was opened for a tool that was already running (nothing left to read). `3`: `ui_command` returned (the operator's
  Ctrl-C: the run stopped, the stand released); the last line says so. `1`: a failure (a start that did not work,
  an unexpected exception: `_Reported`, so that a crash is never the exit code of a verdict, FM-82). `2`: a refusal
  the operator or the installer can fix (D3, D5, the folder). The `.bat` holds its window on **every non-zero
  code**, and `smc tool` itself never waits for a key: nothing in the Python process can hang a test or a script
  on a console read.
- **D8. A console the operator can click in must not freeze the page.** While the tool this window started runs,
  `smc tool` clears `ENABLE_QUICK_EDIT_MODE` of the console's input mode (and sets `ENABLE_EXTENDED_FLAGS`, which
  Windows requires for the clear to hold) and puts the mode back when the command ends, whatever ends it. It does
  nothing without a console, off Windows, and when the call fails (`quick_edit_off` yields `False`, and the log
  says so once). Selecting text in that window is then done with *Mark* in the window's menu, which does not freeze
  the output; the failures are printed after the mode is back.
- **D9. How the operator stops it, and what says the stand is released.** *Set-up 2* (no service): press **Ctrl+C**
  in the window. The command stops a run that is going, stops the server, then releases the stand (`ui_command`,
  §7.1), and `smc tool` then prints `The operator's tool has stopped and the stand is released.` and exits 3, and the
  window stays until a key is pressed. Closing the window with its X ends the process at the system's own pace and
  is **not** a stop: the banner and `docs/ui/service.md` say so; a handler of the console's close event is not built
  here (*What this does not do*). *Set-up 1* (the service runs): there is nothing to stop; the window of the second
  double-click closes by itself; the service is stopped with `nssm stop smc-ui`, and *Disconnect* on the page releases the
  stand for NIS-Elements or ZEN in both set-ups. Closing the browser tab stops nothing and releases nothing.
- **D10. A window that must stay, stays.** The `.bat` prints a first line before anything else is loaded; finds
  Python at `<checkout>\.venv\Scripts\python.exe`, or at `SMC_PYTHON` when that variable is set (a PC with another
  venv, and the Windows jobs of CI, whose Python is the runner's); and says in two lines, then holds the window,
  when it finds none. It runs `smc tool` with the arguments it was given. On a non-zero code it holds the window
  (`pause`) and ends with the same code.
- **D11. What the launcher inherits and does not decide.** It serves `<runs>\run.json`, the document the service's
  parameters name, so a restart or a second morning meets what #920 decides (the pointer to the newest plate), for
  both set-ups at once: this section adds nothing to that question. The folder a plate is written to stays the run
  document's folder; #950 starts from `runs`. The page, its screens and `/ui-check` are unchanged.

### 32.3 Interface

```python
# smc/launcher.py (new: stdlib and pydantic; no Panel, no Micro-Manager)
STAND_FILE_ENV: Final = "SMC_STAND_FILE"
DEFAULT_PORT: Final = 5006
RUN_DOCUMENT_NAME: Final = "run.json"
IDENTITY_PATH: Final = "/smc-ui.json"  # plate_page.serve routes it, the probe reads it
IDENTITY_APP: Final = "smc-ui"
PROBE_TIMEOUT_S: Final = 3.0
SILENT_WAIT_S: Final = 30.0
OPEN_WAIT_S: Final = 120.0


class StandFileError(Exception):
    """What is wrong with the stand file, as one sentence; ``todo`` is what to do about it."""

    todo: str


class StandFile(BaseModel):  # frozen, extra="forbid"
    profile: str
    runs: Path
    port: int = DEFAULT_PORT

    @property
    def run_document(self) -> Path: ...  # runs / RUN_DOCUMENT_NAME


def stand_file_path(*, environ: Mapping[str, str], platform: str, home: Path) -> Path:
    """D3's place: SMC_STAND_FILE, else PROGRAMDATA/smc/stand.toml when ``platform`` is "win32" and it is set, else home/.smc/stand.toml."""


def read_stand_file(path: Path) -> StandFile:
    """Raises StandFileError: a file that is not there, not UTF-8, not TOML (a Windows path in double quotes gets its hint), unknown keys, a bad value."""


class ToolProbe(NamedTuple):
    # "tool" needs a 200 whose JSON body has app == IDENTITY_APP and a str "stand"; any other answer is "other"
    kind: Literal["free", "tool", "silent", "other"]
    stand: str | None  # the identity's, when kind == "tool"
    version: str | None
    detail: str  # a few words for the refusal: the status, the exception's class


def probe_tool(port: int, *, timeout_s: float = PROBE_TIMEOUT_S) -> ToolProbe: ...


def wait_for_tool(
    port: int,
    *,
    wait_s: float,
    wait_while: Collection[str] = ("silent",),
    interval_s: float = 0.25,
    probe: Callable[[int], ToolProbe] | None = None,
    clock: Callable[[], float] | None = None,
    sleep: Callable[[float], None] | None = None,
) -> ToolProbe:
    """Probe until the tool answers, the answer is a kind not in ``wait_while``, or ``wait_s`` has passed; the last probe.

    D5's wait and the wait after a failed start are for ``silent`` only (nobody there, or another program, is an answer);
    the thread that opens the page waits while ``free`` or ``silent``. The defaults are looked up at the call
    (``probe_tool``, ``time.monotonic``, ``time.sleep``), so that a test can replace either the argument or the name.
    """


def tool_url(port: int) -> str: ...  # http://localhost:<port>/


def open_page(url: str, *, opener: Callable[[str], bool] | None = None) -> bool:
    """``(opener or webbrowser.open)(url)``, looked up at the call; False when no browser took it or it raised (the caller says the address instead)."""


@contextlib.contextmanager
def quick_edit_off(*, kernel32: Any | None = None) -> Iterator[bool]:
    """D8. ``kernel32`` is a test's stand-in for ctypes.windll.kernel32."""
```

```python
# smc/ui/plate_page.py
class ToolIdentityHandler(RequestHandler):
    """GET /smc-ui.json (D4): the body of 32.2 D4, and nothing else."""

    def initialize(self, page: PlatePage) -> None: ...
    def get(self) -> None: ...


# serve(): extra_patterns=[(r"/run-files/(.*)", RunFileHandler, {"page": page}),
#                          (re.escape(IDENTITY_PATH), ToolIdentityHandler, {"page": page})]
```

```python
# smc/cli.py
_EXIT_STOPPED = 3  # D7


@app.command("tool")
def tool_command(ctx: typer.Context, file: ..., no_browser: ...) -> None: ...
```

```bat
@echo off
rem The operator's tool on a double-click (m5 section 32, #949). ASCII only, CRLF line ends.
setlocal
title SMC - the operator's tool
pushd "%~dp0..\.."
set "PY=%CD%\.venv\Scripts\python.exe"
if defined SMC_PYTHON set "PY=%SMC_PYTHON%"
if not exist "%PY%" goto :no_python
set "PYTHONUTF8=1"
echo Starting the operator's tool. This takes a few seconds.
"%PY%" -m smc.cli tool %*
set "CODE=%ERRORLEVEL%"
popd
if "%CODE%"=="0" exit /b 0
goto :hold

:no_python
echo.
echo The operator's tool cannot start: there is no Python environment at
echo %PY%
echo Ask whoever installed smc on this PC (docs\hardware\microscope-pc-setup.md, section 1).
set "CODE=1"
popd

:hold
echo.
pause
exit /b %CODE%
```

The rules behind it, so that nobody "tidies" them: no `if ( ... )` block holds a variable that can hold a `)` (a path
under `Program Files (x86)` ends the block early); `%ERRORLEVEL%` is read on the line after the command, outside
any block; the file is ASCII with CRLF (a label with LF-only line ends is not found by `goto`); `exit /b` and not
`exit`, which closes the window of a console it did not open. It was **not run** on Windows when this section was
written: its first run is the Windows jobs of CI (32.4) and then the owner's double-click.

### 32.4 Tests

- `tests/unit/test_launcher.py` (new): the stand file (each place, valid, defaults, each refusal with its sentence
  and `todo`, the Windows-path hint, an unknown key named), `probe_tool` against real listeners on a free port (the
  tool's body, another program's HTTP, a listener that never answers, nothing listening), `wait_for_tool` with a fake
  clock, `open_page`, `quick_edit_off` against a fake `kernel32` (the flags set and put back, a failed call, no
  console).
- `tests/unit/test_plate_page_identity.py` (new, Tornado's `AsyncHTTPTestCase` as `test_plate_page_run_files.py`):
  the route answers the body of D4 for the page it was given, `no-store`, and `tests/unit/test_plate_page.py`'s pin of
  `serve`'s `extra_patterns` gains it.
- `tests/test_cli_tool.py` (new, the `smc.ui.plate_page` stand-in of `test_cli_ui.py`, a real listener for the probe):
  every row of D5, the start's order (D6), each hop of the stand file to `ui_command`'s arguments with a value that
  differs at every layer, the exit codes (D7), the failure that is followed by one more probe, the browser's opener
  called once with the tool's URL and not at all with `--no-browser`.
- `tests/test_tool_launcher_demo.py` (new, a subprocess on the `demo` stand, output to a file): a start answers its
  identity on its port; a second start exits 0 at once, says it found the first, and the first is still the only
  server; the stop (SIGINT; on Windows `taskkill`, which does not exercise the Ctrl-C path, and the test says so)
  ends with the stopped line and exit 3 where SIGINT was delivered.
- `tests/test_tool_bat.py` (new): the file is ASCII with CRLF everywhere; on Windows, run through `cmd /c` with
  `SMC_PYTHON` and a stand file: a missing stand file ends non-zero with the sentence and the `pause`'s prompt
  (the window stays); a `SMC_PYTHON` that does not exist, the same; the start and the second start of the demo
  test run through the `.bat` there.

### 32.5 Docs

`docs/ui/service.md` (the double-click beside the service: the two set-ups, the stand file, how it stops, what
the window says, the *Not verified* items), `docs/hardware/microscope-pc-setup.md` (the stand file and the step that
puts the shortcut on the desktop, with the check), `docs/ui/tool.md` (one paragraph: how the tool is started),
`.gitattributes` (`*.bat text eol=crlf`).

### 32.6 Failure modes

FM-62 and FM-148 (a blocked console on the loop that handles STOP: D8), FM-144 and FM-150 (the port: the probe
reads the tool, not the bind, and `ui_command`'s own check stays), FM-186 (the venv's `python.exe` is a launcher
with a child: the Ctrl-C of the window reaches the child, as `smc.exe`'s does; to be seen at a PC), FM-82 (a crash
is not a verdict: exit 1, never 0 or 3), FM-04 (the tests' child output goes to a file), FM-160 (a child that
inherited SIGINT as ignored: the test sets the default for itself), FM-307 (the banner is flushed: `_say`), FM-37
and FM-20 (no wrapping, ASCII sentences), FM-24 and FM-78 (paths: a Windows path in TOML, a relative `runs`).
New ones, named by their text and written by the build when the adversarial review confirms them: *a port taken
by a program that is not ours, taken for ours*, and *a second start that fails on the first's port, reported as
the failure it only seems*.

### 32.7 What this does not do

- It does not connect the stand, and it does not install, start or stop the service.
- It does not stop on the console's close event: a handler would have to end a shutdown that takes 28 s in the worst
  case inside the 5 s Windows allows (`docs/ui/service.md`), and cannot be seen on a runner. The X is documented as not
  a stop; whether to build it is the owner's, after the first double-click at a PC.
- It does not detect the vendor's software, choose a plate's folder (#950) or decide which plate a restart serves (#920).
- It adds no screen and no widget; `/ui-check` has nothing to photograph for it.

**Not verified (for the owner)**: at the Ti2-E's PC and the Observer 7's, from the desktop: the double-click opens the
tool within the time the banner promises; the second double-click opens the same page and its window closes; the
window's text and the order of the banner against the first lines of `smc ui`; the browser the PC calls its
default opens the page; a click in the window and then STOP on the page while the page writes a line (D8: Windows
Terminal and the console host differ); Ctrl+C in the window while a run goes, and the stand free afterwards for
NIS-Elements or ZEN; closing the window with its X while the stand is connected (what is left held, and for how long);
the `.bat` on a path with a space; the service and the launcher on one PC, in both orders.

## 33. Where a plate is written, chosen from the tool (#950)

Fixed by #950's plan (design session, 2026-12-11). The owner asked on 2026-12-09 (translated): "...and also to be
able to choose the output folder of the scan, of the NIS list, etc." Today the installer's choice decides it:
the service is given one run document (`--run-doc`, or `<runs>\run.json` for `smc tool`, §32), *Start a new plate*
(§30 D10) makes `plate-<date>-<n>` beside it, and everything the recipe writes goes under the run document's
folder. The operator never sees that folder before the done screen, and cannot change it. This section adds **one
row on the plate screen** (the folder in use, a typed path, one button), **one pure check** that refuses a folder
before anything moves, and **the paths shown** on every screen and, copyable, for the list on the done screen. It
changes no plugin, no recipe step and no stand setting. **Merging this section decides it.**

### 33.1 What is known (2026-12-11, planning #950)

On `main` `67948e8`, in the worktree's `.venv` (Python 3.13.0, Panel 1.11.2, Bokeh 3.10.2) on macOS, with
throwaway scripts outside the repository. **Nothing of Windows was measured** (no Windows here): what only a PC
shows is under *Not verified*.

- **A plate writes under one folder.** The only plugin with an output parameter is `nis-export` (`out`, a file
  that must end in `.xml`, in a folder that exists, never created); every other tool writes under `ctx.run_dir`,
  the folder of the run document, and the run document names its files relative to that folder (FM-24). Measured
  on the demo-sample walk of version 7 to the list (`tests/test_recipe_ten_x_end_demo.py`, its first test, 12 s):
  107 files, **54 221 258 bytes** under one folder: `scan/` 39.3 MB (72 frames of 512 x 512 x 2 bytes and two
  mosaic PNGs of 0.76 MB), `plate-walls/` 6.3 MB, `plate-check/` 4.2 MB, `objective-shift/` 4.2 MB, the run
  document and its focus map 0.22 MB, `cells/`, `calibrations/` and `nis-export/` (the list) a few KB. The longest
  relative path is 45 characters (`objective-shift/<12 hex>/target/B3_-X.tif`), 63 with the temporary name that
  `write_atomically` writes first (`temporary_path`, 18 characters longer).
- **What switches a plate's folder.** `StandSession.new_run(run_doc)` (#909) refuses while an activity goes
  (before it looks at any file, FM-238), when the document exists, and when its folder holds anything, and makes the
  folder **one level deep**. `PlatePage.new_plate` names the document (`next_run_doc`), switches, and reads its own
  state again with `_read_document(keep_plate=True)`, which **empties the wells tapped** (`page.selection == ()`
  after it, pinned by `test_new_plate_starts_a_fresh_document_and_keeps_the_stand_the_plate_and_the_orientation`).
  A folder chosen before the recipe's first answer therefore needs the wells kept, which *Start a new plate* does
  not. `next_run_doc` takes `<runs>` from the folder of the current document, or its parent when that is a
  `plate-<date>-<n>` folder: for a folder named otherwise, the next plate would nest **inside** it.
- **Where a plate's question is posted.** The plate screen is the recipe's next step being `stand` or `plate-on`
  (`smc.ui.tool.PLATE_STEPS`); the question is posted by *Connect the stand*, *Begin* or *Start a new plate*, so a
  document that holds only that question is a plate that has not begun. The plate-on question's answer is the
  recipe's next stamp, and from it the next step is `map-objective`.
- **The scan's own disk check** (`_check_disk`: `bytes_needed(n_fields, shape, itemsize)`, 1.1 x the frames'
  pixels, against `shutil.disk_usage(run_dir).free`) runs at the start of the scan, after the registration's turns
  and walls, minutes into the recipe: it is the authority and stays. The recipe's map passes `wells` and
  `objective` to `scan-plan` only, so the grid is the plugin's (`coverage` 1.0, `overlap` 0.1) unless the profile's
  `[suggest.scan-plan]` lowers it (`demo-sample`: 0.4, 6 x 6 = 36 fields a well; the Ti2-E's profile has none).
  `grid_size(fov_um, well_size_um, coverage=, overlap=)` is pure and ignores the clip to the circle, so it is an
  **upper bound** on a round well's fields.
- **What the estimate can be made from without the stand.** The stand's kept camera calibration
  (`read_kept("camera-calibration", profile=, objective=)`, §28.12) holds `image_shape_px` and `pixel_size_um`
  and is read from a file; it holds no bit depth. `useq.WellPlate.from_str(name).well_size` is the well in mm
  (96-well 6.4 x 6.4, 24-well 15.6 x 15.6, 384-well 3.4 x 3.4). Worked with `grid_size`, 2 bytes a pixel, one byte
  a pixel for the mosaic PNG, 4 000 bytes of JSON a field and 40 more frames for the registration, the plate check,
  the shift and the calibrations, times 1.1: the demo's two wells at `coverage` 0.4 give **85.7 MB** against the
  54.2 MB written (1.58 times); at the default 1.0, 364 MB; four wells of a 96-well plate at the Ti2-E's 10x
  (1.12447 µm per pixel, an **assumed** 1200 x 1200 frame: the camera's frame is not in the profile) give 6 x 6
  fields a well and **0.81 GB**; one well of a 24-well plate, 13 x 13 fields, 0.93 GB. A plate is below a gigabyte:
  the check matters on a disk that is nearly full, and its numbers need not be tight.
- **The server listens on `localhost` only** (`serve`, `address="localhost"`): a path typed in the page names the
  disk of the PC the page is served from, and whoever types it is at that PC. A service **does not see mapped
  drive letters** and writes as its own account (`docs/ui/service.md`).
- **The file system** (probe, macOS, Python 3.13.0): `shutil.disk_usage` of a folder that does not exist raises
  `FileNotFoundError`, so the nearest ancestor that exists is asked (FM-260); `Path.mkdir()` with no `parents`
  whose parent is missing raises `FileNotFoundError`, under a file `NotADirectoryError`;
  `tempfile.TemporaryFile(dir=)` leaves nothing behind and raises `PermissionError` in a read-only folder, where
  `os.access(W_OK)` also says `False`; `os.path.samefile` equates a folder with its `.` spelling; the volume folds
  case. On Windows `os.access` does not read an ACL, so the write is the only check that does.
- **Panel 1.11.2**: a `TextInput` has `disabled` and no `readonly`; `Button.js_on_click(args={"path": text_input},
  code=...)` ran in headless Chromium (Playwright 1.64) on `localhost` and put `text_input.value` on the clipboard
  (`navigator.clipboard.readText()` returned the path, `isSecureContext` true). The `document.execCommand("copy")`
  fallback, for a page served on an address that is not secure, was written and not run.
- **The tool shows no folder today**: its done screen links the list through `/run-files/`, which serves a copy to
  the browser's download folder, not a path NIS-Elements can open; the bench shows `Run document <path>`.

### 33.2 Decisions

- **D1. One folder for a plate: the run document's folder, with every file of the plate under it.** The tool offers
  no separate folder for the scan's frames, the mosaics or the list. The run document names every file relative to
  its folder, so a plate is copied to the lab's share whole and read there (FM-24); the scan's checkpoint, a
  resume, `/run-files/` and the kept calibrations' copies all read from it; and no tool but `nis-export` has an
  output parameter. `nis-export`'s `out` stays an expert's parameter on the bench, which the tool never sends. The
  owner's "the scan, the NIS list, etc." is this one folder.
- **D2. A typed path, and no list of roots.** (1) The default is already the installation's (D4): a list adds a
  setting to keep on each PC. (2) The check (D6) refuses what a list would prevent: a drive that is not there, a
  folder that cannot be written, a path too long, a full disk. (3) A data disk is a fact of the PC, not of the
  stand: the profile is the repository's, so the place for roots, if the lab asks, is the stand file (§32 D3,
  `roots = [...]`, shortcuts that fill the same field: no change of this section's interface). (4) A browser cannot
  open a folder dialog on the server's disk. (5) The path is no security boundary: the page listens on `localhost`
  and the typist is at the PC.
- **D3. Where, and until when.** The plate screen's first row, above the plate's list: the text *Folder for this
  plate's files, on this PC*, a text input holding the folder in use and the button *Use this folder*, enabled
  only when the text is not the folder in use; under it one line, red when a press was refused. The row is
  **editable while the recipe has not been answered**: `folder_is_open(recipe, timeline)` is true when
  `next_position` names the step `stand` or `plate-on` (the plate screen's own rule, `PLATE_STEPS`), which a
  document with no stamp does too, and false when a later step is next or the recipe is done. From the plate's
  answer on the folder is fixed and shown on every screen: on the plate screen the row itself (the full path, while
  open); on `focus` and `going` the line `Files: ...\plate-2026-12-11-2`, **short** (the last two components),
  because the tallest left column has one line to spare at 620 px (§30.8 D14, §31.1) and two would cost the maps;
  on `ended` and `done` the full path, wrapped. *Start a new plate* is unchanged (§30 D10): one press, the dated
  folder made at once, the plate screen where the row names it and can change it. The choice is not at that press:
  the first plate has none, and one place is one control.
- **D4. The default is the folder the page holds.** For the first plate of a process, the folder of the run
  document the service was given (`--run-doc`, or `smc tool`'s `<runs>`, §32 D3); for the next plates,
  `next_run_doc` in the **plates folder**: the parent of the last folder the operator used
  (`StandSession.plates_folder`, set by *Use this folder*, kept for the process), else today's rule from the current
  document. The operator who changes nothing gets what they get today, and the PC's installation (NSSM's
  `--run-doc`, the stand file's `runs`) stays the one place a PC says where plates go: **no new setting**.
- **D5. What *Use this folder* does**, in this order: `PlatePage.choose_plate_folder(text)` asks the session
  whether an activity goes (refused first, nothing looked at, FM-238) and whether the folder is still open (else
  `FOLDER_FIXED`, FM-169); runs the check (D6); treats a folder that is the one in use (`os.path.samefile` when
  both exist, else the normalised absolute text) as `FOLDER_SAME`, which changes nothing; switches with
  **`StandSession.new_run(<folder>/run.json)`**, the one switch of #909 with its refusals and its clearing, made one
  level deep; reads the page's state again (`_read_document(keep_plate=True)`) and **keeps the wells tapped** (they
  were chosen for this plate, unlike *Start a new plate*'s); sets the plates folder to the parent of the folder;
  and the view posts the plate's question on the new document for a held stand with nothing going
  (`_post_the_question`, as *Start a new plate*; a closed stand posts it with *Connect the stand*). The folder left
  is left as it is: **the tool deletes nothing**, and a folder that *Start a new plate* made, or that holds only the
  plate's question, stays. `new_run` is the only call that changes the session's document, so that whatever #920
  decides (a pointer to the plate in hand) is written in one place.
- **D6. The check, in this order, each refusal one sentence in the operator's words** (`check_plate_folder`, pure
  but for the file system calls named; nothing is made, and the only file it writes is the probe, gone at close):
  1. the text is not empty, and is cut of its spaces and **one pair of quotes** (Explorer's *Copy as path* puts
     them around a path); `~` is expanded; it is **absolute** (FM-78: a relative path is another folder for each
     process);
  2. no part of it, taken before its first dot and in upper case, is a name Windows keeps for a device
     (`RESERVED_NAMES`, FM-24), on every platform, so that the answer is the same everywhere;
  3. **Windows only** (`max_path` is `None` elsewhere): `len(str(folder)) + 1 + RECIPE_LONGEST_PATH_CHARS` reaches
     `MAX_PATH` (#352's rule, #922's check: the longest path a write makes, with its temporary name, measured as
     written and not resolved);
  4. the folder exists as a folder, or it does not exist and **its parent does** (one level is made, never a tree:
     a typo is refused and not made twice), else `FOLDER_NO_PARENT`, which names the service's blindness to mapped
     letters when the path's drive is not there; a file in its place is `FOLDER_IS_A_FILE`;
  5. it **holds nothing**: any entry is refused (`FOLDER_HOLDS_FILES`), and a `run.json` is named another plate's
     (`FOLDER_HOLDS_A_RUN`), each with a suggestion the operator can type, the dated folder inside it
     (`next_run_doc` of `<folder>/run.json`: a lab's `D:\Data` that holds plates is answered by
     `D:\Data\plate-2026-12-11-1`);
  6. **it is writable**: a `tempfile.TemporaryFile(dir=<folder, or its parent when it does not exist>)`, since
     `os.access` does not read an ACL (`FOLDER_NOT_WRITABLE`, with the system's reason, `strerror`, FM-288);
  7. **free space**: `shutil.disk_usage` of the nearest ancestor that exists (FM-260) against the estimate (D7);
     when no estimate can be made the check passes with the note `FOLDER_SPACE_UNKNOWN`, and D8 makes it.

  Every `OSError` of these calls is a sentence with the folder and the system's reason, never a traceback; the
  sentences are built in the handler and raised after it (FM-98). The calls run on the server's loop, only when
  nothing goes (FM-238); a share that does not answer holds the page for the system's timeout, as `new_run`'s
  `mkdir` does today.
- **D7. The estimate is an upper bound, and says so.** `estimate_bytes(plate, wells, basis)` is
  `1.1 x (fields x (h x w x 2 + h x w + 4000) + 40 x h x w x 2)`, with `fields = rows x columns x wells` from
  `grid_size` at coverage 1.0 and overlap 0.1 (the plugin's defaults; a profile's smaller coverage and the clip to
  the circle only need less), **two bytes a pixel assumed** (the kept calibration holds no bit depth), one byte a
  pixel of mosaic PNG at worst, 4 000 bytes of JSON a field (the demo's run document and focus map weigh 3 000 a
  field), **40 frames** for the registration's walls, the plate check, the shift and the calibration probes (the
  demo wrote 28), and the scan's own 1.1. The basis is the kept calibration of the **map objective**: its pixel size
  and `image_shape_px`. The wells are the ones tapped, else **one well**, an under-estimate that D8 corrects. The
  refusal says what it counted (`FOLDER_TOO_SMALL`), and the number is never presented as the scan's own.
- **D8. The answer checks again.** *The plate is on: go on* re-runs steps 4, 6 and 7 of D6 on the folder in use with
  the wells now chosen, before the recipe's *Run* and so before the answer is stamped: the folder may have dropped
  (a share), filled or become read-only since it was chosen, and the wells are known only now. A refusal is the
  warning line, nothing is written and nothing moves. `_check_disk` of the scan stays the authority at its start.
- **D9. The list's path.** The done screen draws, under the line of notes and above the link, `Written to <folder>`
  and, when the list is a file of the run folder or an `out` the expert typed, **the list's full path** in a
  disabled text input with the button *Copy* (`js_on_click`, `navigator.clipboard.writeText` with the
  `execCommand` fallback). The path is the folder joined with the record's `file` (relative, as recorded) or the
  absolute `out`; the link to the list stays what it is (a copy to the browser). NIS-Elements's file dialog takes the
  pasted path. A dry run writes no list and shows no path of it.
- **D10. No second copy of the list**, to the folder NIS-Elements opens by default. (1) Where that folder is has not
  been seen, and it can differ from one PC's account to the next; (2) a second copy is a second file that the next
  run of `nis-export` (a new file each time, m3 §14) leaves stale, and a write that fails after the list was made
  needs a place in a step that is `done`; (3) the full path, shown and copyable, reaches the file from
  NIS-Elements's dialog in one paste. If a walk at the stand finds the paste too slow, the follow-up is an issue of
  its own: the stand file's `nis_folder` and a copy made by the done screen's own button, with this section's check
  for the second folder.
- **D11. The run document records nothing new.** The folder is the document's own place and every path in it is
  relative to it (FM-24); a second, absolute copy would be stale the day the plate is copied to the share, and may
  name an account (FM-50). A restart finds the plate again when the service is made to serve that document, which
  is **#920's** (the criterion of #950 says "with #920's decision"). What #950 changes for it is that **a plate's
  folder is anywhere the operator typed**, so among #920's options a pointer written in `<runs>` finds it and the
  newest folder beside `--run-doc` does not: the note on #920 says so, for the owner's choice.
- **D12. A refusal touches nothing** (FM-88, FM-30): a refused check made no folder, left no file and did not
  switch the session; a refused switch (`new_run`'s own: an activity began meanwhile, the folder gained a file) is
  the warning line with the system's words.
- **D13. `/ui-check`** photographs the row: `tool-folder-refused` (a folder that holds files typed and used on the
  plate screen: the red line, the suggestion, the folder in use unchanged) and `tool-folder-used` (a new folder
  inside the run folder typed and used: the line with the free space), both at 1280 x 800 on the dry-run server,
  and `tool-dry-end` reads the full path on the done screen. The two states go before `tool-dry-end` in
  `STATE_NAMES`; the pins of `tests/test_dev_ui_snap.py` and the skill's counts move with them.

### 33.3 Interface

```python
# smc/ui/plate_folder.py (new: pure but for the file system calls of D6; no Panel)
RECIPE_LONGEST_PATH_CHARS: Final = (
    90  # measured 63 on the demo, 27 spare: a test walks the recipe
)
ESTIMATE_MARGIN: Final = 1.1
OTHER_FRAMES: Final = 40
JSON_BYTES_PER_FIELD: Final = 4_000
ITEMSIZE_ASSUMED: Final = 2
COVERAGE: Final = 1.0  # the plugin's defaults, pinned against ScanPlanParams by a test
OVERLAP: Final = 0.1
```

```python
class FrameBasis(NamedTuple):
    """What the estimate rests on: the map objective's kept calibration."""

    objective: str
    pixel_size_um: float
    shape_px: tuple[int, int]  # (height, width)
```

```python
class Estimate(NamedTuple):
    need_bytes: int
    fields: int
    wells: tuple[str, ...]
    basis: FrameBasis


def estimate_bytes(
    plate: str, wells: Sequence[str], basis: FrameBasis, *, coverage: float = COVERAGE
) -> Estimate:
    """D7's number for ``wells`` of ``plate`` (a ``useq`` name); ValueError for a plate ``useq`` does not know."""
```

```python
class PlateFolder(NamedTuple):
    path: Path  # absolute, as typed (never resolved: a link in it is the operator's)
    free_bytes: int | None
    note: str  # "" or FOLDER_SPACE_UNKNOWN


class PlateFolderError(Exception):
    """One sentence in the operator's words; ``str(exc)`` is the line."""


def check_plate_folder(
    text: str,
    *,
    max_path: int | None,
    estimate: Estimate | None,
    suggestion: Path,
) -> PlateFolder:
    """D6's steps 1 to 7.

    ``max_path`` is the platform's limit, ``None`` where there is none (the caller reads it from
    ``smc.plugins.plate_walls.loop`` at the call); ``suggestion`` is the dated folder offered when
    the typed one holds files. Raises PlateFolderError.
    """


def check_open_folder(
    folder: Path, *, max_path: int | None, estimate: Estimate | None
) -> int | None:
    """D8: steps 4, 6 and 7 for the folder in use. Returns the free bytes; raises PlateFolderError."""
```

The sentences, as constants of that module (the tests pin them; `{...}` are filled):

```python
FOLDER_EMPTY: Final = "Type the folder this plate is written to."
FOLDER_NOT_FULL: Final = (
    "{text} is not a full path: type it from the drive, for example D:\\Data\\plate-1."
)
FOLDER_RESERVED: Final = (
    "{part} is a name Windows keeps for a device: choose another name."
)
FOLDER_TOO_LONG: Final = (
    "{folder} is {n} characters long and the recipe writes paths of up to {m} "
    "characters inside it: Windows takes {limit} at most. Choose a shorter folder."
)
FOLDER_NO_PARENT: Final = (
    "{parent} does not exist. The tool makes one folder, inside a folder that "
    "exists: check the name{drive}."
)
FOLDER_DRIVE: Final = (
    " (the service does not see mapped drive letters such as Z: use a local drive "
    "or a \\\\server\\share path)"
)
FOLDER_IS_A_FILE: Final = "{folder} is a file, not a folder."
FOLDER_HOLDS_A_RUN: Final = (
    "{folder} holds another plate's run document: a plate is written in a folder "
    "of its own. Type a new folder, for example {suggestion}."
)
FOLDER_HOLDS_FILES: Final = (
    "{folder} already holds files: a plate is written in a folder of its own. "
    "Type a new folder, for example {suggestion}."
)
FOLDER_NOT_WRITABLE: Final = (
    "{folder} cannot be written to ({why}): choose a folder that the service's "
    "account may write."
)
FOLDER_UNREADABLE: Final = "could not look into {folder}: {why}"
FOLDER_TOO_SMALL: Final = (
    "{where} has {free} free and this plate needs up to {need}: an upper bound for "
    "{wells}, {fields} fields of {width} x {height} pixels at {objective}, with the "
    "registration's and the list's files. Free some space or choose another disk."
)
FOLDER_SPACE_UNKNOWN: Final = (
    "The free space is checked against the scan when you press {button}: no usable "
    "camera calibration is kept for {objective} yet."
)
FOLDER_FIXED: Final = (
    "The recipe has begun: this plate's files are written to {folder}."
)
FOLDER_SAME: Final = "That is the folder in use."
FOLDER_USED: Final = "This plate's files go to {folder}. {free} free."
```

```python
# smc/run/next_plate.py
def next_run_doc(
    current: Path, today: date, *, plates_folder: Path | None = None
) -> Path:
    """... ``<runs>`` is ``plates_folder`` when it is given (the operator's, D4), else as before."""
```

```python
# smc/ui/tool.py
def folder_is_open(recipe: Recipe, timeline: RecipeTimeline | None) -> bool:
    """D3: the recipe's next step is `stand` or `plate-on`."""


def short_folder(folder: PurePath, *, parts: int = 2) -> str:
    """D3's `focus` and `going` form: the last ``parts`` components behind ``...`` (ASCII), the whole path when it is no longer."""
```

```python
# smc/ui/session.py
class StandSession:
    @property
    def plates_folder(self) -> Path | None: ...

    def set_plates_folder(self, folder: Path | None) -> None: ...

    def map_frame_basis(self) -> FrameBasis | None:
        """The map objective's kept camera calibration as D7's basis; ``None`` when none is kept or it cannot be read (the store's reason is a note, never an error)."""
```

```python
# smc/ui/controller.py
class PlatePage:
    @property
    def plate_folder(self) -> Path:
        """The folder in use: ``run_doc.parent``."""

    @property
    def plate_folder_open(self) -> bool:
        """D3, from the session's document (an unreadable one reads as open: nothing was answered on it)."""

    def check_plate_folder(self, text: str) -> PlateFolder:
        """D6 without a switch (`/ui-check`, a notebook). Raises RuntimeError while an activity goes."""

    def choose_plate_folder(self, text: str) -> Path:
        """D5. Returns the new run document. Raises RuntimeError (busy, closed, fixed) or PlateFolderError."""

    def check_folder_for_the_wells(self) -> None:
        """D8. Raises PlateFolderError."""
```

```python
# smc/ui/tool_page.py (the view)
LABEL_USE_FOLDER: Final = "Use this folder"
LABEL_COPY: Final = "Copy"
FILES_LINE: Final = "Files: {folder}"
WRITTEN_TO: Final = "Written to {folder}"
FOLDER_LABEL: Final = "Folder for this plate's files, on this PC"
```

`ToolView` gains `folder_input`, `folder_button`, `folder_line`, `files_line`, `list_path_input` (disabled) and
`copy_button` (`js_on_click`), `on_use_folder()` (guarded like every handler: it reads the state on the server,
FM-169), and `_forget_the_document` resets the input to the folder of the new document. A tick draws the input's
value only when the folder in use changed: **a tick never overwrites what is being typed** (FM-145, FM-151).

### 33.4 Tests

- `tests/unit/test_plate_folder.py` (new): each step of D6 and its sentence; the quotes and the `~`; a relative
  path; a device name in any case and with an extension (`nul.txt`); `max_path` with a folder one character under
  and at the limit (a test value that is not the limit itself) and `None` never refusing; a missing parent,
  with and without a drive that exists; a file; a folder that holds a file, one that holds a `run.json`, and the
  suggestion each names; the probe (a patched `TemporaryFile` that raises `PermissionError`) and that it leaves
  nothing; every `OSError` of `exists`, `iterdir`, the parent look, `disk_usage` and the probe patched one at a time
  (`Path.<name>` raising for one path only, FM-116) is a sentence with the system's reason; `disk_usage` is asked of
  the **nearest ancestor** and the test asserts the argument (FM-260); free space below and above the estimate; no
  estimate is the note and not a refusal; `estimate_bytes` for the demo's numbers (85.7 MB at 0.4, the Ti2-E's
  0.81 GB, a 24-well plate), its refusal of an unknown plate, and the mutants that drop the mosaic, the other
  frames or the margin are killed; `COVERAGE` and `OVERLAP` equal `ScanPlanParams`' defaults.
- `tests/unit/test_next_plate.py` gains `plates_folder`: the operator's folder is `<runs>` whatever the current
  document's name, a plate folder inside it is skipped by number, `None` is today's rule.
- `tests/unit/test_tool_state.py` gains `folder_is_open` (no stamp, the question posted, the answer stamped, a
  later step, a done recipe, an `ended` stand step) and `short_folder`.
- `tests/unit/test_plate_page_plate_folder.py` (new, the fake stand as `test_plate_page_new_plate.py`): a use
  switches the document to `<folder>/run.json`, keeps the plate, the orientation **and the wells**, sets the
  plates folder (the next `new_plate` is `<parent>/plate-<day>-1`, not nested in the chosen folder) and posts
  nothing itself; it is refused while an activity goes **and stats nothing** (spies on `Path.exists`, `iterdir`,
  `mkdir`, `disk_usage` and `TemporaryFile`), when the recipe has been answered (`FOLDER_FIXED`), on a closed page,
  and for the folder in use (`FOLDER_SAME`, also spelt with a trailing separator); a refusal leaves the session on
  its document, the folder unmade and no file; the layers of one value, each with a different one: the text, the
  `max_path` the page reads from `plate_walls.loop` at the call (patched `ON_WINDOWS` and `MAX_PATH`, as #922's
  tests), the estimate's basis from the kept calibration (a stand-data root with one, none, and a corrupt one),
  the wells from the selection; `check_folder_for_the_wells` at the answer with a folder that became read-only or
  full since the first check passed.
- `tests/unit/test_tool_page_folder.py` (new): the row on the plate screen with the folder in use, and not on the
  others; the line `Files:` short on `focus` and `going`, full on `ended` and `done`; a press of *Use this folder*
  reads the state again on the server and does nothing on a screen that is not `plate` (FM-169); the button is
  disabled when the text is the folder in use; a tick does not overwrite typed text and does when another tab
  changed the document (`_forget_the_document`); a refusal is the red line and the next success clears it; a press
  of *The plate is on: go on* refused by D8 writes no stamp; the done screen's list path, its input and its *Copy*
  (the button's `js_on_click` holds the input as an argument), and no path in a dry run.
- `tests/test_tool_plate_folder_demo.py` (new, `demo-sample`, as `tests/test_tool_demo.py`): the folder is changed
  on the plate screen with the stand held, the recipe is walked to the list, and **every file of the plate** is in
  the chosen folder (a walk of the default folder finds none), the mosaics and the list included, whose path is the
  done screen's; the longest path the walk wrote plus the temporary name is within `RECIPE_LONGEST_PATH_CHARS` (the
  constant fails when a plugin writes a longer one) and the folder's bytes within `estimate_bytes` for the same
  wells at the profile's coverage; **a STOP during the map's scan** shows `ended`, *Try again* continues the scan
  from its checkpoint **in the chosen folder** (the first attempt's frames are there, no frame is in the default
  folder) and reaches the list; *Start a new plate* then makes `plate-<day>-1` beside the chosen folder, and its
  row says so.
- `tests/test_dev_ui_snap.py` pins the two states (27 to 29 in `STATE_NAMES`, the tool's block, the Zeiss count).

### 33.5 Docs

`docs/ui/tool.md` (the row, the rule of when it is open, what each refusal says, the paths shown, the list's path and
*Copy*, that the tool deletes nothing and what a changed folder leaves, "What a session looks like" steps 1 and 5),
`docs/ui/service.md` (`--run-doc` is the first plate's default; a typed folder must be writable by the service's
account and local or UNC; the *Restarts* paragraph keeps #920's open question and says that a plate in a typed folder
is found by the service only if it is made to serve it), `docs/ui/plate-page.md` (the bench's *Run document* line
shows the folder in use), the `/ui-check` skill (two states, the counts).

### 33.6 Failure modes

FM-24 (paths: the device names, the length, the quotes, a link left unresolved), FM-30 (the check before anything
moves), FM-78 (a relative path), FM-88 (a refusal touches nothing), FM-98 (a sentence raised outside the handler),
FM-116 (each `OSError` handler has its test), FM-139 (a typed text drawn as the characters it holds), FM-145 and
FM-151 (a tick that does not overwrite typing; every tab draws the document's folder), FM-169 (a handler reads the
state on the server), FM-238 (the busy check first, nothing looked at while an activity goes), FM-260 (the nearest
ancestor), FM-288 (`strerror` after the plain path), FM-322 (a switch of the document: the wells are the one thing
this switch keeps, and says why). New ones, named by their text and written by the build when the adversarial
review confirms them: *a typed folder that is a lab's data folder, refused for holding other plates when the
operator meant it to hold this one*, *a check made at one press and a disk that changed before the write*, and
*a folder left behind by a plate that never began*.

### 33.7 What this does not do

- It does not offer roots, a folder dialog, a folder per kind of file or a second copy of the list (D10), and it
  does not change the folder once the recipe was answered: a plate's folder is fixed by its first answer.
- It does not delete: the folder a plate leaves when its folder is changed stays, with the question's document in
  it when one was posted (an empty or question-only `plate-<date>-<n>` per change of mind).
- It decides nothing of which plate a restart serves (#920) and writes no pointer.
- It does not change `nis-export`, the scan's own disk check, the stand file or the recipe.
- It does not bound the time a share takes to answer: the check runs on the server's loop with nothing going, and a
  share that is down holds the page for the system's timeout.

**Not verified (for the owner)**: on the Ti2-E's PC, as the service's account: a folder typed on the lab's data disk
and on a `\\server\share` path is used, written and read back; the refusal for `Z:` says what to do; Explorer's *Copy
as path* (with its quotes) pasted into the row; a path near 259 characters refused by the Windows jobs' patched
limit and by the real one; the probe leaves no file on NTFS and does not fail on a folder the account may create in
and not list; the list's path pasted into NIS-Elements's open dialog; the *Copy* button on the PC's browser, and the
fallback on an address that is not `localhost`.

## 34. The survey's choice shown on the well, large, and the band along the wall (#947)

Fixed by #947's plan (design session, 2026-12-11). The owner asked on 2026-12-09 (translated): "The parameters we must
expose to the user are, for example, the exclusion zone: a ring from the outer edge of the wells, some tens (a
hundred?) of microns wide, so that the glue bubbles are not in the image. So it must be drawn on an enlarged image of
the well (larger still than what we have now), and then the scan's image, the candidate cells, the FOVs and the route
are put on it." Two decisions of the owner of 2026-12-11 (a note on #947) hold here: **the band defaults to 800 µm,
labelled measured**, and **the well's mosaic keeps its canvas as the well's bounding box** (§30.11 D39). Until this
section the recipe went from `fields` to `export` with no stop, and the tool showed neither the cells, the 40x fields
nor the route (§30.7: "no route controls"). This section adds **one step with one question** to plate-to-nis, **one
screen** to the tool, **one control** (the band's width) and **layers over the well's picture**. It changes no
plugin and no algorithm. **Merging this section decides it.**

### 34.1 What is known (2026-12-11, planning #947)

On `main` `25ff94f`, in the worktree's `.venv` (Python 3.13, Panel 1.11.2, Bokeh 3.10.2) on an Apple M5 Pro laptop,
with throwaway scripts outside the repository.

- **The band is `route`'s, and the recipe already passes 800 µm.** `route`'s `wall_margin_um` (default 0) is the
  distance from the wall that every corner of a field keeps (`route.algorithm.allowed`, through
  `WellGeometry.contains(margin_um=)`: a disc of radius `width / 2 - margin`, a rectangle of half-sizes minus the
  margin). `plate_to_nis._fields_pairs` passes `wall_margin_um=WALL_MARGIN_UM` (800, §30.12 D51), and `route`'s
  stage record keeps the pairs as given (`own_pairs_only`, D52): the band of a list is in its run document already.
  `low-mag-survey` places its fields with `SelectionInput.allowed`, so the band is a rule of the **placement**, not a
  filter after it: a wider band moves fields, it does not only drop some.
- **A new band is a new run of `route`, and it costs what the first did.** On the 10x scan of 2026-11-24
  (`local/datasets/2026-11-24-10x-4wells`: B4, B3, C3, C4, **109 frames a well**, 1412 x 1412 `uint16`), copied:
  `cells detector=dark-objects --offline` took **202.5 s** (0.46 s a frame; 28375 objects in its record); then `route
  --offline` with the recipe's pairs (`selector=low-mag-survey`, `objective=3-Plan Apo LmbdD0.25 40x`, the record's
  classes as `labels`) took **273.7 s at 800 µm** (40 fields, 10 a well, holding 326 objects) and **276.2 s at
  400 µm** (40 fields holding 346 objects). That is **about 68 s a well of 109 frames**. Within a well,
  `survey_well` (it reads every frame for the tiles' texture, on both of its paths) took 65.6 to 65.9 s (B3) and the choice
  after it (`candidates_of`, `rank_candidates`, `recentre_fields`) 2.0 to 3.2 s, the same at 400, 800 and 2000 µm:
  **`survey_well` does not read the band**, the choice does. `load_scan` of that run document with its cells file:
  0.07 s. The Ti2-E's PC was not measured; the algorithm's page says "about 80 s a well for the survey" on a laptop.
- **What a STOP reaches in `route`.** `route` checks the stop before the selector and between wells after it; the
  selector is one call over every well and reads no stop: a STOP during a choice ends `route` `stopped` when the
  selector returns, up to the whole choice's time later.
- **One record per plugin.** A second run of `route` replaces the first's record (`write_stage`), `done` or not;
  `nis-export` reads the latest `route`. `cells` and `scan` are not touched by a run of `route`.
- **Where the 40x images.** `route`'s stops are in the **10x scan's stage frame** (the selector's rule, FM-207), and
  `nis-export` adds the plate's shift between the two objectives to every position of the list
  (`nis_export.plugin.offset_for(route, scan, shift)`, m3 §34 D10), or none with its line. A field drawn at its
  stop on the 10x picture therefore covers the cells the 40x will image once the list's shift is added.
- **The screen.** At 1280 x 800 the tool's right half is 640 px wide and its figure's box `calc(100vh -
  FRAME_BELOW_PX)` = 650 px high (`FRAME_BELOW_PX = 150`); §30.11.1 measured the well drawn about 545 px there and
  about 718 px enlarged. A round well drawn with its aspect is bound by the width in a 640 px half and by the height
  in a column of 900 px. `ImageView` draws one grey picture and axis-aligned boxes; it has no polygon, point or
  line layer. `smc.data.draw._outline_of(well)` is the wall as a closed polyline in stage µm.
- **The served demo cannot reach this screen today.** `demo-sample`'s cells are bright (`sample_stand
  .CELL_INTENSITY = +3000`), so `dark-objects` finds none and `fields` is refused; `tests/test_recipe_ten_x_end_demo.py`
  makes them dark by a monkeypatch (`-2500`, with `[sample] cell_radius_um = 6`, §30.12.1), which a server started
  as a subprocess by `/ui-check` cannot take.

### 34.2 Decisions

- **D1. A step with one question between `fields` and `export`.** plate-to-nis gains the step `choice`, titled
  `The fields checked on each well`, whose one action is `Ask(CHOICE_ASK, ...)` with the text `ASK_CHOICE`, and
  whose check is `f.unusable("route")`. `CHOICE_ASK = "choice"` is in `smc.recipes.shape`, beside `MARKS_ASK`
  (#990). `version` is the live version plus one; a timeline of the version before is another recipe's, as before
  (§28.12 D36). The tool's button at this question is `LABEL_SAVE_LIST = "Save the list for NIS-Elements"`: the
  press answers the question, `export` runs `nis-export` on the latest `route` record, and the tool goes to `done`.
  The list is therefore written for the choice the screen shows, by construction (D4).
- **D2. The tool's screen `choice`.** `ToolScreen` gains `"choice"`, given by `tool_state` when the pending ask is
  `CHOICE_ASK`, as `marks` is for `MARKS_ASK` (#990). Its button is blocked (`ToolState.blocked`) by the words of
  `CHOICE_NOT_USABLE.format(why=...)` when the latest `route` record is not usable (a choice stopped or failed,
  D5), and by `<activity> is running` while an activity goes, as on every screen.
- **D3. The band: one number, its value in use read from the record.** The screen's left column holds a
  `pn.widgets.FloatInput` (`BAND_INPUT_NAME = "smc-tool-band"`, label `BAND_LABEL`, `start=0`, `end=MAX_BAND_UM =
  5000`, `step=BAND_STEP_UM = 50`) and the button *Choose again* (`CHOOSE_AGAIN_LABEL`, `smc-tool-choose-again`),
  enabled whenever a number is typed and nothing runs. **As built (#947's Plan deviation 3):** a press with the
  band in use is refused on the warning line, `BAND_SAME = "Type another band first: this one is in use."`,
  starting nothing; a choice that ended `stopped` or `failed` is run again with the same band (D5's retry). Not
  kept: *enabled only when the typed value differs from the value in use*, as first written here. Panel's
  `FloatInput` sends a typed number when the input loses its focus, which is the mouse-down on the button, and a
  button drawn disabled at that moment swallows the click (measured in headless Chromium: the first press started
  nothing, FM-345). The value in use is the latest
  `route` record's `params["wall_margin_um"]` (the recipe's 800 when the key is missing or not a number), read on
  the server at each draw: never a value the view remembers (FM-151). The line under the input says it:
  `BAND_IN_USE_MEASURED` when it is `WALL_MARGIN_UM` (`In use: 800 um, measured on the Ti2-E's 10x frames of
  2026-11-24 (docs/algorithms/low-mag-survey.md)`), else `BAND_IN_USE_CHANGED` (`In use: 600 um, changed from the
  stand's 800 um`). The input is filled with the value in use when the screen appears and after each choice; a value
  being typed is not overwritten by a tick (FM-145, §33's rule for the folder's row).
- **D4. *Choose again* runs `route` again, alone.** `PlatePage.choose_again(wall_margin_um)` forwards to
  `StandSession.choose_again(wall_margin_um, *, page)`, which reads the state on the server first (FM-169): it is
  refused (`say`, nothing started) unless nothing runs and the recipe's pending ask is `CHOICE_ASK`, and for a value
  that is not finite, negative or above `MAX_BAND_UM`. It reads the facts (`_recipe_facts`) and the pairs from
  `plate_to_nis.fields_pairs(facts, wall_margin_um=...)` (today's `_fields_pairs`, made public with the keyword,
  default `WALL_MARGIN_UM`: one function makes the step's pairs and the screen's, so the two differ by the band
  only); a `str` is said and nothing starts. Then `self.run("route", pairs, page=page)`: the pairs alone, no profile
  suggestion and no preset (D52's rule), one activity named `route`. Nothing is scanned or detected again: `scan`,
  `scan-plan` and `cells` are read, not written.
- **D5. What the operator sees while a choice is made.** The band's input and both buttons are disabled. The line
  under the counts is `CHOOSING` (`Choosing the fields again with a band of {band} um: {elapsed} so far; the last
  choice took {last}. STOP ends it once the selector has read the wells.`), `{elapsed}` the activity's time as
  `m:ss`, `{last}` the previous `route` record's `finished_utc - started_utc` (`CHOOSING_FIRST` without it). The
  picture keeps the last choice's layers, titled `{well}: the choice at {band} um, being made again at {new} um`.
  On the Ti2-E's 10x, a choice is about 68 s a well on a laptop (34.1): four wells take minutes, and the
  screen says so rather than a bar that it cannot fill (the selector reports nothing until it returns). A choice
  that ends `stopped` or `failed` is the latest record: the picture shows the mosaic and the band with no fields,
  the counts line says `CHOICE_NOT_USABLE` (`The fields could not be chosen: {why}. Choose again, with this band or
  another.`), and Save is blocked until a choice ends `done`. A choice that keeps no field anywhere is `route`'s own
  refusal (`_no_route`), said the same way.
- **D6. One well at a time, every well reachable.** A `pn.widgets.Select` (`CHOICE_WELL_NAME =
  "smc-tool-choice-well"`) of the map's `scan-plan` wells in their order, each option `WELL_OPTION` (`B3: 10 fields,
  82 objects`, or `B4: no field`); the first well with a stop is chosen when the screen appears, and the operator's
  choice holds until the document changes (FM-151). The counts line over all the wells is `CHOICE_COUNTS` (`At 800
  um: 40 fields holding 326 objects in 4 wells`), from the `route` record: `fields` its stops, `objects` the sum of
  their `counts`.
- **D7. The layers.** Over the well's picture (§30.11: the mosaic, as the operator faces the plate, `MapFlips`
  applied), in this order from below: **Band** (the region between the wall and the wall shrunk by the band, filled
  `BAND_COLOUR = "#ff9800"` at `BAND_ALPHA = 0.3`, its inner edge outlined), **Cells** (each candidate object of the
  well, the `cells` record's cells of the route's `labels`, a circle of 3 screen px in `CELL_COLOUR = "#00e5ff"`),
  **Fields** (each stop's 40x footprint, `footprint(x, y, matrix=route.matrix_um_per_px,
  image_shape_px=route.image_shape_px)`, a polygon of four corners outlined in `FIELD_COLOUR = "#76ff03"`, turned
  as the camera is), **Route** (a line through the well's stops in the route's order, `ROUTE_COLOUR = "#ffd54f"`, and
  each field's order in the whole list, 1-based, at its centre). The missing fields' red boxes of §30.11 D41 stay.
  A `pn.widgets.CheckButtonGroup` (`CHOICE_LAYERS_NAME = "smc-tool-choice-layers"`, options `CHOICE_LAYERS = ("Cells",
  "Fields", "Route", "Band")`, all on) shows or hides each; the picture is always shown. A legend line under the
  figure names the colours (`LAYERS_LEGEND`). A well with no picture (a mosaic not written, §30.11 D42) is drawn on
  an empty canvas of the well (`canvas_of(well_geometry(plan.plate_plan, well), MOSAIC_MAX_PX)`, `UNPLACED_GREY`),
  titled `NO_MOSAIC`: the layers are the record's, the picture is only the background. No axis (§30.8).
- **D8. The frame drawn in, said.** Everything is drawn in the 10x scan's stage frame, at the stops' positions: a
  field covers, on the picture, the cells the 40x will image once the list's shift is added. One line says which
  shift the list adds, from `offset_for(route, scan, shift)` (the list's own rule, so the screen and the list cannot
  disagree): `SHIFT_ADDED` (`Drawn on the {map} frames, over the cells each field holds; the list adds the shift
  measured on this plate, ({dx:+.1f}, {dy:+.1f}) um, so that {scan} images them there.`) or `SHIFT_NOT_ADDED`
  (`Drawn on the {map} frames; the list adds no shift: {line}. In NIS-Elements the cells may lie off the centre of
  their fields.`).
- **D9. The sizes.** On `choice` the body is a narrow left column and a wide right one: the left is a column of its
  own (`choice_column`, `width=CHOICE_LEFT_PX = 360`), shown in place of the screens' left column, so that the right
  takes the rest (920 px at 1280), by the visibility switch §30.8.1 measured, never a width changed on a live
  column. The figure's box keeps `calc(100vh - FRAME_BELOW_PX)`, so a round well is bound by the height: it
  **fills the screen's free height**, about 620 px at 1280 x 800 (estimated: §30.8.1's 650 px box less the title),
  against 545 px in the right half; *Enlarge* gives about 718 px. The picture is sent whole (2000 px <=
  `STILL_MAX_SIDE_PX`), and the wheel zoom, which the figure has active, reaches one mosaic pixel a screen pixel
  at about three times: the line `ZOOM_HINT` names it (`Wheel: zoom in to the mosaic's own pixels ({um:.1f} um
  each); Enlarge: the whole window`). `/ui-check` measures the drawn size (D13).
  **As built (#947's Plan deviation 2):** the picture fills the free height because the tool's `ImageView` is made
  with `range_padding=0.0` (`ImageView(..., range_padding: float | None = None)`, `None` keeping Bokeh's default
  for the bench and the notebooks), on **both** ranges and at construction. Bokeh pads each range by 5 % of its span
  on each side by default, which drew the round well 564 px high in an inner frame of 620 px (measured,
  `tool-choice`); a padding set on one range only drew it 564 x 620 px, stretched, since `match_aspect` fits the
  bounds and then pads each range on its own; and a padding changed after construction is undone at the first
  reframe, since `DataRange1d.reset` restores the value it found at construction. The side effect, kept: every
  picture of the tool (the frames, the well's mosaic, the choice) is drawn edge to edge of its frame, up to 10 %
  larger in the dimension that binds than before #947.
- **D10. The `done` screen keeps the choice in view.** After the save, `done` shows its left column as today (the
  line, the notes, the folder, the list's path and link, *Start a new plate*) and the right half with the same
  picture, well select and layers, **read only**: no input, no *Choose again*, the band said as `BAND_SAVED` (`The
  list was saved with a band of {band} um`, with `, changed from the stand's 800 um` when it was). The list's link
  and the choice it was written for are on one screen. In a dry run `done` is unchanged (no route).
- **D11. What the run document keeps.** The band of the list is the `route` record's `params["wall_margin_um"]`,
  the record `nis-export` read; the selector's resolved parameters are its `selector` (§30.12 D54). The choices
  made before it are not kept (one record per plugin). Nothing is added to the schema.
- **D12. Reads.** The layers of a well are built by the pure `well_choice(...)` (34.3) when the `route` record's
  `(status, started_utc, finished_utc)`, the well chosen, the band or the flips differ from the drawn ones, never
  at a tick that finds them equal (FM-145). The cells are read with `smc.data.load_scan(page.run_doc)` once per
  `(cells record's finished_utc, route record's finished_utc)`, on the server's loop (0.07 s for the record's 28375 objects,
  34.1); a document that does not load says its words in the title (paths scrubbed, FM-50) and draws the picture
  and the band only.
- **D13. `/ui-check`.** Two states at 1280 x 800, on the server of the scan states (not in dry run), after
  `tool-well-mosaic`: `tool-choice` goes on to the question `choice` and photographs it; `tool-choice-band` types
  a band of 1500 um, presses *Choose again*, waits for the choice to end (bound `TOOL_SCAN_TIMEOUT_S`) and
  photographs it. `summary.txt` says, for each, the counts line, the band in use, the well select's options, the
  figure's title, the figure's inner size and the picture's drawn size in screen pixels (the drawn side is the inner
  height, within 2 px: D9's "fills the free height"), and the shift's line. The scan states' served profile gains
  `[sample] cell_intensity = -2500` and `cell_radius_um = 6` (D14), so that `objects` finds the cells; the three
  scan states before them are read again in the same run and their summaries say the same, the cells drawn dark.
  On `demo-zeiss` the two states are named with their reason if its served sample does not reach `choice`.
  **As built (#947's Plan deviation 1):** the two keys alone do not reach the choice. On the demo's glass (texture
  40 over noise 20) every tile of a 10x frame reads rough, and `low-mag-survey` "chose no field in any well (21
  dark-object cells found)" on the served `demo-sample` (measured). The glass is not a profile key, so the scan
  states are served through `scripts/dev/ui_snap_dark.py` (dev tooling, not under `src/`): `serve` runs `python -m
  smc.cli` over a smoother glass (`texture_std` 20 over `noise_std` 60, the values of
  `tests/test_recipe_ten_x_end_demo.py`), and `seed` keeps a camera calibration at the map objective and at the
  scan objective over that glass, since the recipe checks the scan objective's kept calibration (§30.12 D50). The
  profile served is a copy of `demo-sample.toml` with the two keys set (`ui_snap.dark_profile`, refused when a line
  it edits is not there exactly once). `demo-zeiss` keeps its own profile and glass. `tool-well-mosaic` was
  rewritten for version 7 in the same build, so that the state is reached again (#988's item 6).
- **D14. The demo sample's cells, dark on demand.** `SampleSection` gains `cell_intensity: float = 3000.0` (counts
  added to the background at a cell's centre; negative draws it dark; finite, `abs` at most 30000), read where
  `sample_stand.CELL_INTENSITY` is read today, the constant becoming the default. `demo-sample.toml` keeps its
  cells bright. The tests that monkeypatch `CELL_INTENSITY` keep doing so (no change of theirs is needed).

The texts, ASCII (FM-20; `um` for µm as §33's lines do):

- `ASK_CHOICE`: `Check the {scan} fields on each well, change the band along the wall if needed, then save the list`
- `BAND_LABEL`: `Band left out along the wall (um)`
- `CHOOSE_AGAIN_LABEL`: `Choose again`
- `CHOOSING_FIRST`: `Choosing the fields again with a band of {band} um: {elapsed} so far. STOP ends it once the
  selector has read the wells.`
- `NO_MOSAIC`: `{well}: no mosaic of this well was kept; the fields are drawn on its outline`
- `LAYERS_LEGEND`: `orange: the band left out; cyan: the objects found; green: the {scan} fields; yellow: the route
  and its order`

### 34.3 Interface

```python
# smc/recipes/shape.py (additive)
CHOICE_ASK: Final = "choice"
```

```python
# smc/recipes/plate_to_nis.py
ASK_CHOICE: Final[str]


# today's _fields_pairs, public; the step passes no keyword
def fields_pairs(
    facts: RecipeFacts, *, wall_margin_um: float = WALL_MARGIN_UM
) -> tuple[str, ...] | str: ...
```

```python
# smc/data/draw.py: today's _outline_of, public, with the band
# the well shrunk by margin_um as a closed polyline in stage um; [] when nothing is left
def outline_of(
    well: WellGeometry, *, margin_um: float = 0.0
) -> list[tuple[float, float]]: ...
```

```python
# smc/ui/well_mosaic.py (additive): picture_point's inverse
def drawn_point(
    canvas: Canvas, flips: MapFlips, x_um: float, y_um: float
) -> tuple[float, float]: ...
```

```python
# smc/ui/well_choice.py (new); numpy, smc.data.draw, smc.plugins, smc.ui.well_mosaic; no Panel
MAX_BAND_UM: Final = 5000.0
BAND_STEP_UM: Final = 50.0
CHOICE_LAYERS: Final = ("Cells", "Fields", "Route", "Band")
BAND_COLOUR: Final = "#ff9800"
CELL_COLOUR: Final = "#00e5ff"
FIELD_COLOUR: Final = "#76ff03"
ROUTE_COLOUR: Final = "#ffd54f"

Point = tuple[float, float]


@dataclass(frozen=True, slots=True)
class WellChoice:
    """One well's layers, in the drawn picture's pixels (col, row), row 0 on top, flips applied."""

    well: str
    band_um: float
    cells: tuple[Point, ...]
    fields: tuple[tuple[Point, ...], ...]
    orders: tuple[int, ...]  # each field's 1-based order in the whole list
    route: tuple[Point, ...]  # the well's stops' centres, in the route's order
    band_outer: tuple[Point, ...]
    band_inner: tuple[Point, ...]  # empty when the band leaves nothing
    n_fields: int
    n_objects: int


def well_choice(
    canvas: Canvas,
    flips: MapFlips,
    geometry: WellGeometry,
    route: RouteResult,
    cells: Sequence[Cell],
    *,
    well: str,
    band_um: float,
) -> WellChoice: ...


# per well of the plan's order: (fields, objects)
def choice_counts(
    route: RouteResult, wells: Sequence[str]
) -> dict[str, tuple[int, int]]: ...


# the band of a route record's params, WALL_MARGIN_UM when missing or not a finite number >= 0
def band_of(params: Mapping[str, object]) -> float: ...
```

```python
# smc/ui/image_view.py (additive)
OverlayKind = Literal["points", "outlines", "path", "ring"]


@dataclass(frozen=True, slots=True)
class Overlay:
    """One layer over the picture, in the picture's pixels (col, row), row 0 on top."""

    name: str
    kind: OverlayKind
    colour: str
    # points: one ring of one point each; outlines: one closed ring a shape;
    # path: one open ring; ring: (outer, inner)
    rings: tuple[tuple[tuple[float, float], ...], ...]
    # outlines only: one text a shape, at its centre; "" draws none
    texts: tuple[str, ...] = ()
```

```python
# smc/ui/image_view.py (additive)
class ImageView:
    # today's keywords, then overlays, last
    def show(
        self,
        image: npt.NDArray[np.uint8] | npt.NDArray[np.uint16],
        *,
        bit_depth: int,
        pixel_size_um: float,
        boxes: Sequence[Box] = (),
        title: str = "",
        max_side_px: int = STILL_MAX_SIDE_PX,
        stretch: bool = True,
        overlays: Sequence[Overlay] = (),
    ) -> None: ...

    def set_overlays_visible(self, names: Collection[str]) -> None: ...
```

`show` scales an overlay's pixels by `pixel_size_um` as it scales the boxes, and **empties every overlay it is not
given**: a frame or another well drawn after the choice carries no layer of it. Two overlays of one kind, a ring
that is not two rings, or texts not one a shape is a `ValueError` before anything is drawn.

```python
# smc/ui/tool.py (additive)
ToolScreen = Literal["plate", "focus", "going", "ended", "done", "marks", "choice"]
LABEL_SAVE_LIST: Final = "Save the list for NIS-Elements"
CHOICE_NOT_USABLE: Final[str]


# today's arguments, then route_problem, last
def tool_state(
    recipe: Recipe,
    timeline: RecipeTimeline | None,
    *,
    connected: bool,
    dry_run: bool,
    running: str | None,
    recipe_pressed: bool = True,
    recipe_named: bool = True,
    route_problem: str | None = None,
) -> ToolState: ...
```

The keyword #990 adds to `tool_state` (`marked`) stays before `route_problem`.

`StandSession.choose_again(wall_margin_um: float, *, page: PageHooks = NO_PAGE) -> None` and
`PlatePage.choose_again(wall_margin_um: float) -> None` (D4). `ToolView` gains `band_input`, `choose_again_button`,
`choice_well`, `choice_layers`, `choice_column` and `on_choose_again()`, `on_choice_well(value)`,
`on_choice_layers(value)`; the texts of 34.2 are its constants. `SampleSection.cell_intensity` (D14).

### 34.4 Tests

- `tests/unit/test_recipe_plate_to_nis.py`: the step `choice` between `fields` and `export`, its ask `CHOICE_ASK`
  and its check; `fields_pairs` with a band differs from the step's pairs by `wall_margin_um` only.
- `tests/unit/test_well_choice.py` (new): `well_choice`'s fields are the footprints of the stops of the well only,
  under the four `MapFlips` and a turned camera, each corner drawn where `drawn_point` puts the stage point (and
  `picture_point` brings it back); the route's order; the cells of the route's labels only; the band's inner ring
  on `outline_of(margin_um=band)` and empty for a band at or beyond the radius; `choice_counts`; `band_of` on a
  missing key, a string, a negative and `nan`.
- `tests/unit/test_image_view.py`: overlays drawn scaled by the pixel size; a `show` with none empties them;
  `set_overlays_visible`; the refusals.
- `tests/unit/test_tool_state.py`: the pending `CHOICE_ASK` is `choice` with `LABEL_SAVE_LIST`; blocked by a route
  problem and by an activity.
- `tests/unit/test_tool_page.py`: the band's line measured / changed; *Choose again* enabled only for another value;
  a typed value kept across ticks; the well select's options; the layer toggles; `done` read only; a document change
  forgets the choice's state; a refusal of `choose_again` by the session said.
- `tests/unit/test_choose_again.py` (new, over the session tests' fake stand): refused while an activity runs, off
  the `choice` question, for a negative, `nan` or too large band; the pairs reach `route`'s record with the band
  typed (one value at each layer: the view's 650, the page's, the session's, the record's); `scan` and `cells`
  records unchanged after it.
- `tests/test_tool_choice_demo.py` (new, `demo-sample`, dark cells as `tests/test_recipe_ten_x_end_demo.py`): the
  tool reaches `choice`; *Choose again* at a band wider than the stand's keeps **no field with a corner in it**
  (every corner of every stop's footprint `contains(margin_um=band)`) and fewer fields than before, which the test
  asserts first so that it can fail; `scan` and `cells` records' `started_utc` unchanged; Save writes the list from
  the new record (its stops are the list's points) and `done` says the band changed; a STOP during *Choose again*
  leaves Save blocked and the next choice unblocks it; a restart of the page at the question shows `choice` again.
- `tests/unit/test_profile.py`: `cell_intensity`'s default and bounds; `tests/test_dev_ui_snap.py`: the two states.

### 34.5 Docs

`docs/ui/tool.md`: the `choice` screen (the band, *Choose again* and its time, the wells, the layers, the shift's
line, Save) and the `done` screen's right half. `.claude/skills/ui-check/SKILL.md`: the two states. `profiles/README.md`:
`[sample] cell_intensity`. §30.7's "no route controls" reads "no route control but the band (§34)".

### 34.6 Failure modes

FM-14 (no turn here: the question names none), FM-20 (ASCII texts), FM-50 (no path in a title), FM-74 and FM-75 (a
point's pixel bounded before it is drawn; a band bounded before it is a pair), FM-107 (nothing new in the document),
FM-125 (the records read as data: a `route` or `cells` record that does not validate draws nothing of it and says
so), FM-145 (no read at a tick that finds nothing changed), FM-151 and FM-169 (per view: the well and the layers;
every handler reads the state on the server), FM-207 (the fields in the scan's frame, the shift said), FM-236 (a
choice replaces only `route`'s record). New ones, named by their text and written by the build when the adversarial
review confirms them: *a list saved from a choice other than the one shown*, *a typed band overwritten by a tick*.

### 34.7 What this does not do

- No other parameter of the algorithm on the tool (`exclude_centre_um`, `fields_per_well`, the selector's own),
  no choice of a field by a click, no edit of the route by hand.
- No faster re-choice: the survey of a well does not read the band (34.1), and keeping it across runs of `route`
  is the selector's (#997, of the analysis track); nor a progress bar inside the selector, nor a STOP inside it.
- No history of the choices made before the saved one; no mosaic of the 40x.
- No layer on the `focus` and `going` screens' mosaic (§30.11 stays as it is).

**Not verified (for the owner and the collaborator)**: at the Ti2-E, on a real well, whether the glue's bubbles are
out of every field at 800 um; the time of a choice on the stand's PC; the layers' colours over a real 10x mosaic.
