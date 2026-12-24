# Microscope profiles

One TOML file per instrument. A profile is the **only** place where "this
stand is special" may be written: which Micro-Manager configuration to
load, which device fills which role when the heuristics would guess wrong,
the safety limits, per-objective pixel sizes and the vendor quirks the
facade must honour (ADR-0003). `demo.toml` is the simulator's profile and
the loader's reference fixture.

```python
from smc.hardware.profile import Profile, list_profiles

profile = Profile.load("demo")  # by name, over the search paths
profile = Profile.load("profiles/demo.toml")  # or by path
profile = Profile.demo()  # built in code, no file needed
```

## Where profiles are found

`Profile.load(name)` looks for `<name>.toml` in, in order:

1. every directory in `$SMC_PROFILES` (separated by `:` on macOS/Linux,
   `;` on Windows) — keep site profiles outside the repository here;
2. `./profiles` (relative to the working directory);
3. the working directory itself.

The first match wins. An argument that is a `Path`, contains a `/` (or `\`
on Windows) or ends in `.toml` is read as given instead. `"demo"` falls back
to the built-in `Profile.demo()` when no `demo.toml` is found.
`list_profiles()` returns every `(name, path)` a bare name would resolve to.

## Schema

Every section rejects unknown keys, so a misspelt safety limit is an error
at load time rather than a limit that silently does not apply. `[quirks]` is
the one free-form table. Only `[microscope].name` is required.

```toml
[microscope]
name = "demo"
vendor = "Micro-Manager"
description = "DemoCamera adapter: simulated camera, XY, Z, turret, shutter, autofocus."

[micromanager]
config = ""                    # "" = demo configuration; relative paths resolve against this file
device_timeout_ms = 60000
adapter_search_paths = []      # extra adapter directories, searched before pymmcore-plus's; must exist

# [zeiss]                      # a Zeiss stand only (m4 §5)
# mtb_api_dll = "C:\\Program Files\\Carl Zeiss\\MTB 2011 - 3.14.10.0\\MTB Server Console\\MTBApi.dll"   # the installed MTB's MTBApi.dll; omitted: MTB 2.12's MTBApi\MTBApi.dll; checked when the stand opens (#873)
# mtb_runtime_config = "C:\\Program Files\\Carl Zeiss\\MTB 2011 - 3.14.10.0\\MTB Server Console\\MTBService.runtimeconfig.json"   # MTB 3.14 is .NET 8: pythonnet loads coreclr from this file before clr; omitted: .NET Framework (MTB 2.12); checked when the stand opens (#878)

[roles.assign]                 # overrides only; keys are Role values
# xy_stage = "XY"

[roles.exclude]                # extra name substrings per role
# focus = ["piezo"]

[safety]
max_jog_um = 5000.0
# max_z_jog_um = 100.0         # omitted: 100 µm, assumed and logged
# z_soft_limits_um = [-1000.0, 1000.0]
# xy_soft_limits_um = [[-60000.0, 60000.0], [-40000.0, 40000.0]]
turret_requires_confirm = true
# turret_turn_z_um = 10.0  # Z is lowered to this before the objective turret turns, when it lies nearer the sample; needs z_away_from_sample (m2 §15)
# max_autofocus_offset_jog = 50.0                # in [autofocus] offset_unit
# autofocus_offset_soft_limits = [0.0, 15000.0]  # in [autofocus] offset_unit
# stop_refused_by = []         # roles whose device refuses stop(), measured at the stand
# max_engage_excursion_um = 50.0  # omitted: only z_soft_limits_um bound Z while the autofocus engages
# z_away_from_sample = "decreasing"  # which way Z moves away from the sample, "decreasing" or "increasing"; seen at the stand, never guessed (m2 §12.10, #98)
# first_lock_max_rise_um = 5.0  # how far Z may move toward the sample during a first lock from the floor; omitted: max_engage_excursion_um (m2 §12.11)
# max_segment_um = 5000.0      # cut an XY move into segments of at most this; only with "xy_stage" in stop_refused_by (m2 §11.12)
# max_z_segment_um = 100.0     # the same for a Z move; only with "focus" in stop_refused_by (m2 §11.12)
# z_landing_wait_s = 2.0       # read a Z move's end again for up to this long when it lies beyond 1 µm of its target; omitted: read once, and warn (m2 §16)
# [safety.turn_z_step_um."2-Plan Fluor 10x"]   # the steps a turn from this objective was read to make, per objective turned to; needs z_away_from_sample and turret_turn_z_um (m2 §16, §16.7 D16)
# "3-Plan Apo LmbdD0.25 40x" = [-47.6, -47.3]

[camera]
pixel_size_um = { "Nikon 10X S Fluor" = 0.65, "Nikon 40X Plan Fluor ELWD" = 0.1625 }

[autofocus]                    # every key optional; omitted = unknown
offset_unit = ""               # "" = unknown, shown as "device units"
# lock_timeout_s = 5.0         # omitted: 5 s, assumed and labelled
offset_per_um = {}             # objective label -> offset change per µm, measured
# [autofocus.offset_law."2-Plan Fluor 10x"]   # one table per objective: where it locks, Z = intercept_um + um_per_unit x offset (m2 §12.14)
# intercept_um = 3020.3; um_per_unit = 0.1575; z_range_um = [3018.8, 4239.8]; below_um = 10.0; measured = "session 8 (#839)"   # all five required
in_range_property = ""
in_range_values = []
# engage_drives_z_to_offset = false  # true: engage only at an offset seen locked
# settle_s = 0.0               # 0: the first locked read ends engage()
# settle_tolerance_um = 0.5

[light_source]
intensity_property = ""        # "" = found by hints on the light_source device

[channels]
group = ""                     # "" = the config group named for channels
exclude = []                   # device labels a capture never records

[objectives]                   # offsets between objectives, all unknown until measured (m2 §13)
reference = ""                 # "" = no offsets: the objective every offset is measured from, by its turret label
# [objectives.offsets."1-Plan Fluor 4x"]   # one table per objective but the reference, by its turret label
# xy_offset_um = [12.5, -4.0]  # stage XY under this objective minus under the reference, the same feature centred
# z_offset_um = -8.7           # focused Z under this objective minus under the reference
# measured = "2026-11-12, session 3 (#NNN)"   # required with a value

# [condenser]                  # which condenser position follows each objective (m2 §14)
# for_objective = { "2-Plan Fluor 10x" = "2-Ph1", "3-Plan Apo LmbdD0.25 40x" = "7-N2" }   # objective label -> condenser label
# measured = "2026-11-24, session 6 (#620, F13): the owner at the stand"   # required with a map

# [focus_plane]                # under which objective's focus an objective's glass plane lies (m3 §29)
# glass_under_focus_of = { "3-Plan Apo LmbdD0.25 40x" = "2-Plan Fluor 10x" }   # objective label -> the label of the objective whose focus it lies under
# measured = "2026-12-01, session 7 (#737, F16), and the demo of 2026-12-02"   # required with a map

# [holder]                     # where the plate holder puts a plate: an estimate the plate page draws, never a registration (m5 §15)
# plate_centre_xy_um = [400.0, -325.0]   # stage XY of the centre of the plate's grid of wells, seated in its holder
# measured = "2026-11-10, sessions 2 and 3 (#334, #405): ..."   # required with a value
# xy_restarts_at_power_on = false   # true where XY counts from where the stage stands at each power-on: the centre is then not used
# back = "+Y"                  # stage direction towards the back of the stand, seen from the front (m5 §16)
# right = "+X"                 # stage direction towards the operator's right; both or neither, on different axes
# directions_measured = "..."  # required with back and right

# [recipe]                     # the objectives the recipe from the plate to the NIS list turns to (m5 §28.12)
# map_objective = "2-Plan Fluor 10x"            # where the operator focuses and locks, and the focus map is scanned
# scan_objective = "3-Plan Apo LmbdD0.25 40x"   # where the cells are scanned
# register_objective = "1-Plan Fluor 4x"        # omitted: the rule's, the lowest magnification with a usable kept calibration
# measure_objective_shift = true                # false: the recipe does not measure the plate's shift between the map and scan objectives (m3 §34 D9)
# default = "plate-to-timelapse"                # the recipe the operator's tool offers first: "plate-to-nis" (omitted: the first of the tool's list) or "plate-to-timelapse" (timelapse D34)

# [replay]                     # the demo stand whose camera serves a recorded run's frames at the positions they were taken at (m1 §8); never with a config or a [sample]
# runs = ["../local/scans/2026-12-01/run-10x.json"]   # run documents whose `scan` frames are replayed; relative ones follow this file; checked when the stand opens
# match_um = 1.0               # in (0, 100]: this close to a recorded frame's position, the frame is served as recorded
# z_origin_um = 4204.28        # the recording's Z that the demo's Z calls 0 (it reaches ±300 µm only); omitted: the median recorded Z
# z_tolerance_um = 10.0        # in [0, 1000]: this close to a frame's recorded Z it is sharp; beyond, blurred (assumed)
# [[replay.surveys]]           # a probe's grid of frames (its index.json), replayed beside the runs or alone (`runs = []`); its camera is typed, not measured (m1 §8)
# index = "../local/surveys/zeiss-observer7/session2/well1/index.json"   # relative ones follow this file; checked when the stand opens
# well = "B4"                  # the well the grid lies over
# pixel_size_um = 2.127        # in (0, 100]: um per pixel, and the [camera] entry of its objective to 0.1 %
# camera_rotation_deg = -177.6 # in [-180, 180], camera-calibration's convention (m3 §3.1); omitted: 0.0
# mirrored = true              # a TOML boolean; omitted: false
# measured = "..."             # one line: where the three camera numbers come from

[quirks]                       # free-form, consumed by backends; documented per key in M2

# [suggest.scan-plan]          # one table per plugin: what this stand suggests for its run
# params = ["coverage=0.4"]    # smc run --param pairs, as written on the command line
# why = "a few wells take seconds on the demo stage"   # one line
```

| Key | Meaning |
| --- | --- |
| `micromanager.config` | Must exist when the profile is loaded. Relative paths resolve against the profile file's directory. |
| `micromanager.device_timeout_ms` | Applied to MMCore; a plate traverse exceeds its 5 s default. |
| `roles.assign` / `roles.exclude` | Keys are role names: `camera`, `xy_stage`, `focus`, `autofocus`, `autofocus_offset`, `objective_turret`, `shutter`, `light_source`, `light_path`, `filter_turret`, `condenser`. |
| `safety.max_jog_um` | A relative XY move larger than this is refused unless forced. |
| `safety.max_z_jog_um` | A relative Z move larger than this is refused unless forced; omitted means 100 µm, assumed and logged. Set it per stand and objective, and set `z_soft_limits_um` too, since they bound a forced jog. |
| `safety.*_soft_limits_um` | `[low, high]` with `low < high`; omit for no soft limit on that axis. |
| `safety.max_autofocus_offset_jog` | A relative change of the autofocus offset larger than this is refused unless forced, in `autofocus.offset_unit`. Omitted, **every** non-zero relative change needs `force=True`: the unit is the stand's own, so no default is assumed. Positive and finite. |
| `safety.autofocus_offset_soft_limits` | `[low, high]` for the autofocus offset, in its own units; a target outside is refused and cannot be forced. Omit for no soft limit. The lower bound is the *floor* of a first lock from below (m2 §12.10), what `smc autofocus offset --floor` sets: write a value the device holds as written (the Ti2-E holds whole units, so a whole number), or, on a stand that declares `engage_drives_z_to_offset`, the readback lands off the floor, on either side, and the command says so (m2 §12.12 D16). |
| `camera.pixel_size_um` | µm per pixel per objective label, at binning 1 and a magnification factor of 1.0 (the convention of MMCore's own pixel-size presets): the layer multiplies by the camera's binning and divides by the core's `getMagnificationFactor()`, the product of the stand's `Magnifier` devices. A stand whose changer MMCore cannot read needs sizes measured with it in place. A missing objective is *unknown* (0.0), never guessed, and so is any size while that factor is not a positive number. |
| `autofocus.offset_unit` | What the offset's numbers are (`"PFS offset steps"`), for messages; `""` is unknown and shows as "device units". The offset is never converted to µm implicitly. |
| `autofocus.lock_timeout_s` | How long `engage()` and the Z interlock wait for a lock, in (0, 600] s. Omitted: 5 s, a figure from `nikon-control` that was never measured, labelled as assumed wherever it shows. A Z move under an engaged autofocus that finds no lock within it raises `AutofocusLostError`, and the autofocus is then off. |
| `autofocus.offset_per_um` | Objective label (as the objective turret reports it) -> offset change per µm of focus, **measured** with the autofocus locked, sign included; finite and non-zero. `focus_by_um()` while locked refuses for an objective that has none. |
| `autofocus.offset_law."<label>"` | One table per objective label (as the objective turret reports it): where the autofocus locks, as a line of its offset, **measured**. Under lock the plane lies at Z = `intercept_um` + `um_per_unit` × offset; `z_range_um = [low, high]` is the span of Z it was measured over; `below_um` is how far under the Z focused by eye (away from the sample) the seed's plane is placed; `measured` says where and when. All five are required: no boolean, every number finite, `um_per_unit` not 0, `low < high`, `below_um` above 0, `measured` not blank. With `[safety] z_away_from_sample` set, a lower offset must name a plane away from the sample (`um_per_unit` > 0 with `"decreasing"`, < 0 with `"increasing"`), and a factor in `[autofocus.offset_per_um]` for the same objective must have the same sign; otherwise the profile is refused. On a stand that takes a first lock from below, a first lock at that objective (with the autofocus off, the offset at its floor) is *seeded*: the offset is first set, which moves no Z with the autofocus off, to the whole unit the law gives for Z by eye minus `below_um`, rounded down, and the lock lands near the focus, under the first lock's band. A Z by eye outside the range, or a seed at or below the floor, above the offset's soft limits or whose plane lies past the Z soft limits, takes the floor, with a WARNING that says why (a seed the device does not read back is not taken as one either); so does every first lock at an objective whose seeded lock tripped its guard since the stand was opened. A seed counts as seen only once read locked; until then an engage at it, with the autofocus off, is a first lock again. No law: the first lock drops to the floor's plane, as before (m2 §12.14). |
| `autofocus.in_range_property` / `in_range_values` | The autofocus device's property that says whether its reference is in range, and the values of it that mean so. Both or neither, and no empty value. Without them, `is_in_range()` is `None`: the layer never guesses which property means "in range". |
| `autofocus.engage_drives_z_to_offset` | `true` declares that engaging drives Z to the plane the stored offset names, whatever the operator focused (measured on the Ti2-E, #205). `engage()` and the Z interlock's relock then send nothing unless the offset now set is one this autofocus has been read locked at, with the same objective, since the stand was opened: lock it at the stand first, and smc sees the lock at its first read. Not forceable. `false` (the default): it engages as before (m2 §12). |
| `autofocus.settle_s` / `settle_tolerance_um` | With `settle_s` > 0, `engage()` returns `True` only once every Z read of the last `settle_s` seconds lies within `settle_tolerance_um` µm of each other, still locked; a lock that has not settled by the lock timeout is switched off and is `False`. `settle_s` is in [0, 60] s and below `lock_timeout_s` (5 s when unset), which bounds the lock and the settling together; the tolerance is positive and finite. `0` (the default): the first locked read ends the wait (m2 §12.2 D3). |
| `safety.max_engage_excursion_um` | How far Z may move while the autofocus engages, beyond where it started (or, for the relock after a Z move, where it held focus before). Beyond it, or past `z_soft_limits_um`, the autofocus is switched off and `AutofocusExcursionError` is raised. Z is read every 10 ms, so this limits a jump, it does not prevent one. Omitted: only the soft limits bound it. Positive and finite (m2 §12.2 D2). |
| `safety.z_away_from_sample` | Which way Z moves away from the sample: `"decreasing"` or `"increasing"`, a reading of Z and not a gesture (on an upright or a light-sheet stand, "down" is not a sign of Z). Seen at the stand from the side, never guessed (#98). With it, `autofocus_offset_soft_limits`, `max_engage_excursion_um`, a focus drive and `z_soft_limits_um` (only they bound Z on the open side, m2 §12.12 D11), `engage()` on a stand that declares `engage_drives_z_to_offset` also engages an offset never seen locked when it is at or below the offset's floor (the lower bound of `autofocus_offset_soft_limits`): a *first lock from below*, whose band bounds Z only toward the sample. A factor in `[autofocus.offset_per_um]` for the objective in place whose sign contradicts the direction (positive with `"increasing"`, negative with `"decreasing"`) puts the floor's plane toward the sample, and refuses the first lock (m2 §12.12 D12). Omitted: unknown, and no first lock runs; the refusal names what is missing. Any other value, a boolean included, is refused (m2 §12.10). |
| `safety.first_lock_max_rise_um` | How far Z may move toward the sample during a first lock from the floor (`R`). A first lock asks for a drop, so any rise means the floor's plane was not below where Z started: past `R` the autofocus is switched off and `AutofocusExcursionError` says so. It also bounds an `engage()` at or below the floor at an offset already seen locked elsewhere, which is a first lock again while the autofocus is off (one floor named planes 104 µm apart in two wells, #402). Omitted: `max_engage_excursion_um`. Positive and finite, and not above `max_engage_excursion_um` when both are set (equal is accepted). One value for every objective (m2 §12.11 D8, D9). |
| `safety.stop_refused_by` | The roles whose device refuses `stop()`, among `xy_stage`, `focus` and `autofocus_offset`, each named once; empty (the default) declares nothing. A hardware session fills it from what the stand did, and `test_a_declared_stop_refusal_still_holds` checks it at each later session. The stop is still sent, so a firmware that accepts it still stops. What changes is what smc says: a move under way on a declared role runs to its target, `smc stage`/`smc z` moves and `smc run` print a `!` line saying so before anything is sent, and the Ctrl-C line, `close()` and the emergency stop name the refusal instead of "stopped" (m2 §11). |
| `safety.max_segment_um` | On a stand that refuses the stop of its XY stage, cut an XY move longer than this into equal segments along the straight line, sent one after the other, so that a stop, a halt or a Ctrl-C leaves the segments after the current one unsent: the move then runs at most one segment further. Each segment but the last must read back within 1 µm of its target before the next is sent, or the move stops with a diagnosis. Accepted only with `xy_stage` in `stop_refused_by`; finite and at least 2 µm (twice the landing tolerance: below it the check could not fire). Omitted (the default): a move is sent whole. It costs one call per segment, and a move that would need more than 200 segments is refused before anything is sent (m2 §11.12, §11.12.8). |
| `safety.max_z_segment_um` | The same for a Z move, with `focus` in `stop_refused_by`. Under an engaged autofocus, it is switched off once, before the first segment, and engaged once, after the last. The same floor and bound (m2 §11.12, §11.12.8). |
| `safety.z_landing_wait_s` | How long a Z move's end read is read again, every 10 ms from the first read, when it lies more than 1 µm from the move's target, until it lies within it. Every Z move's end read beyond 1 µm of its target is a WARNING with both numbers, the last or only segment and a move sent whole included, and the drive's text on the page says it too; with this key set the read is first repeated, an intermediate segment that ends late goes on, one that never lands still stops the move, and a halt or a stop ends the wait. The wait holds the microscope lock. Finite, above 0 and at most 120 seconds. Omitted (the default, and the Ti2-E's until session 9 measures how late its reads arrive): one read, as before (m2 §16). |
| `safety.turn_z_step_um` | The steps a turn from one objective to another was read to make, in µm of Z: a table per objective turned from, each holding the objective turned to as a key and a band `[low, high]` as its value (`[safety.turn_z_step_um."2-Plan Fluor 10x"]`, `"3-Plan Apo LmbdD0.25 40x" = [-47.6, -47.3]`). A turn that lowered Z checks the step it read once still at both ends against the band of its pair: inside it, or within 1 µm of it, the step is used as read; further out, Z is brought back by the step farther from the sample (the lower one with `z_away_from_sample = "decreasing"`), with a WARNING. A pair with no band keeps the step read, and an INFO line says so. Each band is two finite numbers with `low <= high`, within ±500 µm, between two different objectives; the table needs `z_away_from_sample` and `turret_turn_z_um` (a band checks the step of a turn that lowered Z, and with no height no turn lowers it: the profile is refused at load). The labels of the table are compared with the objective turret's when the stand is opened: one WARNING names those the turret does not have, whose turns are never checked against a band. Omitted: no pair has a band (m2 §16, §16.7 D14 and D16). |
| `safety.turret_requires_confirm` | `true` (the default): `ObjectiveTurret.select()` refuses unless the call passes `confirm=True`, because turning the nosepiece can drive an objective into a loaded plate. `false`: it turns without `confirm`, and an INFO line says so whenever a select passes none. Either way, a turn switches the autofocus off first and never engages it again. |
| `safety.turret_turn_z_um` | An absolute Z the focus drive is lowered to before the objective turret turns, when Z lies nearer the sample than it (by `z_away_from_sample`, which it needs). After the turn, once Z is still and the condenser has followed, Z goes back to where it was plus the stand's own step read on this turn, never nearer the sample than the stand alone would have put it. A step above 500 µm, a Z that cannot be read, or a move back that fails leaves Z low and raises `TurnZNotRestoredError`. A Z that cannot be read before the turn refuses it. Finite and inside `z_soft_limits_um`. Omitted: Z is not moved for a turn (m2 §15). |
| `light_source.intensity_property` | The `light_source` device's property that sets how bright, in the device's own units. Used when the device has it and it is writable; otherwise a WARNING, and the hints decide. `""`: the first writable numeric property whose name holds `intensity`, `brightness`, `power`, `level` or `voltage`, one with limits first. With none, the light source has no knob, and `set_intensity_native()` refuses. |
| `channels.group` | The config group whose presets are channels; printable ASCII, no comma, no leading or trailing space. `""`: the core's channel group if its name holds `channel` and none of `camera`, `objective` or `system`, else the one group so named; with several, none (set this key). It may name a group that does not exist yet: the first `capture()` creates it. |
| `channels.exclude` | Device labels that `capture()` never records (a `State` device that is not part of a channel). The objective turret is never recorded, listed or not. |
| `objectives.reference` | The objective every offset is measured from, by its turret label. `""` (the default): no offsets, and every one is unknown. It has no entry of its own: its offset is `(0, 0)` and `0` by definition. Needed as soon as `offsets` has an entry. |
| `objectives.offsets."<label>"` | One objective's `xy_offset_um` (exactly two numbers), `z_offset_um` and `measured`. Each number is finite, not a boolean and within ±1000 µm (XY) or ±500 µm (Z): chosen guards against a unit or a sign slip, not measurements. A value needs a `measured` that is not blank. A key left out is unknown, never `0`. See [`[objectives]`](#objectives-offsets-between-objectives). |
| `condenser.for_objective` / `condenser.measured` | Objective label (as the objective turret names it) -> the condenser position (as the condenser names it) that follows it. A turn of the objective sets that position, after the objective reads back and Z is still, in the same action; an objective left out leaves the condenser where it is, and says so. A mapped position the condenser does not have refuses the turn before anything is sent. No key and no value is blank, and a map needs a `measured` that is not blank. Empty (the default): the condenser never follows, and a turn is what it was before. A map on a stand with no `condenser` role is a WARNING when the stand opens. See [`[condenser]`](#condenser-the-position-that-follows-the-objective). |
| `focus_plane.glass_under_focus_of` / `focus_plane.measured` | Objective label (as the objective turret names it) -> the label of the objective under whose focus its glass plane lies: a lower Z, as the focus drive reads it. `scan` at a key's objective refuses a start Z above the Z `plate-walls` ran at under the value's, before anything moves; at or under it, it runs and says that the plane is not proven to be the glass's. No key and no value is blank, a key is not its own value, and a map needs a `measured` that is not blank. The labels are not checked against the stand: a label that names no objective is never matched, and `scan` says so. Empty (the default): no objective is checked, and `scan` says nothing about it. See [`[focus_plane]`](#focus_plane-which-focus-the-glass-plane-lies-under). |
| `holder.plate_centre_xy_um` / `holder.measured` | The stage XY, in µm, of the centre of a plate's grid of wells when the plate sits in its holder: exactly two numbers, finite, not booleans, each within ±150 000 µm (a stage is not longer: a larger value is a unit mistake). It needs a `measured` that is not blank. Omitted: the stand does not say where its plate lies. An **estimate**, never a registration: see [`[holder]`](#holder-where-the-holder-puts-a-plate). |
| `holder.xy_restarts_at_power_on` | `true` where XY counts from where the stage stands at each power-on (the Zeiss, #1038), so that a position written in a file is wrong after the next one. `plate_centre_xy_um` is then **not used**, and `smc doctor` says so when it is set. The time-lapse recipe asks the operator for one well instead, once a plate. Default `false`. See [XY that restarts](#xy_restarts_at_power_on-a-stand-that-forgets-where-the-plate-is). |
| `holder.back` / `holder.right` / `holder.directions_measured` | The stage directions (`"+X"`, `"-X"`, `"+Y"`, `"-Y"`) towards the back of the stand and towards the operator's right, seen from the front. Both or neither, on different axes, with a `directions_measured` that is not blank. Omitted: the plate page speaks in stage terms. See [`back`, `right`](#back-right-the-sides-of-the-stand). |
| `recipe.measure_objective_shift` | `true` (the default): the recipe's step `shift` (*The shift between* the two objectives) runs `objective-shift` on the first two wells clicked, turning between the two objectives over the loaded plate (its first ask names those turns), and `nis-export` corrects the list by the plate's shift when the positions were found at the map objective. `false`: the step is `not needed`, the first ask does not name those turns, and the list says it is not corrected; the recipe **skips the three steps that only serve the shift** too: the turn to the scan objective, the question of its focus and the check of its kept calibration each end `not needed: the profile's [recipe] measure_objective_shift is false, so nothing is measured at <objective>` (m5 §35 D8, #868). See [`objective-shift`](../docs/plugins/objective-shift.md). |
| `recipe.default` | The recipe the operator's tool offers first on a plate whose run document holds no step yet: its name, `"plate-to-nis"` or `"plate-to-timelapse"` (timelapse D34). Omitted: the first of the tool's list (`plate-to-nis`). A name that matches no recipe of this smc is said in the page's problems and the first one is offered; the operator can still choose the other in the *Recipe* select until the first press of the plate. A smc older than this key refuses the whole profile (its `[recipe]` models forbid a key they do not know, FM-107): remove the line before going back to one. |
| `suggest.<plugin>` | What this stand suggests for that plugin's run, shown by the plate page's next step: see [`[suggest]`](#suggest-what-the-stand-suggests-for-a-run). Allowed on every stand. |

**A capture writes the configuration file.** `Channels.capture(name)` replaces
the preset in the profile's `micromanager.config` file (an atomic text edit:
every other line, comment and line ending is kept), then in the running core.
`nikon-ti2.cfg` is committed, so a capture at the stand edits the repository's
copy; the owner decides whether to commit it.

The new numeric keys (`lock_timeout_s`, `offset_per_um`'s values,
`max_autofocus_offset_jog`, the offset soft limits, `settle_s`,
`settle_tolerance_um`, `max_engage_excursion_um`, `first_lock_max_rise_um`,
and an `offset_law`'s `intercept_um`, `um_per_unit`, `z_range_um` and `below_um`)
refuse a TOML boolean
(`true` would otherwise load as `1.0`) and accept an integer.

Errors name the file, the dotted key and what to change, e.g.
`profiles/x.toml: … safety.max_jog: unknown key in [safety] — fix the
spelling or remove it; allowed keys: max_jog_um, …`.

## `[objectives]`: offsets between objectives

A plate registered with the 4x or the 10x (a wide field, walls easy to see) is
scanned with the 40x. Two objectives do not centre the same feature at the same
stage position (parcentricity), nor focus it at the same Z (parfocality), so the
stage would visit a position that is tens of µm off. This section holds what a
session at the stand measured, and `goto-well` and `scan-plan` move the plate
by it (m3 §18).

- **The sign.** Offsets are from one reference objective, with the same
  point-like feature centred in the frame under each, each after a focus:
  `xy_offset_um(O) = (x_O − x_ref, y_O − y_ref)` in the stage positions
  `smc stage get` reads, and `offset(O) = p_O − p_ref`. A position found with
  objective `A` is the position `+ offset(B) − offset(A)` with objective `B`.
  The shift is a translation, the same for every position on the stage.
- **The magnifier lever at 1.0x.** The offsets are keyed by objective alone and
  measured with the Ti2-E's intermediate-magnification lever at 1.0x (the same
  convention as `camera.pixel_size_um`); whether the lever at 1.5x moves the
  image's centre is not known (FM-103).
- **Z is stored and shown, never applied.** The Ti2-E corrects Z by itself on a
  turn (m2 §13.1, #330), so a Z offset on top would count it twice. `z_offset_um`
  is the focused Z *after* that correction; `smc objective offset` prints it.
- **Unknown moves unshifted and says so.** A label without an entry, a profile
  with no reference and a plate that does not record its objective all give an
  unmeasured offset: `goto-well` and `scan-plan` use the registration's own
  positions, say so in `assumed` and log a WARNING. An unknown offset is never
  taken as zero.
- **Measuring them** is a session's job, and nothing is entered in `nikon-ti2.toml`
  before it has run. The XY offsets are measured **from the plate** by the
  `objective-offsets` tool ([its page](../docs/plugins/objective-offsets.md), m3 §20):
  the plate registered with `plate-walls`, the turret turned to each other objective
  with your confirmation, the registered wells found again under it. `smc objective
  offset --from-run-doc run.json --session "session 3 (#NNN)"` shows what that would
  write, and `--write` writes it. The **hand procedure** (m2 §13.6) is a point (not a
  wall) seen with every objective, centred under each, XY and Z read, the 10x again to
  bound its own repeatability, twice, at two places. It is the only way to measure Z,
  which the tool does not, and the cross-check of the tool's XY once, at the stand.
- **What `--write` writes.** One block in the profile's file, between two marker lines
  (`# >>> [objectives], written by smc objective offset --write` and `# <<< …`), appended
  when there is none and replaced in place when there is one. No line outside it is
  touched, CRLF line ends are kept, and an `[objectives]` table outside the block, or a
  damaged block, is refused: delete the hand-written table first. An entry the run
  measured is replaced, not merged, and a `z_offset_um` it held is dropped and said so.
  Edit the values in the block only if no write follows.

`smc objective offset` prints one line per turret label with its offset and
when it was measured, `unknown` for what was not, and a line for every label of
the profile that no turret position carries. With `--from-run-doc` it opens no
stand and prints what the run measured would put into the profile; `--write`
writes it.

## `[condenser]`: the position that follows the objective

The Ti2-E's condenser module is turned by hand at every objective change: Ph1 for the
10x, N2 (dry DIC) for the 40x (session 6, #620 F13). A turn from smc that left it would
put the 40x under a Ph1 annulus, and every frame would change. This optional table names
the position for each objective (m2 §14):

```toml
[condenser]
for_objective = { "2-Plan Fluor 10x" = "2-Ph1", "3-Plan Apo LmbdD0.25 40x" = "7-N2" }
measured = "2026-11-24, session 6 (#620, F13): the owner at the stand; the labels as read in session 0 (#126)"
```

- **Every turn sets it**: `smc objective set`, the page, `scan`, `objective-offsets`, a
  notebook. After the objective reads back and Z is still, in the same action, so nothing
  comes between. The condenser follows the objective that is read back: a turret that did
  not reach its label leaves the condenser where it is, and a WARNING says so. A turn to
  the objective already in place still sets its condenser.
- **A typo refuses the turn.** A mapped position the condenser does not have is refused
  before anything is sent, the objective included. An objective label the turret does not
  have is never reached, so it does nothing; `smc condenser list` names both kinds.
- **Its own turn needs no `--confirm`**: the condenser's turret turns inside its housing,
  above the plate, and moves no Z. `smc condenser set` turns it, and says when the profile
  names another position for the objective in place; the next turn of the objective sets
  that one again.
- **A channel never sets it**: the condenser is the objective's. The lab's `BF` preset in
  `nikon-ti2.cfg` still sets `CondenserTurret` to `7-N2` until #633 rebuilds it.
- `nikon-ti2` maps the 10x and the 40x; the 4x's position is not known and is left out.
  `demo-sample` maps the demo's 10x and 40x to its demo condenser ([`[sample]`](#sample-the-synthetic-plate-of-demo-sample)
  `condenser`); `demo` and `nikon-tie` have none.

## `[focus_plane]`: which focus the glass plane lies under

At the Ti2-E (session 7, #737 F16) the operator focused the 40x by eye on a plane 47 µm
above the cells on the glass, and the 40x scan, its route and its NIS-Elements list were
all taken there. Every 40x plane of cells or beads seen at that stand lay *under* the
10x's focus (by 23 to 130 µm); the one wrong plane lay above it. This optional table
says, for an objective, under which objective's focus its glass plane lies (m3 §29):

```toml
[focus_plane]
glass_under_focus_of = { "3-Plan Apo LmbdD0.25 40x" = "2-Plan Fluor 10x" }
measured = "2026-12-01, session 7 (#737, F16), and the demo of 2026-12-02; sessions 5 (#550) and 6 (#620) agree"
```

- **The sign only.** The difference ran from 23 to 130 µm between visits and from well to
  well, so no distance is written here (FM-207); only the sign held at every visit.
- **What reads it.** `plate-walls` records the Z it ran at under its objective, and `scan`,
  at an objective the table names, refuses a start Z above that Z before anything moves
  (`check_start_plane`; `docs/plugins/scan.md`). The layer applies no Z offset: the Z is
  compared with, never moved to.
- **A typo is never matched.** The labels are not checked against the stand, as
  `[condenser]`'s are not; `scan` says when the plate it reads was registered under another
  objective than the table names.
- `nikon-ti2` names the 40x under the 10x; the 4x is left out, since nothing is known
  about it. `demo`, `demo-sample`, `nikon-tie` and `zeiss-axio-observer` name none.

## `[holder]`: where the holder puts a plate

A plate seated in its holder hardly moves, so the stage's XY already says roughly where
one is on the plate before any registration. This optional table gives the plate page
that one point, and the page draws its map from it, labelled *estimated* (m5 §15):

```toml
[holder]
plate_centre_xy_um = [400.0, -325.0]   # stage XY of the centre of a plate's grid of wells
measured = "2026-11-10, sessions 2 and 3 (#334, #405): the Greiner 24-well's centre was (543, -313) and (258, -336) um; their mean to 5 um"
```

- **One point for every plate the holder takes.** The point is the centre of the plate's
  *grid of wells*, and an SBS plate's grid is centred on its footprint (the standard says
  so; it is measured for the Greiner 24-well only). The same point therefore serves a
  96-well and a 24-well plate, and a plate turned 180° lands on itself, so the point does
  not say which way round the plate lies. A plate of another footprint (a slide, a dish)
  is not an SBS plate: the map still says *estimated* and claims nothing more.
- **Estimated, never a registration.** The page reads it to draw the map and to label the
  well under the cross. It fills no slot of the run document and feeds no tool: a scan
  still needs a registered plate. Only a deliberate drive acts on it: `goto-well` with
  `plate=` (and a drive click on the page's estimated map) goes to a well's centre where
  it puts the plate, and its record says that the target was estimated
  ([`goto-well`](../docs/plugins/plate-registration.md#before-registration-the-holders-estimate)).
  Writing it from a registration is not done yet.
- **How to measure it.** Register a plate with its four corner wells measured (for example
  with `plate-walls`), take the mean of those four registered centres, and enter it to a few
  µm: the stage XY of the plate's grid centre. Put the plate back and measure it again before
  trusting it: a plate taken off and put back moved by 285 µm in X on the Ti2-E, so the value
  is good to a few hundred µm at best.
- **`measured` is required** with the value, as an objective's offset needs it: the date,
  the session and how it was measured. A value nobody can trace is a guess.
- **Unset, the map says so.** `demo` and `nikon-tie` have no `[holder]`: their map is
  *unplaced*, with A1 drawn at stage (0, 0), and says that the stand does not say where its
  plate lies. `demo-sample` sets `[0.0, 0.0]` by construction, since its sample's plate is
  centred on the stage origin; were `[sample]` to set `a1_center_xy_um`, that value would be
  wrong and the map would still say *estimated*.

### `xy_restarts_at_power_on`: a stand that forgets where the plate is

`true` says that XY counts from where the stage stands at each power-on, as the Zeiss's does
(#1038): the same plate, not touched, reads other positions the next day, and nothing in a file
says so. What follows from it (design: `docs/design/timelapse.md` §4.5):

- `plate_centre_xy_um` is not used, by any tool. A profile that holds both loads, and `smc doctor`
  says `[holder] plate_centre_xy_um is not used: this stand's XY restarts at each power-on`.
- The time-lapse recipe asks the operator to bring one well under the objective, once a plate, and
  keeps the plate's place in memory until the stand is disconnected
  ([the tool](../docs/ui/tool.md#at-a-stand-that-forgets-where-the-plate-is)).
- A registration made before the stand was connected is refused on the page, and a WARNING at a
  console.

### `back`, `right`: the sides of the stand

Which way the stage moves towards the back of the stand, and towards the operator's
right, seen by the operator standing at the front (m5 §16 D1). The plate page names the
corner A1 is at in these words ("A1 at the back left", "A1 at the front right"), draws
the map as the operator faces the plate (the top of the map is the back, its right is the
operator's right) and labels its sides "back of the stand", "front of the stand",
"operator's left" and "operator's right":

```toml
[holder]
back = "-Y"
right = "-X"
directions_measured = "2026-11-17, session 5 (#198, #540), at the stand: the joystick moved the field towards row A at -Y and towards column 6 at -X; ..."
```

- **Each is a stage direction**: `"+X"`, `"-X"`, `"+Y"` or `"-Y"`, the way
  `XYStage.position_um()` counts. **Both or neither**, and **on different axes**: one
  alone, or two on one axis, is refused at load.
- **A mirrored pair is accepted.** The stage's axes may be left-handed seen from above;
  the words then still say where A1 really is, which is the point.
- **`directions_measured` is required** with them: when and how they were seen at the
  stand, or that they are inferred and from what.
- **Unset**, the page speaks in stage terms ("Not turned: A1 at stage -X +Y"), draws no
  side labels, keeps the stage's axes for its map (X right, Y up), and says under its
  *Plate lies* choice that the stand does not say which side is the back. **Set on the
  usual axes** (the back on Y and the right on X), the map is drawn as you face the stand,
  its axes run backwards where the stand needs it, and the page starts on the pose with A1
  at the back left (m5 §26): on a back on `-Y` and a right on `-X` that is the plate turned
  180° in the stage's terms, which the choice no longer says. With the back on X and the
  right on Y the map keeps the stage's axes and says so. `nikon-ti2` sets `-Y` and `-X`,
  **measured** at the stand in session 5 (#540; session 3 had inferred `+Y` and `+X` from a
  plate it took for one with A1 at the front right, and was wrong), so its map is the
  stage's drawing turned by 180° and a plate with A1 at the back left is its first choice;
  `demo-sample` sets `+Y` and `+X`, by construction (its map's +Y is up and +X right, the
  stage's own drawing); `demo` and `nikon-tie` neither.

## What a recipe needs of a profile

A recipe declares what it needs of a stand (`Recipe.needs`, m5 §35), and the operator's tool and
`smc recipes check <recipe> --profile <name>` say what a stand lacks **before the first step**.
Three needs are read in this file, so they are known with the stand closed; the fourth is read on
the stand once it is open.

| Need | Where it is set | `plate-to-nis` | `plate-to-timelapse` |
| --- | --- | --- | --- |
| a map objective | `[recipe] map_objective` | yes | yes |
| a scan objective | `[recipe] scan_objective` | yes | no (it scans nothing at the scan objective) |
| the holder's centre | `[holder] plate_centre_xy_um` (with its `measured`) | yes | yes, or `[holder] xy_restarts_at_power_on = true`: it then asks the operator for one well |
| an autofocus that holds focus | the stand's autofocus (`Autofocus.can_engage()`): not a profile key | yes | yes (it shares the map's steps) |

A profile that lacks one of the first three is refused before the stand is opened; a stand whose
autofocus focuses one shot at a time (Definite Focus 2) is refused once it is open, and the
stand is left open. Not declared: the turret's labels (said once the stand is connected), the
kept camera calibrations (made on the bench while the service runs) and `[suggest.*]` (the
plugins run at their defaults without them). Of the shipped profiles, as `smc recipes check
plate-to-nis -p <name> --no-stand` reads them: `demo-sample`, `demo-zeiss` and `nikon-ti2` lack
nothing in the file; `demo` and `nikon-tie` name none of the three keys; `zeiss-observer7` and
`demo-zeiss-rough` have no centre that may be used (their XY restarts at each power-on, #1038), and
`plate-to-timelapse` runs there all the same (#1153). Once the stand is open,
`demo-zeiss` and the Zeiss lack the autofocus, until #1067 gives them a recipe of their own.

## Shipped profiles

| Profile | Stand | Configuration | State |
| --- | --- | --- | --- |
| `demo` | Micro-Manager's demo devices | the one shipped with the adapters | the regression bed of every test |
| `demo-sample` | The demo devices, with a camera that images a synthetic 96-well plate | the one shipped with the adapters | for trying the plate tools without a microscope; the pixels are drawn, see [`[sample]`](#sample-the-synthetic-plate-of-demo-sample) |
| `demo-sample-rough` | `demo-sample`'s plate, on `FakeCore`'s copy of the demo devices with the Ti2-E's measured misbehaviours turned on at once (a Z move that unlocks the autofocus, a Z that lands off, a stale read, a STOP that is refused, a 40x sharp only near the plane, an offset constant that changes with the plate, a first lock that does not come, ...) | none: `FakeCore` opens no adapter | for walking a tool or the whole `plate-to-nis` recipe on a stand that is not polite, with no microscope; the misbehaviours are measured at the Ti2-E, the stand is not, see [`[rough]`](#rough-the-misbehaviours-of-a-measured-stand-on-a-demo-stand) |
| `demo-zeiss` | The Zeiss's Python devices (MTB, Definite Focus 2, Colibri) over a fake MTB, with the demo camera imaging a synthetic 24-well plate | `demo-zeiss.cfg`, the ten `#py` devices of `zeiss-observer7.cfg` | for trying a tool on a Zeiss-shaped stand, a one-shot autofocus and a one-LED light source, with no Zeiss software; the optics are not the Zeiss's and its pixel sizes are assumed, see [`[fake_mtb]`](#fake_mtb-the-fake-mtb-under-the-zeiss-devices) |
| `demo-zeiss-rough` | `demo-zeiss`'s stand with the Zeiss's four measured behaviours on at once (rows toward +Y, an XY origin that restarted at the last power-on, a login that hangs every second open, a Z in a frame of its own) | `demo-zeiss.cfg`, as `demo-zeiss` | for walking a tool or the Zeiss recipe on a stand that is not polite, with no Zeiss software; the behaviours are measured at the stand, the stand is not, see [`[rough]`](#rough-the-misbehaviours-of-a-measured-stand-on-a-demo-stand) |
| `replay-2026-12-01` | The demo devices, with a camera that serves session 7's plate 1 as it was recorded | the one shipped with the adapters | for walking the page with no microscope; the frames are recorded, not imaged, and only a checkout that holds `local/scans/2026-12-01/` opens it, see [`[replay]`](#replay-a-recorded-runs-frames-on-the-demo-stand) |
| `replay-zeiss-2026-12-10` | The demo devices, with a camera that serves the 64 brightfield frames of Zeiss session 2's grid of well B4 (Fluar 5x/0.25 M27) | the one shipped with the adapters | for walking the page and a scan of B4 with no microscope; the recording is a survey, not a run, and private (`local/surveys/zeiss-observer7/session2/well1/`, 176 MB, not in git), and the camera (2.127 µm per pixel, -177.6 deg, mirrored) is **typed** from the stand's calibration and a refit on the grid's own overlaps (#1040), see [`[replay]`](#replay-a-recorded-runs-frames-on-the-demo-stand) |
| `nikon-ti2` | Nikon Ti2-E, Prime 95B on PVCAM | `nikon-ti2.cfg` | measured in session 0 (#126), with the owner's limits |
| `nikon-tie` | Nikon Ti-E | `nikon-tie.cfg` | **assumed**: written from the adapter's fixed device list, never loaded on the stand |

A test loads every `*.toml` in this folder. A key a profile leaves out is
unknown, not defaulted silently: `nikon-ti2` has no pixel size, no autofocus
offset factor and no autofocus soft limit until a session at the stand
measures them. Each value in `nikon-ti2.toml` says in a comment whether it
was measured, set by the owner or chosen; `max_z_jog_um` is chosen, not
measured, and the owner revises it when the PFS session (#16) has run.

## `[sample]`: the synthetic plate of `demo-sample`

An optional table, on the demo stand only: `Microscope.open` (so `smc run`, `smc ui
plate` and a notebook) then replaces the demo camera's pixels with a rendering of a
synthetic well plate at the stage's position, so the plate tools can be tried without a
microscope (`smc.testing.sample_stand`; design in `docs/design/m1-hardware-layer.md` §8).
Every key has a default, so `[sample]` alone is a 96-well plate centred on the stage
origin; `profiles/demo-sample.toml` writes each one out.

| Key | Default | Meaning |
| --- | --- | --- |
| `plate` | `"96-well"` | A `useq` plate name ending in `-well` (`6-well`, `24-well`, `384-well`, ...). |
| `a1_center_xy_um` | omitted | Where well A1's centre is on the stage, in µm, within ±1e6. Omitted: the plate centred on the stage origin, (−49 500, 31 500) for 96 wells, so a frame at the origin is plastic. |
| `rotation_deg` | `0.0` | The plate's rotation about A1, in [−45, 45]. |
| `camera_rotation_deg`, `mirrored` | `0.0`, `false` | How the camera sits on the stage: its rotation in [−180, 180], and whether the image is flipped left to right. |
| `cells_per_well` | `40` | The mean over the plate's columns, 0 to 500: the first column holds half of it and the last one and a half times, so density and route have something to tell apart. |
| `doublet_fraction` | `0.3` | The share of cells that are two spots side by side, in [0, 1]. |
| `cell_radius_um` | `5.0` | The radius of a cell's spot, in [1e-6, 50] µm. |
| `cell_intensity` | `3000.0` | The counts a cell adds to the background at its centre, finite, `abs` at most 30 000; negative draws it dark, as the 10x survey's detector reads the cells (m5 §34 D14). `demo-sample` leaves it out (bright cells). |
| `seed` | `0` | The same seed gives the same cells, texture and noise. |
| `objective_shift_um` | `{}` | Turret label → `[x, y]` µm, each within ±1000: under that objective a feature is centred at its stage position plus this, the offsets of `[objectives]` (m2 §13.2) from an objective whose shift is zero. A label with no entry has none. Empty: the camera reads no turret. It lets `objective-offsets` recover a declared shift on the demo (m3 §20.8). |
| `well_plane_um` | `{}` | Well → the Z of its cells, µm, finite and within ±200: frames in that well are rendered at `z − plane`, so its cells are sharp at their own Z; a well not named is at 0. The wells are the plate's (`B03` is `B3`; one not on the plate, or named twice, is refused). Empty: one flat plane at z = 0, as m1 §9 says. `demo-sample` names it commented (m5 §30.13 D66). |
| `depth_of_field_um` | `{}` | Turret label → the depth of field of that objective, µm, finite, above 0 and at most 1000: a frame under it is blurred by 2 px at that distance from the well's plane (the `z − plane` of `well_plane_um`) and by 1 px more for each `depth / 2` µm beyond, up to the largest blur the renderer draws. An objective with no entry blurs 1 px per 10 µm, which is the sample's own and the one every `demo-sample` frame has always had; the 40x of a real stand is sharp over a few µm, so that its frames are blurred where the 10x's are not. A label that is blank, a text or a TOML boolean is refused. Empty: every objective blurs 1 px per 10 µm, and the camera reads the turret on no account of this key. `demo-sample` leaves it out; `demo-sample-rough`'s catalogue sets the 40x's (`forty-sharp-near-plane`, below). |
| `lock_follows_offset` | `false` | The autofocus's lock holds Z at its offset divided by the objective's `[autofocus] offset_per_um`, as PFS holds the plate's bottom (`SampleLock`, D67): engaged, an offset changed while locked, a locked `focus_by_um` and a relock each put Z there. No factor for the objective in place: Z is left where it is, with a WARNING. True with no `offset_per_um` is refused. A simulation of the lock, not of PFS's search. |
| `condenser` | `[]` | The labels of a demo condenser, in position order: `DemoCamera`'s `DStateDevice`, loaded as `Condenser` before the roles are resolved, so it fills the `condenser` role (m2 §14.7). `demo-sample` gives it the Ti2-E's seven labels and maps its two objectives under [`[condenser]`](#condenser-the-position-that-follows-the-objective). No label is blank and none is given twice. Empty: none. |

A `[sample]` is refused with a `micromanager.config` other than `""` (synthetic frames
over a real stage would look like a working stand) unless the profile has a
[`[fake_mtb]`](#fake_mtb-the-fake-mtb-under-the-zeiss-devices), with a plate that is not
a `useq` well plate, with a number that is out of its bounds or is a TOML boolean, and
when `cells_per_well` times the plate's wells is above 50 000. `smc doctor -p demo-sample`
says what the sample is and what it is not; `Profile.demo()` and `demo.toml` have none.

## `[rough]`: the misbehaviours of a measured stand on a demo stand

Two stands have a catalogue (`like`): the Ti2-E on `demo-sample` (this section, up to
[the Zeiss's four](#the-zeiss-observer7-catalogue-and-demo-zeiss-rough)), and the Zeiss on
`demo-zeiss`.

An optional table, on a stand with a `[sample]` and no other source of frames:
`Microscope.open` then builds `FakeCore`'s copy of the demo devices (no adapter is
loaded) and switches on, all at once, the misbehaviours the Ti2-E showed at the stand and
that `FakeCore` already has a knob for, so that a tool, `/ui-check` and the whole
`plate-to-nis` recipe meet them before a visit does (`smc.testing.rough_stand`; design in
`docs/design/m1-hardware-layer.md` §8, "The rough demo-sample stand";
`profiles/demo-sample-rough.toml`). It models nothing new: a faithful simulated Ti2-E was
rejected (#912). What it shows beyond the first eight misbehaviours (#1066) is a 40x that
is sharp only near the plane, an offset constant that changes with the plate and a first
lock that does not come (#1070).

| Key | Default | Meaning |
| --- | --- | --- |
| `like` | required | The stand whose misbehaviours are on: `"nikon-ti2"` or `"zeiss-observer7"`. |
| `off` | `[]` | Misbehaviours of that catalogue to leave off, by name, none twice: for a walk that wants one of them out of the way. A name that is no entry of the catalogue is refused when the stand opens, with the names listed, so that a misspelling never leaves an entry on that a person thought off. Empty: every entry is on (all eleven of the Ti2-E's, all four of the Zeiss's). |
| `plate` | `1` | Which of the catalogue's plates is on the stage, counting from 1, a whole number and no TOML boolean: the Ti2-E's offset law has one constant per plate (`offset-constant-per-plate`), and the catalogue knows two, the two extremes of the four plates of #1047: plate 1 is 2026-12-15 C3 (−66 µm) and plate 2 is 2026-12-10 B3 (+57 µm). A number beyond the catalogue's is refused when the stand opens, with the plates listed. The plate is per open: two plates are two opens (a second walk takes a copy of the profile with `plate = 2`), and `smc doctor` names the one on the stage. The Zeiss's catalogue has no plates: `plate = 2` is refused there. |

The eleven misbehaviours of `nikon-ti2`, each with the session and issue that measured it
(`smc doctor -p demo-sample-rough` prints each one with its source, and what in it is
assumed):

| Name | What the stand does |
| --- | --- |
| `z-move-unlocks` | A Z move switches the autofocus (PFS) off (FM-12, session 2, #330). |
| `z-lands-off` | One Z move in 8 ends with two reads 8.0 µm off its target, then the target (session 8, #838; session 10, #1044). The 1 in 8 and the two reads are assumed. |
| `z-read-stale` | One Z move in 31 first reads the plane before it (session 6, #622). The 1 in 31 is assumed, so that a walk of 32 Z moves meets it once. |
| `turn-reads-500` | A turn to the 10x or the 40x returns with Z reading 500.0 µm once, then the Z it had (sessions 2 and 3, FM-188). Z itself does not move. |
| `turn-sets-offset` | A turn to the 10x sets the autofocus offset to 9370, a turn to the 40x to 17794 (session 3, #405, #407). |
| `offset-whole-units` | The autofocus offset holds whole units: 7927.5 reads back 7927 (session 1, #207, FM-119). |
| `stop-refused` | `stop()` of the XY stage and of Z raises `Unsupported device command (11)` (session 1, #208). |
| `property-read-stale` | The first read of the camera's `Exposure` after a write gives the value before it (session 2, FM-188; the demo has no lamp, so the exposure stands in). |
| `forty-sharp-near-plane` | A frame under the 40x is blurred by 2 px 3 µm from the well's plane and more beyond, so it is sharp only within a few µm of it and the operator focuses by eye: it sets the sample's [`depth_of_field_um`](#sample-the-synthetic-plate-of-demo-sample) for the 40x (session 10, #1049 F11, F15, #1046). The 3 µm is chosen, never measured. |
| `offset-constant-per-plate` | The lock drives Z by a law of the autofocus offset whose constant is the kept one moved by the plate on the stage (`[rough] plate`): the layer's first lock is two locks, a probe under the focus and a second from the constant that probe reads, and it ends about 10 µm under the focus on either plate (#1047: the constant moved by −66 to +57 µm between four plates of the same objective). The law is the Ti2-E's moved into the demo's Z by −4200 µm, by construction, and the two plates are the extremes of the four reads. |
| `lock-refused-once` | The first switch-on of the autofocus from off never reads locked and is switched off after `lock_timeout_s`, with Z where it was; the next one locks (session 10, #1045 F19). That it is the first one is assumed. |

With `like = "nikon-ti2"` the table is refused with a `micromanager.config` other than `""`,
with a `[fake_mtb]` or a `[replay]`, and without a `[sample]`. `demo-sample-rough` copies `demo-sample` and gives
the Ti2-E's limits that a rough stand needs: `stop_refused_by`, `max_segment_um`,
`max_z_segment_um`, `max_autofocus_offset_jog`, `autofocus_offset_soft_limits`,
`max_engage_excursion_um`, `first_lock_max_rise_um` and `z_away_from_sample` under
`[safety]`, `offset_unit`, `engage_drives_z_to_offset`, `lock_timeout_s` (2 s, chosen, not the
Ti2-E's), `offset_per_um` and `[autofocus.offset_law]` under `[autofocus]` (the law's
declarations, without which the layer would seed no first lock and the law would be a knob
that nothing reads), so that the layer's guards meet what they meet at the Ti2-E. The
camera's pixel size follows the turret as the demo's does (0.25, 1.0 and 0.5 µm at the 40x,
10x and 20x), and its XY takes time to travel as the demo's does (10 mm/s, the XY stage's
`Velocity` property; `FakeCore.make_xy_travel`), so that a STOP can catch a scan in a move:
neither is an entry of the catalogue, so `[rough] off` cannot name them. The stand is a
simulation of the misbehaviours, not of the microscope: a turn
that lands Z 47.5 µm under (#988), wells at their own planes (#926) and a 40x focus 12 µm
from the 10x's (#1049) are not faked yet, and `smc doctor` says so.

### The `zeiss-observer7` catalogue and `demo-zeiss-rough`

`like = "zeiss-observer7"` goes with a `[fake_mtb]` and a `[sample]` and is refused without
either, and beside a `[replay]`: `Microscope.open` builds the Zeiss's own Python devices
over a fake MTB, as `demo-zeiss` does, and switches the stand's behaviours on in that
session (`profiles/demo-zeiss-rough.toml`; design in `docs/design/m1-hardware-layer.md` §8,
"The rough demo-zeiss stand"). The catalogue has four entries and no plates.

| Name | What the stand does |
| --- | --- |
| `rows-toward-plus-y` | The plate's rows run toward +Y: A1 is at -Y of the plate's centre (`[holder] back = "-Y"`, `right = "+X"`), as the stand's do (session 3, #1036 F9, #1037). A key of the profile's file. |
| `xy-restarts-at-power-on` | XY restarted at the stand's last power-on, so the plate lies (+8688.8, -4152.5) µm from where the holder's centre says: `[sample] a1_center_xy_um` is the centred A1 of the mirrored 24-well plate moved by that shift (session 3, #1036 F8, #1038), and `[holder] xy_restarts_at_power_on = true` says that the centre written is not used (#1153). The shift's source, and that the holder's centre was written before the power-on, are assumed. Two keys of the profile's file. |
| `login-hangs` | The login of every second open of a process waits for ever, as a server stuck in an earlier client's logout does: the open gives up after 60 s with `MTB STUCK` and the recovery block (2 hangs in 70 connections, sessions 2 and 3, #967, #1039). Every second open is assumed: a page that connects, disconnects and connects meets it once, and a command line, which opens once, never does. A knob of the fake MTB. |
| `z-frame-in-doubt` | Z is in a frame of its own: an absolute Z move is refused ("the frame of Z is in doubt") until smc is started again after an objective turn made with nothing on the stage (sessions 2 and 3, #968). That the stand starts so at every open is assumed. A knob of the fake MTB. |

`off` cannot name the two that are keys of the profile's file: the page reads its own
profile's `[holder]` and `[sample]`, so `off` would switch them off for the facade and leave
them on for the page. Naming one in `off` is refused when the stand opens, with the keys to
remove from the file (a walk that wants the rows or the shift out of the way takes a copy of
the profile without those keys). `smc doctor -p demo-zeiss-rough` reads the profile: an entry
whose keys are not in it prints as off, with the keys it looks for. The last line it prints
says what is not faked yet: the first XY read of (5.1, 26.8) µm and the cause of the restart
(#1038), the cause of the hang and the logout that hangs (#967, #1039), and the absolute frame
the next process reads after the first turn (#968).

`demo-zeiss-rough` copies `demo-zeiss` and adds the `[rough]` table, a `[holder] measured`
that is the centre as it was written down before the stand's last power-on, and the shifted
`[sample] a1_center_xy_um` (`[-38811.2, -32652.5]`). The stand is a simulation of the behaviours, not of the Zeiss: the
shift, the hang rate and the in-doubt start are assumed, and nothing here replaces a visit.

## `[fake_mtb]`: the fake MTB under the Zeiss devices

An optional table, on a stand whose `micromanager.config` is a `.cfg` with Python devices:
`Microscope.open` then enters `smc.testing`'s `FakeMTB` as the process's MTB session before
the `.cfg` loads, and `close()` leaves it, so the Zeiss's own devices (`MTBFocus`,
`MTBDefiniteFocus`, `MTBColibri`, ...) run over a fake with no Zeiss software
(`profiles/demo-zeiss.toml`; design in `docs/design/m1-hardware-layer.md` §8). Its one key,
`focus_um` (default `1000.0`, the fake's own start), is where the fake's focus axis starts, a
finite number inside its travel of ±14 000 µm; `demo-zeiss` sets `0.0`, the sample's plane.
The table is refused with the demo configuration, which has no Python device, and with a
`[zeiss]` `mtb_api_dll` or `mtb_runtime_config`, which would show the fake as that stand.
`smc doctor` says the MTB is the fake. One MTB session exists per process: a second open of
a `[fake_mtb]` stand while one is open is refused with a message that names the open stand,
and so is the open of a profile that names an MTB (a `[zeiss]` `mtb_api_dll` or
`mtb_runtime_config`, or a `.cfg` with the Zeiss's Python devices) while a `[fake_mtb]` stand
is open: its devices would log in to the fake. Close the stand (Disconnect) first, or use
another process.

## `[replay]`: a recorded run's frames on the demo stand

An optional table, on the demo stand only, and never with a `[sample]`: `Microscope.open`
(so `smc run`, `smc ui plate` and a notebook) then replaces the demo camera's pixels with
the frames of the scans that recorded run documents hold, at the stage positions they were
taken at, so that the page, `scan`, `cells` or a selection algorithm runs on real frames
with no microscope (`smc.testing.replay_stand`; design in
`docs/design/m1-hardware-layer.md` §8). The demo turret takes the recorded objectives'
labels, the first one in place; nothing else of a scan is replayed (the frames of
`plate-walls`, `camera-calibration` and the cell-focus sweeps are not).

A recording that is not a run document is a **survey**: a probe's folder of TIFFs and its
`index.json` (a JSON list, one record per field: `file`, `target_um`, `xy_um`, `z_um`,
`objective`, ...). It is a second kind of source, `[[replay.surveys]]`, beside `runs` or
instead of them (`profiles/replay-zeiss-2026-12-10.toml`). Its frames carry no camera, so the
profile types it, with a `measured` line that says where the numbers come from, and `smc
doctor` says the camera is typed and not measured from the frames.

| Key | Default | Meaning |
| --- | --- | --- |
| `runs` | `[]` | The run documents whose `scan` frames are replayed, as typed: a relative path follows this file, `~` expands. None empty; at least one run or one survey is required. They are read where they lie and never copied; the paths are checked when the stand opens, not when the profile loads, so the profile loads (and is listed) on a machine that does not hold the recording. |
| `surveys` | `[]` | An array of tables, `[[replay.surveys]]`, one per survey; its keys are below. Read where it lies, like a run, and each frame's pixels when a snap asks for them. |
| `match_um` | `1.0` | In (0, 100]. A position this close to a recorded frame's gets that frame as recorded. Farther, the frame is cut from the recorded ones in whole pixels, and refused where any pixel was not recorded. |
| `z_origin_um` | omitted | The recording's stage Z that the demo's Z calls 0 (the demo's Z stops at ±300 µm), finite within ±1e6. Omitted: the median recorded Z, so the stand opens in focus. |
| `z_tolerance_um` | `10.0` | In [0, 1000]. This close to a frame's recorded Z the frame is served sharp; beyond it, blurred by the synthetic sample's rule (labelled *assumed*). |

A `[replay]` is refused with a `micromanager.config` other than `""` (recorded frames over a
real stage would look like a working stand), with a `[sample]` (both replace the camera's
pixels), and with a number out of its bounds or a TOML boolean. The `[camera] pixel_size_um`
of a recorded objective must be the recording's to 0.1 %; an absent entry is unknown. Two
scans of one objective must share a frame shape and a camera matrix. `smc doctor -p
replay-2026-12-01` says what the frames are and what they are not.

Each `[[replay.surveys]]` table has these keys, and no other:

| Key | Default | Meaning |
| --- | --- | --- |
| `index` | required | The probe's `index.json`, a file and not its folder, as typed: a relative path follows this file, `~` expands. Not blank. Checked when the stand opens: a missing file, a record without its file, a position or an objective, two objectives in one index, or a TIFF the index names and the folder lacks refuses the open, naming the index as typed. |
| `well` | required | The well the grid lies over, as the replay's refusals name it (`b4` is read as `B4`). Not blank. |
| `pixel_size_um` | required | In (0, 100], µm per pixel. A survey's frames carry no camera, so this is typed; it must be the `[camera]` entry of the survey's objective to 0.1 %. A TOML boolean or a number that is not finite is refused. |
| `camera_rotation_deg` | `0.0` | In [−180, 180]: `camera-calibration`'s convention, `ps * R(rotation) * diag(-1 if mirrored else 1, -1)` (m3 §3.1), so that the calibration run on the replay reads these three numbers back. |
| `mirrored` | `false` | A TOML boolean; a number is refused. |
| `measured` | required | One line, not blank: where the three numbers come from. The doctor prints it. |

A survey and a run that hold one objective must share a frame shape and a camera matrix,
like two runs. A field on a recorded position gets the file's pixels as they are; a field
between frames is a composite, with the seams of frames that were not blended (brightness
steps and a misfit of up to about 25 pixels on the Zeiss's grid), and a field in a part
that was not recorded is refused, naming the well and the objective. The camera numbers of
`replay-zeiss-2026-12-10` are typed, from two measures that agree to 0.01 %: Zeiss session 3's
`camera-calibration` at the stand (#1036) and a refit on the overlaps of the grid's own 64 frames
(#1040). Its first typing, session 2's 2.066 from one pair of fields on one larva, was 3 % low:
a camera typed from a hand measure is checked against the overlaps of neighbouring fields.

## `[suggest]`: what the stand suggests for a run

An optional table on any stand, one entry per plugin, that the plate page's **Next
step** reads (`docs/design/m5-web-ui.md` §8.1). Stand-specific knowledge belongs in the
profile and not in a plugin: which values make a tool useful on this stand, and why.

```toml
[suggest.scan-plan]
params = ["coverage=0.4"]
why = "a scan covers 40 % of each well, so that a few wells take seconds on the demo stage"
```

| Key | Meaning |
| --- | --- |
| `params` | At least one `key=value` item, written as `smc run --param` takes it: the suggestion **is** the command's call. A key has no space and is given once. The profile checks the shape only. |
| `why` | One non-empty line, with no newline: the page prints it beside the values. |

The table's keys are plugin names. That such a plugin exists and takes those keys is
checked by the page when it is built: a wrong entry is a line under the page's problems
and is ignored. A value is not checked there either; a value its plugin refuses is that
run's own `ParamsError`. Only `demo-sample` has entries today (`coverage=0.4` for
`scan-plan`, `detector=blobs` for `cells`); what a real stand suggests is the owner's
call after a session there.

The recipe from the plate to the NIS list runs its tools with these values first, then
the preset's, then its own (m5 §28.3). It sets no `focus_range_um` for its 40× `map` scan,
so the scan's default (10 µm) holds: `[suggest.scan] params = ["focus_range_um=..."]`
widens how far each well's anchor looks from the operator's, for a stand whose wells'
anchors are found farther apart (m5 §28.8, m3 §21.12 D23).

## Presets: the assay's choices

A **preset** is a TOML file in a `presets/` folder: the choices an assay repeats, which
the plate page loads and saves by name and `smc run --preset` applies
([plate page](../docs/ui/plate-page.md#presets), [commands](../docs/plugins/README.md#presets-smc-run---preset-and-smc-presets)).
It is not a profile: it has no device and no limit, and moves nothing.

```toml
stand = "demo-sample"        # the profile's microscope.name where it was saved; another stand is a note
plate = "96-well"            # a useq plate key
wells = "B2,B11"             # what scan-plan's wells takes (A1:D6, C*, B2,B11)
saved_utc = 2026-11-03 10:00:00+00:00   # written by the page

[params]                     # per plugin, the smc run --param pairs
scan-plan = ["coverage=0.4"]
cells = ["detector=blobs"]
```

Every key may be left out, and an unknown key is refused as in a profile. `stand`,
`plate` and `wells` are one non-blank line. Each list under `[params]` has the shape of a
`[suggest]`'s `params` (`key=value`, a key given once, no space in a key) and may be
empty. `wells`, `plate`, `refs` and `walls` are not kept under `params`: the first two are
the preset's own fields, and a preset never holds a position (`plate-walls`' `refs` and
`plate-finding`'s `centre_x_um` and `centre_y_um`, stage positions, join them). The checked-in example
is [`presets/weekly.toml`](presets/weekly.toml), for `demo-sample`.

**The name** is the file's stem: 1 to 64 lower-case letters, digits, `-` and `_`,
starting with a letter or a digit, and not a name Windows keeps for a device (`nul`,
`com1`). Lower case only, so that two presets never differ by case alone on Windows and
macOS. **Where they are**, in the order a name is looked for (the first file of a name
wins, and a folder that does not exist is skipped):

1. `presets/` beside the profile file, when the profile was loaded from a file;
2. `presets/` of each directory of the [search order above](#where-profiles-are-found):
   `$SMC_PROFILES`, `./profiles`, the working directory.

So a preset of one stand sits beside its profile, and `profiles/presets/` serves every
stand of the checkout. The plate page saves into the first of them (for the built-in
`demo` profile, which has no file, the first of the second list). A path to a `.toml`
file is read wherever it is. The file is read as UTF-8, with or without the byte-order
mark Notepad writes, and written as UTF-8 without one. `smc presets list` shows what
was found and what could not be read.

## Rebuilding a profile's configuration

A profile's `.cfg` is rebuilt from the devices that answer with

```sh
smc config build --profile <name> --out <its .cfg> --force
```

(`--dry-run` first). The command carries the file's presets, pixel sizes, typed
state labels and delays over, sets aside, as `# not carried:` comments, what names a
device that is no longer loaded, and saves the previous file as `<its .cfg>.bak`.
It initialises the stand's devices: only at the stand, with the vendor software
closed. See `docs/hardware/microscope-pc-setup.md`.

## Windows paths

Write paths with forward slashes (`config = "C:/Micro-Manager/scope.cfg"`),
or in single-quoted TOML literal strings (`'C:\Micro-Manager\scope.cfg'`).
In a double-quoted TOML string a backslash starts an escape sequence.

Site-specific `.cfg` files that embed COM ports or serial numbers are not
committed; a profile points at them by path and `smc config build` can
regenerate them. `nikon-ti2.cfg` is committed because it holds no COM port,
serial number, host or account name (the repository is public, FM-50); a
configuration that does hold one stays outside it.
