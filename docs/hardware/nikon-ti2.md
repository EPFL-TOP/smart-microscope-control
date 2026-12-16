# Nikon Ti2-E — PC survey and the sessions at the stand (0, 1, 2, 3, 5, 6, 7, 8, 9 and 10)


Thirteen visits are curated here. The **PC survey** (2026-09-25, below down to
*Surprises*) read the PC without initialising anything. **Session 0**
(2026-10-07, state re-read 2026-10-14; [its section](#session-0--the-stand-through-pymmcore))
initialised the stand through pymmcore and moved nothing. Session 0
answers most of the survey's surprises; each one says so. **Session 1**
(2026-10-21 and 2026-10-26, #208; [its section](#session-1--first-moves-contracts-pfs))
moved the stand through the layer, ran the contracts and read PFS.
**Session 2** (2026-11-03, #334; [its section](#session-2--a-24-well-plate-at-10-the-reads-the-page))
put a 24-well plate under the 10× and used the plate page for the first
time. **Session 3** (2026-11-10, #405; [its section](#session-3--first-locks-from-the-floor-three-calibrations-a-40-jump))
locked PFS from the floor at the 10× and the 40× and calibrated the camera
at three objectives. **Session 5** (2026-11-17, #550; [its section](#session-5--segments-at-the-stand-a-10-scan-with-pfs-the-40-in-water))
ran a 10× scan with PFS, took the 40× into a well with water and loaded the
export's positions in NIS-Elements. **Session 6** (2026-11-24, #620; [its section](#session-6--cells-at-the-10-with-pfs-whole-wells-at-the-40-without-it-no-40-lock))
scanned cells at the 10× with PFS and whole wells at the 40× without it, and
found that the 40× reads PFSOffset back +1 at 0 and 1, so no lock from the
floor can be tried there. **Session 7** (2026-12-01, #737; [its section](#session-7--a-40-scan-of-cells-into-nis-pfsoffset-as-written-without-a-plate-no-offsets))
took a 40× scan of cells to a list loaded in NIS-Elements. **Session 8**
(2026-12-07, #836; [its section](#session-8--both-calibrations-kept-the-recipe-to-the-40-turn-no-baseline))
kept both camera calibrations and ran *Run the recipe* to the turn to the
40×. It found Z's end reads 8 µm off their targets, and +X walls lost by the
detector's threshold. **Session 9** (2026-12-08, #884; [its section](#session-9--the-operators-tool-at--from-the-plate-to-the-40-ask-the-10-locked-high))
walked the operator's tool at `/` from the plate to the 40× ask in 10 min,
with no refusal. Its 10× lock sat about 18 µm above the cells, set by eye on
a small Live image. **Session 10** (2026-12-15, #1049; [its section](#session-10--from-the-plate-to-an-exported-list-on-one-well-the-10-to-40-shift-wrong))
went from the plate to an exported list on one well. Its 10×→40× shift was
about 110 µm wrong, and the list was not loaded in NIS-Elements. The section
also holds two short visits, 2026-12-09 and 2026-12-10. What the sessions say about PFS, taken together,
is [nikon-ti2-pfs.md](nikon-ti2-pfs.md).

Curated by the design session from the raw survey in `local/surveys/nikon-ti2/` (private, never committed)
(issue #16), collected 2026-09-25 with the hardware connected and the
vendor software closed. `smc discover` was run without `--out`, so there is
no `inventory.json`; the four console captures (`smc-discover`,
`smc-doctor`, `pytest`, `pre-commit`) are all there is. Facts below come
only from those four files and from `docs/hardware/inventory.md`, marked
where used. The host name and the account name in file paths are redacted
throughout; nothing else in the raw files needed it.

## System

| | |
|---|---|
| OS | Windows-11-10.0.26200-SP0 (build 10.0.26200) |
| Python | 3.14.7 |
| smc | 0.0.1 |
| pymmcore-plus | 0.18.1 |
| Micro-Manager | 2.0.3, nightly build 20260914 |
| Device API | version 75, Module API version 10 |
| MMCore | 12.5.0 (from `smc doctor`) |
| Adapters installed | 265 |
| Other MM install present | `Micro-Manager-75.20260319` (an older nightly; **inferred** same device-interface generation from the name only — not stated by either tool) |

265 installed adapters matches "a full Micro-Manager nightly with every
device adapter" from `mmcore install` (`docs/hardware/microscope-pc-setup.md`
§1). The install path itself contains the Windows account name and is
redacted; in the shape `docs/hardware/microscope-pc-setup.md` §1 already
uses, it is `%LOCALAPPDATA%\pymmcore-plus\pymmcore-plus\mm\Micro-Manager_2.0.3_20260914`.

## Micro-Manager adapters and devices

`smc discover` lists the device set for "the adapters this lab is likely to
use" (§2 of the setup doc) without initialising anything. That means most
of the rows below are the adapter DLL's **static declared device list**,
not proof that matching hardware is attached — the same caveat
`docs/hardware/inventory.md` already gives for the Ti-E ("eighteen devices
appear with no microscope attached, so a device list proves nothing — only
a probe does"). This survey did not run `--probe-adapter` (correctly — it's
disallowed on a first visit).

Devices that plausibly belong to this stand:

| adapter | device label | type | description |
|---|---|---|---|
| NikonTi2 | Ti2-E__0 | Hub | Nikon Ti2 microscope |
| NikonTi2 | Ti2-Simulator | Hub | Nikon Ti2 simulator (SDK required) |
| HamamatsuHam | HamamatsuHam_DCAM | Camera | Universal adapter using Hamamatsu DCAM interface |

The Hamamatsu camera confirms `docs/hardware/inventory.md`'s note that "the
stand adapter never provides the camera." The `NikonTi2` row is only its two
top-level hub entries; `smc discover` does not initialise the hub (§2), so
this does **not** confirm the Nikon SDK/`Ti2_Mic_Driver.dll` is reachable —
see Surprises #4.

The sibling `NikonTI` (Ti-E) adapter is also installed (full nightly) and
listed exactly 18 fixed devices with no microscope attached, matching
`docs/hardware/inventory.md`'s Ti-E note precisely — expected, not evidence
of a second stand on this PC.

Also queried, with no serial/USB/PCI evidence tying them to this PC
specifically (the lab-wide "likely to use" set, §2): `ASIStage`, `ASITiger`,
`Marzhauser`, `MarzhauserLStep`, `Prior`, `SutterLambda`, `TriggerScopeMM`,
`Omicron`, `Cobolt`, `CoherentOBIS`, `PI_GCS_2`, `ThorlabsFilterWheel`,
`Arduino`, `ZeissCAN29`, `DemoCamera`. Two exceptions with real hardware
evidence — `PVCAM` and `NIDAQ` — are in Surprises #2.

`AndorSDK3` failed to load ("Failed to load device adapter … from
…\mmgr_dal_AndorSDK3.dll"); nothing in the survey or in
`docs/hardware/inventory.md` suggests Andor hardware on this stand, so this
reads as an unrelated full-nightly artifact, not a Ti2 problem.

## Serial ports

One serial port: **COM3**, FTDI USB-serial bridge, VID:PID `0403:6001`.
`smc discover`'s own hint says this bridge could carry Marzhauser, ASI
(Stage/Tiger), Sutter (Lambda), Prior, CoherentOBIS, Cobolt or Omicron
protocol — "the label on the device tells which." No photo was taken this
visit to settle it (Surprises #3). The port's serial number is redacted.

## USB / PnP devices that matter

154 USB/PnP devices total; almost all are standard PC peripherals. Two
matter:

- **Nikon USB Microscope**, VID:PID `04B0:7836`, manufacturer Nikon
  Corporation — hinted to `NikonTi2`/`NikonTI`; this is the Ti2 stand's own
  USB link.
- **Sentinel/Gemalto dongles** ("Sentinel HASP Key", "Sentinel USB Key"
  VID:PID `0529:0001`, "Sentinel HL Key") — vendor-software licence dongles,
  hinted as "no adapter." Almost certainly NIS-Elements'; no key material
  was printed, only device names.

## PCI devices that matter

111 PCI devices total; the rest is the workstation's own chipset, CPU,
storage and networking (an HP Z4 G5 workstation, Intel Xeon w3-2435, NVIDIA
RTX 4000 Ada, Samsung/Seagate storage, Intel/Marvell networking —
**inferred** from device names only, not confirmed by notes or photos, and
not microscope-relevant). Two entries matter and are unexpected for this
stand — see Surprises #2:

- **National Instruments PCIe-6323**, VID:PID `1093:C4C4`, hinted to
  `NIDAQ`.
- **Teledyne Photometrics PVCam PCIe camera**, VID:PID `1B6B:0001`, hinted
  to `PVCAM`.

## What `smc doctor` says

`smc doctor` confirms the same install (Device API 75 / Module API 10,
MMCore 12.5.0, 265 adapters, demo devices "yes"). No `profiles/nikon-ti2.toml`
existed at survey time, so `smc doctor` validated only the **demo
configuration**: core roles camera=Camera, xy stage=XY, focus=Z,
autofocus=Autofocus, shutter=White Light Shutter, xy position (-0.0, -0.0)
µm, ending "✓ demo configuration loads and answers." None of this exercised
the real Ti2 hardware, the `NikonTi2` adapter, PFS, or the Hamamatsu camera
— see Surprises #5.

## pytest

245 collected, **242 passed, 3 skipped, 23.14 s** — Python 3.14.7,
pytest-9.1.1, on this Windows machine with the full 265-adapter install.
Skips: an `--all-adapters` test (would load vendor adapters on this
install), one `NotificationTester` case ("did not crash the child on this
install"), and the macOS-only crash-guard test (skipped by platform, as
expected on Windows). No failures. The default suite kept off vendor
adapters and hardware, per `docs/design/failure-modes.md` FM-40.

## pre-commit

`pre-commit installed at .git\hooks\pre-commit` — installed; no run output
was captured this visit.

## Surprises / open questions

1. **Python 3.14.7 was used**, not the Python 3.11 that
   `docs/hardware/microscope-pc-setup.md` §1 asks for ("Python 3.11 for all
   users"). The full suite still passed. Open question: relax/update the
   setup doc, or re-provision the PC with 3.11? (**inferred**: likely a
   pre-existing system Python or a newer "for all users" install; the
   survey does not say which.)
   *Settled (owner, 2026-10-14)*: Python 3.14 stays; the setup guide
   already says 3.14.
2. **A Photometrics PVCAM PCIe camera and an NI PCIe-6323 DAQ card are
   physically present** on this Ti2 PC (real PCI evidence, not just a
   static adapter list), but `docs/hardware/inventory.md`'s Ti2-E entry
   names only the Hamamatsu camera; PVCAM/Photometrics is attributed there
   to the Zeiss stand, and a PCIe DAQ to the Viventis LS1 as "a candidate
   light-sheet timing controller." Is this PC shared or repurposed, is
   `docs/hardware/inventory.md` missing something about the Ti2, or is
   another instrument colocated here? Nothing in this survey (no photos, no
   notes.txt) can settle it.
   *Session 0*: the PVCAM card carries **the camera this stand uses**, a
   Photometrics Prime 95B (`Camera-1` in the lab's configuration). No
   Hamamatsu is fitted. The DAQ's wiring is still unknown (part P of #16).
3. §2 of `docs/hardware/microscope-pc-setup.md` asks every visit for
   `photos/` and `notes.txt`, and, for Nikon PCs with `nikon-control`
   installed, `nikon-control-adapters.txt` / `nikon-control-stand.txt`.
   None of these are in `local/surveys/nikon-ti2/` — only `smc-discover`,
   `smc-doctor`, `pytest`, `pre-commit`. Without them, what is actually
   connected to COM3, and whether `nikon-control` is even installed on this
   PC, is unknown.
   *Session 0*: `notes.txt` came back. `nikon-control-scope` is not on the
   PC's `PATH`, but a `nikon-control` checkout is there, with the
   `MMConfig.cfg` it generated on 2026-09-16. COM3 is an FTDI FT232R; what
   it is cabled to is still unknown (part P). Photos: none yet.
4. Whether **`Ti2_Mic_Driver.dll` was copied** into the Micro-Manager
   adapter folder (`docs/hardware/microscope-pc-setup.md` §1, "Nikon Ti2
   only") cannot be confirmed from this survey: `smc discover` does not
   initialise the `NikonTi2` hub, so the two entries it lists (`Ti2-E__0`,
   `Ti2-Simulator`) are the adapter's static declared device types, not
   proof the SDK was reached. A future visit needs `--probe-adapter` (vendor
   software closed, stand powered before the controller box, per
   `docs/hardware/inventory.md`) to settle it.
   *Session 0*: settled. `Ti2_Mic_Driver.dll` 2.1.0.159 is beside the
   adapter, with the same SHA-256 as the copy in `Ti2-SDK\bin`, and the hub
   initialises.
5. `smc doctor` only validated the demo configuration this visit (no
   profile/`.cfg` existed yet), so none of the Ti2-specific facts already in
   `docs/hardware/inventory.md` (four `XYStage` devices, PFS as a `Stage`
   device, `DiaLamp`/`Turret1Shutter`/`Turret2Shutter`) were re-confirmed —
   they still rest on the earlier `nikon-control`-derived institutional
   knowledge, not on this survey.
   *Session 0*: all re-confirmed on the stand (below).
6. A second Micro-Manager install, `Micro-Manager-75.20260319`, sits
   alongside the fresh `Micro-Manager_2.0.3_20260914` nightly. Both look
   like device-interface 75 by name (**inferred**, not confirmed by either
   tool), so no DIV mismatch is apparent, but why a second install exists is
   not stated.
   *Session 0*: `mmcore list` gives device interface 75 for both and marks
   `Micro-Manager-75.20260319` "incompatible". *Owner, 2026-10-14*: it was
   installed for nikon-control's standalone control of the stand; smc
   ignores it.

## Session 0 — the stand through pymmcore

Run on 2026-10-07 from a remote connection, with nobody at the stand,
following the plan on #16. Nothing was commanded: the hub and its
peripherals were initialised and read, and released. NIS-Elements 6.20.02
and Ti2 Control 2.90.108 were closed, and the stand was powered before the
controller. Commit `f92bf85` (smc 0.0.1, pymmcore-plus 0.18.1, Python
3.14.7). On 2026-10-14, a second remote read added a property dump of every
device through the lab's configuration, the Windows driver store, and the
corrected property check of that configuration. Report: #126. The account
name, host name and serial numbers are redacted.

### The hub's peripherals

The `NikonTi2` hub `Ti2-E__0` initialises, and `getInstalledDevices` lists
16 peripherals. Each one loads without being initialised, which is enough
to read its type. All of them then initialise with the hub through the
lab's configuration. **Ti2 Control 2.90.108 does not crash pymmcore**,
nosepiece included (2.10/2.20 do, per `inventory.md`).

| label | type | what it holds (read 2026-10-14) |
|---|---|---|
| `ZDrive` | Stage | `Speed` 0.50–2.50 mm/s (2.50 set), `Tolerance` 0.000–0.160 µm or `Open` (0.000 set); **focus direction 0, unknown** |
| `XYStage` | XYStage | `Speed` 0.25–51 mm/s (25 set), `Tolerance` 0–0.80 µm or `Open`, `Invert-X/Y` No |
| `Nosepiece` | State | 6 positions |
| `CondenserTurret` | State | 7 positions: `1-OPEN`, `2-Ph1`, `6-Shutter`, `7-N2`; 3–5 unlabelled |
| `FilterTurret1` | State | 6 positions, all unlabelled |
| `Turret1Shutter` | Shutter | |
| `FilterTurret2` | State | 6 positions, labels below |
| `Turret2Shutter` | Shutter | |
| `LightPath` | State | `1-EYE`, `2-R100`, `3-AUX`, `4-L100` |
| `PFS` | AutoFocus | see *PFS* |
| `PFSOffset` | Stage | position in device units (7803.0 read), focus direction 0 |
| `IntermediateMagnification` | Magnifier | `1.0x` or `1.5x`, **read-only**: a manual lever the stand reports |
| `DiaLamp` | Shutter | `Intensity`, a free number (501 read), and `State` |
| `TIRF1`–`TIRF3` | XYStage | (0, 0); `XPosition`/`YPosition` 0 |

- Every peripheral's installed description is `N/A`, and its description
  is empty once loaded. Role resolution has names and types only.
- `Ti2-Simulator` fails with `(Error message unavailable) (-10)` when the
  real stand is connected.
- `smc discover --probe-adapter NikonTi2` initialises `Ti2-E__0` and
  reports no peripherals and no note: that is #48. The
  load-without-initialising loop above is the evidence that #48's design
  works on this stand.

### The lab's configuration

`MMConfig.cfg`, generated by nikon-control on 2026-09-16, in a nikon-control
checkout under the account's `software\` folder. `nikon-control-scope` itself
is not on `PATH`.

- It loads the hub, the same 16 peripherals and `Camera-1` (`PVCAM`). Core
  roles: camera `Camera-1`, XY `XYStage`, focus `ZDrive`, autofocus `PFS`,
  shutter `DiaLamp`, auto-shutter on. `smc doctor --config` loads it and
  every core role answers.
- **No `System`/`Startup` preset, and no device property set during
  loading**: only `Core` properties. The checks are in the
  hardware-session skill.
- **No pixel-size configuration**, so smc reports the pixel size as 0,
  unknown, whatever the lever reads. A size the profile gives later is divided
  by the core's magnification factor, which includes
  `IntermediateMagnification` (#167). **No `Core,TimeoutMs`** either: MMCore's
  5 s default applies unless the profile sets `device_timeout_ms`.
- One config group, `Channel`, with one preset, `BF`: `CondenserTurret`
  `7-N2`, `FilterTurret1` `1-`, `Turret1Shutter` 0, `FilterTurret2`
  `1-ANALY`, `Turret2Shutter` 0, `LightPath` `4-L100`, `DiaLamp` state 0 and
  intensity 210, exposure 10 ms.
- **The state labels are the configuration's** (`Label,…` lines), written by
  nikon-control from what the stand reported on 2026-09-16. The adapter's
  own labels were not read. Nosepiece: `1-Plan Fluor 4x`,
  `2-Plan Fluor 10x`, `3-Plan Apo LmbdD0.25 40x`, `4-` to `6-` empty. NA and
  immersion are not known yet (part P6). FilterTurret2: `1-ANALY`,
  `2-MXR00700 -96372 - GF`, `3-96372 - GF96373 - YF`,
  `4-96373 - YF96375 - mC`, `5-96375 - mCMXR00712 -`, `6-MXR00712 -`. Each
  of these is two 10-character fragments, and the second fragment of one
  position is the first of the next. They look like truncated part names
  (GFP, YFP and mCherry cubes, **inferred**), so they cannot be used as
  channel names. Whether the adapter or nikon-control cut them is unknown.
- MMCore offers `PFSOffset` as a `Core,Focus` device too, and `TIRF1`–`3` as
  `Core,XYStage` devices.
- A comment in the file records that `HamamatsuHam_DCAM` did not connect
  (`Native module failed to load (6)`), and the smc probe says the same.
  **No Hamamatsu is fitted.**

### PFS

The whole picture of the Perfect Focus System, from the principle to the
protocol of the next visit, is [nikon-ti2-pfs.md](nikon-ti2-pfs.md) (#742).

Read on 2026-10-14 with continuous focus off: `FocusMaintenance` `Off`
(`Off`/`On`, writable), `PFS in Range` `Out of Range` (read-only),
`PFS Status` `0000000000000000` (read-only, 16 characters),
`DichroicMirrorInserted` `Yes` (writable), `LEDIntensity` 40. Which of
these reads *in range* and *locked* while PFS works is unknown until a
session with PFS on.

### Camera: Photometrics Prime 95B

- `Camera-1`, PVCAM 3.10.2, adapter 1.4.5, firmware 19.35, chip `GS400BSI`,
  **1412×1412**, 16-bit (`Mono16`), port `CMOS`, readout `100MHz 16bit` (or
  `200MHz 12bit`), gain `1-HDR` only, binning 1×1 or 2×2, cooled to −15 °C.
- It is the **22 mm variant** of the Prime 95B (purchase quote: 1412×1412,
  11 µm pixels, PCIe or USB 3.0). The 11 µm figure comes from the
  datasheet; it has not been measured.
- At a 10 ms exposure the camera reports a readout of 29.03 ms and a clear
  of 58.06 ms (`ClearMode` `Pre-Exposure`, 2 cycles). A snap costs much more
  than its exposure (#24).
- **Despeckle is on.** Post-processing filters PP1–PP4 (despeckle bright
  low/high, dark low/high) are enabled; denoising and QuantView are off.
  They change pixel values. *Owner, 2026-10-15*: despeckle is the
  camera's default and the lab keeps it; denoising and denoising.ai are
  not used. smc leaves them as the camera has them until it offers the
  same options as NIS-Elements (#134).
- Trigger `Internal Trigger`, `ExposeOutMode` `First Row`; a circular buffer
  of 20 frames; metadata off.

### The rest of the PC

- **Andor Zyla**: present, switched off during the session, and not in
  the configuration. **Not used on this stand** (owner, 2026-10-14), so smc
  ignores it and nobody needs to fix its adapter. Its interface is
  unknown: the driver store holds Andor WinUSB/libusb drivers and a BitFlow
  (CameraLink frame grabber) driver. The `AndorSDK3` adapter does not load.
  The adapter folder holds `atmcd64d.dll` (the SDK2 runtime) and no SDK3
  `at*.dll`, although "Andor Driver Pack 3" is installed in
  `Program Files`. The likely cause is that the SDK3 runtime DLLs are not
  beside the adapter (**inferred**).
- **The epi light is a Lumencor Spectra III** (owner, 2026-10-15, and the
  purchase quote). It is on neither the hub nor the configuration. Its
  **USB** and **TTL** (DB15) ports are cabled; LAN and RS-232 are not
  (photos). **COM3 (FTDI FT232R) is the Spectra's USB link**: it disappears
  from Device Manager when that cable is unplugged, and comes back when it
  is plugged in again (owner, 2026-10-16). The TTL lines come from the NI
  breakout box (below).
- **NI PCIe-6323**, with its trigger breakout box. The owner traced each
  BNC (2026-10-15):

  | NI line | connected to | carries (**inferred** from the wiring) |
  |---|---|---|
  | `AO 0` | MCL Nano-Drive `input` | the piezo's position, as a voltage, DAQ to piezo |
  | `P0.0`–`P0.7` | Spectra III TTL breakout | one line per light channel, DAQ to light |
  | `PFI 1` | Prime 95B `EXPOSE OUT 1` (green lead) | the camera's exposure signal, camera to DAQ |
  | `PFI 0` | the Andor Zyla | unknown direction (the Zyla is unused) |

  The thick cable of the Prime 95B's I/O breakout (the "multiplex") goes to
  the camera. The breakout also has a red `TRIGGER IN` lead, which goes to
  the TI2-CTRE controller. So the
  **camera's exposure clocks the DAQ**, and **the Nikon controller can
  trigger the camera** (**inferred** from the wiring; the timing itself
  is NIS-Elements' configuration).
- **The Mad City Labs piezo is installed and used for Z scans** (owner,
  2026-10-15), although no MCL device appears on USB. Its Nano-Drive
  controller's `input` takes `AO 0` from the NI breakout box, and its DB15
  output drives the stage insert. Its `sensor` output (the measured
  position) and its own USB port are not connected, so nothing reads the
  piezo's position back. The piezo is driven by the DAQ's analog output,
  not by a USB command. One Micro-Manager route is the
  `NIDAQ` adapter's analog output, wrapped as a Z stage by `Utilities`' DA Z
  Stage. That is an option for M2; it has **not been tried**.

### What was bought (purchase quotes, 2024-11 and 2025-05)

The owner provided the two purchase quotes; they stay private in `local/`.
They say what was ordered, not what is installed. Each line below is either
matched to a session 0 measurement or marked "not seen".

- **Stand**: Ti2-E with an encoded motorised Z drive (10 nm steps open
  loop, 20 nm closed loop), the TI2-CTRE controller, a PFS unit with a
  motorised nosepiece, and a motorised encoded XY stage with joystick,
  well-plate holder and stage-up kit. The light path has four positions
  (left 100 %, eyepiece 100 %, right 100 %, left/eye 80/20). The stand
  reports them as `1-EYE`, `2-R100`, `3-AUX`, `4-L100`; how `AUX` maps to
  80/20 is unknown.
- **No TIRF illuminator.** So `TIRF1`–`TIRF3`, listed by the hub at
  (0, 0), are devices with nothing behind them (**inferred**).
- **Condenser**: a motorised condenser turret (long working distance,
  NA 0.52, WD 30 mm) with Ph1 and dry DIC (N2) modules, a 40× DIC slider,
  an intelligent polarizer, and an **analyzer cube**. These match
  `CondenserTurret` `2-Ph1` and `7-N2`, and `FilterTurret2` `1-ANALY`.
- **Epi**: an EPI-FL module (25 mm field), **two motorised epi filter
  turrets**, the Spectra III, a 2 m liquid light guide, and a DB15-to-9-BNC
  trigger cable. The Spectra III has 8 channels, with filters 390/22,
  440/20, 475/28, 510/25, 555/28, 575/25, 635/22 and 740/20.
- **Cubes** (Semrock, Ti2 format, zero pixel shift): DAPI-1160B, GFP-4050B
  (466/40 → 525/50), YFP-2427B (500/24 → 542/27), mCherry-C
  (562/40 → 641/75) and Cy5-4040C (628/40 → 692/40). FilterTurret2's
  truncated labels start with `MXR00700` (DAPI), `96372 - GF`,
  `96373 - YF`, `96375 - mC` and `MXR00712` (Cy5). FilterTurret2 therefore
  probably holds, from 1 to 6: analyzer, DAPI, GFP, YFP, mCherry, Cy5. Six
  items fill one turret, so FilterTurret1 is probably empty (both
  **inferred**; part P6 confirms).
- **Dia**: an LED lamp house (`DiaLamp`), a dia filter slider and a
  rectangular field-stop slider.
- **Objectives**: CFI Plan Fluor DL 4XF (NA 0.13, WD 16.4 mm, PhL),
  CFI Plan Fluor DL 10XF (NA 0.30, WD 15.2 mm, Ph1), and CFI Plan
  Apochromat Lambda D 40X (the quote gives no NA). They match nosepiece
  positions 1–3. Nothing was bought for positions 4–6.
- **Piezo**: a **Mad City Labs Nano-Z100-N2** sample Z insert (100 µm
  travel, closed loop, Nano-Drive controller), with well-plate and
  universal holders. Installed and used for Z scans (see above): a second
  focus device that M2 must plan for (#13).
- **Incubation**: an Okolab BL3 cage incubator with a heated chamber for
  the piezo stage. Not seen by session 0.
- **Software**: NIS-Elements AR, with modules for fast triggering, 6D, a
  wavelength switcher and Z drive control.

### Positions, for the record

| | 2026-10-07 | 2026-10-14 |
|---|---|---|
| XY (µm) | (4125.0, −7214.6) | (−4465.2, −16603.3) |
| Z (µm) | 1792.18 | 4199.8 |
| Nosepiece | — | `2-Plan Fluor 10x` |

The stand was used between the two reads. Neither reading is a travel
limit: the Z and XY soft limits are still unmeasured (part P2).

### The console on this PC (cp850, conhost)

Rehearsed on the demo devices.

- Redirected without `PYTHONUTF8`, `smc doctor` writes `?` for `✓` and a
  wrong byte for `µ`, and does not crash (FM-20). With `PYTHONUTF8=1`, the
  files are correct UTF-8; only `type` shows them wrong.
- Redirected tables wrap at 80 columns. The install path ends in
  `Micro-Man…`, and the `--config` table title is cut (#94, FM-37).
- In a 9 s snap, a Ctrl-C after about 2 s prints `✗ interrupted` only when
  the exposure ends. The exit code is 130 and no file is written. The
  line speaks of a move (#94).
- A QuickEdit selection freezes output until Esc. With a selection up,
  the first Ctrl-C only copies it; the second interrupts.
- A Ctrl-C during the contracts stops cleanly: no later test starts, and
  nothing needs putting back. A Ctrl-C while pytest is still starting (its
  first run under 3.14 is slow) prints pytest's own `KeyboardInterrupt`
  traceback.
- The DemoCamera ignores an exposure above 10 000 ms, and `smc snap` does
  not say so (#125).

### Profile entries, measured

For the Ti2 profile. Its form, and where its configuration file lives, are
M2's design (#13).

- `[micromanager] config`: the lab's `MMConfig.cfg`, with which every role
  fills. `device_timeout_ms = 60000`, because the file leaves MMCore at 5 s.
- Roles: the configuration's core roles plus the heuristics fill all ten.
  `light_source` wrongly offers `LightPath` (#124). `filter_turret` has two
  real candidates. It should be assigned to **`FilterTurret2`**, NIS's
  "up" turret: the only one with six cubes. `FilterTurret1`, NIS's "low"
  turret, is empty. Matching up/low to 2/1 rests on which turret has
  labels (**inferred**).
- Light path to the camera: `4-L100`. The Prime 95B is on the left port.
- Z direction: the adapter gives none, so the profile must say (#98).
- `[camera] pixel_size_um`: nothing measured yet. The nominal values,
  11 µm divided by the magnification, are 2.75 µm (4×), 1.1 µm (10×) and
  0.275 µm (40×) at 1.0×. They are assumed, not measured; camera
  calibration (#22) measures them. The 1.5× magnifier divides them by 1.5:
  the profile's sizes are for a factor of 1.0, and the layer divides them by
  the core's `getMagnificationFactor()` (#167), so the lever is accounted for
  **if** MMCore reads it. What the factor reads at 1.0× and 1.5× is not
  verified (#16); if it reads 1.0 at both, the fix is a pixel-size preset
  keyed to the lever in the stand's configuration, not code.
- `[safety]` soft limits, **set by the owner** (2026-10-15) for plate work,
  not measured end stops: `xy_soft_limits_um = [[-49000, 49000],
  [-29000, 29000]]`. Z must never go above **4350 µm**, where the 40× is
  close to the sample. The bottom of the travel reads about 5–6 µm, so a
  lower bound just above it completes `z_soft_limits_um`. Set `max_z_jog_um` too: without it, every command
  warns that the 100 µm default is assumed.

### Part P, at the stand (2026-10-15)

With the owner at the stand; smc only read.

- **P1**: `smc z get` gave Z 4256.48 µm, and `smc stage get` gave XY
  (23070.30, −8804.70) µm.
- **P2**: the owner set the limits above, from plate work rather than from
  the end stops. With the focus knob turned fully down, Z reads about
  5–6 µm: that is the bottom of the travel.
- **P3**: the Spectra III's USB and TTL ports are cabled; LAN and RS-232
  are not (photos).
- **P4**: the NI wiring is in the table above, and the piezo is described
  above (photos). The owner traced the camera's leads: `EXPOSE OUT 1` (green)
  goes to `PFI 1`; `TRIGGER IN` (red) goes to the TI2-CTRE.
- **P5**: the Prime 95B is on the left port (`4-L100`).
- **P6**: NIS-Elements shows two turrets, "up" and "low". Only "up" is
  filled: `ANALY`, then DAPI, GFP, YFP, mCherry, Cy5, as inferred from the
  labels.

Photos (private) show the Spectra III's back panel, the Nano-Drive with
the NI breakout box, the piezo insert, the TI2-CTRE, and the
`TRIGGER IN` lead.

Nothing is left open from session 0. COM3 was confirmed as the Spectra's
USB link on 2026-10-16.

## Session 1 — first moves, contracts, PFS

2026-10-21 (no sample, 10×, PFS off) and 2026-10-26 (a glass-bottom dish
with cells, 10×), the owner at the stand, commit `a5cfa51`. Report: #208,
with the raw excerpts. The PFS reads went through pymmcore directly (a
throwaway script, posted on #16), every 100 ms.

### Stopping

- **`stop()` is refused by every axis**: `XYStage`, `ZDrive` and
  `PFSOffset` answer `Unsupported device command (11)`, idle or moving;
  `PFS` answers `Cannot stop "PFS": not a stage`. A move that was sent
  runs to its target: a Ctrl-C during `smc stage jog 20000 0 --force`
  left the stage 20000 µm on (#204). The CLI still printed "any move under
  way was stopped" (#206).
- **Switching PFS off stops a Z move that PFS drives**, at once (one
  trial: Z stopped after +4.2 µm of about +6.7 µm). It is the only stop
  measured to work on this stand.
- The stand's own controls stop everything: the joystick, the focus knob
  and the PFS button.
- **What smc does about it** (m2 §11.12, #221): the profile cuts a long move
  into segments, `[safety] max_segment_um = 5000.0` for XY and
  `max_z_segment_um = 100.0` for Z (chosen equal to the jog limits, not
  measured), so a Ctrl-C, a stop or the emergency stop lets a move run at
  most to the end of its current segment. Each segment must read back within
  1 µm of its target before the next is sent. Not yet run at the stand (#198).

### PFS (m2 §4)

| § | Read | Result |
|---|---|---|
| 4.1 | Lock | `locked` True at the first read (0.1 s) in all three engagements, and once 0.5 s **before** Z moved (below). `PFS in Range` reads `In Range` whenever a sample reflects, PFS on or off. |
| 4.2 | No reference | No sample, PFS on for 10 s: never locked, Z within 0.02 µm, `Out of Range`. |
| 4.3 | #1815 | `setPosition(ZDrive, z − 5)` with PFS locked switches PFS off. |
| 4.4 | Offset under lock | A larger offset gives a larger Z. +50 units: +6.68 µm (7.5 units/µm); −50: −4.64 µm (10.8); a manual re-set of −1443 units: −243 µm (5.9). Each round trip leaves Z higher. Z settles in about 0.3 s, then creeps by about 0.3 µm over 5 s. |
| 4.5 | Offset, PFS off | Z does not move (+10, +50). |
| 4.6 | Limits, stop | `PFSOffset` exposes no property, so no limits. `stop` is refused. Values seen: 7803, 7927, 9370. |
| 4.7 | Slot API | `getAutoFocusOffset()` equals `PFSOffset`'s position; `setAutoFocusOffset()` moves it. |
| 4.8 | Switch-off under motion | Z stops at once. |
| 4.9 | Z busy | `deviceBusy("ZDrive")` never read True, in 928 reads, during PFS-driven moves included. `PFSOffset` neither; it reads its target at once. |

- **Engaging PFS drives Z to the plane of the stored offset**, not to
  the operator's focus. With an offset of 9370 left from earlier use,
  Z went from 4269.44 to 4504.76 µm between two reads, 155 µm above the
  4350 µm limit. The stand's PFS button did the same (about 200 µm).
  Once the offset was set with the knob (PFS on, the knob turns the
  offset), engaging moved nothing. At 40× such a jump reaches the sample;
  the 40× reads were skipped for that reason (#205).
- **`PFSOffset` holds whole units**: 7927.5 reads 7927, 7925.75 lands on
  7925 (#207).
- `PFS Status` (16 characters): `0000000000000000` off with no sample,
  `0000000100000000` off with a sample, `…1000001001` / `…1000011001`
  searching, `0000001100001001` / `0000001100001010` locked. It read
  `…1001` while Z was still to move and `…1010` once it had. That a bit
  means "settled" is a hypothesis.
- Loading the configuration leaves PFS as the stand had it: on and locked
  if the button left it on. The offset is whatever the last user left.

### Contracts

Without autofocus, no sample: 40 passed, 10 skipped (the expected skips),
2 failed: `test_stop_on_an_idle_stage_is_harmless` on XY and Z, the
refused stop. Autofocus, the dish in focus: 13 passed, 1 skipped (no
`offset_per_um` then), 1 failed: the offset jog contract, on the
whole-unit offset.

### Positions and the profile

- A glass-bottom dish at 10× focuses at Z 4261–4269 µm, 80–90 µm under
  the 4350 µm limit.
- The profile now has `[autofocus]` `offset_unit`, `in_range_property`,
  `in_range_values`, `offset_per_um` for the 10× (5.9, the smallest of
  the three factors), and `[safety] max_autofocus_offset_jog = 50`
  (chosen). `lock_timeout_s` stays assumed; `autofocus_offset_soft_limits`
  stays unknown.

### Not settled by session 1

- Which way Z goes, seen from the side (#98). The reads say that a larger
  Z is closer to the sample on this inverted stand (a larger offset under
  lock gives a larger Z, and the knob fully down reads 5–6 µm); nobody
  watched the objective.
- `smc snap` on the Prime 95B (#125): the snap ran without `-p` and used
  the demo camera.
- The 40× (factor, lock), what `IntermediateMagnification` reads at 1.0×
  and 1.5×, and the turret block of m2 §8.9.

## Session 2 — a 24-well plate at 10×, the reads, the page

2026-11-03, the owner at the stand, commit `ef866eb`. Report: #334, with
the raw excerpts. The sample was a 24-well plate with cells, imaged
through its bottom with the 10× only. The reads went through pymmcore
directly (a throwaway script, every 10–50 ms). The session ended before
the 40×, the chain on the plate and NIS-Elements (#198).

### Moves and reads

- **XY and Z moves return only once they have ended**, and busy never
  reads True: `setXYPosition` 10 mm in 0.59–0.67 s, 1 mm in 0.22–0.25 s;
  `setPosition(ZDrive)` 50 µm in 0.23–0.35 s. The position reads the
  target at the first read after the call; landing within 0.1 µm (#221).
- **Reads cost nothing**: Z, XY, the offset, the lock, `PFS Status` and
  busy each take 0.00–0.05 ms (a cache in the adapter, inferred).
- **`Microscope.state()`** takes 0.4 ms idle and 133 ms median, 464 ms
  at most, while snaps run (a 10 ms exposure; a snap takes 166 ms). The
  waiting is probably a camera read behind the snap (#333).
- **The Ctrl-C drill** printed the lines of #206 and #223 (errorlevel
  130): a Ctrl-C after about 0.5 s let a 20 mm jog run to its end, and one
  at once moved nothing.
- **The camera** applied 20 ms as 20 and 12.345 ms as 12.35 (#125).

### The turret block of m2 §8.9

| Read | Result |
|---|---|
| Magnifier | `getMagnificationFactor()` reads 1.0 at the lever's 1.0× and 1.5 at 1.5×; the property is `Magnification` (`1.0x`, `1.5x`). The pixel size reads 0 (no preset). |
| `DiaLamp` `Intensity` | Limits [0, 2100]. A read 0.3 s after a set returns the new value; a read 9 ms after a set returns the **previous** one (#330). |
| `setConfig("Channel", "BF")` | Returns after **7.1 s**, no device of the preset ever busy. Every value then matches the preset, yet `getCurrentConfig` reads `""`: `Exposure` reads `10.0000` for the preset's `10` (FM-100). |
| Nosepiece 10× → 4× → 10× | Each `setState` returns after about 1.0 s, never busy. **The stand switched PFS off by itself** (it was on and searching). **Z moved by itself**: 500.0 µm at the call's return (from 561.5), 570.2 µm with the 4× (+8.7 µm), 561.4 µm back with the 10×. A different mechanical noise and a beep (#330). |

### PFS on the plate

- **The stand's button jumped +206.6 µm** (Z 4191.34 → 4397.92 µm, 48 µm
  past the 4350 µm limit), to the plane of the stored offset 9370: the
  value session 1 also started from. Nobody noticed until a later command
  refused. smc's engage refused twice, as designed: outside the soft
  limits at 4398.14 µm, and at an offset not seen locked at about 4202 µm.
  The refusal's advice, "switch PFS on with the stand's own controls", is
  the step that jumped (#331).
- **The way out**: the button again with Z already in the offset's plane
  (no jump), then the knob with PFS on until sharp. The offset went
  9370 → 8141 and Z came back to 4195.26 µm: 6.0 units/µm.
- **At an offset seen locked**, PFS off for 1 s then on locked after
  0.016 s and moved Z by 0.00 µm.
- **Offset moves under lock**: +10 units moved Z 0.00 µm; +50 moved it
  +5.22 µm (9.6 units/µm), starting 0.47 s after the write and within
  0.1 µm of its end after 1.18 s; −50 moved it −4.78 µm (10.5), starting
  after 0.15 s. The round trip left Z 0.44 µm higher (#233).
- `PFS Status` alternated `…1001` and `…1010` at every read while Z
  moved, so neither bit means "settled".
- The 24-well plate focuses at Z 4191–4195 µm at 10×, 155 µm under the
  limit.

### Contracts

Without autofocus, no sample: 42 passed, 12 skipped (the declared
refusals and the expected skips), none failed. Autofocus: the first run
started at Z 4398 and every test failed in its set-up (the stand too
close to its soft limit); after the knob, 16 passed and 1 skipped (the
fake-only whole-unit test).

### The page

- Connect, Live (5.9 frames/s at full frame), the drive and *Light off*
  worked. `↑` (stage +Y) moves the image content up, `→` (+X) right; the
  owner keeps this convention.
- **Wall sides are named in the stage frame while the operator reads them
  on the image.** A one-wall-per-axis seed put B3's centre 15.5 mm off on
  both axes; snaps of B3's four walls put it at (10267.7, −10038.1) µm,
  15599 µm wide in X and 15401 µm in Y against a nominal 15600 (#327).
- A second attempt recorded B3's right wall under B4, and failed. The
  owner found the page very hard to get to grips with (#332, #328).

### Not settled by session 2

- Which way Z goes, seen from the side (#98: "not visible"), and which way
  the knob moves Z with PFS on (#208).
- How a first lock is reached at 40× without the jump (#331), and what a
  turn does to Z under a plate (#330).
- The 40×, the chain on the plate, the NIS export (#198); the plate's brand
  (a marking on one long edge, to read next time).

## Session 3 — first locks from the floor, three calibrations, a 40× jump

2026-11-10, the owner at the stand, commit `caaa60e`. Report: #405, with
the raw excerpts; the folder stays in `local/surveys/nikon-ti2/session3/`
and `local/scans/2026-11-10/`. The sample was session 2's 24-well plate,
a **Greiner 24 Well SensoPlate with a glass bottom** (662892 / 662896),
holding debris and no cells. It was called "standard plastic" at the stand,
a slip the owner corrected on 2026-11-11 (#402). The 4×, 10× and 40× were used, the lever at 1.0×,
the Prime 95B on the left port (`L100`).

### Z, the offset and the turns

- **Z decreasing moves the nosepiece down, away from the sample**, seen
  from the side (#98): `z_away_from_sample = "decreasing"`.
- **Under lock, turning the knob clockwise lowers Z** (#208).
- **`PFSOffset` with PFS off** reads back every value from 0 to 20000 as
  written and clamps 30000 to 24370; no write moved Z (2999.26 →
  2999.22 µm over nine writes). Hence
  `autofocus_offset_soft_limits = [0.0, 20000.0]` (#401).
- **The stand keeps a PFS offset per objective and restores it on a
  turn** (F3/F5, inferred from these reads): 9370 for the 10× (also at
  power-on, although session 2 left 8141: the plane of the button jumps of
  sessions 1 and 2), 17794 for the 40×; a turn to the 4× leaves the
  offset as it was. A `--floor` written before a turn is gone after it
  (#407).
- **Every turn drops Z to 500 µm, whatever the start, and brings it back
  inside the call** (F4). Without a plate, PFS off, 10× → 4× → 10×:

  | Z before | 10×→4× call | 4× Z max / last | 4×→10× call | Z after | round trip |
  |---|---|---|---|---|---|
  | 561 µm | 1.00 s | 569.74 / 569.54 | 2.82 s | 560.72 | −0.28 µm |
  | 1500 µm | 1.86 s | 1508.70 / 1508.42 | 2.05 s | 1499.34 | −0.62 µm |
  | 3000 µm | 3.31 s | 3008.70 / 3008.16 | 3.39 s | 2999.22 | −0.78 µm |
  | 4195 µm | 4.30 s | 4203.70 / 4203.02 | 4.38 s | 4193.80 | −1.20 µm |

  The Z read at the return of 10× → 4× is 500 µm, and the next one, 10 ms
  later, 4203.70: the first is **stale** (FM-188), since Z cannot travel
  3.7 mm in 10 ms. Busy never read True. smc's turn line reports the
  settled Z. The stand's parfocal steps from the 10× are **+8.7 µm for
  the 4×** and **−47.5 µm for the 40×** (−47.48 there, +47.20 back).
- **A turret left between positions** gives `getStateLabel('Nosepiece')
  failed (Cannot get current position label)`; when the stand seated it,
  Z rose by itself from 485.38 to 3656.86 µm: the unfinished turn's escape
  height, then its restore (F1, F2, inferred; #406).

### First locks from the floor (m2 §12.10.7)

| Objective, well | By-eye focus | Z after `engage` from offset 0 | Z moved |
|---|---|---|---|
| 10×, B3 | 4132.38 µm | 3006.14 µm, locked | 1126 µm away |
| 40×, C4 | 4005.56 µm | 3958.68 µm, locked | 46.9 µm away |
| 40×, C3 | 4017.28 µm | guard tripped at 4074.08 µm | **+56.8 µm toward** |

- At C3 the floor's plane lay above the by-eye focus. The excursion guard
  (`max_engage_excursion_um = 50`) switched PFS off one 10 ms read past
  its bound. Why the same floor sits 47 µm below the focus at C4 and at
  least 57 µm above it at C3 is unknown (#402). Whether the 40× touched
  the plate is not known.
- **Factors**: 10×, **6.34 units/µm** (floor to 7061; sessions 1 and 2:
  5.9, 6.0); 40×, **about 115 units/µm** from four points under lock,
  (0, 3958.68), (4048, 3993.04), (5388, 4004.58), (6973, 4018.66): pairwise
  112.6–117.8. Ratio 18, near (40/10)² = 16.
- **At the 40× PFS held** over two 5×5 grids of 350 µm steps (Z within
  1.7 µm over 1.4 mm) and through a 7.5 mm move inside a well (+2.1 µm).
  An engage at an offset already seen locked moved Z by −0.04 µm (D1).
- The 40× (Plan Apo λD, working distance 0.17–0.25 mm) focused through the
  plate's glass bottom at Z 4005–4011 µm, 344 µm under the
  4350 µm limit. The lab uses this plate at the 40×.

### The camera

`camera-calibration`, lever 1.0×, binning 1:

| Objective | Pixel size | Step | Residual | Rotation |
|---|---|---|---|---|
| 4× | 2.73909 µm | 900 µm | 0.894 µm | 177.437° |
| 10× | 1.12447 µm | 350 µm | 0.642 µm | 177.443° |
| 40× | 0.276136 µm | 100 µm | 0.535 µm | 177.437° |

- **The camera sits 2.56° off the stage's axes** at all three objectives
  (the "180°" of earlier notes was a rough value). Effective
  magnifications 4.02×, 9.78×, 39.8× for 11 µm pixels; the 40× field is
  389.9 µm.
- With no pixel size known, the step falls back to 50 µm: at the 4× that
  is about 18 px, and the fit gave a 10.7 µm residual, 21 % of the step,
  where the three good fits have 0.1 to 0.5 % (F6, #408). The plugin now
  names such a probe in `assumed` and suggests a `step_um` (about 970 µm
  at the 4×); not run at the stand yet.
- **A frame with the light path on the eyepiece** made the calibration
  refuse with "parallel shifts: did the stage move?" (F8, #408). Live on
  the page was dark for the same reason, with no hint. The lab calls the
  left port "the Zyla"; it is the Prime 95B (1412 × 1412 px).
- **The Prime 95B's dark frame** (the two `smc snap` frames of session 2,
  12 and 20 ms, 1412 × 1412 uint16, taken with no light on the camera):
  mean 100.5, standard deviation 2.3, 95 to 106 between the 1st and the
  99th percentile (a spread of 11 counts), range 79 to 126. Of 200 frames of
  the surveys, the dimmest with light spans 177 counts between the same
  percentiles (the 4× scan fields 395 to 1123, B3 at the 10× 5319). The
  calibration refuses a frame under 50 before the first move (#408).

### The plate

- **Column +1 lies at stage −X** (#327).
- Hand registration from wall reads at the 10×: B3 (10003, −10051),
  B5 (−28982, −9919), C3 (10031, 9375) µm; **pitch 19.49 mm between
  columns, 19.43 mm between rows**; the plate sits square to 0.1–0.2°.
  B3 is 265 µm off session 2's in X: the plate was put back between them.
- useq's `24-well` has a 19.0 mm spacing, so `plate-walls` refused the
  plate at +2.7 % (F9, #400). At the 10× it found the walls of all three
  wells; at the 4× it took an edge 1.6 mm inside B5's wall (F7, #409).

### Loads

Three of about ten `smc` commands in a row failed to load and the next
one loaded: `Error in device "Ti2-E__0": (Error message unavailable)
(-10)` twice, and once PVCAM's `pl_cam_open failed
(PL_ERR_DDI_DEVICE_OPEN_FAILED)` (F10, #411). A failed load sends
nothing.

### Not settled by session 3

- Why the 40× first lock from the floor went toward the sample at C3, and
  whether it touched the plate (#402).
- The plate's Greiner reference (#400).
- The page's STOP during a drive and during Live (#333), the chain on a
  registered plate (scan, cells, route), the objective offsets (#380),
  the NIS export (#198); a plate with cells at the 40× (#342).

## Session 5 — segments at the stand, a 10× scan with PFS, the 40× in water

2026-11-17, the owner at the stand, commit `405590c`, a guide session on a
laptop beside them. Report: #550, with the raw excerpts; the folders stay in
`local/surveys/nikon-ti2/session5/` and `local/scans/2026-11-17/`. Three
**Greiner 24 Well SensoPlates, glass bottom** (662892 / 662896), A1 at the
back left: a dry empty one, one with water and debris, and one with **water
and 10 µm polystyrene beads** in B2, C2, B3, C3 (B5 dry), used from the
registration on. No cells. The 10× and 40×, the lever at 1.0×.

### Moves and segments (#221, m2 §11.12)

- Z is sent in segments of at most 100 µm and XY in segments of at most
  5000 µm. **A Ctrl-C ends a move at the end of its current segment**: a
  12 mm jog stopped at X 8000.3, the end of segment 1. No `beyond 1 µm`
  read-back line all day, at the 10× or the 40×.
- Timed with `cmd /v:on /c "echo !time! & … & echo !time!"` (a plain
  `%time%` on one line is expanded once and prints the same time twice):
  8000 µm of XY in 2 segments, 5.53 s; 2720 µm of Z in 28 segments, 15.37 s;
  `smc z get` alone, 4.81 s. So roughly 0.7 s for the XY move and 0.38 s per
  97 µm Z segment (rough: the load time varies).
- Over SSH and in `cmd`, `<` and `>` are redirections: a checklist line
  with a placeholder such as `<Z − 200>` fails with a syntax error, and
  could write a file.

### The plate and the holder

- **The stand's stage frame is turned 180° from useq's for a plate with A1
  at the back left**. A drive to the estimated C5 landed on B2, and the
  reverse; the joystick moves the field towards row A (the back) at −Y and
  towards column 6 (the operator's right) at −X. Measured: `back = "-Y"`,
  `right = "-X"`, the reverse of what session 3 had inferred. Session 3's
  raw centres agree, so its plate also lay A1 at the back left. The profile
  says it now (#540). **For a plate with A1 at the back left, ask for
  `Turned 180°: A1 at the back left` in *Plate lies*** (the other choice
  reads `A1 at the front right`). The map's sides are named for the stand:
  the back at the bottom of the map and the operator's right on its left
  (the map is still drawn in stage terms, #547). The next checklist keeps
  one line that checks it: a drive to B2 lands on B2.
- The page draws the map in stage terms, so the operator sees it turned
  from the plate in front of them (#547).
- `plate-walls` at the 10× on B2, B5, C3: **residual 90.7 µm** against its
  100 µm bound, rotation −179.96°; pitch 19.509 mm between columns and
  19.496 mm between rows (`greiner-24-well` says 19.45, the maker 19.5:
  #541). Wells 15 520–15 643 µm across.
- **The plate is `greiner-662892-24-well`** (#541): the maker's drawing,
  19.5 mm between wells and a well 15.66 mm across at the bottom, for the
  SensoPlate 662892 / 662896. The same three centres fit it at **19.6 µm**
  (rotation −179.96°, `scale_error` +0.0004), where `greiner-24-well` left
  90.7. **Ask for `plate=greiner-662892-24-well` from the next session on**;
  `greiner-24-well` stays, with its 19.45 mm, for the run documents that name
  it. Not yet tried at the stand: a registration, and a `goto-well` to a
  fourth well, under the new name.
- **A plate lifted and put back moved −0.056° and about (−5, +1) µm**, and
  nothing noticed until `objective-offsets` refused (#542). A `plate-walls`
  recheck on the same captures measured it, with residuals ≤ 1.5 µm.

### First locks from the floor at the 10× in water

| Well | By-eye focus | Z after `engage` from 0 | Z sharp under lock | Offset | Units/µm |
|---|---|---|---|---|---|
| C3 | 4244 µm | 2977.52 µm | 4220.98 µm | 7849 | 6.31 |
| C2 | 4229.06 µm | 2995.10 µm | 4233.98 µm | 7808 | 6.30 |
| C2, again | — | 2995.66 µm | 4238.10 µm | 7850 | 6.32 |

- Z goes about 1240 µm away from the sample. The floor's plane follows the
  sample from well to well (sharp minus floor 1243.5 and 1238.9 µm), and
  repeats within 0.6 µm at C2.
- A console `smc autofocus engage` at a non-floor offset is always refused:
  the offsets seen locked live in the process that opened the stand, and
  each command opens it anew (D12; #546).

### The 40×

- The 40× focused by eye in C3 at 4161.14 µm, **about 60 µm under the 10×'s
  sharp plane** (4220.98).
- **The first lock from the floor did not lock** in C3, with water:
  `no lock within 5 s …; in range: no; switched off`, nothing moved
  (#539). Session 3 locked it at C4 on a plate without water, as far as is
  known.
- With PFS off, Z drifted −1.8 µm in about 10 minutes.
- `camera-calibration` refused a field with two beads ("parallel shifts:
  did the stage move?", #545) and passed on a field with more.

### Turns

- 10× → 40× moves Z by −47.32 to −47.52 µm, and 40× → 10× by +47.12 to
  +47.30 µm (5 console turns, 16 from the page). The stand restores 9370
  for the 10× and 17794 for the 40× on every turn, whatever offset was
  locked before.
- The page's turns were made near the 10×'s focus, without a drop, and the
  stand drops Z to 500 µm during the turn by itself. A turn to the 40× from
  the 10×'s focus lands about 12 µm closer to the sample than the 40×'s
  focus. The highest landing was about 84 µm above C3's 40× focus, in
  another well. Inferred: the turn is safe while the 10× is within about
  100 µm of its focus, since the working distance is 0.17–0.25 mm. The
  checklist keeps its 500 µm drop.

### The camera

| Objective | Pixel size | Step | Residual | Rotation |
|---|---|---|---|---|
| 10× | 1.12494 µm | (page) | 0.440 µm | 177.418° |
| 40× | 0.275748 µm | 100 µm | 1.38 µm | 177.499° |

Within 0.05 % (10×) and 0.14 % (40×) of session 3's.

### Scans and the page

- **A 10× scan with PFS (`required`), 218 of 218 fields in 116.3 s**, on
  C3 and C2, with one relock per well (#495). A 40× scan of C3 with PFS off,
  25 of 25 in 10.2 s; its records carry `well_dx_um` and `well_dy_um`.
- The time estimate was 2.7–3.3 times the real one: it charges the timed
  lock (1.02 s) at every field (#549).
- `objective-offsets` found every wall at the 40× with PFS off, twice. On a
  fresh registration it read B2 (+17.51, −37.97), B5 (+9.39, −31.64) and
  C3 (+14.51, −41.25) µm. The spread of 10.89 µm is over the 2.25 µm
  bound, so it was refused and nothing was written. The two wells with
  water agree within 4.4 µm, and the dry one is the odd one (#548).
- STOP on the page shows the facade's text (#544). STOP between two fields
  of a scan, then *Resume* and *Continue the scan*, finished it (#537).
  The chain on the page ran end to end. The NIS export's positions load in
  NIS-Elements.
- Two `Ti2-E__0 (-10)` load failures in a row at the page's *Connect*,
  right after a console command; the third loaded (#411).

### SSH (read-only)

OpenSSH Server on the stand's PC, key login only (the smc account has no
password), the inbound rule `OpenSSH-Server-In-TCP` set to `Profile Any`
and limited to the guide's laptop address. `sshd` is started and the rule
enabled at a session's start, and both are switched off at its end.
**`smc doctor` over SSH exits 0: PVCAM and the Ti2 hub load from an SSH
session.** Prefix smc with `set PYTHONUTF8=1&&` there, or `✓` and `µ`
arrive in the console's code page. `scp -r` copied the session's folders
(1.3 GB, 374 files) in 95 s.

### Not settled by session 5

- Why the 40× does not lock from the floor in water, and how to lock it
  (#539); then the 40× scan of two wells with PFS, a Z-stack, and the
  contracts with autofocus.
- A plate with cells at the 40× (#342, #343).
- The objective offsets on another day, on wells of one kind (#548).
- Whether beads were in view at the NIS export's points.

## Session 6 — cells at the 10× with PFS, whole wells at the 40× without it, no 40× lock

2026-11-24, the owner at the stand from 10:30 (power-on) to about 16:00 CET,
commit `d811ea0`, a guide session on a laptop beside them. Report: #620,
with the raw excerpts; the folders stay in `local/surveys/nikon-ti2/session6/`,
`local/scans/2026-11-24-train/` and `local/scans/2026-11-24/`. Two **Greiner
24 Well SensoPlates, glass bottom** (`greiner-662892-24-well`), A1 at the
back left, in turn: a practice plate until 13:45 (water and beads in B2, B3,
C2, C3, water in D1, a sticker with a printed grid inside C4, the rest dry),
then a plate with **cells** at different concentrations in B3, B4, C3, C4
(liquid in D1, the rest dry). The day was reordered at the stand: the plate
with cells came at 13:30 only. The 10× and 40×, the lever at 1.0×, the
light path on the camera port, vendor software closed. Power-on order:
stand, TI2-CTRE, Prime 95B.

### The plate and the holder

- **STOP on the page reads as designed** (#589, #616), with no plate: the
  strip and the note name what the stand refuses to stop (`PFSOffset,
  XYStage and ZDrive`). STOP idle, during Live and during a drive all
  worked; a drive to B4 stopped at the end of segment 3 of 8 (X 15025.2
  µm). The lock notes while halted could not be checked without PFS.
- **The holder's sides are right** (#540): with `Turned 180°: A1 at the back
  left`, a drive to B2 landed under B2 (the cross read "over B2
  (estimated)").
- **The SensoPlate's geometry holds** (#541): `plate-walls` on B2, C2, B5
  gave a **residual of 19.2 µm**, rotation 179.99°, `scale_error` 0.00046,
  wells 15 527–15 654 µm across (8 frames each); session 5's was 90.7 µm
  under `greiner-24-well`. On the plate with cells, on B2, B5, C5 at the
  holder's estimates: 25.5 µm, rotation 179.97°, wells 15 447–15 508 µm
  across.
- **The map is drawn in stage terms** (#547): reading it, the owner captured
  C2 where C3 was meant. B2, C2, B5 was a valid set, but this is a
  wrong-well risk in a scan's well list. The owner (translated): "We have
  to decide that the panel's view and reality are the same, otherwise it is
  confusing."
- **The scan's plate check works at the stand** (#542): before the first
  field, C2 and B5 lay within 1.0 µm of their registered centres (bound
  25 µm), and B2 and C5 within 3.2 µm on the plate with cells. **It costs
  about 17–18 s**, the stand's load included (#609). At the 40× the check
  is skipped with a warning: the offset between the 10× and the 40× is not
  measured (the profile's `[objectives]`), and a check would read it as a
  move.

### First locks from the floor at the 10×

| Well | Z after `engage` from 0 | Z sharp under lock | Offset | Units/µm |
|---|---|---|---|---|
| C3, practice | 2964.88 µm | 4231.58 µm | 7987 | 6.31 |
| C3, cells | 3000.06 µm | 4260.40 µm | 7950 | 6.31 |

- On the practice plate the lock settled in 2.8 s, with Z 1262.2 µm below
  the by-eye focus (4227.08 µm; session 5: 1266.5 µm). On the plate with
  cells, the lock from the morning's plane (4227 µm, no by-eye focus)
  settled in 2.4 s, with Z 1226.9 µm below it.
- `smc autofocus offset --to 7987` on the plate with cells was refused by
  the implied-Z check (Z target 4353.7 µm, outside the soft limits
  [10.0, 4350.0] µm). The check uses the smallest factor, 5.9 units/µm;
  the real one is 6.31. `--to 7950` passed: Z 4260.40 µm, locked, in
  range.
- Under the 10× lock the bottom varies from 8.6 µm (C4) to 36 µm (C2) within
  one well.

### The 40× and PFS

- **PFSOffset reads back the write + 1 at the 40×, at 0 and at 1** (F8,
  #621); at the 10× the same morning, 0 read back 0, twice. In C3, near
  the wall, water and beads, PFS off, by-eye Z 4149.96 µm:

  | Written | Read back at the 40× | `in range` |
  |---|---|---|
  | 17794 (the stand's own) | 17794 | **yes** |
  | 14000, 10000, 8000, 6000, 4000, 3000, 2000, 1000 | as written | no |
  | 0 | 1 | no, at every Z tried (below) |
  | 1 (the floor set to 1.0 for the probe) | 2 | not read |

  `in range` held at 17794 only. At offset 1, Z moved to every target from
  10 to 200 µm under the by-eye focus (10, 20, 30, 40, 60, 80, 100, 150,
  200), and `in range` was no at every one.
- So `autofocus offset --floor` refuses ("offset 1 although 0 was asked",
  D16) and `engage` refuses (offset 2 has not been seen locked at the 40×
  since the stand was opened). **No first lock from the floor can be tried
  at the 40×**, and the probe of #539 ended with its reads. The floor's
  one-line change in the profile, the owner's decision for the probe, was
  restored with `git checkout`. The probe left the 40×'s offset at 2; the
  stand restores 17794 at the next turn to the 40×. #621 blocks #539.
- **The dry control was not glass and air** (F9): C4's sticker is glass and
  adhesive. By-eye Z 4228.28 µm; `in range` no at 17794, 6000 and 2000. It
  cannot stand for session 3's dry C4.
- **The condenser follows the objective** (F13, #628): `2-Ph1` for the 10×,
  `7-N2` (dry DIC) for the 40×. The page cannot switch it: no role takes a
  condenser turret (`roles.py` leaves it out of the heuristics).

### Turns

- 10× → 40×: Z 3731.74 → 3684.16 µm (−47.58 µm), the offset 7987 → 17794.
  40× → 10×: Z 2999.72 → 3046.86 µm (+47.14 µm), the offset 2 → 9370
  (session 5: −47.32 to −47.52 µm and +47.12 to +47.30 µm). The stand
  restores 9370 and 17794 again, whatever offset was left.
- Each console turn dropped Z on its own line first (`smc z move 3732 &&
  smc objective set … --confirm`; 3000 µm before the return to the 10×).
- **The turret is unchanged** (owner, and `smc objective list`).

### The camera

`camera-calibration`, lever 1.0×, binning 1:

| Objective | Pixel size | Step | Residual | Rotation |
|---|---|---|---|---|
| 10× | 1.12432 µm | 396.9 µm | 0.68 µm | 178.33° |
| 40× | 0.277555 µm | 97.5 µm | 0.42 µm | 178.32° |

The 10× ran on beads in B2 (2.6 s), the 40× from the Stand screen at C3
near the wall (three runs of 2.5–2.7 s); `mirrored` false in both.

- **The camera turned by about +0.9° since session 5** (F4): 178.33° and
  178.32°, against 177.42–177.50° in sessions 3 and 5. Someone had worked on
  the microscope (owner); the turret is unchanged. **Inferred:** the camera
  was turned on its port. **Any calibration older than 2026-11-24 is
  suspect for rotation.**
- The 10×'s pixel size agrees with session 3 (1.12432 against 1.12447 µm).
  The 40×'s is **+0.51 %** on session 3 and **+0.66 %** on session 5; its
  field is 391.9 µm.
- The Stand screen's *Calibrate the camera* at the 40× on a plate
  registered at the 10× keeps its result in `calibrations/position-3.json`,
  with the routing note, as designed (#619). The page then shows `Camera
  calibration done in 2.5 s` and no pixel size or rotation (F7, #627).
- **On the plate with cells the 10× calibration refused at every field
  tried** (F14, #625), in phase contrast (Ph1): "the two moves gave
  parallel shifts", the probe frames spanning 6674 and 6574 counts. It
  passed at once on beads in the morning. Not Ph1 and not cells as such:
  the fields held almost nothing and the camera's own pattern won the
  correlation (measured offline on that afternoon's scan, m3 §4.4). The
  page did not show the refusal; the morning's calibration was reused
  with `from_run_doc`. A reuse from the run document that is itself
  `--run-doc` refuses as "still running or interrupted" and leaves its
  calibration `failed` (F15, #626).

### Scans and the page

- **10× scans with PFS (`required`)**: 218 of 218 fields on C3 and C2 in
  134.6 s, and **436 of 436 on B3, B4, C3, C4 in 267.9 s**, every field
  locked, 4 relocks. **0.54–0.57 s a field.**
- **The estimate was short** (F6, #549, #609): the fields took
  117.2 s against `estimate_s` 89.7 (1.31×), the whole stage 134.6 s (1.50×).
  Session 5's estimate was 2.7–3.3 times long. The estimate leaves out each
  frame's write, about 0.13 s a field; the plate check's 17 s is the rest.
- `timing` in C3, 15 samples, 5.9 s: stage move 133 ms + 66.9 ms/mm, snap
  167 ms (session 5: 133.8 ms + 63.35 ms/mm, 165.7 ms). The refocus, 400 ms,
  is assumed: the autofocus was off, and the plugin does not switch it on.
- **A whole well tiled at the 40× without PFS: 1544 fields in 527.4 s (C4)
  and 534.7 s (C3), 0.34 s a field, 0 failed, twice** (`scan-plan`
  `coverage=1`, `autofocus=off`, no sweep, Z from a by-eye focus at the
  well's centre; Z read 4137.2–4137.6 and 4131.3–4131.7 µm). The three C4
  frames the guide looked at hold cells sharp enough to read; one shows a
  dried residue.
- **The 40× per-field sweep never moved Z** (F16, F17, #622). With
  `cell_focus=per-field`, 10 µm, 1 µm step (21 planes) and PFS off, it adds
  **7.5–8.5 s a field** (a Z move and a snap per plane) and found a peak on
  0 of 25 sweeps (practice C3) and 0 of 24 (B4, cells). `MIN_RISE = 0.05`,
  chosen on the demo, calls every real 40× sweep flat: the sweeps'
  (max − min)/max is 0.78–3.93 % on cells (median 2.03 %) and 0.36–5.68 %
  on beads, with the best plane anywhere in 4–19 of 21 on cells, mostly
  8–11. One sweep move failed (`FocusDriveOffTarget`: Z read 4198.30 µm
  after a move to 4199.30 µm, exactly the previous plane), one in 504.
  **Inferred:** a read before the stand updated its position.
- **With PFS off the sweep is centred on the scan's start Z at every
  field** (F11, #623), while the 10× lock shows the bottom varying 8.6–36
  µm within a well and the sweep reaches ±10 µm. The owner (translated):
  "Why does a 40× scan take so long? NIS is faster … otherwise searching
  for the cells at the 40× before an experiment saves no time compared with
  doing it by hand." Without the sweep a whole well takes 9 min.
- **The 40× frames with cells use about 2 % of the camera's range at 10
  ms** (median level 1 360–2 159, contrast 256–296 counts, in 40 frames
  drawn from each scan), against a median level of 17 566 and a contrast of
  10 093 at the 10× on the same plate.
- **A map click is refused while Live runs**, as designed (m5 §5.2); the
  owner expected to drive while watching (F1). The page's image view is too
  small to judge cells: "We really need a bigger screen to see the images"
  (F12; #627).
- **Six `Ti2-E__0 (-10)` load failures** in the day (F5, #411): twice
  before `autofocus offset`, twice before `scan-plan`, once at the page's
  *Connect* and once before `nis-export`. Each time the next command loaded.
- **From the third *Connect* of the page on, every line of its console is
  printed twice, and 951 DEBUG lines of other libraries follow** (F18,
  #624). Bokeh's module-level `logging.debug()` calls
  `logging.basicConfig()` while the root logger has no handler; smc's
  handler is on the `smc` logger only, and pymmcore-plus leaves the root at
  DEBUG. A console flooded this way risks FM-62 (a blocked console blocks
  the loop that handles STOP).

### Cells and the deliverable

- `cells` (`cell_classes_model-cat-v2.pth`, on the stand's CPU): **0.70 s a
  frame at the 40×, 0.77 s at the 10×** (436 frames in 343.9 s). Counts by
  class, single / doublet / debris, at the 10× on the plate with cells:
  B4 10 / 7 / 95, B3 7 / 3 / 27, C3 2 / 9 / 29, C4 2 / 12 / 93. At the 40×,
  B4 on 24 frames: 49 / 9 / 8, where the 10× gave 10 / 7 / 95 on 109 frames.
  At the 40× on the practice plate, the beads of C3 count as debris
  (2 / 1 / 3).
- **The deliverable's geometry passes at the 40×** (#198): `cells`,
  `select_fields.py` (4 stops), `nis-export` (4 positions, `z_mode z`, no
  `pfs_offset`), loaded in NIS-Elements at the 40×. NIS shows the file's X,
  Y, Z, its µm values read as mm. A frame saved at each point shows the same
  beads as smc's frames, shifted by 2–37 µm (the beads float; one fibre was
  gone). A sign, origin or unit error would move them by millimetres. Its
  repeatability waits for cells fixed on the glass.
- NIS-Elements' XY position list opens and loads session 5's file. The NIS
  pass with cells was not done: the 10× list (8 positions, `z_mode
  pfs-offset`) and the 40× list (5 positions, `z_mode z`) were exported,
  neither was loaded.

### SSH (read-only)

`smc doctor` over SSH exits 0 again (Z 484.82 µm). It needs `SMC_PROFILE`
set (`set SMC_PROFILE=nikon-ti2&& set PYTHONUTF8=1&& smc doctor`), or `-p`
after the command; `smc -p … doctor` is refused. The guide read the
run documents over SSH until 16:59, when the laptop left the institute's
network; the laptop's VPN address cannot reach port 22. The stand's folders
(1.0 GB and 13 GB) came back from a network disk the same evening.

### Not settled by session 6

- Why the Ti2-E reads PFSOffset back +1 at 0 and 1 at the 40×, and how to
  take a first lock there (#621, #539); then a 40× scan with PFS, a Z-stack
  and the contracts with autofocus.
- Where a 40× field's focus comes from while PFS cannot lock, and the
  sweep's flatness bound (#623, #622).
- A dry glass and air control at the 40× (F9); a 40× by-eye focus at Z
  4208.36 µm, 58 µm above the probe's 4149.96, was not located.
- The objective offsets (#548, not run), the plate check twice and on a
  lifted plate, the route on the Results screen.
- The NIS pass with cells, and the deliverable's repeatability (#198).
- A condenser role (#628) and a 10× calibration on cells in phase contrast
  (#625).
- The put-back: at 16:59 the plate was still on, the 40× in place with the
  condenser at N2, and the 40×'s PFS offset at about 2. Whether the offset
  was set back to 17794 for NIS users, and whether `sshd` and its firewall
  rule were switched off, is not known.

## Session 7 — a 40× scan of cells into NIS, PFSOffset as written without a plate, no offsets

2026-12-01, the owner at the stand from about 10:35 CET, commit `f8d0452`, a
guide session on a laptop beside them until after 16:08. Report: #737, with
the raw excerpts. The folders stay in `local/surveys/nikon-ti2/session7-guide/`,
`local/surveys/nikon-ti2/session7/` (the consoles, copied the next day) and
`local/scans/2026-12-01/` (plate 1). Plate 2's scan folder,
`local/scans/2026-12-01-p2/`, stayed on the stand. Two
**Greiner 24 Well SensoPlates, glass bottom** (`greiner-662892-24-well`), A1
at the back left, in turn:

1. plate 1: **cells in B5 and C5**, an old experiment's water in C3 and D1,
   the rest dry;
2. plate 2, from about 16:00: **cells in B5 only**.

The owner reordered the day twice at the stand: first a 40× scan whose list
an experiment in NIS uses, then a second plate set up fast. The PFS lock, the
10× focus map and the 40× scan of the fields `low-mag-survey` chose were
dropped.

### The stand is shared

- At arrival, another user's plate was on the stage and the 40× in place
  (offset 17794, Z 484.88 µm). Whoever comes next finds the stand as the
  last user left it.
- **NIS-Elements left PFS on** (`autofocus on, not locked; in range: no`),
  and the 40×'s offset at 8, the experiment's own, set in NIS on purpose.
  Nonetheless, at the next turn to the 40× the stand restored **17794**, not
  8. **Inferred:** the offset the stand restores per objective is not the
  last one NIS writes.
- The stand's checkout held a local change to `profiles/zeiss-observer7.cfg`,
  left as found.

### The 40× and PFS

- **Without a plate, PFSOffset reads back as written at both objectives**
  (PFS off, `in range: no`, Z unchanged), after a power-on:

  | Written | 10× | 40× |
  |---|---|---|
  | 0, 1, 2, 3, 10, 100 | as written | as written |
  | the stand's own | 9370 | 17794 |

  Session 6's write + 1 at 0 and 1 at the 40× (#621) is not reproduced.
  Session 6 differed in three ways: a plate with water, near C3's wall,
  `in range: yes` at 17794; writes going down from 17794; and no fresh
  power-on. The repeat with a plate was dropped.
- **The 40×'s by-eye focus at C5 landed 47 µm above the glass** (F10, F16,
  #731): 4222 µm, 27 µm *above* the 10×'s by-eye focus (4195.0). NIS showed
  the same field sharp at 4174, and smc then read 4174: smc and NIS share one
  Z scale. Coming up from 4150, the first sharp plane was **4172.0 µm, 23 µm
  under the 10×'s by-eye focus**. Plate 1's 40× scan and its list were taken
  at the upper plane.

### Turns

- 10× → 40×: −47.58, −50.02 (from the 10×'s focus minus 500 µm) and
  −47.34 µm; 40× → 10×: +47.32, +47.02, +47.08 µm. The stand restored 9370
  and 17794 at every turn; one turn back to the 10× read "from 8 to 9370"
  after NIS (above).
- The condenser was turned by hand: Ph1 for the 10×, N2 for the 40× (#628).

### The camera

| Objective | Pixel size | Rotation | Residual | Where |
|---|---|---|---|---|
| 10× | 1.125514 µm | 178.456° | 0.90 µm | cells in C5, Ph1, 4.4 s |
| 40× | 0.2775545 µm | 178.3158° | 0.42 µm | reused from session 6 |

- **The 10× calibration on cells passed** by #649's sparse second look (the
  peaks 3.3 and 1.8 times the next, 1.5 asked); the return could not be
  checked. Session 6 refused every field of cells (#625).
- **Against session 6, the camera turned by +0.13° and the pixel grew by
  0.11 %** in a week: under the 0.2° that marks a turned camera, and 0.45 µm
  at a 40× frame's edge.
- **The 40× calibration failed on a field of 2 cells** (probe frames
  spanning 348 and 353 counts, peaks 1.6 and 1.2 times the next). Session 6's
  was reused. Everything that read the reuse afterwards dated it 2026-12-01,
  not 2026-11-24 (F15, #735).

### The plate

- **`plate-walls` from B5 and C5**: residual **21.0 µm** (plate 1) and
  **12.5 µm** (plate 2), rotation 179.98° both times, with every centre
  recorded at the holder's estimate. The estimates lay 111–189 µm from the
  registered centres. Air bubbles lie along the walls of B5 and C5.
- **It lost the +X side of a column 2–3 well twice** (F9, F21, #732): C3 on
  plate 1 (an old experiment's water, seen moving at the edge when X moved)
  and B2 on plate 2 (dry). No frame of a lost side is kept.
- **`objective-offsets` lost B5's −Y wall three times** (F14, #548), in the
  frame centred on it: once from Z 4222, twice from the glass plane. The
  third run started at the −Y wall's own frame position, where the second had
  stopped. No offset was measured; the 40×'s positions stay uncorrected.
- **The scan's plate check passed at the 10×**: 18.4 and 15.0 µm (bound
  25 µm), about 15 s before the first field (#609).

### Scans, cells and the deliverable

- **40× scan of C5 at a fixed Z from the page**: 169 fields (`coverage=0.3`
  is a fraction of the well's width: 13 × 13), **58.7 s, 0.35 s a field**, 0
  failed. **10× scan of B5 and C5 without PFS**: 218 fields in 112.1 s,
  **0.44 s a field** (session 6, with PFS: 0.54–0.57).
- Two Z reads of the 10× scan, at edge fields C5_0087 and C5_0107, read
  4196.3 µm against 4204.2–4204.3 at every other field; the next field read
  4204.26. PFS was off and no Z move was sent. Not explained.
- `cells` (v2, the stand's CPU): **0.84 s a frame at the 40×, 0.75 s at the
  10×**. Detection during a 40× scan would fall 2.4 times behind it on this
  CPU (#716, #686). At the 40×, C5 gave 55 single, 12 doublet, 111 debris. At
  the 10×, B5 gave 2 / 23 / 29 and C5 1 / 17 / 30: v2 calls almost every cell
  a doublet or debris there (F20, #736). So `most-cells` on singles chose 3
  fields from the 10× scan, and **`low-mag-survey` chose 150 a well** (300
  positions, `z_mode none`, in 274 s).
- **The chain from a 40× scan to NIS ran end to end**: `cells`, `route` (10
  stops), `nis-export` (`z_mode z`), the list loaded and each stop visited
  in NIS at the 40×. Stop C5_r005 held no cell, and the others held cells
  "not really centred" (owner). No frame was saved, so the geometry was not
  measured; the upper plane (above) fits what was seen.
- **Plate 2, B5 at the 40×**, focused up from below to 4160.7 µm (36 µm
  under the 10×'s by-eye focus, 4196.5):
  - the scan: **1201 frames in 412.7 s, 0.34 s a field**, at a fixed Z;
  - `cells`: 907 s (0.74 s a frame), **903 single, 259 doublet, 404 debris**.
    At the 40× v2 finds singles; F20 is a 10× matter;
  - `route`: **150 stops, 2–8 single cells each**, 118.1 mm of path, 379
    singles left uncovered;
  - `nis-export`: 150 positions, `z_mode z`. Whether the evening's
    experiment in NIS used this list, and where its stops landed, is not
    recorded.
- **No `Ti2-E__0 (-10)` load failure in the day**, in the console or the
  page's logs (#411).
- **The owner (translated): "In general this procedure is far too long; users
  are in a hurry to run their experiment, because the cells age fast."**
  Plate 1 took 52 min from the plate on to the first useful scan, about 4
  min of it acquisition and computation (#733).

### SSH (read-only)

The OpenSSH server had been reinstalled since session 6. The reinstall reset
the firewall rule to its default profile, `Private`, so port 22 timed out as
in session 5; `-Profile Any` opened it, and the key was still accepted. The
laptop left before the checklist's last step: `sshd` and its rule stayed
open, limited to the laptop's address of the day, and the stand's folders
were not copied.

### Not settled by session 7

- The first lock at the 40× (#539), and PFSOffset's read-back with a plate in
  water at the 40× (#621).
- The objective offsets (#548), on wells with clean walls; the +X walls of
  columns 2–3 (#732).
- Where the 40× stops of a list land on cells fixed on the glass: a NIS pass
  with a frame saved at each stop.
- The 10× focus map, `cell_focus=map` and `fields_from` at the stand
  (#634, #637, #688); a whole well at the 40× from the page; a Z-stack.
- The plate check twice and on a lifted plate.

## Session 8 — both calibrations kept, the recipe to the 40× turn, no baseline

2026-12-07, the owner at the stand from 12:21 to about 17:17 CET, commit
`4d37628`. **The guide ran on the stand's PC itself** (local file reads, no
`gh`, no SSH used), not on a laptop beside it. Report: #836, with the raw
excerpts. The folders stay in `local/surveys/nikon-ti2/session8/` (the
consoles, the kept calibrations), `local/surveys/nikon-ti2/session8-guide/`
(the checklist, the notes) and `local/scans/2026-12-07/`. One **Greiner 24
Well SensoPlate, glass bottom** (`greiner-662892-24-well`), A1 at the back
left, cells in medium in at least two wells. C3 was used throughout; what each
well held was not recorded. The plate stayed on, unmoved, from about 13:12.

The goal was round 1 of #733's baseline: one whole well at the 40× through
*Run the recipe*, to the list in NIS. It did not end. `b1` stopped at the
40×'s focus (F16), and its rerun `b1-2` at the scan's plate check (F20). The
PFS protocol (`nikon-ti2-pfs.md` §6) was not reached.

### Z: end reads about 8 µm off the target (#838)

- **An end read lands 7.3–8.1 µm from its target, in either direction, and
  smc says nothing.** 145 page jogs and 18 other moves were read against their
  targets:
  - 19 reads are ≥ 1 µm off. Seventeen of them sit at 7.28–8.06 µm, none
    between 1.24 and 7.28.
  - `smc z move 4100` read 4107.28 three times, from different starts.
  - Page jogs: 3 of 145 missed. `smc z move` and the turns' drops: 8 of 18.
  - PFS was off at every miss, and the knob was not touched.
- **At rest too.** Z reads 8 µm off with no command and comes back by itself:
  - 4092.06 was read by 12 separate processes over 10 min, after a move whose
    end read was 4100.00;
  - 4130.10 at the end of a Live read 4137.98 at the turn seconds later;
  - a turn's drop was refused by the segment guard at 4036.12 for 4044.12.
    Z read 4044.02 a minute later.
- **The turn's measured step inherits the error**, because Z comes back to
  "before plus the step":
  - the first turn of the day read +39.30 µm for the stand's +47.2;
  - 10× → 4× read +0.74 for session 3's +8.7.

  So a step misread by 8 µm can bring the new objective 8 µm nearer the sample.
- **Seen once before.** Session 7's 10× scan read 4196.3 at two fields against
  4204.2–4204.3 elsewhere: the same 7.9 µm, recorded there as not explained.
- Not settled: a drive that lands or rests 8 µm away, or a read 8 µm off. A
  focus score at the 40× is the independent witness (#838's protocol).
  ZDrive's `Speed` and `Tolerance` were last read on 2026-10-14.

### Turns

- **#776 works, with and without a plate.** Z goes down to 3700 µm, the turret
  turns, and Z comes back to where it was plus the stand's step. Measured at
  10× → 40×: −47.34, −47.38, −47.46 µm; at 40× → 10×: +47.10, +47.20,
  +47.22 µm. #753's condenser followed every turn: `2-Ph1` for the 10×,
  `7-N2` for the 40×; the 4× has no position in `[condenser]`.
- **Durations**: 12.4 s inside the recipe with a plate (drop, turn, return,
  condenser). From the console, smc's start included: 12.8 and 14.6 s, and
  7.9 s without a drop.
- **The stand restores its own offsets at every turn**: 9370 at the 10× and
  17794 at the 40×, whatever the knob had set (7057, 7554). Turning away from
  the 10× and back undoes a floor written there. The 4× kept the 10× lock's
  offset, 7554 (inference).
- The 10×'s offset read 7803 at a turn at 14:39 with no smc line that writes
  it. Only the stand's knob or button could have.

### PFS at the 10× (#839)

- **First lock from the floor**: 2.4–2.5 s, Z −1100 µm (three times). Relock
  at a seen offset: 1.0 s.
- **The offset → plane law at the 10×**, from three independent points:
  - offset 0, from 15 jog starts;
  - 7057, from the map's 109 fields;
  - 7554–7556.

  It reads **Z ≈ 3020.3 + 0.1575 × offset µm**, good to about 4 µm over 7500
  units. 9370 would name Z ≈ 4496, about 280 µm above the cells of this plate.
- **Under a lock the page's Z buttons relock to the offset's plane**: 15 jogs,
  each starting from 3018.8–3021.1. So the lock is set with the knob, at the
  stand. Measured here for the first time: `docs/ui/plate-page.md` said "may".
- The knob swept the offset from 0 to 7545 in about 2 min, 73 values read.
- **An engage from 85 µm under the lock's plane** drove Z to it in ≤ 0.31 s and
  tripped `max_engage_excursion_um` (50 µm) at 4215.64.
- The knob's last offset, 7556, was 11 units past the last value smc read, so
  the page refused to engage there: "not seen locked".

### The camera (kept per stand, #773)

| Objective | Pixel size | Rotation | Residual | Where |
|---|---|---|---|---|
| 10× | 1.125179 µm | 177.530° | 0.11 µm | cells in C3, Ph1, 2.7 s; X/Y scales 0.03 % apart |
| 40× | 0.278350 µm | 177.412° | 1.05 µm | a sparse field, 4.1 s; response 0.445; X/Y 1.05 % apart (#841) |

- **The camera turned by −0.93° since session 7** (178.46°), the size of
  session 6's event. Who worked on the stand is not known. The 40×'s rotation
  agrees with the 10×'s.
- **The kept 10× calibration, checked on the plate by the recipe**: −0.09° and
  −0.20 %, then +0.10° and +0.10 % (0.5° and 1.5 % allowed).
- The 40×'s field was the one the 10× calibration left: no XY move was made at
  the 40×, and the field search accepted its first field.

### The plate and the walls (#837)

- **`plate-walls` with wells chosen by smc (#775)** registered on B5, C3, B3
  twice: residual 24.7 and 23.3 µm, rotation 179.915° and 179.921°, scale
  error −0.07 %. B2 and C2 were passed over both times.
- **The holder's estimate** lies 0.19–0.26 mm from the registered centres, in a
  consistent direction, about (−63, +203) µm.
- **The scan's plate check** passed at Z ≈ 4130 (B5 2.4 µm, C3 4.1 µm; bound
  25 µm, 17.5 s).
- **At the cells' plane (≈ 4211–4215) the +X walls of B2, B5, C2 and C5 were
  lost**: the registration failed, and so did the plate check before the scan.
  - The frames show each wall sharp and in place.
  - The detector keeps a line only if it *starts* above the frame's midpoint
    between its 2nd and 98th percentiles. Near these walls the inside of the
    well is a dim plateau (472–525 counts on a black of 100), and the wall's
    bright rim sets the 98th percentile.
  - From 4130 to 4215 the rim brightens by about 20 %; the midpoint follows it
    (500 → 562) and the plateau does not (512 → 522).
  - B3 and C3's insides read about 1000 and pass at every Z.
  - Why the insides near these walls read dim on this plate is not settled:
    sessions 6 and 7 found B2's and C2's +X walls with bright insides.
- The wall frames' sidecars record `x_um` and `y_um`, not Z.

### Focus planes in C3

| Plane | Z (µm) |
|---|---|
| cells, 10× | 4211.48, 4215.98, 4211.64 (by eye, then twice under the lock) |
| cells, 40× | ≈ 4195, 4198.58 |
| 10× minus 40× on cells | 16.5, 17.4, 13.1 µm (session 7: 23) |
| `b1`'s 10× focus by eye, lock and map | 4118.5; 4123.5–4135.5 (rms 3 µm over the well) |

- **`b1`'s plane is about 80 µm under the cells**, and its frames show small
  round objects with rings and no cell layer. Inferred: the glass bottom's
  lower face. #731's check refused the 40× start against this map 70 min
  later (#840).
- The operator's first pass went up to 4202.86, 9–13 µm short of the cells,
  and turned back.

### Scans, the page and the recipe

- **The 10× map of C3 under the lock**: 109 fields in 68.3 s, all `locked`,
  465 ms a field (move 270, focus 10, snap 173, write 11 ms). The first field
  took a 1.55 s move and a 1.12 s focus. The well is flat to about ±2 µm over
  15 mm.
- **Live** runs at 5.5–5.9 frames/s at 10 ms exposure. A `DiaLamp` error −9 in
  `snapImage()` ended Live five times in 2 min, then never again in the day
  (#843).
- **A second smc process cannot open the stand while the page holds it**: the
  load fails on PVCAM's `pl_cam_open`, which the message names instead of the
  page (#411).
- **The recipe's own time**, from the plate to the 40× turn in `b1`: 2.2 min
  of 70.6. The rest was the operator's asks: 52 min of it was an ask waiting
  for an operator away from the stand, at the knob's step.
- `recipe_times.py` leaves the recovery between a failed pass and its retry
  out of every step, and counts only the asks as operator actions (#842).
- **The page's `-v` logs carry no time on any line** (#639).
- `chcp 65001` works in `conhost`: `type` shows `µm`, `✓` and `✗` as written.

### SSH (read-only)

The guide ran on the stand and used no SSH. `sshd` nonetheless ran all day,
set to start automatically, with its rule enabled for one address.
`Stop-Service sshd` typed in `cmd` fails: it is a PowerShell command. At
17:10 `sshd` read Stopped, still `Automatic`, and the rule was still enabled.

### Not settled by session 8

- Round 1 of the baseline (#733); the list in NIS on cells, with frames saved
  at each stop.
- The cause of the 8 µm reads (#838).
- The first lock at the 40× (#539) and PFSOffset's read-back with a plate in
  water (#621): the PFS protocol was not reached for the second visit running.
- The kept 40× calibration checked on a plate (#841).
- The recipe on two wells with a STOP (#777, #810).

## Session 9 — the operator's tool at /, from the plate to the 40× ask, the 10× locked high

2026-12-08, the owner at the stand from 15:17 to 15:53 CET, commit `6991d48`.
The guide ran on a laptop beside the stand, with read-only SSH. Report: #884,
with the raw excerpts. The folders stay in `local/surveys/nikon-ti2/session9/`
(the consoles), `local/surveys/nikon-ti2/session9-guide/` (the checklist, the
notes) and `local/scans/2026-12-08-s9/`. Session 8's **Greiner 24 Well
SensoPlate, glass bottom** (`greiner-662892-24-well`) was still on the stage,
lid on, with cells in C5 and B5. What the other wells held was not known: the
owner's decision was that smc must calibrate whatever they hold. The analysis
track's FOV experiment had used the stand that morning, and left the 10×, its
offset 9370 and PFS off.

The goal was one walk of the operator's tool at `/` (#872) on C5, from
*Connect the stand* to the recipe's ask at the 40× (step 11 of 16). It was met
with no ended step, no refusal and no retry. The 40× ask was not answered.

### The tool's walk (#872, #870)

| From (CET) | What | Time |
|---|---|---|
| 15:31:53 | *Connect the stand*, the plate ask answered | 59 s |
| 15:32:54 | the 10× ask: focus by eye, the lock, the knob, 5 s hands off | 7 min 11 s |
| 15:40:05 | smc alone, steps 5–11 | 2 min 10 s |

- **#870 registered at the 10×** and passed over the 4×, which has no kept
  calibration. Session 8's kept 10× calibration was checked on the plate:
  −0.05° and −0.02 %. The camera has not turned since session 8.
- Session 8's `b1` took 70.6 min over the same steps.
- The turn to the 40× came back from the **last field's** Z, 4227.40: 6.6 µm
  under C5's centre and 10.6 µm under the lock. The 40× ask started 23 µm
  under its focus.

### The walls at the cells' plane (#837)

- **`plate-walls` registered at the cells' plane** (Z 4238.5–4238.8) on wells
  of smc's choice: B2, C5, B4 (session 8: B5, C3, B3). Residual 27.1 µm,
  rotation 179.898°, scale error −0.015 %, 28.9 s. No wall was lost; session 8
  lost every +X wall at this plane.
- C5, the well with cells, fits worst: rms 26.3 µm, against 6.5 (B2) and
  14.7 µm (B4).
- The holder's estimate lay 0.13–0.20 mm from the registered centres.
- **The plate check** passed at the same plane: B2 0.67 µm, C5 5.29 µm (bound
  25 µm), 20.4 s.

### The 10× lock and the 40×'s focus (#839, #840, #885)

| Plane in C5 | Z (µm) |
|---|---|
| cells, 10×, by eye | 4234.60 |
| the lock, after the knob (offset 7669) | 4238 on the strip |
| the 10× map under the lock, 109 fields | 4226.14–4239.76; 4233.98 at the centre |
| cells, 40×, by eye (the stand's knob) | 4203.14 |
| 10× lock minus 40× on cells | 35 µm (session 8: 13.1–17.4; session 7: 23) |

- **The 10× lock sat about 18–20 µm above the cells** (inferred, from two
  independent reads; no Z-stack was taken):
  - the 40×'s difference, 35 µm, against 13–17 µm in session 8;
  - the knob's offset, 7669, against 7545–7556 on cells in session 8:
    +113 to +124 units at 0.1575 µm a unit.
- **The likely cause is the tool's Live image** (#885): 520 px high, no
  *Enlarge*. A cell spans 3–5 screen pixels at the 10×. The operator stepped
  +1 µm through 4210–4215, the cells' plane by both reads, and went on. At
  the 40× the owner found the focus easy.
- **First lock from the floor** through the tool: 2.4 s, Z down to about 3020.
  Relock at the knob's offset after the 5 s hands off: 1.0 s, no refusal.
- **Under one offset Z spans 13.6 µm across C5**: a plane tilted 0.5 µm/mm,
  and ±6 µm around it (rms 3.0). Session 8's law gives 4228.2 for 7669, the
  low end of the map. So the law holds near where it was fitted (C3), and the
  offset, not Z, is what is the same from well to well (inferred).
- 30 of the map's 108 neighbouring fields read exactly the same Z (session 8:
  32). That is either PFS holding Z within its dead band or a read not
  refreshed. Not settled.

### Z reads and turns (#838)

- **No end read lay 1 µm or more from its target**, and no WARNING was printed:
  13 page jogs, `smc z move 4150` (4150.00, then 4149.92) and two turns with
  their 6-segment drops and returns. Session 8 read nineteen 7.3–8.1 µm off.
  What differed is not known.
- `smc doctor` reads `focus ZDrive: Speed 2.50mm/sec, Tolerance 0.000um` and
  `xy stage XYStage: Speed 25.00mm/sec, Tolerance 0.000um`.
- The turns' steps: 10× → 40× −47.50 µm, 40× → 10× +47.08 µm, both in their
  bands. The stand restored 17794 and 9370, whatever the knob had set.
- The recipe's turn took 8.9 s with a plate (drop, turn, return, condenser).

### Scans and the page

- **The 10× map of C5**: 109 fields, all `locked`, 589 ms a field (move 276,
  focus 10, snap 292, write 11 ms). The snap took 292 ms against session 8's
  173 ms at the same 10 ms exposure. Why is not settled.
- **Live** ran 430 s in all and no snap failed (#843's retries were not
  needed). The 40× Live ran at 5.9 frames/s.
- `cmd` prints an unset variable as typed (`[%SMC_STAND_DATA%]`, not `[]`).
- The account's home holds a space: an unquoted `%USERPROFILE%` path splits
  in two and reads "cannot find the path".

### SSH (read-only)

Opened by the operator for the laptop's address at the start. The guide read
the page's log and the run document, and copied the two folders. At 15:53
`sshd` read Stopped, its rule was disabled, and port 22 no longer answered
from the laptop.

### Not settled by session 9

- Round 1 of the baseline (#733): the 40× ask answered, the scan, the list, NIS.
- **The 10× → 40× difference on cells**, measured from sharpness peaks rather
  than by eye (`focus-on-cells` at both objectives in one field). It decides
  whether session 9's 35 µm was the 10×'s error.
- The cause of session 8's 8 µm reads (#838).
- The PFS protocol (#539, #621), not reached for the third visit running.
- The kept 40× calibration checked on a plate (#841). Two wells with a STOP
  (#777, #810).

## Session 10 — from the plate to an exported list on one well, the 10× to 40× shift wrong

2026-12-15, the owner at the stand from 15:40 to about 18:05 CET, commit
`5dba1d9` (plate-to-nis v10). The guide ran on a laptop beside the stand, with
read-only SSH. Report: #1049, with the raw excerpts. The folders stay in
`local/surveys/nikon-ti2/session12/` (the page logs; the names `session10` and
`session11` were taken), `local/surveys/nikon-ti2/session10-guide/` (the
checklist, the notes) and `local/scans/2026-12-15-s12/`.

The plate was an old Greiner 24-well glass-bottom one
(`greiner-662892-24-well`), with water in B3 and C3, a grid sticker in C4 and
**no fresh cells**. The recipe went from the plate to the exported list for
the first time, on one well, B3. Two wells failed in `well-planes`. The list
was not loaded in NIS-Elements.

**Two visits before it were on no issue**, and are known from their files only:

- 2026-12-09, 12:43–13:33, well B2, v5 (`session10/`, `2026-12-09-s10/`);
- 2026-12-10, 14:40–15:00, well B3, v5 (`session11/`, `2026-12-10-s11/`).

Both stop at the 40× ask. The objects, the route and the list were then made
by hand from the console.

### The complete run, one well

| From (CET) | What | Time |
|---|---|---|
| 17:04:43 | the plate ask, the 10× ask (focus, lock, knob) | 1 min 6 s |
| 17:05:49 | smc alone: check, walls, relock, plate check, map, turn | 1 min 50 s |
| 17:07:39 | the 40× ask, discussion with the guide included | 14 min 46 s |
| 17:22:25 | smc alone: 40× calibration check, 10×→40× shift | 24 s |
| 17:22:49 | smc alone, no move: `dark-objects`, `low-mag-survey` | 4 min 4 s |
| 17:26:53 | the choice screen, while the shift was checked | 33 min 6 s |

- smc's own time is 6 min 18 s, of which 4 min is computing on the PC:
  `dark-objects` 101 s for 109 frames (0.92 s each), `low-mag-survey` 142 s.
- The map: 109 fields, all `locked`, 456 ms a field (move 268, focus 10, snap
  168, write 10 ms). The snap took 280 ms on 2026-12-09 and 168 ms on
  2026-12-10. Session 9's 292 ms is still not explained.
- Registration: rotation 179.98°, residual 23.6–24.5 µm, on B2, C5 and B4. The
  plate check passed at 0.3 µm.
- The kept 10× calibration of session 8 still holds: −0.10°, −0.06 %. The kept
  40× one: −0.01°, −0.79 %.

### The 10× to 40× shift (#1043)

| Source | dx, dy to add (µm) |
|---|---|
| `objective-shift`, from the wall's edges in B3 | −48.1, +51.2 |
| the same frames, from the droplets seen at both objectives | **+17, −38.5** |
| typed by hand on 2026-12-10, B3 of another visit | +1, −38 |
| typed by hand on 2026-12-09, B2 of another visit | −5, +44 |

- **`objective-shift` is about 110 µm wrong and reports no problem.** The wall
  shows a soft dark band at the 10× (Ph1) and a sharp edge elsewhere at the
  40× (DIC), so each circle fits its own edge well (rms 2.4 µm).
- `nis-export` applied the wrong value to the list of 10 positions.
- The two vectors typed by hand have opposite signs in Y. The files do not say
  which is right.

### The 10× focus, PFS and the offset (#839, #840, #1047)

- **The offset law's constant moves with the plate.** Z read under the lock,
  minus the law of session 8:

  | Visit | Well | Offset | Difference |
  |---|---|---|---|
  | 2026-12-09 | B2 | 7480 | +52 µm |
  | 2026-12-10 | B3 | 7466 | +57 µm |
  | 2026-12-15 | B3 | 7858 | −57 µm |
  | 2026-12-15 | C3 | 7444 | −66 µm |

  So an offset found on cells is comparable within one plate, not from plate
  to plate. The guide compared it with earlier plates' and had the first well
  locked about 56 µm too low.
- **The seeded first lock** (#952) locked 3 times out of 3, in 3.0–3.2 s,
  always under the eye's focus. On this plate it landed 76 µm under it.
- At one offset, B3 lies 7.1 and 8.2 µm above C3 (two runs).
- **Focus planes in B3**: 10× by eye about 4199; 40× by eye 4139.56, which is
  4186.7 with the stand's step. C3's sweep peak plus the wells' difference
  gives 4188. So the eye at the 10× was about 12 µm high (inferred).
- A criterion that worked at the 10×: the rings around small objects close,
  and the dots are smallest.

### `well-planes`, first runs (#926, #1044, #1046)

- Each well took 16–19 s, for 31 planes over ±30 µm.
- **B3, around a reference about 56 µm too low**: `at-edge`, rightly. The
  sharp plane lay 26 µm beyond the sweep.
- **C3**: a peak at 4180.11, 9.8 µm under the centre. The move back to it then
  read 7.93 µm off, and the step failed with the sweep lost.
- The score moves by 4 % over 60 µm on this sparse, dim field.

### Z reads and turns (#838)

- **The 8 µm misses are back**: 2 of 34 Z moves in one run (7.93 and 8.00 µm
  under the target), none of 32 in the run before. After the second, Z read
  its target within about a minute, with nothing sent.
- Turns: +47.36 µm without a plate, then −47.54, +47.14 and −47.46 µm; −47.54
  and −47.48 µm on the two earlier visits. No step was off.

### 2026-12-09: "the plate moved", and it had not (#1045)

The plate check refused the map three times (C5 at 31 µm). The plate had not
moved: a second registration agrees with the first within 1 µm. The operator
had gone on without a lock, and the recipe locked from the offset's floor. The
check then read the walls at Z 3064–3066, 1.19 mm under the focus.

### On the stand since this session

- **A Mightex Polygon 1000** (a DMD), USB `04B4:00F1`, which Windows names
  "Cypress FX3 USB StreamerExample Device": it disappears when its cable is
  unplugged. It is lit by a **CoolLED pE-300ultra** (`0483:A080`, COM4 and
  COM5). Nothing was driven from smc (#743).
- **The Andor Zyla** (`136E:0014`) is on the right port, to be removed. smc's
  camera stays the Prime 95B.

### Not settled by session 10

- **The list in NIS-Elements on real objects**, in two wells.
- `well-planes` to its end, and on cells.
- How long a late Z read lasts, and whether the drive or the read is late.
- Why the snap takes 168 ms on some days and 280–292 ms on others.
- The PFS protocol at the 40× (#539, #621).
