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

**How it is started.** On a stand's PC the operator double-clicks the desktop shortcut
*Operator's tool* (`scripts\windows\smc-tool.bat`, which runs `smc tool`): it opens the page of
the tool that already runs, whether the service or the first double-click's, and starts the
tool, with the stand closed, when none does. The PC's profile, runs folder and port come from
its stand file, not from the operator. [The service page](service.md#the-double-click-beside-the-service)
says what the window shows and how to stop it (**Ctrl+C** in the window, not its X), and
[the PC's setup](../hardware/microscope-pc-setup.md#the-operators-tool-on-the-desktop) puts the
shortcut on the desktop. An expert still starts it with `smc ui`, or as a service.

Both are views of **one** page: the same plate, wells, stand and run document. A well clicked
on the tool is chosen on the bench, and an expert who opens the bench after a failure finds the
operator's plate and wells there, so nothing is clicked again. *Bench (experts)*, at the top
right of the tool, opens the bench in a new tab.

## The six screens

The screen is chosen from where the recipe stands in the run document, so a second tab, a
reload and a restart of the service all draw the same one. The button always does the recipe's
own next *Run*; the tool adds no step. (Its one control that is not the button, the band of
*The choice of the fields*, below, runs one step of the recipe again and never answers it.)

| Screen | When | You see | The button |
|---|---|---|---|
| **Plate** | the stand is closed, or the recipe asks for the plate | first the **request card** (*The state in a word, the request and the working panel*, below), then the **folder row** (*Where the plate's files go*, below), then the plate (a *Plate* select), the large map: **tap the wells to scan**, *Clear the wells* | *Connect the stand* (the stand is closed) or *Begin* (the stand is open and nothing was asked yet), then *The plate is on: go on* (waits for the plate and a well) |
| **Focus** | the recipe asks for a focus | two halves: on the left the **request card** (headline, numbered steps, the press, the why), how to see single pixels, on a stand with a condenser its row (*Condenser*, a select and *Set condenser*, and under it the line of the last press), then under one *Whole plate* the whole plate and a zoom on the well being imaged, side by side; on the right the live frame, as large as the window allows, with *Enlarge*, and under it *Live*, *End Live* and *Z +10 +1 -1 -10*; at the first focus and at each well's plane also *Lock the autofocus* | *In focus: go on*; at another well's plane than the first's, beside it, *Focus B2 again* (the first well's name) |
| **Going** | the recipe runs | the same two halves: on the left the **working panel** (the step it is on, in its own words, a bar, the count and the time so far; the still line for a step that does not move the stand), *Whole plate*, the whole plate and the zoom, the fields already imaged turning green as the scan goes; on the right each frame the stand takes | none |
| **Choice** | the recipe asks to check the fields (`choice`, after the fields are chosen) | on the left a narrow column: the question, the band left out along the wall and *Choose again*, what the choice holds and what the list adds; on the right the well, as large as the window allows, with the objects found, the fields, the route and the band drawn over it (*The choice of the fields*) | *Save the list for NIS-Elements* |
| **Ended** | a step stopped, failed or was refused | the step's title and the words it ended with, the line `Files: <folder>` (whole), *Open the bench* | *Try again* |
| **Done** | the recipe has no step left, or a dry run ended after the focus map | how long it took and how many actions were yours, under it one line for each thing the list does not carry (*What the done screen says*), `Written to <folder>`, the list for NIS-Elements as a **full path in a box with *Copy*** and as a link (a dry run: its one sentence, with a full stop, no path and no link); on the right the same picture as the choice's, read only, with the band the list was saved with | none; under the link, *Start a new plate* (a dry run's too) |

### The state in a word, the request and the working panel

One chip in the header says what smc is doing, in a colour, decided from the screen and from
whether the stand is halted (m5 §30.15 D98), never from the words of a line:

| Chip | When | Colour |
|---|---|---|
| *smc is waiting for you* | a question is on the screen (the plate, a focus, the choice, the marks) | amber |
| *smc is working* | the recipe runs (the Going screen) | blue |
| *smc stopped* | the Ended screen, or the stand is halted (STOP is pressed and nothing runs until *Resume*) | red |
| *smc is done* | the recipe has no step left (a halt after the end changes nothing, so the chip stays *done*) | green |

**The rail says where the recipe is** (m5 §38 D2). Next to the chip, on every screen, one line
of words and a bar of one segment for each step of the recipe: before the first press `From the
plate to the NIS list: 17 steps` with every segment grey, then `Step 9 of 17: The focus map at
Nikon 10X S Fluor` with the steps done filled, the one going in the chip's colour and the rest
grey, at the end `Done: 17 of 17 steps`, and after a dry run `Ended after step 9 of 17`. It is
read from the same status as the chip, so a second tab and a restart say the same. To the right
of the bar it says **how long is left** (*The time left, and your turn heard*, below).

**The strip**, right of the rail, says the stand's state in the page's own small grey
sans-serif: the objective, the autofocus, `DRY RUN`, `HALTED` and the STOP note. It does not say
where the stage is (`XY` and `Z`): the maps show it by their cross, and an operator reads the
coordinates on the bench.

**One action in the blue.** The button of each screen that asks (*Connect the stand*, *The plate
is on: go on*, *In focus: go on*, *Chosen: go on*, *Save the list for NIS-Elements* and *Start a
new plate*) is the page's one **primary** button: blue, as wide as its column and no more than
480 px. Every other button is light. A screen that has no action (going, a stand that lacks
something) has no blue button.

**A question is a request card.** Where smc waits for you, the top of the left half is the
request, in four parts, each in its own face: the **headline** (bold, large: what to do, for
example `Check the focus in B3 at Nikon 10X S Fluor`), the **numbered steps** (`1. Look at the
cells with Live`, `2. If they are not sharp, lock the autofocus and turn the focus knob until
they are`), the closing step `3. Press "In focus: go on"` (the label is the button's own, read
from the screen: the recipe never types a button's name), and under them a grey **why**
(`Why: smc focused B3 at Nikon 10X S Fluor, +0.0 µm from B2's plane.`). The recipe writes each
question once, in its parts, and the sentence the run document and the bench show is derived
from them (`AskText`, `AskTemplate`; a run document written before this change has the sentence
only, and the card then shows it as its headline). A closed stand says `Connect the stand to
begin` whatever the document holds; an open stand with nothing asked yet says `Begin`.

**Working is a panel.** While the recipe runs, the same place holds the recipe's own line
(the step's title and its detail; the rail above says `Step 9 of 17`), a **progress bar**
(filling when the tool reports a count of fields, moving without a value otherwise, so that a
screen that does not change still shows that smc works) and one line of words that changes at every tick: `12 of 72: B3_0011 (0:20 so far)`
while a scan runs, the time alone (`0:20 so far`) when the step reports no count. While a
time-lapse runs, the line ends with who follows the position just visited (timelapse §4.10 D95):
`1 of 6: time point 1 of 3, B2_1, followed by the tracker synthetic (0:20 so far)`, or
`..., not followed` (no calibration, a tracker that gave up, or a position that never gave the
tracker a first frame: an `assumed` line says why), or
`..., no tracker` when none was asked; a dry run starts none and says nothing of it. A step that
**never drives the stand** (`cells`, `density`, `route`, `nis-export`: the plugins that say
`offline`) adds `The stand does not move: smc is working on what it already measured.`, because
the stage and the zoom, the usual signs of work, do not change then and a still screen looks
like a hang. The **Ended** and **Done** columns are tinted in the chip's red and green, so that
the state reads before a word does.

A step that never drives the stand also says its **own pace** once it has reported twice:
`32 of 109: B3 B3_0037 (1:41 so far, about 4:03 left at this pace)`, from the rate between the
first report and the latest, as the bench's Scan screen does. A scan says none: the rate inside a
well says nothing of the travel between two.

### The time left, and your turn heard

**The time on the rail** (m5 §40). At the right of the bar: `about 4 min left`,
`less than 1 min left`, `about 1 h 05 min left`. It is **smc's own work only**, timed in the last
run of this recipe that **finished on this stand**; the time you take at a question is not in it,
and the element's tooltip says the date of that run. It is what the current step took then, less
what it has taken now, plus all the later steps. When the step has already taken longer it says
`more than` (and `longer than the last run` below a minute): it never counts down to a zero that
does not come. While you have not chosen as many wells as the last run had, or none yet, it says
so, `(last run: 2 wells)`, because a scan's time goes with the wells and smc does not scale it.
`time left not known yet` means no finished run of this recipe is kept here: the first run at a
stand, a new version of the recipe, or a dry run (its scans take no frame). The done screen says
no time.

The times are kept in the stand's store, `recipe-times@<recipe>.json` beside the camera
calibrations (`$SMC_STAND_DATA`, else `~/.smc/stand-data`, one folder per stand), written when a
run finishes and replaced by the next one; a run stopped or a dry run does not replace it. A file
that cannot be read is logged once and the time is not known. Delete it to start again.

**Your turn is heard.** When smc stops working (a question, a STOP once the step has ended, or
the end of the recipe), the browser:

- names the tab: `smc: waiting for you`, `smc: stopped`, `smc: done` (`smc: working` while it
  works), so that a tab you are not looking at says in the tab strip whose turn it is;
- plays two short notes;
- shows a notification, with the tab's title and the line of the rail.

The sound and the notification need you to have **clicked once on the page** (a browser holds the
audio back until then), and at that first click it asks whether it may notify you: allow it for the
notification, or not, and the title and the sound stay. Two tabs of the page give one sound and one
notification. A page opened on a question is not a turn, and neither is *Choose again* (the question
waits while the choice is made). There is no setting for the sound.

A recipe that asks for **marks** (the time-lapse's, #861) has one screen more, **Marks**: the
mosaic of a well on the right, with the objects smc found circled on it and shown as cards under
it, where you tick the ones to image (*The marks*, below). Its button is *Chosen: go on*, and it
waits (`Tick at least one object to image`) until one object is ticked. `plate-to-nis` never asks
for marks; `plate-to-timelapse` does (*Choosing the recipe*, below).

### Choosing the recipe

The tool knows two recipes, in this order: **From the plate to the NIS list** (`plate-to-nis`) and
**From the plate to a tracked time-lapse** (`plate-to-timelapse`, [`timelapse.md`](../design/timelapse.md)
§4). On the plate screen, while this plate's run document holds no step yet, a **Recipe** select
over the button offers both, and the button runs the one chosen; the profile's `[recipe] default`
(a recipe's name) says which one it shows first, and without it the first of the list is. Once the
first press has written a step, the select is gone and a line `Recipe: <title>` says which recipe
the plate follows: the run document's timeline names it, so a reload, a second tab and a restart
show the same one. A choice made in another tab after the first press is refused with `This plate's
run document follows <title>: start a new plate to choose another`, and the screen is drawn again.

**A stand that lacks something a recipe needs** (m5 §35) draws a card instead of the button: the
headline `<recipe> cannot run on this stand`, one numbered line for each lack, and the why. While
nothing is stamped and the stand can run **another** recipe, the card's closing step says which:
`Choose "From the plate to a tracked time-lapse" in the Recipe list` (m5 §38 D3.5). The card has
no button, and the refused press does not write the same words in red above it.

`plate-to-timelapse` shares the first steps with `plate-to-nis` (the map's objective, the focus
map, the camera calibration, the registration, the map's scan: the same steps, so a plate's
calibrations and focus answers are the same), then **finds the objects** of each well on its
stitched picture (`proposals`, the `well-objects` plugin, [`docs/plugins/well-objects.md`](../plugins/well-objects.md)),
asks which of them to image and runs the `timelapse` tool on the ones you ticked: fifteen steps.
One of them, `find-plate`, asks something at a stand whose XY restarts at each power-on only (the
Zeiss): see [At a stand that forgets where the plate is](#at-a-stand-that-forgets-where-the-plate-is).
Where the autofocus holds focus, four of your actions (the plate, the focus map, the plane of a
well at another height, the objects to image). It never turns to the scan objective (the
time-lapse runs at the map objective) and writes no list for NIS-Elements. What the `timelapse`
tool takes besides the marks (the channels, the stack, the time points, the interval, the tracker)
is the stand's `[suggest.timelapse]`, which a preset of the bench can change. A **dry run** ends
after the map, as `plate-to-nis`'s does: it takes no frame, so there is no mosaic to mark an object
on.

**Where the autofocus cannot hold focus** (the Zeiss's Definite Focus 2 corrects one shot at a
time and has no lock to engage, timelapse §4.3 D37 to D44, #1067), the recipe does not ask for a
lock it cannot take, and it does not refuse: it has three actions of yours, the plate, *focus on
the cells by eye*, the objects to image. The focus question comes in the first well at the map's objective,
with *Live* and the Z buttons and no *Lock the autofocus* beside them; *In focus: go on* is the
answer, and the wells are then scanned **at that focus**, with the autofocus off (the step is
called `map-eye` in the run document, and the steps of the lock, `focus-map` and `map`, are
skipped with `not needed: this stand's autofocus does not hold focus: the wells are scanned at the
operator's focus`). Where the autofocus does hold focus the two steps of the eye are the ones
skipped (`this stand's autofocus holds focus: the wells are mapped under its lock`), and nothing
changes for you. Whether one focus is sharp enough across two wells of the plate on the Zeiss is
not yet known (it is on the list for the next visit, `docs/hardware/zeiss-observer7.md`). A click
on a mark with **Drive** armed goes to it there as on any stand.

**Before the stand's first objective turn** (the Zeiss after it was switched on, timelapse §4.9,
#1233) smc cannot set the height, so no stack can be taken. The plate screen's card then begins with
*Before the plate goes on, turn the objective once*: turn to another objective and back on the
stand's touch screen with nothing on the stage, then close smc and start it again: **Ctrl+C** in its
window, or `nssm restart smc-ui` for the service ([how to stop it](service.md#the-double-click-beside-the-service));
closing the browser's tab stops nothing, and a second double-click only opens the same page again. The
card is as usual after that. It still names the turn the press confirms. You may go on without the turn, to scan the wells and choose the objects, but
*Chosen: go on* is then refused on the line under the header (`the time-lapse cannot start: smc
cannot set the stand's height until the objective is turned once ...`), nothing is started, and the
objects stay chosen. A dry run ends before the time-lapse and says none of this.

**STOP** is always in the top row. It halts the stand; *Resume* appears beside it while the
stand is halted, and the one button is refused (`Press Resume (top right) first: the stand is
halted.`) until it is pressed. A press that was waiting for Live to end, or for the lock you
had just asked for, is dropped by a STOP.

The two maps and every button of the focus and going screens fit the stand's 1280 x 620 window
and 1280 x 800: the maps sit side by side, so the left half is the words, the button, the
line `Files: <folder>` (one line, the folder shortened to its last two parts), the
condenser row and its line (`CONDENSER_ROW_PX`, 85 px), *Whole plate*
and 270 px of maps, and the image's box takes what the window leaves (`FRAME_BELOW_PX`, measured on
the page). *Whole plate* is drawn once for the two maps and frames both on the whole plate; the
zoom stays there until the well changes.

The zoom on the left follows the stage until the scan reports its first field: it frames the well
the stage is over (`over B3` beside the cross) and keeps it while the stage crosses between wells.
Before the stage is over a well it frames the first well chosen. From the scan's first field on it
is the well of the last field reported, because the stage's read is one or two ticks old while the
scan's own report is not: the zoom no longer sits on a well the stage crossed on its way. A dry
run reports no field, so its zoom keeps to the stage.

### The well on the right half

While the recipe scans the **focus map** (the 10x scan of the wells you chose), the stand builds a
picture of each well from the frames as they come, each frame placed where the stage read it and
turned by the camera's calibration. The image gets a choice, **Frames** or **Well**, above the
frame:

- **Frames** is the live frame and the scan's frames as they come, as before. It is what the
  image shows while the scan goes.
- **Well** is the picture of one well, as large as the right half allows (*Enlarge* and the wheel
  zoom work on it too; a zoom made on the frames is not carried over to the well, which opens
  whole, and a zoom made on the well stays while the well is drawn again), faced as the maps are,
  so that the well is as you see the plate. With two
  wells or more a list names them in the scan's order, the one being imaged `B2 (imaging)`. The
  list follows the well being imaged until you choose one; your choice holds until the next scan.
  The title says how many of the well's fields are on it; **a field that did not arrive is a red
  box** over the dark grey of the pixels no frame reached, and the title counts the boxes.
  **When the camera sits off the stage's axes by half a degree or more** (the Ti2-E's is 2.5°), the
  view has a line under its title, `Camera 2.5° off the stage's axes: each frame is turned back, so
  its edges tilt`: the tiles' edges are tilted because each frame is turned back by the camera's
  calibration, and the fibres and the well's edge join across the seams. The plate's own turn is
  not corrected on the picture: it is already in the stage positions the frames were taken at.

When the focus map's scan ends, the right half switches to **Well** once, on the well the zoom
shows (the picture is in memory: a second or two after the last frame). The screen does not
change with it: the recipe's next steps (the turn to the scan objective, the shift, the objects)
keep the well on the right until you choose **Frames** or press **Live**, which goes back to the
frames. A second tab or a reload opens on **Frames** and offers **Well**.

**Click a field** on the well to open its frame whole, at full resolution; **Back to the well**
(in the image's bar) returns. A click on no field says so in the title and changes nothing.

Each well is also written when its scan is done, as `scan/<token>/mosaic/<well>.png` in the run's
folder (the picture as the stage has it, +X to the right and +Y up, not faced like the screen),
and **recorded in the run document** (`mosaics`: the file, where its pixels are on the plate, the
fields placed and the ones missing), which the FOV tool and a notebook read. A **STOP** in the
middle of the map's scan keeps the wells it had finished (recorded); the well it interrupted is
scanned again after *Resume* and *Try again*, and the resumed scan's wells are whole. "Finished"
is the scan's own word: a well the scan's checkpoint lists is written, whatever its count of
placed fields, so a well whose last field failed keeps its picture (the failed field is a red box)
and is not scanned again. A service **restarted** after the map's scan reads the wells back from
their files: the well is offered there too (its title says how many fields are missing, and does
not outline them). Only the wells of the **current scan** are offered: the records of another
scan (a scan of the same token is the current one; a resumed scan keeps its token), or of a well
the current plan no longer has, are not. A picture whose file was **locked** at that first read
(an antivirus, a copy under way) is read again at the next tick, once and without waiting, and
joins the others when it opens; the first read is one attempt too (the server's loop never waits
on a file), and a picture of another size is refused from its header, not its pixels.

Only the focus map's scan builds a picture: not a scan of the bench, or a dry run (which takes
no frame). A picture that could not be written is a sentence at the end of the step's
outcome; it never fails the step. So is **a frame the well mosaic left out** (its pictures lack
those fields, the frames themselves are saved: the sentence gives the count and the first reason)
and a **mosaic that stopped receiving the scan's frames** part way (the log says why).

### The choice of the fields

When the recipe has chosen the scan objective's fields (the plate's objects, the fields that hold
them, their order), it stops and asks you to check them before it writes the list
(`Check the 40x fields on each well, change the band along the wall if needed, then save the
list`). The screen is two columns. The left one is narrow (360 px) and holds the question, the
band and what the choice says; the right one is the well, as large as the window allows (*Enlarge*
and the wheel zoom work on it; the line under the picture says how many µm one of the mosaic's pixels
is), with four layers over its mosaic:

| Layer | Colour | What it is |
|---|---|---|
| **Band** | orange | the band left out along the wall: no field may have a corner in it |
| **Cells** | cyan | the objects the detector found on the 10x frames |
| **Fields** | green | the scan objective's fields, each numbered with its place in the list |
| **Route** | yellow | the order the stage visits them in |

The toggles above the picture show and hide each layer for this tab only; the *well* list names
every well of the scan with its count (`B3: 10 fields, 10 objects`, or `B3: no field`) and the
picture shows the one you choose (the first well with a field until you do). A well with no
mosaic kept is drawn on its outline, and the title says so.

**The keys.** With the editor closed, `N` or `PageDown` shows the next well of the list and `P` or
`PageUp` the previous one, in the list's order; at an end nothing changes. Nothing moves. The line
`Keys: N next well, P previous well` stands in the column when the list has two wells or more.

**The band.** Along the wall of a well the glue, the meniscus and the plastic's edge spoil the
images, so the survey leaves a band out. The stand's value is **800 µm**, measured on the
Ti2-E's 10x frames, and the line says so (`In use: 800 um, measured on ...`). Type another
number (0 to 5000 µm, in steps of 50) in the box and press **Choose again**: the recipe runs the
*route* step again, **alone**, with that band, over the frames and objects it already has. Nothing
is scanned and no object is found again; the choice takes about as long as the first one did
(the line says the time so far and the last choice's: `Choosing the fields again with a band of
1500 um: 0:12 so far; the last choice took 1:10`) and **STOP** ends it once the selector has
read the wells. While it runs the last choice stays on the picture. The button waits while another
activity goes and while no number is typed. Pressed with the band in use, it starts nothing and
says so (`Type another band first: this one is in use.`): it is not drawn disabled for that, because
a number being typed reaches the server only when the press takes the box's focus, and a button
drawn disabled at that moment swallows the click. The line then says `In use: 1500 um, changed from
the stand's 800 um`: a number nobody measured, and the done screen repeats it.

A band that leaves no field on any well (a wider one than the well holds), a choice stopped with
STOP, or a failure is a line, `The fields could not be chosen: ...`, and **Save waits**: the
picture then shows the mosaic and the band only. Choose again, with this band or another. The
list is always written from the **latest** choice: a press of *Save* from a screen that was drawn
for an earlier one (another tab chose again meanwhile) is refused and the screen is drawn again.

**Save the list for NIS-Elements** answers the question: the recipe writes the list from the
choice on the screen. The line under the band says what the list adds to the fields' positions:
the shift measured on this plate between the two objectives (`({dx}, {dy}) um`), or that none
was measured and the cells may lie off the centre of their fields in NIS-Elements. The fields are
chosen on the map objective's frames, and the left column says so in both views of the screen.
Only the band changes here: the detector, the selector and its parameters are the recipe's, as
before. A dry run takes no frame and never reaches this screen.

### Looking at the fields at the 40x

**Look at the fields at the 40x**, on the choice screen, opens the editor (m5 §36): the stage goes
to the first field of the well the select names, at the stop plus the shift the list adds, and
its 40x frame is drawn large on the right. The left column asks as every other screen asks: a
**card** (`Look at each field at the 40x`, the keys as two steps, and the closing step `Press
"Save the list for NIS-Elements"`), then *Save the list for NIS-Elements* in the blue and *Back
to the band*, so that both are in the stand's 620 px window. The card says what a click does in
the mode the editor is in. Out of the cells mode its steps are `N and P go from field to field; a
click on the frame moves the field there` and `D deletes the field, A adds one where the stage
is, Z undoes; C corrects the cells, V accepts them`; in the cells mode (*The cells on the 40x
frame*) they are `N and P go from field to field; a click on a cell changes its class, off every
cell it adds one` and `V says every class shown is right, C goes back to the fields`.
The editor opens only when smc has its `fields-edit` plugin, which
writes the edited list: after an update that was not reinstalled, the button says so (`pip install
-e .` in the smc folder, then start the tool again) and nothing moves. Under them the well's picture with
every field (the one visited in white, a field that overlaps another in red, one that reaches
into the band in the band's colour) and where the stage is, with no Bokeh toolbar (the wheel
still zooms) and no scale bar. The picture is as high as the window leaves, from 150 to 340 px,
so that in the 620 px window the rest of the column fits under it: the field's line, the eight
buttons in two rows of four, the problems' line, and the step the arrows move by (three buttons,
2, 10 and 50 um). The time, light and focus lines, in small grey, come last, a scroll away at
620 px.

| Key | Button | What it does |
|---|---|---|
| `N`, `PageDown` | *Next (N)* | the next field in the list's order |
| `P`, `PageUp` | *Previous (P)* | the previous field |
| `D`, `Delete` | *Delete (D)* | delete this field, go to the next |
| `A` | *Add here (A)* | add a field where the stage is |
| arrows, `Shift` + arrow | the step's buttons | move this field toward that side of the image, by the step or five |
| `Z`, `Y` | *Undo (Z)*, *Redo (Y)* | undo or redo the last edit |
| `T` | *Take again (T)* | take the frame again, after focusing with the stand's knob |
| `L` | *Live (L)* | Live on or off: the newest frame is drawn, with the fields' layers and `Live` in its title, while you turn the focus knob |
| `C` | *Cells (C)* | the cells mode on or off: a click on the 40x frame changes a cell's class instead of moving the field (*The cells on the 40x frame*) |
| `V` | *All right (V)* | the classes on this frame are right as they stand |
| `Escape` | *Back to the band* | back to the choice screen, nothing lost |

Under Live nothing moves and nothing is edited: end it with **L**, then **T** takes the field's
frame, and a click edits on that frame only (a click on Live's last frame says so).
A click in the 40x frame makes that point the field's centre; a click on the well's picture
visits the field clicked, or takes the stage to a point off every field, where **A** adds one.
A key or a click while the stage still goes to a field is dropped and the time line says so: a
held arrow never piles up moves. The editor moves no Z, selects no channel and switches no light:
the frame is the stand's own snap, and the light line says which channel the stand is set to and
what the sample is lit by: for each frame only (the auto shutter), one frame after another under
Live, or as the stand has it (the auto shutter off), or that smc cannot tell.
Every relative move keeps the jog limit; an edit is written only when the stage reached its
target, so a STOP or a refused move leaves the list as it was.

The edits are kept in the run document apart from the selector's proposal (`field_edits`); a
page opened again shows the edited list, and *Save* writes it (`fields-edit`, then
`nis-export`). Overlaps and fields outside the allowed area are counted and named over Save and
never block it. *Choose again* with edits asks first: a second press within 10 s throws them
away. The time line says how long a field took from the key to its image on the server, the
first (cold) and the median of the others (warm); the target is 2 s a field.

### The cells on the 40x frame

Each field's frame also goes to the cell model (m5 §41, the same model and settings as the
`cells` stage: [models and the server](../plugins/cells.md#running-the-model-on-a-server)). The image,
the keys and the moves never wait for it. When the answer comes, the cells are drawn over the frame
as boxes with their class and score (`single 0.93`), in a colour of their own for each class, and
the line under the frame says `7 cells: 5 single, 1 doublet, 1 debris (the model's, 0.84 s after
the image); not checked`. The line says `Looking for the cells` while it waits, and
`No classes: ...` with the reason when there is no model (no server, no weights, no torch): the
editor works all the same. The classes are a **proposal you correct**, and they change nothing
else: not the list, not the density, not *Save*.

In the cells mode (**C**, the button stays pressed) a click on a cell gives it the next class in the
model's order, then *not a cell*, then the first again; a click off every cell adds one, of the first
class, which the same clicks change and take away past the last class. A box's cell is the smallest
one under the click. A changed or added box reads `(you)`. **V** accepts the frame as it stands
(a later change takes the acceptance back). While the mode is on, `D`, `A`, the arrows, `Z` and `Y`
are refused with a line, and no click moves the field; Live is not judged (the newest frame is not
the one the model saw). Only what is drawn is judged: a click or **V** in the instant before the
boxes appear draws them and judges nothing, so press again.

Two frames are not judged, and a click or **V** there says why and writes nothing:

- a frame that was not taken at the field it is named for: the stage was moved at the stand and
  **T** took the frame where it stands, or the move to the field stopped short. The line reads
  `This frame was not taken at B2_r001, nothing was changed: press N or P, or click it on the
  well's picture, to go there again`. A stage moved after the frame was taken changes nothing;
- a frame of a list chosen again, on another tab or from the bench, since its field was visited and
  before anything was said about it: `The fields were chosen again since this frame was taken,
  nothing was changed: press N or P to go to one`. **T** does not lift it (the field is still the
  old list's). A frame you judged before keeps its check, which names the list it was judged on.

With the frame enlarged, the warning line is behind it: its words, and the end of the field's line
(a move that did not reach, a STOP, a write that failed) when there is no warning, are said in red
under the picture.

What you say is kept in the run document (`cells_checks`: the model, its identity, the proposal and
every change with its time) and the frame's pixels in `cells/checked/<token>.tif` beside it, written
at the first change or `V`; a proposal nobody touched is not written. A field taken again starts with
no judgement of its own, and the line says `checked before on another frame`; *Choose again* keeps
every check.

### Your corrections, saved as labels

What you change is also written as lines of `run.labels.jsonl` beside the run document, so that
it can serve later to train the models ([ADR-0016](../adr/0016-what-the-tool-keeps-of-its-user.md);
the format is [algorithms §2.6](../design/algorithms.md)): what was proposed (the list of fields,
the cells on a frame, the objects found in a well), what was shown to you and what you said of it
(a field moved, deleted or added, an undo or a redo; a cell's class; a frame accepted; a mark
ticked, unticked, removed or added). Lines are added and never rewritten; an undo is a line too.
Nothing reads the file back: no step and no screen changes with it, and the run document is the
same with it and without. No line holds a name, a machine or a full path.

The label of a field moved or deleted names a 40x frame you saw, kept in
`fields/checked/<token>.tif` beside the run document: one file for a stay on a field (a few MB),
and none twice for a frame the cells were judged on, which `cells/checked/` holds already. A
*Choose again* keeps the lines written before it, and a new plate has its own file.

If the file or a frame cannot be written (a full disk, a file another program holds), your
correction is made as always and the warning line says once, for each plate, `Your corrections
are applied, but not saved as labels: <why>. The work goes on`. The next line is tried again.

### Looking at the shift between the objectives

The list *adds* a shift to every field: the one measured between the two objectives, so that the
40x images where the 10x saw an object (above, the line under the band). The picture of the choice
can show you whether that shift is right **before** you save the list. Above the picture, when the
run measured the shift from the plate's own texture (`objective-shift`, `measured_from` `texture`),
a switch **The fields | The shift** appears; it is not there for a run with no shift, a run that
measured the walls only, a done screen or a dry run (the line under the band already says that
the list is not corrected, and why).

Press **The shift**. The picture is now the two frames of one edge of one well, laid over each
other as they were measured: what the 10x saw in **magenta**, what the 40x saw in **green**, the
40x's moved by the shift of *that edge*. It is the band-passed texture the shift was measured on,
not the plain frames, and the legend under the picture says so. Four lines to read it:

1. Press *The shift*; the first edge that has a shift is shown. The list above the picture chooses
   another edge (`B3 +Y (wall at the top): +16.9, -43.0 um`), with its shift, or `no shift`, or `not
   measured`.
2. Look **inside the well, away from the wall**. The wall looks different at the two objectives, so
   it never coincides; do not judge the shift by it.
3. **With the shift** (the default), the droplets and the objects that both objectives see are
   white or black: the two colours agree to a grey. **Without the shift** (the second button,
   offered for an edge that has one) the same frames as the stage read them: each droplet is a
   magenta one and a green one side by side. The two pictures together are the proof that
   something was measured.
4. The wall, at the edge of the picture, is two bands whichever the shift: that is the two
   objectives seeing different things there, not a wrong shift.

The line under the legend says what the edge measured: `40x sees this edge (+16.4, -40.0) um
from 10x: the best match is 2.7 times the next (1.5 asked), correlation 0.62.`, the distance the
stage walked between the two frames when it was 1 µm or more, and how far this edge's shift lies
from the one the list adds (`The list adds (+16.2, -39.1) um, 0.9 um from this edge's.`). An edge
that has no picture says why in the same place: it gave no shift (its frames are shown as the stage
read them, and the reason of the record is the line), it was not measured, the run did not keep its
frames, or the record is from an older smc that did not keep the two objectives' calibrations (run
`objective-shift` again to see it overlaid).

The left column does not change in this view: *Save the list for NIS-Elements*, the band and
*Choose again* stay where they are, so the list can be saved from here, and it is the same list
whichever view is shown. *The fields* brings back the well and its layers. The view is forgotten
when you leave the choice screen, and with a new plate. Whether the overlay agrees with the stand
(a real well, with medium and cells, may show less texture near its wall than old glass with
droplets) is for the owner to say at the Ti2-E, with one overlay, before the list is loaded in
NIS-Elements.

### The marks

On the **Marks** screen (a recipe that asks for marks, [`timelapse.md`](../design/timelapse.md)
§3, §4.4, §4.6, §4.8) the right half is the mosaic of one well, chosen in the list above it (the wells in
plate order; until you choose one it is the current object's well, so that a page loaded again or a
second tab in the middle of a review shows where you are, else the plate's first), and under it only *Live* and *End Live* (no Z buttons: a mark's Z is its field's). The
left half is the question (*Choose the objects to image*, in three steps), the button *Chosen: go
on*, one row with *Drive (a click on a mark moves the stage there)*, **Previous (P)** and **Next
(N)**, the keys (`Keys: N next, P previous, K keep, D drop, Esc leave the review`), **one status
line**, **the sheet** (it scrolls on its own, so the picture stays in the window), and the two maps,
where **every well's marks** are blue dots.

Where the wells hold objects that smc can see (embryos, larvae: dark parts between 150 and
1000 µm wide, [`well-objects`](../plugins/well-objects.md)), **it has already marked them**: each
is a circle with its name on the mosaic, **amber while it is not ticked** and cyan once it is,
and none is ticked when you first see the screen, so that the time-lapse images nothing you did
not choose. The sheet is one card for each object, in the order the time-lapse will image them
(the plate's order, then the object's number): a crop of the well's picture centred on the object,
a box *`B2_2`: image it* and a button *Go to `B2_2`*. The line over the sheet counts them (`2 of 6
ticked: the time-lapse images them in this order`).

- **Tick a card** (or untick it) to say that the time-lapse is to image that object; the circle
  changes colour on the mosaic. **Go to** sends the stage there, as a click on the mark with
  Drive armed does, and the card's border is the current object's. While the stage still goes a
  *Go to* is dropped and the status line says `Still going to B2_1`, as a key or a button does.
  **The sheet scrolls by itself** so that the current object's card is in view after a visit, at
  each press of *Next*, *Previous*, `N` or `P` (also at an end of the list) and when another tab
  moves the current object; a tick never scrolls, so your own scroll stays.
- **Next** and **Previous** take the stage to the next or the previous object in the sheet's order
  from the one last visited (the first, when none was), and the well's mosaic follows; at the
  ends the page says `B2_6 is the last one` and moves nothing (the buttons do not wrap). With no
  object at all they say `no object to go to yet: click the mosaic to add one` (during Live, `...
  press End Live, then click the mosaic to add one`; while another activity runs, `... scan is
  running`). A visit that moved nothing (a limit or the frame of Z refused it, the autofocus stayed on, STOP came before
  the move) leaves the current object as it was, so *Next* goes to the same one again; the way
  past a mark refused each time is the *Go to* of the card after it. A visit that stopped or
  failed after the stage had moved keeps the new one, since the stage is over it or on the way.

**The keys.** The list can be reviewed at the keyboard. The letters are read without their case,
and a held key is read once:

| Key | Action |
|---|---|
| `N`, `PageDown` | the next object, as *Next*: the stage goes there |
| `P`, `PageUp` | the previous object |
| `K` | keep: the current object is ticked |
| `D`, `Delete` | drop: the current object is unticked |
| `Escape` | leave the review: no object is current, *Drive* goes off, nothing moves |

`K` and `D` move nothing and do not go on to the next object; pressed twice they change nothing.
**`D` never removes a mark**: a click on its circle does. With no current object `K` and `D` change
nothing and the line says what comes before `N`, as below. While the stage still goes to an object a
key is dropped, not queued, and the line says `Still going to B2_1` (the two buttons, a card's
*Go to* and a click on a mark with Drive on say the same); `Escape` is not dropped. A key goes to smc
from a focused checkbox or button; a field that takes text keeps every key, and a focused list keeps
the arrows, `Escape`, `PageUp`, `PageDown` and `Delete` (it passes the letters on).

**The status line** says, first of these that there is: what your last action did (`Going to
B2_1`, `B2_6 is the last one`, `B2_1 will not be imaged`, a click, a refusal); else, with a current
object, `B2_1: 1 of 6, to image` (or `not to image`), whatever the stand does; else, with objects and
none current, what comes before `N`, the first that applies:

| The stand | The line |
|---|---|
| a drive goes | `Still going to B2_1` |
| halted | `press Resume, then N to go to the first object` |
| closed | `press Connect the stand, then N to go to the first object` |
| Live goes | `press End Live, then N to go to the first object` |
| another activity goes | `scan is running: press N when it ends` |
| else | `press N to go to the first object` |

With no mark it says `no object to go to yet: click the mosaic to add one` (a halted or closed
stand can still be marked; during Live `... press End Live, then click the mosaic to add one`, during
another activity `no object to go to yet: scan is running`). What an action said goes when what it
was said about no longer holds: the current object or the halt changed (another tab, a *Resume*), and
`Going to`, `Still going to` and a `mark when it ends` refusal also when the drive or activity ended.
A drive that ends done clears the words, so that the line says where the stage is (the run's record
keeps what it assumed); a drive that ends otherwise says `B2_1 was not reached: ...`, with the run's
own reason.

- **Click an object smc did not find** on the mosaic: it is marked, **ticked**, `<well>_<n>` (`B4_1`, `B4_2`, ...), a circle
  with its name on the mosaic, and the line says where and at which Z
  (`B4_1 marked at (12035, -8410) µm, Z 2150.3 µm`). A mark keeps **the Z the map's scan read with
  the frame it lies in**: a click where no frame of the scan is (the dark grey) marks nothing
  (`No frame of the scan here: mark on an imaged part of the well`).
- **At most 48 ticked objects** (what the time-lapse takes): a click that would make a 49th, or a
  tick on the 49th, says `48 marks are the most a time-lapse takes: click a mark to remove it
  before marking another object` and changes nothing; an object that is not ticked does not count.
  The choice cannot be changed once *Chosen: go on* is pressed, so the limit is said here.
- **Click a mark** (within its circle, 12 screen pixels whatever the zoom) to remove it, whether
  smc found it or you placed it. Its number is never given again on this plate: `B4_1` removed,
  the next mark of B4 is `B4_3`, so a name the time-lapse wrote a folder for designates one place.
  Removing a found object is the way to say that smc was wrong; ticking nothing is the way to say
  that you do not want it.
- **Drive**: switch it on, then click a mark: the stage goes to its X, Y and Z (`goto-point`, the
  autofocus switched off before the move as *Go to* does), and Drive switches itself off. A click
  off every mark with Drive on moves nothing (`Drive is on: click a mark to go to it`, said while a
  drive would start; else the line says what comes before `N`). While the stage still goes to an
  object a click on a mark is dropped, said on the status line, and Drive stays on. A mark
  whose Z the stand will not take is refused before anything moves: the line says why, and the
  stage stays where it is. On the Zeiss before its first objective turn (Z's frame in doubt), a
  mark at the Z the drive already reads is reached in XY and Z is left where it is. While Live
  goes the drive is refused with what to press (`... press End Live, then go to it again`); so are
  `N` and `P`; Drive stays on.
- **Live** shows the camera's frames in place of the mosaic; *End Live* brings the mosaic back.
  The button ends Live by itself before it goes on, as on the focus screen.

A mark is refused while another activity than Live runs (`scan is running: mark when it ends`).
The marks are **in the run document** (`marks`, and `marks_given` for the numbers given), so a
reload, a second tab and a restart of the service show them. A run document that holds marks is
refused by an older smc (its models refuse a field they do not know, FM-107): read it with this
version or a later one. From the console the same drive is
`smc run goto-point -p <profile> --run-doc run.json --param x_um=... --param y_um=... --param z_um=...`
([`goto-point`](../plugins/goto-point.md)).

A drive that is refused before it starts (the stand is closed, another activity runs) is the red
line at the top, and Drive stays on; a drive that starts says `Going to B4_1` on the status line,
which says where the stage is when the drive ends done, or `B4_1 was not reached: ...` when it
does not (stopped, or why it failed).

### Focusing by eye

Press **Enlarge**: the frame fills the window, with *STOP* and *Reduce* above it and the Z
buttons and the lock under it. Turn the mouse wheel over the cells until single pixels show:
while the frame is enlarged, Live sends every camera pixel, and the zoom is kept from one frame
to the next. Focus with the Z buttons, lock the autofocus if the screen asks for it, then press
**Reduce** and go on. A new screen always shows the frame reduced. A warning is said in red under
the enlarged picture, on every screen, since the frame covers the warning line above it.

### The condenser

On a stand with a condenser the focus screen has a row of its own under the question: the text
*Condenser*, a select of the condenser's positions and *Set condenser* (m5 §31). **Pick, then
press**: the select sets nothing by itself, so a wheel or a stray click on it never turns the
condenser under the frame you are focusing, and there is no confirmation (a condenser turn drives
nothing towards the sample). The select shows where the condenser is, and follows it when it
moves (the turn to an objective set it, another tab or a hand turn moved it); your pick stays
until then. The strip names the condenser after the objective (`... | Nikon 10X S Fluor |
condenser 2-Ph1 | ...`).

The line under the row is what the press said (`condenser set: condenser '7-N2'`, or in a dry run
`condenser set: [dry-run] would set the condenser to '7-N2'; it is at '1-OPEN'`, which turns
nothing and leaves the strip as it was). It goes when another action replaces it, such as a Z
jog, or when the screen changes. The press works while Live goes (it runs between two frames and
Live goes on) and is refused while the recipe or another tool runs. A stand with no condenser
shows no row and no line, and the row is on the focus screen only: the **enlarged** frame covers
it, so reduce the frame first, set the condenser and enlarge it again. The recipe sets the
condenser the profile names for each objective when it turns the turret (`[condenser]
for_objective`); the row is for a hand correction at the focus, and the tool remembers nothing of
it.

## What smc records of your actions

`smc ui`, and so the double-click of `smc tool`, keeps a **journal** of what is done on the
pages, to improve the tool ([ADR-0016](../adr/0016-what-the-tool-keeps-of-its-user.md)): where the
minutes of a visit went, and which button was pressed how often. The plate screen says so beside
its button, and the bench does beside the steps' buttons while its first step is shown: `smc
records the actions made here with their times, without your name, to improve the tool. Deleted
after 6 months.` Where nothing is
recorded, neither line is drawn.

**Where.** `<stem>.journal.jsonl` beside the run document, so `run.journal.jsonl` beside
`run.json`: one per plate, in the plate's folder, written as the run goes. *Start a new plate*
(or another folder) begins another; a restart of the server appends to the same file. It is
plain JSON lines, ASCII, one per event, with the time in UTC.

**What is in it.** Every press that changes the stand, the run or the list: Connect and
Disconnect, Run, Stop, Resume, *Try again*, a jog, a turn of the turret, Live, the lamp, the
condenser, the autofocus, the choice of the recipe, the folder, the plate and the wells, *Choose
again*, a field visited, moved, added, deleted or taken again, a cell clicked, the cells
accepted, a mark placed, removed or ticked, a calibration, a preset loaded or saved, a new plate.
Each line holds the page (`tool` or `bench`), its screen, the recipe's step and question, what
changed (the step of a jog, the objective, the well) and how it ended: done, refused with the
words the page showed, or started, with a second line when the activity ended. A press the page
refused before it asked anything of the stand is there too. The screen or question a page shows
is a line of its own.

**What is not.** Zooming, panning, looking at a frame or a picture, the pointer, the keys, the
time between two actions, and what the worker does by itself (the recipe's own steps are in the
run document). Nothing run from a console (`smc run`, `smc recipes`) is in it. **Nobody is
named**: a text of a line has the run folder written `<run folder>`, the home folder `~`
(the last part of it is a login) and is cut at 300 characters; a folder you type and a preset's
file are not kept at all. A refusal that would quote one of them is kept as smc's own sentence
with that part left as `...`, or, where there is no such sentence, as `refused; its words are
not kept, they may quote what was typed`.

**Deleting.** Six months is the journal's life; the first line of each file holds the day it is
due. smc does not delete it yet (#1224): until it does, the person who holds the PC deletes the
file, which loses nothing but the journal.

**If it cannot be written** (a full disk, a share that dropped), the page says so once a plate,
`The actions are not recorded: <why>. The work goes on`, and nothing you asked for is refused
or delayed by it.

**Turning it off.** `journal = false` in the PC's stand file
([the service](service.md#the-stand-file)): no line is written and neither page says that one
is. Without a stand file it is on; with one that cannot be read it is off, and a line in the log
says why.

**Reading it.** `python scripts/dev/recipe_times.py <run.json>` prints the minutes, the refused
presses and the actions of each screen under its table of the steps, and
`python scripts/dev/recipe_times.py --journals <file or folder> ...` totals several, one table
per version of smc, dry runs apart.

## Where the plate's files go

A plate is written in **one folder**: the run document (`run.json`), the scan's frames, the wells'
pictures, the focus map's copy, the calibrations made for it and the list for NIS-Elements
(`nis-export/`). The plate screen opens with a row for it, above the *Plate* list: *Folder for this
plate's files, on this PC*, the folder in use in a box, and **Use this folder**. An operator who
changes nothing gets what they got before: the first plate goes where the service was started
(`--run-doc`, [the service](service.md)), the next ones in a dated folder beside it.

To write a plate elsewhere (a data disk, a folder of the lab's share), type its **full path** and
press *Use this folder*; the text is read as typed, with no Enter. The path is a place on **this
PC**, the one the page is served from: a local drive or a `\\server\share` path, never a mapped
letter such as `Z:`, which a service does not see. Explorer's *Copy as path* works (its quotes are
cut). The page makes **one** folder, inside a folder that exists (a typo is refused, never made
twice), switches the plate to it and keeps the wells you tapped. A press looks at the folder in
this order, and the first thing wrong is said in one red line under the row: the folder in use
does not change and nothing is made.

| Said | When |
|---|---|
| `Type the folder this plate is written to.` | the box is empty |
| `<text> is not a full path: ...` | the text does not start at a drive or a root: a relative path is another folder for each program |
| `<part> is a name Windows keeps for a device: ...` | `CON`, `NUL`, `COM1`... as any part of the path, on every system, so that the answer is the same everywhere |
| `<folder> is <n> characters long and the recipe writes paths of up to 90 characters inside it: ...` | Windows only: the recipe's longest path would pass the 260 characters Windows takes |
| `<parent> does not exist. ...` | neither the folder nor its parent is there (for a drive that is not there it adds that a service does not see mapped letters) |
| `<folder> is a file, not a folder.` | |
| `<folder> already holds files: a plate is written in a folder of its own. Type a new folder, for example <folder>\plate-<date>-1.` | the folder is not empty; one that holds a `run.json` is named *another plate's run document* |
| `<folder> cannot be written to (<why>): ...` | a file is written and removed at once, since Windows' permissions are read no other way |
| `<where> has <free> free and this plate needs up to <need>: ...` | the disk is too small for the estimate (below) |
| `Could not look into <folder>: <why>.` | the disk answered with an error |
| `That is the folder in use.` | nothing to change (also with a trailing separator); the button is disabled while the text is the folder in use |

When the folder holds files, the red line names a folder to use instead
(`<folder>/plate-<date>-1`) and a light button under it says it: **Use plate-<date>-1**. Its press
types that folder in the row and runs *Use this folder*, so the same checks are made again and
nothing is made without them; the button goes with the next outcome of the row.

A press that works says `This plate's files go to <folder>. <free> free.`, and for a held stand
the page asks the plate's question again on the new folder, as after *Connect the stand*: the
button reads *The plate is on: go on*, and the wells you had tapped are still chosen.

**The estimate** is an upper bound, never the scan's own number: 1.1 times (the fields of the
wells you tapped, each a frame at two bytes a pixel, a byte of mosaic and 4 kB of JSON, plus 40
other frames of the recipe), from the map objective's kept camera calibration (its pixel size and
frame). Four wells of a 96-well plate at 10x come to about 0.8 GB. With no usable calibration kept
yet, the line says that the space is checked against the scan when you press *The plate is on: go
on*; the scan's own disk check stays the authority. The check is made **again at that press**, with
the wells now chosen, because the disk may have filled or the share dropped since: a refusal there
is the page's red line above the button, and nothing is stamped.

**Until when the folder can be chosen.** While the recipe has not been answered: from the
page's start to the press of *The plate is on: go on*. From then on the row is gone and every
screen names the folder (`Files: <folder>` on the focus and going screens, shortened to its last
two parts; whole on the ended screen; `Written to <folder>` on the done screen). A tab that
presses *Use this folder* after that is told `The recipe has begun: this plate's files are
written to <folder>.` and nothing changes.

**The list's path.** The done screen shows the list for NIS-Elements as its **full path** in a
box, with **Copy**: paste it into NIS-Elements' open dialog. The link under it still serves a copy
to the browser's download folder, which is not a path NIS-Elements can open. A dry run writes no
list and shows no path.

**What a changed folder leaves.** The tool **deletes nothing**: the folder the page started on
keeps its first stamps (`run.json`), and a folder made and not used stays. *Start a new plate*
makes its dated folder **beside the folder you chose**, in its parent (`D:\Data\run-A` is followed
by `D:\Data\plate-<date>-1`, never by a folder inside `run-A`), and the row shows it.

## What a session looks like

1. **Connect the stand.** The recipe's first step opens it. The page then asks you to put the
   plate on the stage with A1 at the back left, to **name the plate in the list** and to tap the
   wells to scan. The list starts on *Choose the plate* unless the profile names the plate: a
   96-well plate nothing named is only the page's placeholder, and a 24-well plate registered
   as a 96-well one would be wrong everywhere after it, so the button waits for the plate to be
   named (to name the plate that is shown, choose it in the list). A stand that is **already
   open** (connected from the bench, or held for the next plate that a STOP kept from being
   asked) says **Begin** instead: one press that only asks the plate's question,
   which names every turn the recipe will make, and answers nothing, so you read it before the
   button that confirms it. If the plate is to be written somewhere other than the folder the row
   shows, type it and press *Use this folder* now (*Where the plate's files go*): after the next
   press it is fixed.
2. **The plate is on: go on.** The recipe turns to the **map objective** and drives to the
   first well. It stops and asks you to **focus on the cells** there with Live and the Z buttons
   (*Focusing by eye* above) and to **lock the autofocus** (*Lock the autofocus*).
3. **In focus: go on.** If Live is going it is ended for you and the recipe goes on at once. You
   may press it right after *Lock the autofocus*: it waits for the lock, under `Ending Live, then
   going on`. If the lock does not come, the press is dropped, Live stays on and the warning
   line says why. A lock at the autofocus's **lowest offset** is not enough: the line says
   to turn the focus knob until the cells are sharp, then press again. The recipe
   checks the map objective's camera calibration at your focus, turns to the stand's
   **lowest-magnification objective** that can be used (the profile's `register_objective`, or
   the map objective when nothing lower is calibrated) and registers the plate from its walls
   there. It then turns back to the map objective and locks again in the first well. With more
   than one well, it then **finds each other well's plane** of cells (`well-planes`): it sweeps
   the well at the first well's offset, moves the lock to the sharpest plane, and stops in that
   well with the focus screen and *Lock the autofocus*. Either the card `Check the focus in B3 at
   <map>` (1. look at the cells with Live; 2. if they are not sharp, lock the autofocus and turn
   the **focus knob**, the Z buttons move a drive the lock undoes; 3. press *In focus: go on*;
   why: `smc focused B3 at <map>, +15.0 µm from B2's plane`); or `Focus on the cells in B3 at
   <map>` (why: `smc found no sharp plane of cells in B3 ...`): lock the autofocus and focus
   with the knob.
   When the sharpest plane is at the end of the sweep, the question says which way the cells
   likely are (`the cells are likely higher up` or `... lower down`). The stage is already in
   the well when the question comes, and the autofocus is still locked: the drive before it
   moves nothing. Press *In focus: go on*: the plane under the lock is taken, and the next well
   is swept. Do not move Z with the autofocus off before the press: the lock would leave that
   plane, and the recipe asks you to lock and focus again. If you locked again there and the
   autofocus is at its lowest offset, the press is refused with the same line as at the first
   well: turn the knob to the cells first.
   **If the first well's focus was wrong** (every other well is measured from it, so they all
   come out at the edge, or far off), press **Focus B2 again** (the first well's name), beside
   *In focus: go on* at every other well's question. The question you were at is set aside,
   unanswered; the recipe drives back to the first well and locks there at your first focus:
   the card `Focus on the cells in B2 again, at <map>` (lock the autofocus if it is not locked,
   turn the focus knob until the cells are sharp; why: smc then measures the other wells again
   from this focus). Turn the knob under the lock to the cells and press *In focus: go on*
   (refused while the autofocus is not locked): that plane is the new reference, and each other
   well is swept and asked again from it. It then scans the
   **focus map** in the wells you chose, each well at its own plane: the frames and the green fields show it going, and at
   its end the right half shows each well as one picture (*The well on the right half*). It then
   turns to the **scan objective** and drives to the first well, and asks you to **focus there**,
   from below, up to the first sharp plane of cells, with Live and the Z buttons (the focus
   screen again, and the well on its right half; no lock: the scan objective's first lock from
   the floor is not offered). The turn lands the Z away from that plane, so the check and the
   shift that follow are made in the plane you chose. Press *In focus: go on* once more: it
   checks the scan objective's camera calibration on the field you focused, and measures the
   plate's **shift between the map and the scan objectives** on the first
   two wells you chose: two wall edges of each, imaged at both, the turret turning once per
   edge (the plate's question named these turns). It drives back to the first well. Then it finds
   the **objects** (the cells, dark round things at the map objective) on the focus map's own
   frames and chooses the **scan objective's fields** among them and orders them. It stops there,
   on the **Choice** screen (*The choice of the fields*): look at each well, change the band along
   the wall with *Choose again* if a field lies where the images are spoiled, and press *Save the
   list for NIS-Elements*. The recipe writes the **list for NIS-Elements** from the choice on the
   screen, every position moved by the shift. Nothing is scanned at the scan objective by
   smc: that is NIS-Elements' acquisition. The tool then shows **Done**, with the list as a link.
   A shift that could not be measured (an edge not found, two wells that disagree by more than
   5 µm) does not stop the recipe: the list is written uncorrected and the done screen says so.
   A **check of a kept calibration that fails** (no calibration kept at that objective, or the
   field has no cells to read) ends on the *Ended* screen with the reason, then `on this tool, ask
   an expert to do that on the bench, then press Try again`: an expert runs it there, and *Try
   again* checks again on the field where the stage stands. That advice follows only what the
   check itself refused. A halted stand says to press *Resume*, and a calibration folder that
   cannot be made, a camera's fault or a record of another objective than the one in place keep
   their own words (m5 §30.14 D112). A plate on which **no object was found**, or on which the
   selector chose no scan-objective field, says the wells and to **start a new plate** (after an
   expert checks on the bench that the wells hold cells and that the map is in focus): *Try
   again* would read the same records. Any other failure of the choice of the fields keeps the
   plate and its map: it ends with the reason, then `the map is kept: on this tool, ask an expert
   to look at this on the bench, then press Try again` (D113).
4. **In NIS-Elements.** Load the list (copy its full path from the done screen with *Copy* and
   paste it into the open dialog), focus at the scan objective in the first well and switch
   the Perfect Focus on, then start the acquisition: the list carries no Z and no autofocus offset
   (the done screen says so too).
5. **Start a new plate.** Load the list in NIS-Elements first: the link serves the plate that is
   shown, and once the next plate is started the page serves the next plate's folder only. Then
   press *Start a new plate* under the link. The page makes the next run document, in a folder
   `plate-<date>-<n>` beside the last one (`<n>` is the smallest number of the day that is free;
   beside the folder you chose, when you chose one), and keeps the stand connected, the plate you
   named and the way the plate lies. The wells are
   cleared and the page asks for the next plate at once, as it did after *Connect the stand*:
   put the plate on the stage, tap its wells and press *The plate is on: go on* (the folder row
   shows where this plate goes and can change it until then). The last
   plate's run document is left as it was, in its folder. The button is disabled while another
   activity goes (`scan is running`), and nothing is made then. The new plate's folder starts
   with no `calibrations/`, and the last plate's are not read for it: the recipe's calibration
   steps take the stand's kept camera calibrations into the new folder and check them on the
   plate (two small probes of the stage and a return), so nothing is measured again.

This is the recipe's version 9 (seventeen steps, four questions: the plate, the focus at the map
objective, the focus at the scan objective and the choice of the fields; m5 §28.12, m3 §34, m5
§30.12, §34, §30.14): on
a stand with nothing lower than the map objective, the registration is at the map objective and
nothing more is turned there. A profile with `[recipe] measure_objective_shift = false` skips the
shift: the plate's question does not name its turns, the step says `not needed`, and the list
says it is not corrected for the shift; the turn to the scan objective, the question of its focus
and the check of its calibration are skipped with it (each of the three steps says `not needed:
the profile's [recipe] measure_objective_shift is false, so nothing is measured at <objective>`,
m5 §35 D8), since nothing would read them. The objects are found by the detector registered as
`dark-objects` and the fields chosen by the selector registered as `low-mag-survey`, at their own
defaults, with the stand's wall margin (800 µm): neither the profile's `[suggest]` nor a preset
changes them in the recipe. The bench still runs a scan at the scan objective, with its own
buttons, for an expert.

### What the done screen says

Under the time, one line for each thing the list does not carry, which the operator acts on:

- **A well left out of the list**, and why: the map took no frame in it (`B3: the map took no ...
  frame in it ...`: scan it again on a new plate), its frames at the map objective were all taken
  with the autofocus not locked (`B3: the autofocus was not locked on its ... frames ...`: scan it
  again on a new plate), no object was found on them (`B3: no object was found ...`: check on the
  bench that the well holds cells and that the map is in focus), or objects were found but the
  selector kept no field among them (`B3: 12 objects were found ..., but low-mag-survey kept no
  ... field there`). When only some of the well's frames were taken unlocked, the line adds how
  many (`...; 3 of its 4 ... frames were not read: the autofocus was not locked on them`, or `...;
  1 of its 4 ... frames was not read: the autofocus was not locked on it` for one): what was
  found, or not, is of the others. The other wells' list is written in every case.
- **The shift was not measured** (`The list is not corrected for the shift between ...`): in
  NIS-Elements the cells may lie off the centre of their fields.
- **No Z** (`The list carries no Z and no autofocus offset ...`): focus at the scan objective and
  switch the Perfect Focus on in NIS-Elements before the acquisition.

The recipe's line on the bench says the wells left out too (`...; left out of the list: ...`).

The **time-lapse's done screen** (`plate-to-timelapse`) says how long it took and how many actions
were yours, under it where the time-lapse is, **which tracker followed the objects** (timelapse
§4.10 D95: `The objects were followed by the tracker synthetic`, `..., except B2_1` for the
positions that ended not followed, `The tracker synthetic followed no object`, or `No tracker
followed the objects`) and then what the run assumed (`assumed` lines of the tool, such as a Z
carried over from the map), `Written to <folder>`, and **two links** of the plate's files: the folder of the
time-lapse (`timelapse/<token>/`, one folder per position, `t####_<channel>.tif` files) and, as a
link served from `/run-files/`, the **root companion** `ome-tiff.companion.ome` of that folder
(*Time-lapse companion (for Fiji)*): opening it in Fiji with Bio-Formats shows every position
as one series, **from the plate's folder** (`Written to <folder>`, then `timelapse/<token>/`): the
browser saves the link as a download, and a copy in the Downloads folder cannot find the images,
which the companion names relative to its own folder. When some visits took no image, one of the
lines says how many and why (`2 of 6 visits had a problem, the first at time point 2, B2_1: ...`). A
time-lapse that could take **no image at all** never reaches this screen: the recipe ends on the
*Ended* screen, titled *No image was taken*, with the reason or, before the objective's first turn,
what to do (timelapse §4.9, #1233). A time-lapse that was stopped continues from its checkpoint when you press *Try
again* (the first time points are never taken again: a camera calibration the plate already holds
is skipped and does not put that checkpoint out of date); a time-lapse written before this recipe
is run again by its step, never claimed as done. A smc older than this version refuses a profile with
`[recipe] default` (its models refuse a key they do not know, FM-107): remove the key before going
back.

A plate with nothing to list never reaches this screen: the recipe ends on the *Ended* screen
with the wells named (up to six, then `and 2 more`) and what to do, never *press Try again*, which
would read the same records. The wells named are the ones whose frames the cells stage counted
(the wells clicked, when its record counts none or cannot be read). `no object was found on the
... frames of B2 and B3, so no ... field can be chosen: start a new plate, after checking on the
bench that the wells hold cells and that the map is in focus` is said when the cells stage counted
no object in any well, followed by `; 3 of the plate's 8 ... frames were not read: the autofocus
was not locked on them` (`1 of the plate's 8 ... frames was not read: ... on it` for one) when some
of the map's frames were taken unlocked; `no ... field was chosen on this plate (7 objects on the
... frames of B2 and B3): start a new plate, and an expert chooses the fields from this plate's
run document on the bench; route said: ...` when it counted some and the selector kept none; and
`the objects found on this plate cannot be read: start a new plate, and an expert looks at the
cells record on the bench` when the record cannot be read at all. A choice of the fields that
failed for any other reason (a calibration or a pixel size that cannot be read, a selector that
raises) is not the plate's: it ends with the reason, then `the map is kept: on this tool, ask an
expert to look at this on the bench, then press Try again`, and the plate stays.

## At a stand that forgets where the plate is

The Zeiss counts XY from where the stage stands when it is switched on (#1038), so no file can say
where its holder puts a plate. Its profile says so (`[holder] xy_restarts_at_power_on = true`), and the
time-lapse recipe then asks you **once a plate**, after *The plate is on: go on*:

```text
Bring B2 under the objective
1. Move the stage with the arrows, or with the stand's joystick, until the light goes through B2
2. With Live, bring the middle of B2 into the picture, to about 2 mm
3. Press "The well is there: go on"
Why: This stand forgets where the plate is when it is switched off: smc finds the plate from B2.
```

- B2 is **the first well you clicked**. Read its name on the plate itself, not on the map: until you
  answer, the map does not know where the plate is, and draws no cross (nor at the second plate,
  where smc still holds the place of the first).
- Under the picture, below the Z buttons, are four **arrows** and their step (100, 1000 or 5000 µm, none
  above the profile's `[safety] max_jog_um`). They say where the view goes **on the plate as you face
  it**: *Left*, *Right*, *Back*, *Front*. A stand whose profile does not state its sides shows `X -`,
  `X +`, `Y -`, `Y +`. They work during *Live*, and at this question only.
- smc reads XY at your press and moves nothing. The registration then finds the walls from there; up to
  3 mm from the middle was enough on the simulated stand (measured on `demo-zeiss-rough`, not at the
  Zeiss).
- **If the well under the objective is not the one named**, the registration sees that no well of an edge
  of the plate was found and stops: `smc found no well of row D: is the well you brought under the
  objective B2? ...`, B2 being the well the question named, even if you changed the wells since. Until you
  press something nothing uses that place or that registration: *Go to* on the bench is refused. Press
  *Start a new plate* and show the well again. If the well was the right one, look for a bubble or liquid
  at the walls of that row or column, then press *Try again*: the walls are measured again from the same
  place and nothing is asked again. If you press STOP during that measure, or it fails, the place stays
  unused, and *Go to* refused, until a registration ends: press *Resume*, then *Try again*.
- **Disconnect, a restart of smc or a power-on loses the place.** The screen then says `The plate's place is
  not known any more`, and its one button is *Start a new plate*, which keeps the recipe. smc cannot
  tell a power-on from a reconnection, so it asks after both. The bench refuses in the same way a tool
  that would use a place measured before the connection, tools that move nothing included, and says what
  unblocks it:
  - a registration: register the plate again, or start a new plate here;
  - anything made from it (the fields, a scan): register the plate again, then run again each tool
    after it, up to the one named; or start a new plate here;
  - an object marked before it: register the plate again, scan it again and mark the object again, or
    start a new plate here. The old marks stay in the list after a new scan, and stay refused, by
    *Go to* and by a time-lapse given the place of one of them;
  - a time-lapse from before the connection, continued or started again at the same places: start a new
    plate here, or register the plate again and choose its places again. Places you type from a note
    carry no date, and smc cannot judge them;
  - well centres or walls captured before it: capture them again, or turn on *Expert view* and press
    *Forget* there.

  Its map draws no cross while nothing says where the plate is, or when the registration is from before
  the connection, and its title says why. `smc run` at a console, where every command is a connection,
  warns and goes on.

On such a stand *Start a new plate* is also beside *Try again* whenever a step did not finish. When what
stopped could still be continued (a time-lapse, a scan), the first press starts nothing and says so:
`Time-lapse stopped and can go on with Try again. Press Start a new plate again within 10 s to leave it
there`. A second press within 10 s starts the plate. Where the place is lost, one press is enough.

## When a step does not finish

The **Ended** screen names the step and says what it ended with, in the recipe's own words (the
one thing to do first, then what the stand said). Do what it says, then press **Try again**: the
recipe goes on from that step, never asks again what you answered, and never runs again a tool
whose result it already holds. If the words name a bench tool (a calibration, a lock by hand),
*Open the bench* is the way: the plate and the wells are the ones you chose.

A plugin writes its refusals for the bench, which has its own buttons. Where the tool has none of
them, the step's words say what this screen offers instead: the wells' scan refused because
another program left the autofocus's periodic mode on says `an expert presses Autofocus off on
the bench, then press Try again` (and *run the scan again* becomes *press Try again*, since the
tool has no scan button). The timeline's action line keeps the plugin's own words.

A press that the recipe **refuses before it writes anything** (a run document that another
program holds open, a run folder kept from another version of the recipe, a halted stand) draws
no new screen, so the reason is said in red above the button, in the recipe's own words, until
the next press that works. A run document that cannot be read for a moment is said under the
button, and the screen already drawn stays until it can be read again.

A stand that was closed in the middle of the recipe (the service restarted) shows the screen the
recipe is at with the button *Connect the stand*: the press opens it and answers nothing, so no
answer is written without your focus behind it. A stand that does not open is said in red above
the button, line for line, with the commands to paste when there are some (a stuck MTB), until
the next press that works; only the tab that pressed says it. **The plate and the wells you chose are kept in
the run document with your answer to the plate's question**, so a restart in the middle of the
recipe finds them again: the page starts on the plate that was registered, else the one you
answered with, else the profile's `[sample]`, and its wells are the ones you had tapped when you
pressed *The plate is on: go on* (the wells of the scan plan, once that ran, come first). A
run document written **before** this change holds neither: the step that needs the wells says
so (`click the wells to scan on the map`); *Open the bench*, choose them there, then press
*Try again*. An older `smc` refuses a run document that holds them, as it refuses any timeline
it does not know the fields of: serve the folder with the same `smc` that wrote it.

A press that finds **Live going after a restart** (Live started on the bench) is not the
recipe's: this process never pressed the recipe, so nothing of it runs, the screen is the one the
stamps draw, and the button says `live is running` until you end Live.

While another activity of the bench goes (a snap, a scan of the bench, a calibration), the button
is disabled and its hint names it (`snap is running`).

A restart of the service serves the run document the service was given (`--run-doc`), and not
the newest plate nor the folder chosen in the row: a restart in the middle of the second plate
shows the first plate's screen, and a plate written in a typed folder is found again only by a
service started on its `run.json` (what a restart should serve is the open question of #920).
Start the service on the run document of the plate in hand (`docs/ui/service.md`): the bench
shows the run document the service serves (after a use of the row, the new folder's `run.json`) and
has no control that opens another.

A tab that fell behind (a second tab went on, or the browser slept) is not allowed to answer a
question it never drew: its press says `The question changed while this page was open: read the
screen again.`, draws the question that waits, and writes nothing.

## What it needs

The same as the recipe: the profile's `[recipe]` with `map_objective` and `scan_objective`
(`register_objective` is optional: without it the recipe chooses the lowest magnification with a
usable kept camera calibration), the holder's `plate_centre_xy_um` (or, for the time-lapse,
`xy_restarts_at_power_on`), and a kept camera calibration at each objective, made on the bench. [The plate page's recipe section](plate-page.md#run-the-recipe) says what each step does
and what to do when it stops. In a **dry run** the tool ends on **Done** after the focus map
(`a dry run ends after the focus map ...`).

Each recipe **declares what it needs of a stand** (`Recipe.needs`, m5 §35), and the tool says what
this stand lacks **before the first step**, in the stand's words. `plate-to-nis` needs the map
objective, the scan objective, the holder's centre and an autofocus that holds focus;
`plate-to-timelapse` needs the map objective and the plate's place: the holder's centre, or a stand
whose XY restarts, where it asks you for one well. The objectives and the holder
are read in the profile (`[recipe] map_objective` and `scan_objective`, `[holder]
plate_centre_xy_um`), so the page knows them before anything is connected; the autofocus is read on
the stand (`Autofocus.can_engage()`: Definite Focus 2 focuses one shot at a time and cannot hold),
so it is judged once the stand is open, and a closed stand is never refused for what only its
devices can say.

A stand that lacks one shows a **card** in the place of the request: `<recipe> cannot run on this
stand`, each lack as a step with where it is set (`No map objective: an expert names it in the
profile, [recipe] map_objective`), and the why, and **no button**: nothing the operator could press
changes what the stand lacks. While nothing of the recipe has run, the *Recipe* select is still
there and the why says so (`Choose another recipe in the list, or ask an expert to complete the
stand: nothing of this recipe has run.`); once a step was stamped, the plate's run follows that
recipe and the why says to ask an expert. The screens that have a button (the plate, the focus, the
marks, the choice of the fields and the ended screen) show the card and none; the going and done
screens are unchanged. On the ended screen the line above is the same sentence the command says.

The first press of a **closed** stand connects it, judges the recipe on the stand as it is and, if
the stand lacks something, ends there: the stand stays open, nothing is stamped in the run
document and no step is made (the recipe can still be chosen), and the card follows at the next
refresh. A stand that does not open ends the press with its words, and nothing is stamped either.
`smc recipes check <recipe> --profile <name>` says the same at a desk, before anyone walks to the
stand (`--no-stand` judges the profile alone).

A profile that names **no `[recipe]` objectives** (`demo`, `nikon-tie`) cannot
run the recipe, and says so on the first screen, with no *Connect the stand*: an expert adds
`map_objective` and `scan_objective` to the profile
and restarts the service, or works on the bench with *Open the bench*. A recipe a stand can run
and another it cannot is the operator's to choose in the *Recipe* select.

## For the next developer

- `smc.ui.tool` is the pure part (no Panel): `tool_state(recipe, timeline, connected=, dry_run=,
  running=, recipe_pressed=, lacking=, marked=)` returns the screen, the step, the pending
  ask, the button's label and why it waits. Tested with hand-written timelines
  (`tests/unit/test_tool_state.py`). The three last keywords are facts only the view holds: whether
  this process pressed the recipe (`status.recipe is not None`), whether the stand lacks something
  the recipe needs (`lacking`: the view reads `StandSession.recipe_lacks(recipe)` at each refresh
  and tick, a profile read and `can_engage()` inside `reading()`, no file and no device, FM-145;
  `lacks_card` draws it, `smc.recipes.lacks` judges it) and whether the run document holds a mark
  (`page.marks()`).
- `smc.ui.tool_page` is the Panel view, `ToolView`, built once per browser session by `build(page)`
  over the server's one `PlatePage`. It keeps view state only and re-reads the server's state at
  each press, since a button Panel draws disabled still calls its handler (FM-169).
  `tests/unit/test_tool_page.py` draws each screen without a browser;
  `tests/test_tool_demo.py` walks the whole recipe on the demo-sample stand.
- **Why `going` is read from the timeline**: while the recipe runs, the page's activity is named
  for the action in hand (`goto-well`, `scan-plan`, `turn scan`), not `Run the recipe`
  (measured on the demo stand, #782). The tool treats an activity as the recipe's when the
  timeline's last stamp says the worker is mid-recipe **and this process pressed the recipe**
  (`recipe_pressed`: an activity's name is shared by the worker's actions and the expert's tools,
  so after a restart a Live of the bench is no evidence of a worker, FM-321), and as the
  operator's (Live at a focus, a bench tool after a failure) otherwise.
- *Begin* is the plate screen of a held stand whose run document holds no stamp. Its press is
  `ToolView._post_the_question`, the same helper *Start a new plate* calls and the one place that
  posts the plate's question: a tick never does, for it would stamp a document with no press behind
  it (FM-145, FM-146). On a run document that cannot be read the press posts nothing and says
  why on the warning line, with the words of the note under the button (FM-311, FM-229). The
  answer to that question carries the plate and the wells
  (`RecipeEvent.plate`, `.wells`, an `answered` event only, left out of the file when empty), which
  `PlatePage._read_document` reads back at the page's start.
- Every line is the bench's escaping `TextPane`: the stand's and the tools' words are shown as the
  characters they hold (FM-139, FM-271). The three links are the only HTML.
- `smc.ui.well_mosaic` is the pure part of the well's picture (no Panel): `WellMosaics` is the
  scan's `on_frame` listener (a second one, beside the going screen's own), builds each well on
  the scan's thread under one lock and writes the PNGs and their records in `finish`;
  `picture_point`, `drawn_grey` and `missing_boxes` are the three helpers the view draws with
  (m5 §30.11 D37 to D49). `StandSession.mosaics()` serves the builder in hand, or one made of the
  document's records of the current scan and plan, and asks it at each call to read again (one
  attempt, no wait, no log) a picture that was locked (`WellMosaics.read_again`, #960);
  `WellMosaics.mark_checkpointed` finishes the wells the scan's checkpoint lists before `finish`
  writes them. `ToolView` keeps `_right` (*frames*, *well* or *field*), the well chosen and
  what it drew last, and draws the well again only when its count of placed fields changed (FM-145).
- `smc.ui.tool` also holds the words of the state (m5 §30.15, #1042): `tool_mode(state, halted=)`
  is the chip's one word, `request_card(asked, text, state, connected=)` the card's four parts as
  words (`RequestCard`), `still_line(running, offline)` the claim of a step that moves nothing and
  `progress_words(progress, elapsed_s, left_s)` the working panel's line (`left_s` from
  `smc.ui.guide.pace_left_s`, for an offline step only). The time left and the turn are there
  too: `time_left(steps, kept, step, spent_s)`, `rail_time(...)`, `TAB_TITLES` and
  `turn_id(mode, timeline)` (m5 §40); what smc spent on each step is `smc.recipes.times`
  (`smc_seconds`, `wells_answered`), the kept run `smc.plugins.kept_times` (`RecipeTimes`,
  `keep_times`, `read_times`), written by `StandSession` at the end of a run and read by
  `StandSession.recipe_times` at the view's refresh, never at a tick. The browser's half is
  `smc.ui.turn.TurnNotice`, a hidden component of each view; the view writes its `turn` only when
  the tab drew `working` and then another mode, and the browser claims the sound and the
  notification in `localStorage` so that two tabs give one. The question's parts are
  `AskText` on the `asked` event (`smc.run`; the sentence is derived from them), written once by
  each recipe as an `AskTemplate` (`smc.recipes.shape`: `parts_ask`, `parts_ask_for`) and stamped
  by `StandSession` beside the sentence. `ToolView` draws the chip (`MODE_CHIP_NAME`) and one
  `_StatePanel` per column (`STATE_PANEL_NAME`: the card, or the working panel with its
  `pn.indicators.Progress`), each a Panel object in one place only (FM-174) with every `styles`
  key written whole at every draw (FM-161). A plugin that never drives the stand says so with the
  class attribute `offline = True`, which `StandSession.offline_tools()` reads. Tested without a
  browser in `tests/unit/test_tool_mode.py` and `tests/unit/test_tool_page.py` (the last section),
  and walked on the demo stand in `tests/test_tool_demo.py`.
- `/ui-check` photographs thirty-one states of the tool: `tool-focus-enlarged`, `tool-ask-plane`
  (B3's plane question as a request card at 1280 x 620, before it is answered), `tool-going-scan`,
  `tool-well-mosaic` (the scan that `tool-going-scan`'s STOP interrupted, resumed and ended: the
  well on the right half, a click on a field, *Back to the well*), `tool-going-offline` (the going
  screen of the fields' step: the still line, the bar and the words), `tool-choice` (the recipe goes
  on by itself to the question of the fields: the counts, the band in use, the layers, the picture's
  drawn size against its frame's inner height, the shift's line) and `tool-choice-band` (1500 um
  typed with no Enter and *Choose again* pressed with the mouse, as a hand does), then the
  shift's two views and the field editor's four: `tool-edit` (*Look at the fields at the 40x*,
  the first field's frame, and the key to image in the browser, `N` timed once cold and five times
  warm), `tool-edit-cells` (the classes of a frame that has cells, `C`, a click on a box, a click off
  every box, `V`, and the field not moved), `tool-edit-moved` (`N`, a click 60 camera pixels right of the frame's centre, `D`, `A`,
  back to the first field) and `tool-edit-620` (the editor at 1280 x 620), on a server of the
  demo-sample stand without dry run (m5 §30.8 D22, §30.11 D49, §34 D13, §36 D15). That server serves
  `scripts/dev/ui_snap_dark.py`, which gives the demo's cells the dark look the survey reads
  (`[sample] cell_intensity = -2500` and `cell_radius_um = 6` in a copy of the profile, over a
  smoother glass for the 10x's frames, and the demo's own for the 40x's, #1025) and keeps a camera
  calibration at both objectives. It also serves a fake model server, so that the editor's cells are
  walked with no torch (m5 §41 D11). On a server in dry run,
  `tool-closed`, `tool-closed-short` (1280 x 620), `tool-recipe` (the closed plate screen with the
  time-lapse recipe chosen in the select, timelapse D36), `tool-lacks` (the card of a stand whose
  recipe is refused, with no button: on the plain demo the page as it opens, on `demo-zeiss`
  after *Connect the stand*; named not reached on `demo-sample`, which lacks nothing; m5 §35 D9),
  `tool-wells`, `tool-folder-refused` (the
  stand's own data folder typed and used: the red line, the folder it suggests, the document in
  use unchanged), `tool-folder-used` (a new folder in the run folder typed and used: the line with
  the free space; m5 §33 D13), `tool-focus`, `tool-focus-short`
  (the focus screen at 1280 x 620), `tool-focus-condenser` (the same screen after a pick and a
  press of *Set condenser*, at 1280 x 620: the row, the button, the line and the two maps all
  lie in the window, m5 §31 D12) and `tool-dry-end` (m5 §30.2 D11, §30.9 D27; a dry run's frame is
  noise and its recipe ends after the focus map; it reads the done screen's `Written to <folder>`
  whole). The going screen at 1280 x 620 is read, not
  photographed, in `tool-going-scan` (the scan lasts about seven seconds on the demo). A third
  server, not in dry run, serves the time-lapse recipe: `tool-lapse-plate` (timelapse §4.9, #1233:
  the plate's card asking for the objective's turn, at 1280 x 620, on `demo-zeiss-rough` only, whose Z
  is in doubt), `tool-lapse-focus` (its focus question as
  it opens) and `tool-lapse-going` (its scan going), then `tool-marks` (walked to its marks screen
  with a mark clicked in each of B2 and B3), `tool-marks-620` (the same screen loaded at
  1280 x 620), `tool-mark-visited` (a card ticked in each well and *Next* pressed),
  `tool-mark-keys` (with a card's checkbox focused: `N`, `K` and `D`, each waited for on the status
  line), `tool-mark-driven` (timelapse §4.3 D44, #1067; §4.6 D72): `Escape`, *Drive* and a click
  on B2's mark, which sends the stage there, and the line the page says when the drive ended,
  `tool-lapse-imaging` (§4.10, #1073): *Chosen: go on*, photographed once the progress line says a
  time point is going (`time point 1 of 3, ...`), so that the tracker's name in it is read; if the
  time-lapse ended before it was read the state says so; not reached on `demo-zeiss-rough`, whose
  Z is in doubt so that none starts, and
  last `tool-lapse-end` (§4.9, #1233): *Chosen: go on* when the screen still offers it, then the
  done screen of the time-lapse or, on `demo-zeiss-rough`, the refusal's line at the marks. On
  the plain demo every state that goes on from a press is
  named not reached (`the recipe is refused before its first step on this stand (#868)`,
  or no sample to register from): the page has no button to go on with. On `demo-zeiss` the
  first recipe is refused so, but the time-lapse recipe is not (the operator focuses by eye): the
  third server is served and both states are reached, the walk of `tool-marks` pressing no
  *Lock the autofocus* there.
- The done screen's notes are `done_notes(document, map_objective=, scan_objective=)` of
  `smc.recipes.plate_to_nis` (pure, m5 §30.12 D57), read when the view reads the document and
  drawn by `ToolView._draw_done` in one `TextPane` line under the time (FM-139: a well's or an
  objective's name is shown as the characters it holds). The walks of the recipe's 10x end (version 7, and 8 with its choice) are
  `tests/test_recipe_ten_x_end_demo.py`; the other walks run stand-ins of the detector and the
  selector under their names (`tests/recipe_stand_ins.py`).
- The choice screen (m5 §34, #947) is `smc.ui.well_choice` (pure, no Panel: `well_choice(canvas,
  flips, geometry, route, cells, well=, band_um=)` turns a `route` record, the cells and a well's
  geometry into the layers in the drawn picture's pixels, each point through `drawn_point`, the
  inverse of the click's `picture_point`; `band_rings`, `choice_counts`, `band_of`), drawn by
  `ToolView` through `ImageView`'s overlays (rings, points, outlines with numbers, a path; shown or
  hidden by name). The state is the **run document's**: the band in use is the latest `route`
  record's `params["wall_margin_um"]`, so a restart or a second tab draws the same screen; the view
  keeps only the well and the layers chosen (per tab, FM-151) and the last band it wrote into the
  input, so that a tick never overwrites a number being typed (FM-145). *Choose again* is
  `StandSession.choose_again(band_um)` (through `PlatePage.choose_again`): it reads the recipe's
  state on the server, refuses off the `choice` question, and runs `route` alone with
  `plate_to_nis.fields_pairs(facts, wall_margin_um=)`, the function the recipe's `fields` step
  runs. `export` reads the latest `route` record, so *Save* writes the choice drawn; a press of
  *Save* from a screen drawn for an older record is refused (`CHOICE_CHANGED`). The scan is read
  with `smc.data.load_scan` once per `(cells record's end, route record's end)`. The tool's image
  is `ImageView(range_padding=0.0)`: Bokeh pads each range by 5 % per side, which drew the well 91 %
  of the frame's height (564 of 620 px); both ranges, since a padding on one stretches the picture;
  it is set at construction, because BokehJS restores that value at every reset (FM-347). *Choose
  again* is open for the band in use and says so when pressed, because a number being typed reaches
  the server only when the press takes the box's focus (FM-345). Tested without a browser in
  `tests/unit/test_well_choice.py`, `test_choose_again.py` and `test_tool_page.py`, and on the
  demo-sample stand in `tests/test_tool_choice_demo.py`.
- The sizes are constants of `smc.ui.tool_page` (`PLATE_MAP_PX`, `WELL_MAP_PX`, `FRAME_BELOW_PX`,
  `LEFT_ABOVE_MAPS_PX`): a unit test pins that the left column's height and the image's box fit the
  620 px window, and `/ui-check` reads the real boxes. When the header grows, change them there.
- The marks (timelapse §3, #990): `smc.ui.marks` is the pure part (`next_mark_name`, `mark_near`,
  `new_mark`, the Z of the field); `StandSession.place_mark`, `remove_mark` and `goto_point` write
  under the session's lock with a fresh read, and refuse while another activity than Live runs
  (one writer, D26); `StandSession.marks()` costs one `stat` a tick (FM-145) and is in the view's
  `_shared`, so a mark from any tab redraws every tab. `PlatePage.click_mark` and `goto_mark` read
  the marks again at the click (FM-169). The view converts a tap with `picture_point` and draws a
  mark back with `drawn_point` (both through the maps' flips), as `ImageView`'s spots, rings of
  `SPOT_RADIUS_PX` screen pixels. The tool reads its recipe through `PlatePage.recipe()` (D34a):
  `tests/unit/test_tool_page.py` sets a toy recipe that asks `MARKS_ASK` as the page's
  `_recipe`, and `tests/test_tool_marks_demo.py` walks it on the demo-sample stand.
- The two recipes (timelapse §4, D29 to D36, #861): `smc.recipes.RECIPES` holds them in the order
  the select offers, `recipe_named(name)` finds one, and `smc.recipes.plate_to_timelapse` builds the
  second from `plate_to_nis`'s own step objects by key (`SHARED_STEPS`; a test pins that they are the
  same objects, so a change of a shared step is made once). The page's rule is
  `PlatePage.recipe()` (D34): the timeline's recipe, else the page's choice (`choose_recipe`, which
  refuses once a timeline exists), else the profile's `[recipe] default`, else the first of
  `RECIPES`; `recipe_for(timeline)` reads no file, so a tick of the view never decides a recipe from
  the disk (FM-145). The checkpoint guard of `StandSession` (`_recipe_drops_a_checkpoint`) reads
  the facts of a `Run` that has a `skip_when` and counts no tool the facts skip, as the run itself
  does. Tested in `tests/unit/test_recipe_plate_to_timelapse.py`, `test_recipe_choice.py` and
  `test_tool_page.py`, and walked on the demo-sample stand in
  `tests/test_recipe_timelapse_demo.py` (the whole recipe, a dry run, a stop and *Try again*, the
  profile's suggestion, a time-lapse from before the step) and `tests/test_tool_demo.py` (the
  tool's presses).
- Not in this version: *Back* (m5 §30), a zoomable pyramid, a canvas turned by the plate's
  angle and seam blending (m5 §30.11), a choice of the detector or the selector (m5 §30.12); of
  the choice's parameters, only the band along the wall is the screen's (m5 §34): no other
  parameter of the selector, no field chosen or moved by a click.
- The folder row is `smc.ui.plate_folder` (pure but for the file system calls of the check, no
  Panel: `check_plate_folder`, `check_open_folder` for the answer's re-check, `estimate_bytes`,
  every sentence a constant `FOLDER_*`), `PlatePage.choose_plate_folder(text)` (busy check first,
  then whether the recipe is still unanswered, `folder_is_open` of `smc.ui.tool`, then the check,
  then `StandSession.new_run`, the one switch of the session's document, keeping the wells) and
  `ToolView.on_use_folder`. The view reads the box's `value_input`, the text as typed, since
  `value` follows only on Enter or blur, and says a refusal in the row's own line, never in the
  page's warning line. `StandSession.plates_folder` is the parent of the last folder used, so
  that `next_run_doc(..., plates_folder=)` makes the next plate beside it. Tested without a
  browser in `tests/unit/test_plate_folder.py`, `test_plate_page_plate_folder.py` and
  `test_tool_page_folder.py`, and on the demo stand in `tests/test_tool_plate_folder_demo.py`
  (every file of a plate is in the chosen folder, the longest path stays inside
  `RECIPE_LONGEST_PATH_CHARS`, a STOP and *Try again* continue there).
- *Start a new plate* is `PlatePage.new_plate()`: `next_run_doc` (`smc.run.next_plate`, pure) names
  the folder, `StandSession.new_run` switches the session to it and clears what described the last
  document, and the page reads its state again from the empty one. A view forgets its own state of
  the last document when it finds another (`ToolView._forget_the_document`), every tab at its own
  tick. The press posts the plate's question once, by running the recipe's own *Run* on the fresh
  document (`ToolView._post_the_question`), and never answers it (FM-14).
