# Plugins

A plugin is an interchangeable microscope tool: plate registration, plate
finding, camera calibration, a scan. It asks the stand for **capabilities**, never
for a device, so the same plugin runs on every microscope that offers them
([ADR-0003](../adr/0003-capabilities-roles-and-profiles.md),
[ADR-0004](../adr/0004-plugin-architecture.md)). The contract (names, rules,
messages) is [`docs/design/m3-plugins.md`](../design/m3-plugins.md) §1; this page
is how to use it.

- [Running a plugin: `smc run`](#running-a-plugin-smc-run)
- [Plate names](#plate-names)
- [Trying the workflow without a microscope](#trying-the-workflow-without-a-microscope)
- [Writing a plugin](#writing-a-plugin)
- [The run document](#the-run-document)
- [Testing a plugin](#testing-a-plugin)

Plugins with a page of their own: [`camera-calibration`](camera-calibration.md)
(how the camera's pixels map to the stage: pixel size, rotation, mirror),
[`plate-registration` and `goto-well`](plate-registration.md) (where the plate is on
the stage, from wells you centred and walls you touched, and the move to a well or
its wall),
[`goto-point`](goto-point.md) (the move to a stage point and its Z, what the operator's tool
sends for a mark),
[`timelapse`](timelapse.md) (positions visited at time points, a Z-stack per channel in
LiLiTTool's layout with OME companions, each position followed by a tracker),
[`plate-walls`](plate-walls.md) (the same slot, from images of the walls of two or three
wells you centred by eye with the joystick: it moves the stage around them, XY only, and
fits each well's centre and size, then the plate; it needs the camera's calibration),
[`objective-offsets`](objective-offsets.md) (the offsets between objectives, measured from the
plate: it turns the turret to each objective you name, with your confirmation, finds again the
wells `plate-walls` measured, and `smc objective offset --write` puts the result into the
profile; it needs one camera calibration per objective),
[`objective-shift`](objective-shift.md) (the plate's shift between the map's objective and the
scan's, read on the texture inside each well that two frames of one wall edge, imaged at both
objectives without a move between, both show: it turns the turret once per edge, with your
confirmation, keeps the value in the run document for `nis-export`, and never writes the
profile),
[`plate-check`](plate-check.md) (whether the registered plate still lies where
`plate-walls` registered it: it measures again two wells the registration measured and
refuses a plate that moved; the scan makes the same check before its first field),
[`plate-finding`](plate-finding.md) (which plate it is and where, from a coarse survey
of the plate with the stage and the camera; it switches the autofocus off),
[`plate-orientation`](plate-orientation.md) (which way the registered plate lies in its
holder: it renames the wells of a plate turned 180°, and measures nothing),
[`cells`](cells.md) (single cells and doublets on a scan's frames, in stage µm,
each counted once; needs the `detect` extra and the trained weights),
[`scan-plan`](scan-plan.md) (which wells and which fields of each to image, from the
camera's real field of view), [`scan`](scan.md) (one TIFF per planned field, with
the stage's readback and the focus state, and optionally each frame at the cells' plane),
[`focus-on-cells`](focus-on-cells.md) (a short Z sweep around where the stage is, kept as
a Z-stack, and the move to the sharpest plane; it switches the autofocus off for the
sweep and locks it again), [`well-planes`](well-planes.md) (each well's plane of cells
at the map objective, taken as an autofocus offset and confirmed by the operator in the
well; the scan's `well_offsets` engages each well at it), [`density`](density.md) (the cells of each
well and class, divided by the area that was imaged), [`well-objects`](well-objects.md) (the
objects of each scanned well, proposed from its stitched picture, to be visited and ticked as
the list to image), [`route`](route.md) (the
fields that hold the most cells of the wanted classes, then the shortest route
through them), [`fields-edit`](fields-edit.md) (the route's fields with the edits made by
hand in the tool's editor at the 40x applied: the list `nis-export` writes; it moves
nothing), [`report`](report.md) (one static HTML file: the plate's density
per class, the cells and fields of each well, and the route),
[`nis-export`](nis-export.md) (the route as an XY position list that NIS-Elements
6.20 loads; it moves nothing) and [`timing`](timing.md) (what a stage move, an autofocus lock, a channel switch and a
snap cost on this stand, and how many positions fit in an interval; it moves the stage
and switches the autofocus off and on).

## Running a plugin: `smc run`

```text
smc run --list
smc run NAME --show-params
smc run NAME [-p PROFILE] --run-doc PATH [--preset NAME|PATH] [--param KEY=VALUE]... [--dry-run] [--resume] [--offline]
smc presets list [-p PROFILE]
smc presets show NAME|PATH [-p PROFILE] [--run-doc PATH]
smc presets save NAME --run-doc PATH [-p PROFILE] [--overwrite]
```

`--list` and `--show-params` open no stand. A run needs `--run-doc`: the JSON file
that holds the stages of one experiment. It has no default, so a file is never
created where you did not say.

```text
$ smc run --list
stage-report  Read where the stage is, and send no move.  requires XYStage  provides stage-report  reads -

$ smc run stage-report --show-params
samples      int    1     ge=1 le=100  How many readings to take.
interval_ms  float  0.0   ge=0.0 le=10000.0  Wait between two readings.
include_z    bool   True  Also read Z when there is a focus stage.

$ smc run stage-report -p demo --run-doc run.json --param samples=3
stage-report: 1/3 read
stage-report: 3/3 read
✓ stage-report done in 0.0 s — run.json, stage stage-report
{
  "assumed": [],
  "profile": "demo",
  "readings": [
    {
      "x_um": -0.0,
      "y_um": -0.0,
      "z_um": 0.0
    },
    ...
  ]
}
```

(The demo stage sits at the origin and reads `-0.0`; the reading is recorded as the
device gave it.) `stage-report` only reads positions, which is why it is the
built-in plugin: it exercises the whole path on the demo devices without a move.

**Parameters.** `--param key=value`, repeated. A scalar (`int`, `float`, `bool`,
`str`, a path, an enum member, a `Literal`) is given as text; a list or a tuple
takes JSON (`--param 'wells=["A1","B2"]'`); `null` is "none" for a field that
admits it. Every problem is reported at once, and `--show-params` lists the keys.
The quoting of JSON is the shell's business: bash keeps the double quotes inside
single quotes, but PowerShell 5.1 and `cmd.exe` strip them (documented behaviour of
their native-argument passing; check it at the stand), and a value then fails with
`'wells' takes JSON`. Escape each inner quote with a backslash there:
`--param "wells=[\"A1\",\"B2\"]"`.

**What is checked before the stand opens.** The plugin loads, the parameters are
valid, `--run-doc` is a file in a folder that exists, the run document is readable,
and every stage the plugin reads is in it and current. Then the stand opens, and
the capabilities the plugin requires are checked before anything is written: a
stand that lacks the XY stage gets one error naming every missing capability and
`[roles.assign]`, and an untouched run document.

**Stopping.** Ctrl-C sends a stop to any move under way, records the stage as
`stopped` (its checkpoint kept) and exits 130. The line it prints says what each
stop did: on a stand whose profile declares `[safety] stop_refused_by`, a move
that was sent runs to its target (m2 §11). `--resume` continues the last attempt
from its checkpoint, when the parameters and the profile are the same. A real run
does not resume a dry run's checkpoint: it stands for work that was never done. A
stage that is stale (something it read has been produced again since) is not
resumed either: its checkpoint was made against inputs that no longer match.

**Exit codes.**

| Code | Meaning |
|---|---|
| 0 | Done, or a listing. |
| 1 | A hardware, profile or file error; a plugin that does not load; a stand that lacks a capability; a run document that cannot be read or written; a plugin's own exception. When only the final write failed, the result is still printed. |
| 2 | Nothing was sent, and a command fixes it: an unknown plugin, a bad `--param`, a missing or bad `--run-doc`, a stage that is not usable, nothing to resume, a safety refusal. |
| 130 | Ctrl-C, or a plugin that stopped itself. |

When a run makes other stages stale (their input was produced again), one
`! <plugin> read <slot> from an earlier run; run it again` line says so. Nothing
is deleted or refused: running the stale stage again is the operator's call.

## Presets: `smc run --preset` and `smc presets`

A **preset** is the plate, the wells and the `--param` pairs an assay repeats, named
and kept in a TOML file (the format and where the files are:
[profiles/README.md](../../profiles/README.md#presets-the-assays-choices); on the plate
page: [Presets](../ui/plate-page.md#presets)). It is a convenience: the run document
keeps the values a run used.

```text
smc run scan-plan -p demo-sample --preset weekly --run-doc run.json
smc run scan-plan -p demo-sample --preset weekly --param coverage=0.5 --run-doc run.json
```

`--preset` takes a name (looked for in the preset folders) or the path of a `.toml`
file. The command applies **the preset first, then `--param`**: a key given by
`--param` replaces the preset's value, so the preset is only ever a default. For the
plugin that is run, the preset gives:

- `scan-plan`'s `wells` and `plate-registration`'s `plate`, from the preset's own `wells`
  and `plate` fields (they are not kept under `params`);
- the pairs it names under `[params.<plugin>]`.

Only the plugin run is looked at: the command imports no other plugin to check a
preset. What of the preset does not apply is **printed before the run starts, one line
each, and left out**; the rest of the assay still runs:

```text
preset weekly was saved on nikon-ti2; this stand is demo-sample
preset weekly [params.scan-plan]: overlap is not a parameter of scan-plan (keys: <the plugin's parameters>)
preset weekly is for a 96-well plate; this run document's plate is registered as a 384-well: its plate and wells are not applied
```

A value the plugin refuses is that run's own error (exit 2), as for a profile's
`[suggest]`. An unknown or invalid preset is a usage error (exit 2) that names the
folders searched, or the file and the field. The stage's record then holds
`"preset": "weekly"`; `--resume` compares the parameters as it always does, so a preset
that changed between the two runs is refused there for the parameters that differ.

`smc presets list` shows each preset as `name  stand  plate  plugins  path`
(`-` for what it leaves out), a file that cannot be read with its error, and the folders
searched. `smc presets show NAME|PATH` prints one preset: its fields and pairs, then
what would not apply here (against every registered plugin, the profile's stand and, with
`--run-doc`, the plate that document registered; a missing file registers nothing), or
`no mismatch on <stand>`. Neither opens a stand.

**`smc presets save NAME --run-doc PATH`** writes a preset from a run document, so that
the next run takes its choices from the last one and not from a retyped command. It saves
what the document's **finished** stages (`done`, a dry run's included) used: the plate the
document registered, `scan-plan`'s wells, and for each plugin the parameters that **differ
from the plugin's default**: a value equal to its default is not saved, so the preset follows
the plugin's default as a profile's `[suggest]` does. A `stopped`, `failed` or `running`
stage is not saved. It is written beside the profile (`-p`), as the plate page's *Save*
writes it; a name that exists is refused (exit 2) unless `--overwrite` is given. It opens no
stand and moves nothing.

What it leaves out is **said, never dropped**: the positions (`plate-registration`'s `refs`
and `walls`, `plate-walls`' `refs`, `plate-finding`'s centre) are never saved, nor is the plate's
`orientation` (how the plate lies is declared again every session: a saved one would rename every
well of the next plate), and a plugin whose recorded values
do not read back as the same values (the string `null` in a field that also admits an
absent value), do not encode as text, or are no longer valid for this smc loses **all** its
pairs, with one line that names the key. The lines after the preset are those notes, and
`a stage was run on another stand` is one of them. It does not judge a value: a path such as
`nis-export`'s `out` is saved like any other pair, and every pair written is printed.

```text
$ smc presets save weekly --run-doc run.json -p demo-sample
saved weekly to profiles/presets/weekly.toml
stand: demo-sample
plate: 96-well
wells: B2,B11
saved_utc: 2026-11-05T11:21:59+00:00
scan: autofocus=off
scan-plan: coverage=0.4
$ smc run scan-plan -p demo-sample --preset weekly --run-doc next.json   # next.json has its plate registered
```

## Offline: a copied run folder

`smc run NAME --offline --run-doc RUN_DOC` runs a plugin that never drives the stand on a run
folder copied to another computer, with no Micro-Manager and no stand opened, so that a
collaborator runs the same tools as the stand on a dataset. The six plugins that do it are
`cells`, `density`, `route`, `report`, `nis-export` and `well-objects` (`smc run --list` does not mark them; a
plugin's class sets `offline = True`, and a third-party plugin may).

```text
$ smc run cells --offline --param detector=blobs --run-doc copy/run.json
offline: no stand is opened; the profile, nikon-ti2, is the run document's
...
$ smc run density --offline --run-doc copy/run.json
$ smc run route --offline --param objective="Nikon 40X Plan Fluor ELWD" --run-doc copy/run.json
```

**Copy the run folder first.** An offline run writes its stage into the run document it is
given, as a run on a stand does, so work on a copy and keep the original as it was made.

**The profile is the one the run document recorded**: the `profile` of the stages the plugin
reads, looked up by name like any `--profile`. Run from the repository folder, where
`profiles/` is, or set `SMC_PROFILES` to the folders that hold the profiles (separated by `:`
on macOS and Linux, `;` on Windows). `--profile` (or `SMC_PROFILE`) may be given, and must then be that
profile: a different one is refused, naming both. A profile whose file is not named after its
`[microscope] name` (`ti2-lab.toml` holding `name = "Ti2 lab"`) is not found by the recorded name: give
its file, `-p profiles/ti2-lab.toml`, which is accepted when its name is the recorded one. The copy of the
profile on this computer is what the run reads (its `[camera] pixel_size_um`, its autofocus factors): keep it
as the stand's, since the record names the profile and not its version. No Micro-Manager configuration is read, so
the profile's `[camera] pixel_size_um` is the only stand knowledge a plugin takes from it:
`route --param objective=...` scales the field from that table, to the same result as on the
stand, and an objective that is not in it is refused naming the table.

**What the record says.** The stage's record holds `"offline": true`, written only then: a
stage made at a stand keeps no such key, so an older smc still reads the document, and the
stages made at the stand are left as they were. Nothing reads the key yet; it says where the
result was made.

**Refused (usage error, exit 2), before anything is written:**

- a plugin that drives the stand (`scan`, `plate-registration`, ...): the message lists the
  ones that run offline;
- `--dry-run`: an offline run opens no stand, so there is nothing to rehearse;
- a `--profile` that is not the recorded one, or a recorded profile that is not on the search
  path (the message carries where it looked), or one that names a file instead of a profile;
- a run document that does not exist (it is never created), or whose upstream stages were made on
  two profiles, or that has no stage upstream of the plugin.

`--resume`, `--param` and `--preset` behave as on a stand. The design is in
[`docs/design/algorithms.md`](../design/algorithms.md) section 4.

## Plate names

Every tool names its plate (`--param plate=…`, the page's plate menu, the profile's
`[sample] plate`) by a `useq` key: `useq`'s own (`6-well`, `12-well`, `24-well`,
`48-well`, `96-well`, `384-well`, `1536-well`) and the lab's, from
[`src/smc/plates.toml`](../../src/smc/plates.toml), which `smc` registers with `useq`
when it is imported. A lab plate is used exactly as a `useq` one.

| Name | Rows x columns | Pitch (mm) | Well (mm) | Sources |
|---|---|---|---|---|
| `greiner-662892-24-well` | 4 x 6 | 19.5 | 15.66, round | **The Ti2-E's plate**: Greiner Bio-One 24 Well SensoPlate, PS, glass bottom, items 662892 (with lid) and 662896. Pitch and well (at the bottom) are the **maker's**, from its drawing (revision 9, 2024-09-20). Session 5 (2026-11-17, #198, #541) read 19.509 mm along the columns and 19.496 along the rows, a `plate-walls` residual of 19.6 µm on B2, B5, C3. |
| `greiner-24-well` | 4 x 6 | 19.45 | 15.6, round | The same plate, as session 3 measured it. Pitch **measured** in session 3 (2026-11-10, #405): 19.49 mm along the columns, 19.43 along the rows, 19.45 on both by the owner's decision. Well size **assumed**: `useq`'s 24-well. Kept, with its numbers, for the run documents that name it; session 5's registration under it left 90.7 µm of its 100 µm bound. |

`useq`'s `24-well` has a 19.0 mm pitch: a Greiner plate registered under that name
is refused (`the measured well spacing is off the 24-well definition by +2.4%`), and
it must not be fitted as one, which would put its sixth column 2.25 mm off.

**Adding a plate.** Add a table to `src/smc/plates.toml` with every key the others
have; each of the two measures says where it comes from: `measured` (where, when,
how, the issue), `maker` (the reference and its datasheet) or `assumed` (taken from
elsewhere, not checked on this plate). The name is lower case, ends in `-well`, and is
never one of `useq`'s: `smc` refuses to import otherwise, naming the file and the
plate. Add the plate's numbers to `PUBLISHED` in `tests/unit/test_lab_plates.py`, and
a line to the table above.

**A name keeps its numbers.** A run document stores the plate's name, not its
geometry: editing a used plate's pitch would move every well of every run that names
it, with nothing to say so. A corrected plate (the maker's datasheet replacing a
measurement) takes a **new name**, such as `greiner-<catalogue>-24-well`; the old
one stays, its description saying what replaced it (m3 §22 D5): `greiner-24-well`'s
measured 19.45 mm became `greiner-662892-24-well`'s 19.5 mm that way (#541). The test above fails
an edit in place until its literal is changed in the same commit.

**`plate-finding`** fits every registered `-well` plate, the lab's included. A survey
cannot tell `24-well` from the two Greiner definitions, 2.4 and 2.6 % apart, and says
so (`… barely beats …`): name the plate, or give `plates`.

## Trying the workflow without a microscope

The `demo-sample` profile is the demo stand whose camera images a **synthetic
96-well plate**, so the whole plate-scan workflow can be followed on images, on any
PC, before there is a stand to follow it on. Everything that reads the stand reads
this one, because the facade builds it from the profile: `smc run`, `smc ui plate`
(see [the plate page](../ui/plate-page.md#trying-the-workflow-without-a-microscope))
and `Microscope.open("demo-sample")` in a notebook. From the smc folder:

```text
smc doctor -p demo-sample
smc run plate-finding -p demo-sample --run-doc run.json
smc run scan-plan -p demo-sample --run-doc run.json --param wells=B2,B11 --param coverage=0.4
smc run scan -p demo-sample --run-doc run.json
smc run cells -p demo-sample --run-doc run.json --param detector=blobs
smc run density -p demo-sample --run-doc run.json
smc run route -p demo-sample --run-doc run.json --param 'labels=["single","doublet"]'
smc run report -p demo-sample --run-doc run.json
```

The commands are written for a POSIX shell. In `cmd.exe` and PowerShell 5.1, escape
each inner double quote of a JSON value with a backslash, as the **Parameters**
paragraph above says (`--param "labels=[\"single\",\"doublet\"]"`).

`plate-finding` is the slow stage: it surveys the plate with the demo stage, which
takes about 7 minutes (measured: 407 s). To skip it, register the plate from its two
corners, which takes no time (on the centred plate, A1 is at (−49 500, 31 500) µm and
H12 at (49 500, −31 500) µm):

```text
smc run plate-registration -p demo-sample --run-doc run.json --param 'refs=[{"well": "A1", "x_um": -49500, "y_um": 31500}, {"well": "H12", "x_um": 49500, "y_um": -31500}]'
```

`smc doctor -p demo-sample` prints, after the roles, three lines that say what this
stand is and what it is not:

```text
Sample: a synthetic 96-well plate, A1 at (-49500.0, 31500.0) µm, turned 0°; 40 cells per well on average, 30 % of them doublets (seed 0)
  frames are rendered where the stage is, not imaged: one flat plane at z = 0 (Z only blurs), no optics
  pixel sizes up to 4 µm (the texture aliases above); the cells are bright round spots: run cells with detector=blobs
```

**What is synthetic.** The pixels. The stage, the focus drive, the turret and the
exposure are the demo devices, and so are the halt, the motion guard and the lock:
the camera snaps the demo camera first, then draws the plate at the stage's position,
at the demo camera's frame size and pixel size. The plate is centred on the stage
origin (the stage starts on plastic), its cells are bright round spots (one, or two
side by side for a doublet), and there are more of them towards the last column than
towards the first, so that `density` and `route` have something to tell apart. The
`[sample]` table of `profiles/demo-sample.toml` sets the plate, where A1 is, the
rotations, the cells per well, the share of doublets, the cells' size and the seed.

**The limits.** The sample is one flat plane at z = 0: Z only blurs the frame (the
same blur on either side of 0). That blur stands in for defocus, so
[`focus-on-cells`](focus-on-cells.md) finds Z = 0, but there are no cells above a
plate's bottom and no optics behind it.
There is no optics, no shading and no illumination. Its texture is built for pixel sizes up
to 4 µm; above that the stand logs a warning, since only whole-pixel shifts correlate.
The trained model does **not** see these cells (at most 2 `single` of 14 objects), so
`cells` needs `--param detector=blobs`; its counts are of bright round spots, and the
result says that on a real sample they are not cells. A result made here carries the
profile name `demo-sample` in the run document, so it is never taken for a sample's.

## Writing a plugin

A plugin is a class with these members; the registry checks all of them before it
lets the plugin be listed or run.

```python
class StageReport:
    name = "stage-report"
    summary = "Read where the stage is, and send no move."
    Params = StageReportParams
    Result = StageReportResult
    requires: tuple[type, ...] = (XYStage,)
    provides = "stage-report"
    reads: tuple[str, ...] = ()
    reads_optional: tuple[str, ...] = ()

    def run(self, microscope, params, ctx): ...
```

| Member | Rule |
|---|---|
| `name` | Kebab-case (`[a-z][a-z0-9]*(-[a-z0-9]+)*`), equal to the entry point's name. It keys the plugin's record in the run document and names its logger. |
| `summary` | One line, for `smc run --list`. |
| `Params`, `Result` | Subclasses of `PluginParams` and `PluginResult`. |
| `requires` | Capability Protocols (`XYStage`, `ZStage`, `Camera`, ...): a tuple of classes that `smc.hardware.microscope.CAPABILITY_ROLES` knows. |
| `provides` | The slot of the run document the result fills, by the same pattern. By convention the plugin's name, unless several plugins produce the same thing (plate registration and plate finding both provide `plate`). |
| `reads` | Slots the plugin needs; the runner refuses to start without them. |
| `reads_optional` | Slots the plugin uses when they are usable (timings, a calibration). Disjoint from `reads`, and never holds `provides`. `reads` may hold it (`plate-orientation` reads the plate it renames): every read then leaves the plugin's own record out. |

`run(microscope, params, ctx)` is the hardware loop: it asks `microscope` for
capabilities (`microscope.require(XYStage)`), does its work, and returns its
`Result`. It never writes the run document itself, and never imports
`pymmcore_plus` or names a device label ([ADR-0003](../adr/0003-capabilities-roles-and-profiles.md)).
The algorithm it applies is a pure function in another module that takes no
`Microscope`, unit-tested on synthetic data
([ADR-0004](../adr/0004-plugin-architecture.md)).

### Parameters and results

```python
class StageReportParams(PluginParams):
    samples: int = Field(1, ge=1, le=100, description="How many readings to take.")
```

The bases make every float finite (`nan` and `inf` are refused even where you
forgot a bound), refuse unknown keys and freeze the model. Put the bounds and a
`description` on every field: `--show-params` prints them. Unknown is `None`,
never `nan` ("unknown beats guessed"). `PluginResult.assumed` lists what the
result rests on that was assumed and not measured. A result that says where to
image is a `useq` object.

### The context

`ctx` is what the plugin gets besides the microscope. It is built by the runner;
a plugin never builds one.

| Member | Use |
|---|---|
| `ctx.progress(done, total=None, message="")` | Report progress. Never validated, never fatal: a callback that raises is dropped after one warning. |
| `ctx.show_frame(image, *, xy_um=None, label="")` | Hand a frame you have taken, and no longer write to, to whoever runs the plugin (the plate page shows the newest). Never copied, never validated, never fatal; nothing when nobody listens. |
| `ctx.should_stop()`, `ctx.raise_if_stopped()` | Has a stop been asked for? Check between units of work; `raise_if_stopped` raises `StopRequested`, which is an outcome and not an error. |
| `ctx.wait_s(seconds)` | Wait, ending at a stop. **Never `time.sleep`**: it cannot be stopped, and on Windows one long wait keeps Ctrl-C from being delivered. |
| `ctx.upstream(slot, Model)` | The result of the provider of a slot in `reads`, validated by `Model`. |
| `ctx.upstream_or_none(slot, Model)` | The same for a slot in `reads_optional`; `None` when it was not usable. |
| `ctx.save_checkpoint(state)`, `ctx.checkpoint(Model)` | Save what you would not want to repeat after each unit (a well, a field); read the one an attempt resumed from. |
| `ctx.logger` | `smc.plugins.<name>`. Log through it; `smc -v` shows it. A plugin never prints. |
| `ctx.run_dir` | The folder of the run document. Write files under it and store their paths relative to it, as `Path.as_posix()` strings (a Windows `str(Path)` has backslashes, which another OS does not read as a separator), so the folder moves as a whole. |
| `ctx.run_doc` | The run document's path as the runner was given it, for its `.name` (the report prints it). Never written by a plugin and never put in a result: a path does not go into a record or a report (FM-50). |
| `ctx.dry_run` | `microscope.dry_run`, for a plugin that must label what it did not do. |

A loop that can be stopped:

```python
for index, well in enumerate(wells):
    ctx.raise_if_stopped()
    scan_well(microscope, well)
    ctx.save_checkpoint(ScanProgress(done=index + 1))
    ctx.progress(index + 1, len(wells), well)
```

`StopRequested` derives from `Exception` and from nothing in
`smc.plugins.errors` or `smc.hardware.errors`, so an `except PluginError` or
`except SafetyRefusedError` in your loop never swallows a stop.

### Registering it

A plugin with an algorithm is a package, `smc/plugins/<snake_name>/`, with
`algorithm.py` and `plugin.py`. Register the **class** in `pyproject.toml`:

```toml
[project.entry-points."smc.plugins"]
stage-report = "smc.plugins.stage_report:StageReport"
```

The registry instantiates it with no argument. A third-party package registers
under the same group. Entry-point metadata is written at install time, so a plugin
that was added by editing `pyproject.toml` or by `git pull` is not listed until smc
is reinstalled: `pip install -e .` in the checkout (on a microscope PC, in its
`.venv`), or `python scripts/dev/worktree.py setup` in a worktree. Without it,
`smc run --list` says no plugin is registered.

A plugin that fails any check (it does not import, the name differs from the
entry point's, a member is missing, `requires` names something that is not a
capability) is not lost silently: `smc run --list` prints it with the reason,
and the others still load.

## The run document

One JSON file per experiment, ASCII only, written atomically. A stage's record is
keyed by the plugin's **name**; its result fills the **slot** the plugin provides.

```json
{
  "schema_version": 1,
  "created_utc": "2026-10-26T13:20:40.222054Z",
  "stages": {
    "stage-report": {
      "plugin": "stage-report",
      "provides": "stage-report",
      "attempt": "2cde6cd1db174a29bc51a4fdf396d259",
      "status": "done",
      "started_utc": "2026-10-26T13:20:40.222031Z",
      "finished_utc": "2026-10-26T13:20:40.222475Z",
      "profile": "demo",
      "dry_run": false,
      "smc_version": "0.0.1",
      "plugin_version": "0.0.1",
      "params": { "samples": 3, "interval_ms": 0.0, "include_z": true },
      "result": { "assumed": [], "profile": "demo", "readings": [] },
      "checkpoint": null,
      "reads": {},
      "error": null
    }
  }
}
```

- **Status.** `running` is written before `run` starts, so a crash shows
  `running`; then `done`, `stopped` (a stop, Ctrl-C included) or `failed`. Only
  `done` is a result to read: the others, `running` included, are never mistaken
  for one.
- **Attempts.** Every run of a stage has a new `attempt`, and a re-run replaces
  the stage's record when it starts. A stage that reads a slot records the
  `plugin` and `attempt` it read.
- **Slots.** The provider of a slot is the record with the latest start, even if
  it failed: a re-run of plate registration that failed leaves no usable plate,
  rather than the older one silently. A read never resolves to the reader's own
  record: a plugin that reads the slot it provides reads the latest *other*
  provider, and is judged stale against that one.
- **Staleness.** A stage is stale when something it read has been produced again
  since, directly or through a stage it read. `smc run` warns about the stages a
  run made stale.
- **A slot can be read** when it has a provider that ended `done`, is not stale,
  ran on the same profile, and was not a dry run (a dry run may read a real
  result). When it cannot, the error says why and what to run.
- **Nothing identifies a person or a PC**: no host name, user name or serial
  number, because run documents get attached to issues.
- **An unreadable document is never overwritten.** A corrupt file, a file written
  by a newer smc (`written by a newer smc (schema N); this smc reads schema 1`) or
  a file with a field this smc does not know is refused with its reason and left
  as it is: it may be the only record of an experiment. A byte-order mark from
  Notepad is accepted. A write that Windows refuses for a moment (antivirus, an
  indexer) is retried; if it still fails, the new text is kept in a
  `.<name>.<token>.smc-tmp` file next to the document and the error names it.
- **One writer at a time.** `write_stage` reads the file again before it writes,
  so a stage written meanwhile survives, but nothing locks the file.

## Testing a plugin

Test a plugin through `run_plugin`, with a run document under `tmp_path`, never by
building a context:

```python
def test_stage_report_reads_xy_and_z(demo_microscope, tmp_path):
    record = run_plugin(
        StageReport(),
        demo_microscope,
        StageReportParams(samples=3),
        tmp_path / "run.json",
    )
    assert record.status is StageStatus.done
```

- `fake_microscope` (a `FakeCore`, no Micro-Manager) is the fast bed for runner and
  logic tests; `demo_microscope` runs on Micro-Manager's demo devices
  (`@pytest.mark.demo`). Never `-m hardware` from a development machine.
- Test plugins are classes of the test module, loaded with
  `EntryPoint(name="x", value=f"{__name__}:Class", group="smc.plugins")` and passed to
  `discover(...)`/`load(...)`. Never put one under `src/` or in `smc.testing`.
- A test module's basename must be unique under `tests/`: pytest imports it by that
  name, and the entry point's `value` names the same module.
- Assert the text the code wrote (an error message, a record's `error`), not a word
  that the path or the fixture could also supply, and make sure each test can fail:
  break the line it guards and watch it fail.
- Test the pure algorithm on synthetic data and the loop on the demo devices
  ([ADR-0004](../adr/0004-plugin-architecture.md), [ADR-0005](../adr/0005-testing-strategy.md)).

`/new-plugin <name>` scaffolds all of this.
