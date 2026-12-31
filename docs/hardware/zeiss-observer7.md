# Zeiss Axio Observer 7 — microscope PC survey

Curated by the design session from the raw survey in `local/surveys/zeiss-observer7/` (private, never committed):
(`smc-discover`, `smc-doctor`, `pytest`, `pre-commit`; console text only, no
`inventory.json` — `smc discover` was run without `--out`). Collected
2026-09-24 (UTC), stand issue #27. Host name and the
Windows user name embedded in installation paths are redacted throughout;
see the private survey notes for what was removed (repo is public, FM-50).

Facts below come from the four survey files unless marked **inferred**.

## Since 2026-12-01: the PC reinstalled, MTB 3.14

Found at Zeiss session 1 (2026-12-08, #27, #873): the PC was reinstalled on
2026-12-01 with Windows 11, ZEN and **MTB 2011 - 3.14.10.0**, and keeps that
installation for years (owner). The survey below describes the PC before the
reinstall (Windows 10 LTSB 2015, MTB 2.12.0.7); what it says of the OS and of
MTB no longer holds.

- MTB 3.14 has **no `MTBApi\` folder**. `MTBApi.dll` (FileVersion
  3.14.26294.7, ProductVersion 3.14.10.0) lies in three identical copies under
  `C:\Program Files\Carl Zeiss\MTB 2011 - 3.14.10.0\`: `MTB Server Console\`,
  `MTB Test\` and `MTBMonitor\`.
- The profile names the one under `MTB Server Console\`:
  `[zeiss] mtb_api_dll` in `profiles/zeiss-observer7.toml`. Without the key
  smc looks for MTB 2.12's `MTBApi\MTBApi.dll` (m4 §5), which is not there.
- Measured without logging in (`dotnet.connect()` on that DLL, read-only): it
  loads, `ZEISS.MTB.Api` imports, all 14 names the backend uses exist, and
  `Login` and `GetRoot` have the signatures `DotNetMTB.login` calls.
- **MTB 3.14 is a .NET 8 stack** (found at the same session, #878).
  `MTB Server Console\MTBService.runtimeconfig.json` and
  `MTBProviderConsole.runtimeconfig.json` (same content) say `"tfm": "net8.0"`,
  framework `Microsoft.NETCore.App 8.0.0`; its connection is a zrpc client
  (`zRpcFramework.dll`) logging through `Microsoft.Extensions.Logging`. pythonnet
  loads .NET Framework 4.8.1 by default on Windows, which has no
  `System.IAsyncDisposable`: with the DLL alone, every MTB device failed at
  `MTBConnection()` with `TypeInitializationException` > `TypeLoadException:
  Could not load type 'System.IAsyncDisposable'`. The PC has
  `Microsoft.NETCore.App` 8.0.24, 8.0.34, 9.0.3 and 10.0.14
  (`dotnet --list-runtimes`).
- **Measured**: loading coreclr first fixes it. With no `Login` and no
  `GetRoot`, `pythonnet.load('coreclr', runtime_config=<MTBService.runtimeconfig.json>)`
  and then `connect(...)` and `MTBConnection()` gives `MTBConnection OK:
  ZEISS.MTB.Api.MTBConnection` and zrpc's `info:` lines (the client connected
  to `MTBServer_3.14.10`). The profile names that file:
  `[zeiss] mtb_runtime_config` in `profiles/zeiss-observer7.toml`; smc loads
  coreclr from it before the first `import clr` (m4 §5) and logs
  `MTB .NET runtime: coreclr, <path>`. Without the key smc stays on .NET
  Framework (MTB 2.12). zrpc's logger writes those `info:` lines to stdout
  (the console), which is harmless but noisy: a follow-up if it gets in the
  way.
- **Measured at session 2** (2026-12-10, #966): `Login` and `GetRoot` under
  coreclr work, and every device initialises (below). The contract suite is
  still to run. `smc -v doctor -p zeiss-observer7` logs the DLL and the
  runtime it loaded (`MTB API: <path>`, `MTB .NET runtime: coreclr, <path>`).
  zrpc's `info:` lines go to stdout in every command (#971).

### Session 1 (2026-12-08): the reinstalled PC and the stand as MTB describes it

From the report #881 (the stand's folder and the guide's notes stay in
`local/surveys/zeiss-observer7/session1*/`). smc never initialised the stand
that day: nothing below was read through smc's devices.

| | |
|---|---|
| PC | HP Z6 G4 (was an HP Z840) |
| OS | Windows-11-10.0.26300 (was Windows 10 LTSB 2015) |
| .NET | Framework 4.8.1 (Release `0x82718`); `Microsoft.NETCore.App` 8.0.24, 8.0.34, 9.0.3, 10.0.14 |
| VC++ x64 | 14.51 |
| Python | 3.14.10, from the Python install manager (its default is 3.15.2) |
| smc checkout | `C:\Tools\smart-microscope-control`, `pip install -e ".[dev,ui,zeiss]"` |
| pythonnet / pymmcore-plus / pymmcore | 3.2.1 / 0.19.0 / 12.5.1.75.0 |
| Micro-Manager | `Micro-Manager_2.0.3_20261207` under `C:\Users\<user>\AppData\Local\pymmcore-plus\...`, device API 75; no other install |
| Vendor software | ZEN, MTB 2011 3.14.10.0 (`MTBService.exe` runs at logon); `pvcam64.dll` 2024-02-22 |
| PCI | `PVCam PCIe Camera` (1B6B:0001), `MicoIf (CZMI)` (10EE:0303) |

- **The Prime 95B initialises** through `PVCAM` (`Camera-1`) with that
  Micro-Manager. This was read from `smc -v doctor`: a C++ device that fails
  its initialise fails the load, and the doctor's list of devices that did not
  initialise named only the ten MTB devices. No frame was taken.
- `smc discover`: PVCAM lists `Camera-1` to `Camera-4`; `ZeissCAN29` lists the
  `ZeissScope` hub, which stays unusable (CAN29 over USB, below).
- MTB 3.14's configuration lives in
  `C:\ProgramData\Carl Zeiss\MTB2011\3.14.10.0\` (140 xml files);
  `Objectives.xml` is under `GeometryData\`.
- **Remote Desktop.** The owner may drive the PC's console over Remote
  Desktop from the same room. A file pasted that way arrives with CRLF line
  endings, so its sha256 differs from the laptop's copy.
- **OpenSSH Server** has been installed since 2026-12-08 (`sshd` stopped, its
  firewall rule disabled outside a session). Session 2 removed its
  temporary key at the end; the file was not read after that, so the next
  visit reads it first (each key by its last 60 characters). Each visit adds
  a temporary key and removes it at its end.

The stand per MTB 3.14's `Active Configuration.xml`. These are **MTB's
configured names, not what smc reads**. MTB's configuration names an objective
by catalogue number (`Objective.420140-9901-000`) and shows a `DisplayName`.
Under MTB 2.12, smc's `Name` read gave `Fluar 10x/0.50` with no `M27`. Every
label in a checklist or a profile is taken from `smc objective list` and the
like, at the stand.

| Component | Configured |
|---|---|
| Objectives (0-based) | 0 `Fluar 5x/0.25 M27` (**new**), 2 `Fluar 10x/0.50 M27`, 4 `Plan-Apochromat 40x/0.95 Korr M27`; others empty; a motorized correction per objective |
| Reflector | `38 HE eGFP`, `64 HE mPlum`, `46 HE YFP`, `96 HE BFP`, `91 HE CFP / YFP / mCherry`, none |
| Sideport | 100% BP, 100% L (the camera, through `CameraAdapter.1xCSU`), 100% R |
| TL lamp | `Aquila.TL_LEDLamp`, an LED under the `MTBTLHalogenLamp` id |
| TL shutter | elements `Shutter.Closed` (0) and `Shutter.Open` (1), each with an `<Open>` flag |
| Condenser | BrightField, PH1, PH2, PH3, none, none |
| Colibri | LED 385/30, 423/44, 469/38, 508/20, G/Y behind a 2× filter changer (555/30, 590/27), 631/33 |
| Also | Definite Focus 2, piezo WSB 500 µm, PeCon incubation, RL/TL switch |

Session 2 settled the two questions this left: the TL shutter initialises,
and the blue LED's key is `475nm` (below).

### Session 2 (2026-12-10): the stand through smc

From the report #966, on `7f3aec6`. The stand's folder and the guide's notes
stay in `local/surveys/zeiss-observer7/session2*/`.

**Power-on order: the camera, then the PC, then the stand.** The camera
must be on before the PC (the owner's word at the stand); session 2 used
this order, where the checklist had said PC first.

`smc -v doctor` exits 0 in 31 s, and every role is filled but `autofocus
offset`:
- `focus Focus (also: Piezo)`, `autofocus DefiniteFocus` (`Definite Focus 2,
  operation mode Balanced`), `shutter Colibri (also: TLShutter)`;
- `condenser Condenser [heuristic]`, the rest `[profile]`.

Labels, as smc reads them:

| Device | Labels (current first) |
|---|---|
| Objective | `Fluar 5x/0.25 M27`, `none (2)`, `Fluar 10x/0.50 M27`, `none (4)`, `Plan-Apochromat 40x/0.95 Korr M27`, `none (6)` |
| Condenser | `Bright Field`, `PH1`, `PH2`, `PH3`, `none (5)`, `none (6)` |
| Sideport | `100% VIS` (eyepieces), `100% L` (the camera), `100% R` |
| Reflector | `none`, `38 HE Green Fluorescent Prot`, `64 HE mPlum`, `46 HE Yellow Fluoresc. Prot`, `96 HE BFP`, `91 HE CFP / YFP / mCherry` |
| Colibri `LED` | `None`, `385nm`, `430nm`, `475nm`, `511nm`, `567nm`, `630nm` (MTB's configuration says 423/469/508) |
| DefiniteFocus | `OperationMode` Balanced, `PiezoFocusUsage` Off, `Periodic` Off |

Measured, at the 5× unless named (the pixel size and the angle were estimates,
see their lines):

| | |
|---|---|
| Z sense | **increasing = toward the sample**; away is `decreasing` |
| Turn | 21.5–21.7 s, the process's start included; 5×↔10× parfocal step ±14.99 µm |
| Jog | lands on target (±20 µm, 0.00 µm off) |
| Pixel size | **superseded by session 3 (2.127)**. Session 2's estimate, 2.066 µm/px from crops of one larva, was 3 % low: its own grid gives 2.127 when refitted (#1040) |
| Camera angle | mirrored, about −177.6° in `camera-calibration`'s convention, read on the grid's neighbours (#865, m1 §8); measured by session 3 |
| TL shutter | opens in 0.15 s |
| Colibri | `smc light on` refused while no LED is chosen (P1); a snap did not light it (P2; the layer opens it for the exposure since #862, not yet seen at the stand); an open takes 10.22 s (#969) |
| Grid | 0.62 s a field (an 8×8 grid in 40 s) |
| DF2 | learn 0.36 s; stabilize residuals −2.0, −1.0, −0.6 µm (#970) |
| Opening the stand | about 12 s per process |

Session 2's grid of well B4 is kept as `local/surveys/zeiss-observer7/session2/well1/`
(64 TIFFs and an `index.json`; private, 176 MB, not in git). `profiles/replay-zeiss-2026-12-10.toml`
replays it on the demo devices with no microscope (#865): a survey and not a run, with the
camera above typed in the profile (2.127 µm per pixel, refitted on the grid's own overlaps as session 3's
calibration read it, #1040; rotation −177.6°, mirrored), and `smc doctor -p replay-zeiss-2026-12-10` says so.

Three behaviours to know before driving the stand:
- **Every process makes MTB start and stop the whole stand.** smc is MTB's
  only client, so each command pays about 12 s. Each start logs two ERRORs
  for the PeCon incubation's temperature and CO2 modules, which are not
  connected; session 2 saw no effect of them.
- **MTB can hang in a client's logout** (#967): once in 46 processes. The
  process does not exit, and MTB accepts no new client (`Not possible to
  connect to MTB server`). Since #1039 smc says `MTB STUCK` and prints this
  block, which is pasted **as it is** into an administrator PowerShell on the
  stand's PC (it stops `ZISProtocolServerx64` and the service, waits for the
  service, the process and the pipe `zrpc_1.7.4.0\MTBServer_3.14.10` to be gone,
  1 to 2 min, a dot a turn, then starts the service). First check that no
  other client is using the stand (ZEN, another smc command, `smc ui`): the block
  stops MTB under it. The service is found by its wildcard name, as it carries
  MTB's version (`MTBService_3.14.10.0`):

  ```powershell
  $svc = Get-Service 'MTBService*' | Where-Object Status -eq 'Running'
  Stop-Process -Name ZISProtocolServerx64 -Force -ErrorAction SilentlyContinue
  $svc | Stop-Service -Force -ErrorAction SilentlyContinue
  while ((Get-Service 'MTBService*' | Where-Object Status -ne 'Stopped') -or (Get-Process ZISProtocolServerx64 -ErrorAction SilentlyContinue) -or ([System.IO.Directory]::GetFiles('\\.\pipe\') -match 'MTBServer')) { Write-Host -NoNewline '.'; Start-Sleep -Seconds 2 }
  $svc | Start-Service
  ```

  A service that was already `Stopped` (the next command's diagnosis, when the
  login was refused) is not in `$svc`: `Start-Service` it by hand. **Never
  `Restart-Service`**: the new instance crashes on the old pipe (exit 1067).
  The block was written without PowerShell at hand and **not run yet**: the
  first visit that needs it says what changed.
- **smc's Z and the touch screen agree only until the first turn after a
  power-on** (6284.31 µm apart in session 2). Session 3 found why: see *Z has
  two frames*, below (#968).
- The doctor read Z 0.01 µm right after power-on and the next `smc z get`
  −4.21 µm. It did not happen again in session 3.

### Session 3 (2026-12-15): the first scans of a plate

From the report #1036, on `5dba1d9`. The stand's folder and the guide's notes
stay in `local/surveys/zeiss-observer7/session3*/`.

**Z has two frames (#968).** `screen = smc's Z - GetMeasurementOrigin`, a member of
MTB's focus axis (`IMTBAxis`), at every read.

| State | smc's Z | `GetMeasurementOrigin` |
|---|---|---|
| after a power-on, no turn yet | counted from where Z stood at power-on, like the touch screen | 0.0 |
| the process that makes the first turn | the same, until it exits | 0.0 |
| every later process | **absolute** | the touch screen's zero, in that frame |

- The stand's own turn does it: the nosepiece goes down, turns and comes back
  up, whether smc or the touch screen asks for it.
- The absolute Z survives an MTB restart exactly, a power cycle to 0.9 µm, and
  five days to 4.1 µm.
- **smc's Z is MTB's `GetPosition`, never converted** (m4 §15): the power-on
  frame until the first turn, absolute in every process started after it. The
  focus device reads `GetMeasurementOrigin` live at each check and declares
  `Frame = "in doubt"` while it reads 0.0, `"absolute"` otherwise.
- **While the frame is in doubt**, smc refuses every absolute Z move (`smc z
  move`, a z-stack, the page's Z, a focus sweep), dry run included, with the
  advice: make one objective turn with nothing on the stage (from smc or the
  touch screen), then start smc again. A process open during the turn, the
  page included, keeps the old frame: Disconnect then Connect is not enough.
  Jogs (`smc z jog`) stay allowed within `max_z_jog_um`, a forced longer one is
  refused, and the Z soft limits are not in force (their targets are not
  compared). The turn itself and a DF2 stabilize are not refused, unless the
  profile sets `turret_turn_z_um`: a height in the absolute frame, so that turn
  is refused, before the autofocus is switched off and in dry run too, and is
  made from the touch screen. A turn on the page is not compared with the
  registration's focus, and says so. **A drive to a mark** (`goto-point`) is
  refused before anything moves, unless the drive already reads the mark's Z
  within 0.5 µm: the stage then goes in XY and no Z is sent (m4 §15.4).
- `smc z get` prints the frame and the touch screen's value, `Z - origin`:
  `Z 6266.94 µm, absolute; the stand's display: 14.99 µm`; in doubt, it names the
  cause (`frame in doubt (Focus reports Frame = 'in doubt')`). At a visit, make one
  turn first, with nothing on the stage, then start smc again; every Z after it
  is in the absolute frame.

**XY restarts at each power-on (#1038).** It is counted from where the stage
stands at that moment, and the first read is (5.1, 26.8) µm. This was found by
comparing the wells of two visits: one row apart to 0.3 mm in that frame,
8 mm off otherwise. No registration and no position is valid after another
power-on. The profile says it (`[holder] xy_restarts_at_power_on = true`,
#1153): see *What the operator does first*, below.

**What the operator does first** (the time-lapse recipe, #1153; walked on
`demo-zeiss-rough`, not yet at the stand):

1. Switch the stand on. **With nothing on the stage**, turn the objective turret
   once from the touch screen, to the 5x and back: Z is in the absolute frame from
   then on (#968). Forgotten, the tool's plate card says it first (*Before the plate goes
   on, turn the objective once*), and the time-lapse does not start without it (#1233).
2. Start smc, or start it again if it was running (Ctrl+C in its window, then the
   double-click; closing the browser's tab does not stop it): it reads Z's frame when it
   connects. Open the tool, choose *From the plate to a tracked time-lapse* and
   press *Connect the stand*.
3. Put the plate on, choose it in the list, click the wells, and press *The plate
   is on: go on*.
4. The tool asks `Bring B2 under the objective` (B2: the first well clicked).
   Read B2 on the plate itself. Drive with *Left*, *Right*, *Back* and *Front*
   under the picture, or with the joystick, until the light goes through B2; with
   *Live*, bring its middle into the picture, to about 2 mm; press *The well is
   there: go on*.
5. Go on as the tool asks. If it says `smc found no well of row D ...`, the well
   under the objective was not the one it named: *Start a new plate*, and show it
   again.

Each new plate is asked for once. After a *Disconnect*, a restart of smc or a
power-on the tool says `The plate's place is not known any more`: press *Start a
new plate*.

**Rows go toward +Y, columns toward +X (#1037).** smc's plate model has rows
toward −Y. Until #1037 is fixed, register with two wells **of the row to be
scanned** and scan that row only: every other row gets the wrong well, and no
message says so. The refusal's advice, `orientation=turned-180`, is wrong here.

Measured:

| | |
|---|---|
| Pixel size | **2.127 µm/px at the 5×** (2.1271, residual 0.94 µm), **1.073 at the 10×** (1.0730, residual 0.81 µm), by `camera-calibration` on a grid sticker with `step_um=300`. Fields of 2552 and 1288 µm |
| Camera | mirrored, −177.48° at the 5×, −177.56° at the 10× |
| Turn 5×↔10× | ±14.99 µm, with and without a plate |
| Focus on the sticker in C4, absolute frame | 6252.3 µm at the 5×, 6266.9 µm at the 10× |
| `scan`, `autofocus=off` | 98 fields in 66.2 s (two wells), 45 in 29.4 s; about 0.43 s a snap; Z unchanged |
| Wells of a Greiner 662892, walls by eye | 14.9 to 15.4 mm (the definition says 15.66) |
| DF2 at the 10× | residuals 0.26, 0.25 and 0.38 µm after 2 µm steps; learn 0.17 s, stabilize 0.34 to 0.43 s |
| DF2 at the 5× | answers `True` and can leave 2 to 4 µm (#970); Z does not move after the call returns |
| LED open | 10.2 s, all of it in `SetOperationMode`, which answers `False` (#969) |
| TL lamp | the stand sets it per objective: 4.9 % at the 5×, 14.3 % at the 10×. smc does not read it |

- **Focus at the 10×, then turn back to the 5×.** By eye at the 5× the focus
  was 142 µm too low, and the first scan was out of focus. The 10×'s focus
  carried by the turn gave a sharp one.
- **MTB hung twice in 70 connections** (#967). The bounded logout works: an
  ERROR after 20 s, exit code 1. **The next command then waited with no message**
  for more than 2 min each time, until Ctrl-C. Since #1039 that login is bounded
  too: it gives up after 60 s with one `MTB STUCK` line and the recovery block
  above, and the process ends with exit code 1; a process that leaves MTB stuck
  in its logout or its login leaves a note, and the next command on the PC says
  `MTB STUCK` before it connects (the words to look for in any command's output,
  however long). `Get-Service` reads `Stopped` about 15 s before the old pipe is
  gone: the block waits for the pipe too. After a stuck login the same process
  fails every later login at once (a page's next *Connect* too: start `smc ui`
  again after the recovery).
- The TL shutter closes at the start and the end of every smc process, so
  by-eye work loses its light at each command.
- Windows updated itself on 2026-12-14: build 26300.10253, .NET 8.0.34, 9.0.23
  and 10.0.16. smc was not affected.
- *MTB2011 Configuration*, in the Start menu, edits the stand's description:
  it is not MTBMonitor. Close it without saving.

### A lit frame, the channels and the profile (#862, m4 §13)

What smc does with session 2's measurements. Session 3 ran the channels at the
stand (list at the end).

- **P2 and the gate.** A snap under the Colibri was dark because MMCore's
  auto-shutter lives in the C++ `snapImage` and reaches C++ devices only; the
  Colibri and the TL shutter are Python devices. It reproduces without the
  stand (a spy on `FakeMTB`, pymmcore-plus 0.18.1 and 0.19.0). So `Camera.snap`
  opens the core's shutter slot's device before the exposure and closes it
  after, when auto-shutter is on and that device is a Python one (the slot is
  read at each snap). A Ti2-E, whose shutter is a C++ device, is sent nothing.
  A close that fails says `LIGHT MAY STILL BE ON`, returns no frame and raises.
  The cost is one open and one close a snap: 0.15 s for the TL shutter, and
  **10.22 s for an LED** until #969 is fixed, so a fluorescence snap, a stack
  plane and a live frame each pay it.
- **The slot at open is the TL shutter** (`#py Property,Core,Shutter,TLShutter`):
  a snap of the stand as it opens is a brightfield frame lit by the lamp the
  stand's screen sets (smc does not control the TL lamp's intensity). With the
  Colibri in the slot and no LED chosen, the snap would be refused (`Colibri:
  no LED is selected`). The `.cfg` chooses **no LED** at startup: a `#py
  Property` line on a Python device hides the diagnosis of a load MTB refused
  (FM-343). `smc light on` stays refused with no LED chosen (P1), and every
  command is its own process, so a frame under an LED is taken with `smc snap
  --channel`.
- **The channels** (`Channel` group of `zeiss-observer7.cfg`), each preset a
  complete state of what it touches, applied setting by setting because
  `setConfig` refuses a preset that names a Python shutter:

  | | `BF` | `GFP` |
  |---|---|---|
  | `Core,Shutter` | `TLShutter` | `Colibri` |
  | `Colibri,LED` | `None` | `475nm` |
  | `Colibri,Intensity` | not set | `10` (**chosen, not measured for a sample**) |
  | `Reflector,Label` | `none` | `38 HE Green Fluorescent Prot` |
  | `Sideport,Label` | `100% L` | `100% L` |

  No exposure, no condenser and no other LED or cube is in a preset: none was
  measured for a channel. `smc snap --channel GFP` writes the channel in the
  TIFF's metadata.
- **What the profile holds**: `[safety] z_away_from_sample = "decreasing"`,
  `[recipe] map_objective` the 5× and `scan_objective` the 10× (the labels
  above), the pixel sizes session 3 measured at the 5× and the 10×, and
  `[holder] back = "-Y"`, `right = "+X"` (#1037): the back from C4's back wall
  in session 3 (#1036), the right from the owner's reading of column 6 at the
  operator's right with row A at the back (2026-12-16). The pair is
  left-handed: the stage's axes are mirrored against `useq`'s layout, so with
  A1 at the back left the plate's rows run toward **+Y**, and every plate tool
  takes that from these two keys (m3 §35).
- **What stays unset, and why**: the Z soft limits (the clearance with a plate
  on was not measured; smc now knows the frame, m4 §15, and they are written in
  the absolute frame once measured), the
  XY soft limits (the travel was not measured, and XY restarts at each
  power-on, **#1038**), `max_engage_excursion_um` (**#970**), the turret's Z
  keys (the clearance under the 10× and the 40× with a plate on), the 40×'s
  pixel size (unknown, never guessed), `[holder] plate_centre_xy_um`
  (**#1038**), and `[condenser]`, `[focus_plane]` and `[kept]`.

**Seen at the stand in session 3** (#1036):
- `smc snap --channel BF`: mean 28 555 at 20 ms with nothing on the stage (a
  closed shutter gives 102.6).
- `smc snap --channel GFP`, on a white card: mean 301.9, against 269.4 with the
  LED off; `light off` after it. The command takes 27.5 s.
- `smc doctor -p zeiss-observer7` passes with the `.cfg` and its `Channel` group.

**Not verified, for the next visit** (the owner at the stand):
- *Light off* and STOP close the TL shutter too (#1013, m4 §14): Live on `BF`
  from the bench, then *Light off*, the TL shutter read closed and the lamp off
  on the plate, the outcome saying `closed too: the shutter of channel BF`; the
  same with STOP, whose note ends `Closed: ...`. Measured on `demo-zeiss` only.
- *The time-lapse recipe at this stand* (`plate-to-timelapse` version 4: the
  operator shows smc one well, timelapse §4.5, #1153, then the
  operator focuses by eye, the wells are scanned at that focus with the
  autofocus off, the embryos are found on each well's picture and the operator
  ticks the ones to image, timelapse §4.3 D37 to D44, #1067, and §4.4, #1068).
  Measured on `demo-zeiss` and `demo-zeiss-rough` only; six things to check at
  the stand:
  - One well shown (*What the operator does first*): that *Right* and *Back* take
    the view to the operator's right and to the back, that XY read by smc follows
    the joystick, how far from the middle a well centred by eye is, and how long
    the question takes (about a minute is assumed). That a power-on always ends
    MTB's connection is assumed too: if smc stays connected through one, the
    place it kept is wrong and nothing says so (#1038).
  - A turn with nothing on the stage **before smc starts** (Z's frame, #968):
    otherwise the drive to a mark is refused with nothing moved and the page says
    so, except to a mark at the Z the drive reads, which goes in XY only. To try
    once after a power-on with no turn: a click on a mark right after the scan
    goes in XY, and the same after `smc z jog 20` is refused. That a drive at
    rest reads within 0.5 µm of the Z the scan read is assumed. To read on the
    tool (#1233, seen on `demo-zeiss-rough` only): connected **before** the turn,
    the plate card begins with *Before the plate goes on, turn the objective
    once*, and *Chosen: go on* is refused at the marks with nothing started;
    **after** the turn and a new smc, the card is the plate's own and the
    time-lapse starts. While Z is in doubt the page reads the frame at every
    tick: note whether the page feels slower then.
  - The unit of `GetMeasurementOrigin` where MTB offers only the overload with no
    argument (m4 §15.4): after a turn and a new process, the display in `smc z
    get` matches the touch screen. The frame itself does not depend on it.
  - The focus by eye at the 5x, on the tool's *Live* in the first well, then
    both wells' mosaics read sharp. Two things are assumed there (the second
    well's objects lie within the 5x's depth of field at the first well's
    focus, and a focus by eye on the tool's *Live* is sharp enough: the one of
    session 3 was 142 µm off at the stand's eyepieces); if a mosaic is not
    sharp the visit notes which, and one DF2 shot per well is the follow-up
    (the recipe makes none).
  - The wells' scan timed: `scripts/dev/recipe_times.py` gives the step
    `map-eye` its scan line, to compare with the 66.2 s of two wells measured
    above (`scan`, `autofocus=off`).
  - A click on a mark with *Drive* armed lands the embryo in the field of the
    camera, and so does *Next* on each proposed object, at the 10x (the
    proposals land within 100 µm of the object on the demo; on the 5x
    survey's well the picture's centre of an object is the darkest part of a
    head, an eye or the yolk).
  - On a plate with embryos, the proposals of each well **counted against the
    eye's** (how many embryos the operator sees on the well's picture, how many
    circles smc draws, which are false and which are missed), with the
    parameters used: the stage's `well-objects` record names them
    (`detector`, with every default resolved). The 6 of 6 larvae of session 2's
    well were measured on frames, not at the stand with the plate in the
    recipe.

## System

| | |
|---|---|
| Host | redacted — see the private survey notes |
| OS | Windows-10-10.0.10240-SP0 (build 10.0.10240) |
| Python | 3.14.7 |
| smc | 0.0.1 |
| pymmcore-plus | 0.18.1 |
| Micro-Manager (active) | `Micro-Manager_2.0.3_20260828` |
| Micro-Manager install path | `D:\Users\<user>\AppData\Local\pymmcore-plus\pymmcore-plus\mm\Micro-Manager_2.0.3_20260828` (user name redacted) |
| Device API / Module API | version 75 / version 10 |
| MMCore | 12.5.0 |
| Adapters installed | 265 (full nightly, `mmcore install` default) |
| Other Micro-Manager install found | `Micro-Manager-75.20260319` |

Build 10.0.10240 is Windows 10's original 1507/LTSB 2015 release, matching
`docs/hardware/inventory.md`'s existing note that this PC runs "Windows 10
LTSB 2015 (unsupported)".

The Micro-Manager install directory is on `D:`, not `C:`, unlike the plain
`%LOCALAPPDATA%` layout `docs/hardware/microscope-pc-setup.md` §1 describes.
**Inferred**: either this PC's user profile is redirected to a data drive,
or `mmcore install` was pointed at `D:` explicitly — worth one line in
`notes.txt` on the next visit.

## Relevant adapters and devices

`smc discover` lists devices for the 20 adapters "this lab is likely to
use" (per `docs/hardware/microscope-pc-setup.md` §2); it does not probe or
initialise anything, so this is each adapter's own declared device
catalogue, not a confirmation that a device is physically present.

- **`PVCAM`**: `Camera-1`..`Camera-4` (`Camera` type, "Universal PVCAM
  interface - camera slot N"). Backed by physical evidence: PCI device
  `PVCam PCIe Camera` (`1B6B:0001`, Photometrics and QImaging, class
  `PMPCIEWDF`, status OK), vendor-hinted to adapter `PVCAM`. Matches
  `docs/hardware/inventory.md`'s documented camera route (Photometrics
  Prime 95B via `PVCAM`).
- **`ZeissCAN29`**: `ZeissScope` (`Hub` type, "Zeiss AxioObserver
  controlled through serial interface") — the adapter's own description,
  not a live connection.
- Adapters in the same "likely to use" list that **failed to load** on
  this PC: `AndorSDK3`, `HamamatsuHam`, `NIDAQ`, `NikonTi2` (all "Failed to
  load device adapter ... .dll"). None of these correspond to hardware
  seen elsewhere in this survey (no Andor or Hamamatsu camera, no NI-DAQ
  card in the PCI list, no Nikon stand) — read as expected absence of
  unrelated vendor DLLs/dependencies on a full "every adapter" nightly
  install, not a fault in this stand's own route.
- Remaining adapters in the list (`ASIStage`, `ASITiger`, `Arduino`,
  `Cobolt`, `CoherentOBIS`, `Marzhauser`, `MarzhauserLStep`, `NikonTI`,
  `Omicron`, `PI_GCS_2`, `SutterLambda`, `ThorlabsFilterWheel`,
  `TriggerScopeMM`, `DemoCamera`) loaded their device catalogues normally;
  none has a matching serial port, USB/PnP or PCI entry elsewhere in the
  survey, so none of this hardware is present on this stand.
- The 265-adapter list includes `ZeissCAN`, `ZeissCAN29` and
  `ZeissAxioZoom`, but **no adapter for MTB** — there is none to have,
  which is itself first-hand confirmation of ADR-0007's premise (see
  below).

## Serial ports (1)

Only `COM1` ("Communications Port (COM1)"), a standard Windows port type
with no manufacturer, VID:PID, serial number or vendor hint. No ASI,
Sutter, PI, Marzhauser or Thorlabs serial device is physically connected.
Consistent with `docs/hardware/inventory.md`'s note that `ZeissCAN29`'s
"COM probing returns error 10015 at every baud" on this stand: there is no
working legacy-serial route into it.

## USB / PnP devices (105 total; instrument-relevant ones below)

- `Axio Observer Stand` — `0758:1004`, Carl Zeiss Microscopy GmbH, class
  `ZeissCanNode`, status OK. This is the CAN29-over-USB node into
  `CZCanSrv` that `docs/hardware/inventory.md` and ADR-0007 describe: the
  stand's CAN bus is wired over USB, not a physical serial port, which is
  why the empty serial-port list above is expected rather than a fault.
- Three licence dongles (Gemalto): `Sentinel USB Key`, `Sentinel HL Key`,
  `Sentinel HASP Key` — hinted by `smc discover` as "licence dongle of a
  vendor software; no adapter". **Inferred**: likely required by ZEN and/or
  MTB; not confirmed which software from this survey alone.
- The remaining ~100 entries are ordinary workstation peripherals (an HP
  Z27n display, an HP LaserJet 4200/4300 print queue listed twice, and
  standard Microsoft/ACPI/system/software devices) — not instrument
  hardware, omitted here.

## PCI devices (153 total; instrument-relevant ones below)

- **`MicoIf (CZMI)`** — `10EE:0303`, Carl Zeiss Microscopy GmbH, class
  `PCMCIA`, status OK, hinted "Zeiss realtime card (Xilinx FPGA); reached
  through MTB, no adapter". This is the proprietary FPGA card
  `docs/hardware/inventory.md` already documents ("Zeiss `MicoIf` FPGA
  card with proprietary `MicoIfDrv`"); the driver loads cleanly, and the
  hint states directly that it has no Micro-Manager adapter — first-hand
  confirmation of ADR-0007's premise for this stand (see Surprises /
  ADR-0007 note below).
- `PVCam PCIe Camera` — `1B6B:0001`, Photometrics and QImaging, class
  `PMPCIEWDF`, status OK, hinted "Photometrics" → adapter `PVCAM`.
  Confirms the camera route.
- CPU: twelve logical `Intel(R) Xeon(R) CPU E5-2623 v3 @ 3.00GHz` entries
  (a dual-socket Haswell-EP part, c. 2015). GPU: NVIDIA Quadro M4000.
  **Inferred**: consistent with `docs/hardware/inventory.md`'s "PC: HP
  Z840" (a dual-Xeon-E5-v3/v4 workstation class), though no HP system-model
  string appears in this capture to confirm the chassis directly.
- One PCI device reported in an **error** state: `Base System Device`
  (`10B5:8609`), status Error — the same VID:PID appears twice elsewhere as
  a healthy `PCI-to-PCI Bridge`. Not obviously instrument-related; flagged
  below as unexplained.
- The remaining ~148 entries are Xeon/chipset/QPI/memory-controller
  housekeeping devices, network adapters (Intel I218-LM, two ×X520-2,
  I210), audio and SATA/USB host controllers — ordinary workstation
  hardware, not instrument-relevant.

## Vendor hints (3)

| vendor | matched | adapter | note |
|---|---|---|---|
| Sentinel | usb `Sentinel USB Key` | — | licence dongle of a vendor software; no adapter |
| Zeiss | pci `MicoIf (CZMI)` | — | Zeiss realtime card (Xilinx FPGA); reached through MTB, no adapter |
| Photometrics | pci `PVCam PCIe Camera` | `PVCAM` | — |

## `smc doctor`

Ran against the **demo** configuration — no Zeiss-specific `.cfg` exists
yet: Device API version 75, Module API version 10, MMCore 12.5.0, 265
adapters, demo devices yes. Core roles are the demo config's own (`Camera`,
`XY`, `Z`, `Autofocus`, `White Light Shutter`); xy position `(-0.0, -0.0)
µm`. Result: "✓ demo configuration loads and answers." This proves the
install itself is sound; it says nothing about this stand's own hardware,
which has no `.cfg` to load yet (MTB route, ADR-0007).

## `pytest`

245 collected, **242 passed, 3 skipped**, 30.62 s, Python 3.14.7, pytest
9.1.1. All three skips are environment-appropriate, not failures:
`--all-adapters` was not requested, `NotificationTester` did not crash the
child on this install, and the macOS-only crash guard test is skipped on
Windows. No failures.

## `pre-commit`

Only the install step was captured: `pre-commit installed at
.git\hooks\pre-commit`. No `pre-commit run` output is in this survey, so
the hooks' actual behaviour on this PC is unverified.

## Surprises / open questions

1. **Python 3.14.7** was used, not the Python 3.11
   `docs/hardware/microscope-pc-setup.md` §1 instructs (`py -3.11 -m venv
   .venv`). It is within `requires-python = ">=3.10"`, so nothing failed,
   but it deviates from the documented procedure — worth confirming
   whether 3.14 is now the intended version for new PCs, or whether this
   PC's operator used whatever `py` resolved to by default.
2. The Micro-Manager install lives on `D:`, not `C:` (see System, above).
3. **`notes.txt` is empty (0 notes) and no `mtb-config` folder or photos
   were captured.** `docs/hardware/microscope-pc-setup.md` §2 specifically
   asks the Zeiss PC for both: a `robocopy` of
   `C:\ProgramData\Carl Zeiss\MTB2011` and the MMStudio GUI's *Help → About
   Micro-Manager* device-interface version in `notes.txt`. Without them we
   cannot confirm the standalone MMStudio GUI's DIV matches pymmcore-plus's
   DIV 75 (the mismatch §1 warns about), nor confirm the MTB component
   list, ports or version against `docs/hardware/inventory.md`'s "MTB 2011
   - 2.12.0.7".
4. The second on-disk install, `Micro-Manager-75.20260319`, is **not
   confirmed** to be the vendor MMStudio GUI that
   `docs/hardware/microscope-pc-setup.md` §1 says is already on this PC
   ("The Zeiss PC has one") — it may equally be a second
   pymmcore-plus-managed nightly. Only the GUI's own About dialog (item 3,
   above) would settle this.
5. One PCI device (`Base System Device`, `10B5:8609`) is in an Error
   state, while the same VID:PID is healthy elsewhere as a `PCI-to-PCI
   Bridge`. Not obviously instrument-related, but unexplained.
6. `smc doctor` only exercised the demo configuration; nothing here
   confirms end-to-end camera or stage control on real hardware — that
   needs the MTB backend (ADR-0007 option A) to exist first, plus a
   hardware session with the vendor software closed.
7. The survey folder was first named `zeiss-axio-observer`; it now follows the setup guide's `zeiss-observer7`.

## Does this support or contradict ADR-0007?

**Supports it, directly.** ADR-0007 already assumed the MTB route from
`lightsheet-live-tracking-tool`'s field experience; this survey adds
first-hand OS-level evidence for the same conclusion on this PC:

- The `MicoIf` FPGA card is present and its driver loads, but
  `smc discover`'s own vendor hint says in as many words that it has "no
  adapter" and is "reached through MTB" — there is no Micro-Manager
  adapter for it in the 265 installed, and none could be, since MTB is a
  Windows service/API, not a device with a serial or USB device protocol
  a C++ adapter could speak.
- The stand's CAN bus enumerates as a USB device (`ZeissCanNode`), not a
  serial port; the only COM port present is a standard, unrelated one.
  This is exactly the "CAN29 over USB into `CZCanSrv`" picture ADR-0007
  describes, and it is why `ZeissCAN29` (which speaks CAN29 over a serial
  port) cannot reach this stand.
- The camera route through Micro-Manager's `PVCAM` adapter is confirmed
  independently (PCI device present, driver OK, correctly hinted).

Nothing in the survey contradicts ADR-0007's direction for this stand.
