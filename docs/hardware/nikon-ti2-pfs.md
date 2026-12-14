# Nikon Ti2-E — the Perfect Focus System as far as we know it

## Status of this page

Written on 2026-12-04, on commit `de7a6c3`, for #742, without the stand. It
gathers what the sessions at the stand (1 to 7) read about the Ti2-E's Perfect Focus System (PFS),
what the vendor publishes about it, what smc does with it today, and the
protocol of at most 45 minutes that answers the rest at the next visit
(session 8). The sessions themselves stay in
[nikon-ti2.md](nikon-ti2.md); this page links to them and does not repeat
their tables.

Every statement carries one label:

- *documented* — said by Nikon or by Micro-Manager, with the page it comes
  from;
- *measured (session n, #issue)* — read at this stand, through smc or
  pymmcore;
- *assumed* — neither: an inference from the two others, or a reading of the
  principle that no source states. An assumed statement is a question for
  the protocol, not a fact to build on.

The vendor pages were read on 2026-12-04 through a fetch tool that can trim
a page. The quotes from MicroscopyU and from the NIS-Elements help were read
twice and agree; the others (the TE2000-E and Ti-E manuals, the
NIS-Elements manual, Nikon's news and product pages, Micro-Manager's pages)
were read once.

The questions the page answers, and where:

| Question | Section |
|---|---|
| What PFS measures, and what "in range" and "the offset" are | [1](#1-the-principle) |
| What the stand shows of it through Micro-Manager | [2](#2-the-ti2-es-pfs-through-micro-manager) |
| What smc does with it today | [3](#3-what-smc-does-with-it-today) |
| What NIS-Elements does that smc does not | [4](#4-what-nis-elements-does-that-smc-does-not) |
| What each session measured, and what it rules out | [5](#5-our-measurements) |
| The protocol for session 8 | [6](#6-the-protocol-for-the-stand-session-8) |
| What the answers would change in smc | [7](#7-what-it-would-change-questions) |

## 1. The principle

Nikon's public material on the Ti2-E's own PFS (PFS4) is thin: its manual and
brochure were not reachable (2026-12-04). Most of what follows is documented
for the PFS in general (MicroscopyU), or for the earlier Ti-E and TE2000-E,
and each line says which. A statement about an earlier stand is a lead for
the Ti2-E, not a fact about it.

The sources, cited below by their key:

| Key | Source |
|---|---|
| MU-PFS | MicroscopyU, *Nikon Perfect Focus System (PFS)*, <https://www.microscopyu.com/applications/live-cell-imaging/nikon-perfect-focus-system> |
| MU-MECH | MicroscopyU, *Perfect Focus Offset System Mechanics*, <https://www.microscopyu.com/tutorials/perfect-focus-offset-system-mechanics> |
| MU-TUT | MicroscopyU, *The Nikon Perfect Focus System*, <https://www.microscopyu.com/tutorials/the-nikon-perfect-focus-system-pfs> |
| NIS-DEV | NIS-Elements help, *Devices* (the Ti2-E pad), <https://www.nisoftware.net/NikonSaleApplication/Help/Docs-D/eng_d/reference.devices.html> |
| TE-PFS | Nikon, TE2000-E PFS manual (M383), as hosted by a reseller: <http://www.mvi-inc.com/wp-content/uploads/TE2000-PFS-0206.pdf> |
| TI-E | Nikon, Eclipse Ti-E instructions, pp. 86–90, as hosted by ManualsLib: <https://www.manualslib.com/manual/928710/Nikon-Eclipse-Ti-E.html?page=86> |
| MM-TI2 | Micro-Manager, *NikonTi2*, <https://micro-manager.org/NikonTi2> |
| MM-TI | Micro-Manager, *NikonTI* (the earlier stand), <https://micro-manager.org/NikonTI> |

### What it measures

- **A near-infrared beam reflected at an interface, read by a line CCD.**
  "a near-infrared 870-nanometer light emitting diode, and a line-CCD
  detector" (*documented, MU-PFS*). The TE2000-E's unit used 770 nm
  (*documented, TE-PFS*); the Ti2-E's wavelength is not found.
- **Which interface depends on the objective.** "The aqueous refractive
  index boundary serves as the reference plane when water or oil immersion
  objectives are employed, but dry objectives use the air-glass boundary on
  the opposite side of the coverslip facing the objective front lens
  element" (*documented, MU-MECH and MU-PFS*). **The 10× (Plan Fluor) and
  the 40× (Plan Apo λD 0.95) of this stand are both dry**, so by this text
  their reference is the underside of the plate's bottom, and the water
  above it is not what PFS sees (*assumed*: a reading of the text for our
  objectives; nothing at the stand has tested it).
- **A closed loop on Z.** PFS "controls the focus of the microscope by
  tracking the vertical fluctuation of the boundary surface" (*documented,
  TE-PFS*). On the Ti2-E "the detector portion of the Perfect Focus System
  (PFS) has been detached from the nosepiece" (*documented*, Nikon's Ti2
  product page,
  <https://www.microscope.healthcare.nikon.com/products/inverted-microscopes/eclipse-ti2-series>).

### What "in range" means

- **The reference lies inside the region where PFS can work for that
  objective.** "The focusable range … is the region within which the PFS
  function is enabled for that objective", and the stand's message for its
  absence reads "There is no reference position (boundary surface) within
  the focusable range" (*documented, TI-E*, the Ti-E). NIS-Elements' Ti2-E
  signals: "PFS Status (Surface)": "Hi = in range, Lo = out of range"; "PFS
  Status (Vicinity)": "Hi = in range but not in focus" (*documented,
  NIS-DEV*). That `PFS in Range` is the *Surface* signal is *assumed*.
- **No figure for the range** is published for any objective; the TE2000-E
  says the control range is "predetermined for each objective" (*documented,
  TE-PFS*). The 40×'s range of about 80 µm in m2 §12.13.1 is *assumed* (an
  inference from the 10×'s).
- **Searching.** On the earlier generation, "the nosepiece is driven to the
  registered vertical position for the objective, and then closer to the
  specimen chamber by half the working distance", then "the PFS unit
  searches for the reference plane (termed hunting)", and "the search
  operation ceases after a pre-defined period" (*documented, MU-MECH*). The
  Ti-E instead starts "once the boundary surface enters the focusable
  region" (*documented, TI-E*). Whether the Ti2-E hunts is not found. The
  one engage out of range at the 40× moved no Z (*measured, session 5*,
  F13); session 6 sent none (the engage was refused, #621).

### What the offset is

- **An optical shift of the plane held, relative to the reference.** An
  offset lens in the beam's path "is allowed to translate back and forth
  along the optical axis to shift the position of the slit image"; "The
  distance between the focal points F and A is known as the offset
  quantity" (*documented, MU-MECH*). The offset is "the deviation of the
  focus point from the reference position (boundary surface)" (*documented,
  TE-PFS*).
- **Its range depends on the objective**: "from the coverslip interface
  (zero millimeters) to a maximum of around 10 micrometers for oil
  immersion objectives, 20 micrometers for water immersion objectives, and
  up to 100 micrometers or more for dry objectives" (*documented, MU-MECH*);
  "The range of the offset amount depends on the objective" (*documented,
  TE-PFS*). So the same number of offset units is a different Z at each
  objective: about 6 units/µm at the 10×, about 115 at the 40× (*measured*,
  [§2](#2-the-ti2-es-pfs-through-micro-manager)).
- **Its unit is not µm.** On the earlier Ti, Micro-Manager's `TIPFSOffset`
  says "The units are _not_ micrometers", its position being "1/40 of the
  raw steps reported by the Nikon driver", and its valid range "depends on
  the objective in use, even though the apparent range is fixed"
  (*documented, MM-TI*). The Ti2-E's unit is not found; `PFSOffset` holds
  whole numbers (*measured*).
- **An offset per objective, kept by the stand.** On the TE2000-E, "The
  vertical position … of the nosepiece and the focus offset amount for each
  objective can be registered" (*documented, TE-PFS*), and on the Ti-E they
  are registered for each of the six nosepiece positions (*documented,
  TI-E*). That the Ti2-E's 9370 and 17794 are such registered values, and
  that writing the offset does not register it, are *assumed*: they fit what
  sessions 3–7 measured (a turn restores them; NIS's 8 was not restored).

### What a lock needs

- **A thin glass bottom**: "a coverslip ranging in thickness from 150 to
  180 micrometers (#1 or #1.5 coverslips)"; "Thick glass coverslips
  (greater than 180 micrometers) or plastic tissue culture dishes are also
  not recommended, as the boundary surface may not be detectable due to
  insufficient offset" (*documented, MU-PFS*). A later PFS "now allows
  researchers to image through plastic dishes" (*documented*, Nikon, 2012,
  <https://www.nikon.com/company/news/2012/1015_pfs_01/>).
- **The material of the carrier, chosen per objective.** In NIS-Elements'
  Ti2-E pad: "If the current objective supports two materials of the sample
  carrier (glass slide, plastic dish), a pull-down menu appears next to this
  button where the actual material in the sample holder shall be selected"
  (*documented, NIS-DEV*). Micro-Manager's `PFS` device shows no such
  property on this stand (*measured*, [§2](#2-the-ti2-es-pfs-through-micro-manager)).
- **Enough medium**: "It is important to ensure there is adequate aqueous
  solution (culture medium) bathing the specimen", or "complete failure to
  detect the interface can also occur" (*documented, MU-PFS*); the TE2000-E
  asks for 3 mm or more (*documented, TE-PFS*).
- **The PFS mirror in the path**: "PFS works only if set to the In
  position" (*documented, NIS-DEV*). This stand reads
  `DichroicMirrorInserted` `Yes` (*measured, session 0*, 2026-10-14).
- **A compatible objective**: PFS works with "dry, water, and oil immersion
  objectives" (*documented, MU-PFS*). Nikon's list for the Ti2-E is not
  found; the 40× here locked once (session 3), so it is compatible
  (*measured*).

### The vendor's sequence for a first lock

- **Focus first, then PFS on, then the offset.** On the Ti-E: focus on the
  specimen with the focus knobs, press PFS ON, then adjust the offset dial
  (*documented, TI-E*, pp. 86–88); on the TE2000-E, "after the [FOCUS] LED
  is lit, adjust the offset knob to focus on the target" (*documented,
  TE-PFS*).
- **NIS-Elements' two ways to switch PFS on** (*documented, NIS-DEV*):
  - "The main PFS button turns the perfect focus system on and applies the
    current PFS offset." That is the jump sessions 1 and 2 measured: Z goes
    to the stored offset's plane (*measured*).
  - "Find PFS Offset: Turns the PFS on and finds the offset value so that it
    corresponds to the current Z-drive position." **That is the first lock
    smc does not have**: the offset is found for the focus, instead of Z
    being moved to the offset.
- **In a multipoint experiment** NIS offers "Leave PFS offset ON between
  points" and "Redefine reference Z after Auto Focus/PFS" (*documented*,
  NIS-Elements manual 5.30, p. 78, as hosted by KTH:
  <https://www.nanophys.kth.se/nanolab/micr-optical/nis-elements/NIS-Elements_Manual_d-en-5.30.00.pdf>).
  Whether a point of the XY list carries its own offset is not documented;
  the list's file holds a `dPFSOffset` per point (*measured*, [§3](#3-what-smc-does-with-it-today)).

### Micro-Manager's adapter

- The `NikonTi2` adapter is "Freeware. Source code cannot be made available,
  sorry", and needs Nikon's `Ti2_Mic_Driver.dll` (*documented, MM-TI2*). Its
  page names no PFS property; the names on this page come from the stand.
- Micro-Manager's core reads the lock with `isContinuousFocusLocked()` and
  switches it with `enableContinuousFocus()` (*documented*, the MMCore API).

## 2. The Ti2-E's PFS through Micro-Manager

**The adapter.** The stand is reached through Micro-Manager's `NikonTi2`
adapter. Its source is not public: "Source code cannot be made available"
(*documented, MM-TI2*), and `micro-manager/mmCoreAndDevices`'s
`DeviceAdapters/` holds `Nikon`, `NikonKs` and `NikonTE2000`, and no Ti2
adapter (read on 2026-12-04). Nothing on this page is read from its code;
what follows is what the stand answered.

**The devices and their properties** (*measured, session 0, 2026-10-14*,
[nikon-ti2.md *PFS*](nikon-ti2.md#pfs)):

| Device | Type | What it holds |
|---|---|---|
| `PFS` | AutoFocus | `FocusMaintenance` `Off`/`On` (writable), `PFS in Range` (read-only), `PFS Status` (16 characters, read-only), `DichroicMirrorInserted` (writable), `LEDIntensity` |
| `PFSOffset` | Stage | the offset, in its own units, with no property and so no declared limits |

**What the stand answered** (each line *measured*; the session links are in
[§5](#5-our-measurements)):

- `PFS in Range` reads `In Range` whenever a sample reflects, PFS on or off,
  and `Out of Range` with no sample (session 1, #208). It says that the
  reference is seen, not that PFS is locked.
- `PFS Status` changes between off, searching and locked (session 1:
  `0000000000000000` off with no sample, `0000000100000000` off with a
  sample, `…1000001001` / `…1000011001` searching, `0000001100001001` /
  `0000001100001010` locked). That one bit means
  "settled" is refuted (session 2: `…1001` and `…1010` alternate while Z
  moves). The bits are otherwise unread.
- **The offset holds whole units**: 7927.5 reads 7927 (session 1, #207).
  With PFS off it reads back every value from 0 to 20000 as written and
  clamps 30000 to 24370 (session 3, #401), except twice at the 40× in water:
  0 read 1 and 1 read 2 (session 6, #621). Session 7 did not reproduce that
  without a plate (#621).
- **With PFS off, an offset write moves no Z**, at the 10× (sessions 1 and
  3) and at the 40× (sessions 5, 6 and 7).
- **Under lock, a larger offset gives a larger Z**, closer to the sample on
  this inverted stand (session 1; the side view of session 3, #98). At the
  10× the factor is 5.9–6.34 units/µm over long spans (sessions 1, 2, 3, 5,
  6) and 7.5–10.8 over steps of ±50 units (sessions 1 and 2). At the 40× it
  is 112.6–117.8 units/µm between offsets 0 and 6973, on a glass-bottom
  SensoPlate, dry as far as is known (session 3). The ratio, about 18, is near
  (40/10)² = 16; that the factor scales with the square of the
  magnification is *assumed*.
- **Engaging drives Z to the plane of the stored offset**, not to the
  operator's focus: +235 µm from smc (session 1, #205) and +206.6 µm from
  the stand's button (session 2, #331), both at the 10×. At an offset seen
  locked on the same sample, an engage moves Z by less than 0.1 µm (sessions
  2 and 3).
- **The stand keeps an offset per objective and restores it on a turn**:
  9370 for the 10×, 17794 for the 40×; a turn to the 4× leaves the offset as
  it was (sessions 3, 5, 6, 7). The value NIS-Elements wrote at the 40× (8)
  was not the one restored at the next turn (session 7, F19). Where the
  stand keeps these values, and what sets them, is not known.
- **A turn switches PFS off by itself** (session 2, #330) and drops Z to
  about 500 µm, bringing it back inside the call (session 3).
- **Switching PFS off stops a Z move that PFS drives**, at once; no axis
  accepts a `stop` (session 1, #204). The stand's PFS button, the focus knob
  and the joystick stop everything.
- **Busy never reads True** on `ZDrive` or `PFSOffset`, PFS-driven moves
  included (session 1, 928 reads).
- **Loading the configuration leaves PFS as the stand had it**, on and
  locked if it was (session 1); NIS-Elements leaves it on when it closes
  (session 7, F18).
- **At the 40× in water, at the by-eye focus, `in range` read `yes` at
  17794 only**: no at 14000, 10000, 8000, 6000, 4000, 3000, 2000 and 1000;
  at 0 (read back 1) it was not read at the focus. At offset 1 it read no at
  every Z from 10 to 200 µm under the focus (session 6, #539). In session 7, at the 40× over C5, it read `yes` at 17794
  with PFS off (*measured, session 7, the guide's log*).

## 3. What smc does with it today

What smc does is *documented* by the design or the code each line names;
what it gave at the stand is *measured*, with its session.

- **Roles.** The role heuristics (`src/smc/hardware/roles.py`) give the
  autofocus role to `PFS` (an AutoFocus device) and its offset to
  `PFSOffset`; the profile does not assign them. `profiles/nikon-ti2.toml`
  adds `offset_unit = "PFSOffset units"`, the in-range property and its
  value, `engage_drives_z_to_offset = true`, `settle_s = 1.0` and the
  factors `[autofocus.offset_per_um]`: 5.9 at the 10× and 112.6 at the 40×.
  `lock_timeout_s` is unset, so 5 s is assumed.
- **Commands.** `smc autofocus get` (off, on, locked, and `in range: yes|no`),
  `engage` (`--timeout-s`), `disengage` (never refused), `offset` (read, or
  `--to V`, or `--floor`); the page's autofocus switch calls the same
  `engage` and `disengage`.
- **An engage only at an offset seen locked** (m2 §12.2 D1). smc engages at
  an offset it has itself read locked with that objective, in that process.
  The seen offsets are keyed by objective (m2 §12.10, #407) and live in the
  process that opened the stand, so each console command starts with none
  (*measured, session 5, #546*). Any other offset is refused, with the
  first-lock advice. An engage at a seen offset is bounded by a band of
  `max_engage_excursion_um = 50.0` on both sides of where Z started (m2
  §12.2 D2).
- **The first lock from the floor** (m2 §12.10 D4–D7, §12.11 D8). The
  exception to D1: at or below the floor (`[safety]
  autofocus_offset_soft_limits`' lower bound, 0 on this stand), an engage is
  a first lock. The operator focuses by eye with PFS off, writes the floor
  (`smc autofocus offset --floor`, no Z move), engages (Z should drop, away
  from the sample), and brings the focus back up with the knob under lock.
  A first lock's band is one-sided: the guard switches PFS off if Z rises
  toward the sample by more than `first_lock_max_rise_um = 5.0` (m2 §12.10
  D5, §12.11 D8), and only the Z soft limits bound the drop. *Measured*: it
  locks at the 10× (sessions 3, 5, 6, drops of about 1130 to 1270 µm); at the 40×
  it locked once and tripped once on a glass-bottom SensoPlate, dry as far
  as is known (session 3); in water at the 40× it was tried once and did not
  lock (session 5, F13), and could not be tried in session 6 (#621).
- **An offset write with PFS on** needs a lock and a factor for the
  objective, and is then bounded by the implied Z (m2 §12.10 D6). With PFS
  off it is free.
- **The scan** (`src/smc/plugins/scan/plugin.py`, m3 §8) takes
  `autofocus=if-engaged | required | off`. It never switches on a PFS the
  operator left off: it uses a lock the operator left, and reads it at its
  start, which makes the offset seen in its own process. **PFS never crosses
  a well's wall locked** (#416): before each well's first field the scan
  switches it off, reads it back off, and engages it again at that field,
  at the seen offset, within the band of 50 µm. `off` refuses a PFS left on.
  *Measured*: the 10× scans of sessions 5 and 6 ran `required`, every field
  locked; the 40× scans of sessions 5, 6 and 7 ran `off`, at a fixed Z or
  with a Z sweep per field. Session 3 held a 40× lock over two 5×5 grids
  of stage moves, on a dry plate.
- **The focus on the cells** (m3 §21) sweeps Z with PFS off for the frame;
  `cell_focus=map` takes each field's Z from a scan made with PFS locked.
- **The NIS export** writes `z_mode` `z`, `pfs-offset` or `none` (m3 §14):
  NIS's multipoint list has one flag for the whole list, `bPFSEnabled`, and a
  `dPFSOffset` per point (*measured* on a list exported from NIS-Elements
  6.20 on this stand, 2026-10-29; `nis_export/format.py`). Every 40× list so
  far was `z` or `none`. A list exported from NIS-Elements 6.20 with PFS on
  (two positions in two wells, 2026-12-11, #973) has `bPFSEnabled` true,
  `bIncludeZ` false and an offset of its own in each point: since #973 the
  `pfs-offset` mode writes that pair (m3 §14).

## 4. What NIS-Elements does that smc does not

**What session 7 saw, and what it did not** (*measured, session 7, #737*,
the guide's log):

- The owner loaded smc's 40× list in NIS-Elements at about 13:14 and
  visited its points; the cells were sharp in NIS at Z 4174, the glass
  plane. NIS was closed at 13:19. smc then read **`autofocus on, not locked;
  in range: no`** at Z 4174.14 µm (F18).
- The 40×'s offset read **8** at the next turn away from the 40× (14:30).
  The owner: it was set in NIS on purpose, the experiment's value (F19).
- At 16:08 the next turn to the 40× restored **17794**, not 8.
- The experiment that ran in NIS that evening, and whether its points used
  PFS, were not seen.

So **no lock at the 40× in water has been seen from NIS either**: at the
only read, NIS had left PFS on and searching, out of range, at offset 8 (the
offset at 13:19 is *assumed*: it was read at 14:30, and nothing between
wrote it). The issue's premise that "the experiment ran with PFS on at
offset 8" is the owner's account of the experiment's setting, and P1 of
the protocol checks it.

**What NIS has that smc does not** (from [§1](#1-the-principle)):

| NIS-Elements | smc today | Label |
|---|---|---|
| **Find PFS Offset**: PFS on, and the offset found for the current Z | No such call. smc engages at a seen offset or from the floor, and Z goes to the offset's plane | *documented, NIS-DEV*; smc *documented*, m2 §12.10 |
| **The carrier's material** per objective (glass slide or plastic dish), when the objective supports both | Not a property the adapter shows; never set | *documented, NIS-DEV*; *measured*, session 0 |
| The main PFS button: PFS on at the current offset | `smc autofocus engage`, the same act, refused at an offset not seen locked | *documented, NIS-DEV*; m2 §12.2 D1 |
| A multipoint experiment that leaves PFS on between points | The scan switches it off before each well and engages it again (#416) | *documented*, NIS manual p. 78; m3 §8 |
| An offset typed in the edit box while PFS is on | `smc autofocus offset --to` with PFS on, only while locked with a factor (m2 §12.10 D6) | *documented, NIS-DEV* |

**The leads for #539**, each a question P1 answers:

1. **The material of the carrier.** If the 40× supports both materials,
   the pull-down next to NIS's PFS button decides what PFS looks for. A
   setting of "plastic dish" under a glass-bottom SensoPlate may put the
   reference outside what PFS can find. *Assumed*: nobody has read the
   pull-down. Every 40× attempt so far was on the same glass-bottom
   SensoPlate; session 3's plate, described as plastic at the stand, was
   one too (the owner, 2026-11-11, #402).
2. **The reference of a dry objective.** If the 40× references the
   underside of the bottom (MU-MECH), the water in the well should not
   decide the lock. Yet the only 40× lock was in a well dry as far as is
   known (session 3), and the one attempt in water failed (session 5). The
   text and the measurements disagree, or another difference between the
   wells decides; the wet and dry comparison of m2 §12.13 (H1b) stays
   useful. *Assumed*: a reading of a general text, not of the Ti2-E's.
3. **Find PFS Offset.** It finds an offset at the focus without moving Z to
   a stored plane: the step smc's first lock from the floor stands in for.
   If it locks the 40× on the SensoPlate, the offset it finds is the number
   smc never reached from below (*assumed*: not tried).
4. **The offset's range at the 40×.** 17794 is the only offset that read
   `in range` at the 40×'s focus in water (session 6). If a dry objective
   holds the cells across the whole thickness of the glass bottom (MU-MECH
   gives "up to 100 micrometers or more" of offset for dry objectives; the
   SensoPlate's thickness is not read here), the offset that focuses may lie
   near the top of the 40×'s range, and the floor's plane outside what PFS
   can find from the focus. *Assumed*.

## 5. Our measurements

Every row is *measured*, in the session it names; *what it rules out* is the
reading of this page, and says so where it is only a reading.

| Session | Date | Objective, sample | What PFS did | What it rules out | Source |
|---|---|---|---|---|---|
| Survey, 0 | 2026-09-25, 10-07, 10-14 | none, PFS off | The devices and properties of [§2](#2-the-ti2-es-pfs-through-micro-manager); `Out of Range`, status all zeros. | Nothing; it names what can be read. | [Survey *PFS*](nikon-ti2.md#pfs), #16 |
| 1 | 2026-10-21, 10-26 | 10×, a glass-bottom dish with cells | `locked` read True at the first read of three engagements. **Engaging drove Z +235 µm** to the stored offset's plane (9370). In range with a sample, PFS on or off. Factor 5.9–10.8 units/µm. An offset write with PFS off moves no Z. Switching PFS off stops its Z move. | "Engaging holds the operator's focus"; "in range means locked". | [Session 1](nikon-ti2.md#session-1--first-moves-contracts-pfs), #208, #205 |
| 2 | 2026-11-03 | 10×, a 24-well plate with cells | **The stand's button jumped +206.6 µm** (to 9370's plane); the way out was the button at that plane, then the knob under lock (9370 → 8141). A turn switched PFS off by itself. | The stand's button as a safe first lock; a status bit that means "settled". | [Session 2](nikon-ti2.md#session-2--a-24-well-plate-at-10-the-reads-the-page), #334, #331 |
| 3 | 2026-11-10 | 4×, 10×, 40×; a Greiner SensoPlate, glass bottom (called plastic at the stand, a slip, #402), debris, dry as far as known | Offset written 0–20000 as read back, 30000 clamped to 24370. **The stand restores 9370 (10×) and 17794 (40×) on a turn.** First lock from the floor (0): 10× locked 1126 µm under the focus; **40× locked at C4, 46.9 µm under the focus**, and **tripped at C3, +56.8 µm toward the sample**. 40× factor 112.6–117.8 units/µm (offsets 0–6973). PFS held over two 5×5 grids at the 40×. | "PFS cannot lock the 40× on this stand" (it did, dry); "the floor's plane lies under the focus at every well" (C3). | [Session 3](nikon-ti2.md#session-3--first-locks-from-the-floor-three-calibrations-a-40-jump), #405, #401, #402 |
| 4 | 2026-11-11 | — | Step 0 only, remotely; nothing was read about PFS. | Nothing. | #198 (the session's notes) |
| 5 | 2026-11-17 | 10×, 40×; a Greiner SensoPlate (glass bottom), water and 10 µm beads | 10× first locks from the floor in water, three of three, about 1240 µm under the focus (6.30–6.32 units/µm). **40× from the floor in C3, water: no lock in 5 s, `in range: no`, Z unchanged** (F13). With PFS off, Z drifts −1.8 µm in 10 min. The 40×'s focus lies about 60 µm under the 10×'s. | "Water stops PFS at every objective" (the 10× locks in water); "an offset write at the 40× moves Z with PFS off". | [Session 5](nikon-ti2.md#session-5--segments-at-the-stand-a-10-scan-with-pfs-the-40-in-water), #550, #539 |
| 6 | 2026-11-24 | 10×, 40×; SensoPlates, water and beads, then cells | 10× first locks from the floor, 2.4–2.8 s. **40× in C3, water, PFS off, at the by-eye focus: `in range` yes at 17794 only**, no from 14000 down to 1000, and no at offset 1 from 10 to 200 µm under the focus. **0 read back 1, and 1 read back 2** (F8), so `--floor` and the engage were refused and no lock was tried. The dry control was a sticker (glass and adhesive), so no dry reading. | In that well: a first lock from any offset from 1000 to 14000 at the focus, and from offset 1 at any height within 200 µm under it (the hypotheses H1a of m2 §12.13). Not ruled out: a lock near 17794, and H1b (no dry control). | [Session 6](nikon-ti2.md#session-6--cells-at-the-10-with-pfs-whole-wells-at-the-40-without-it-no-40-lock), #620, #621, #539 |
| 7 | 2026-12-01 | 10×, 40×; SensoPlates with cells | **Without a plate, after a power-on, 0, 1, 2, 3, 10, 100 read back as written** at both objectives. At the 40× over C5, PFS off, `in range: yes` at 17794. **After NIS-Elements had visited a list at the 40×, PFS was on, not locked, `in range: no`**, Z 4174.14 µm (the glass plane); the 40×'s offset read 8 at the next turn (set in NIS on purpose, the owner), and the stand restored 17794 at the turn after (F18, F19). | "The +1 is how the device reads 0 and 1" (not without a plate, after a power-on); "the stand restores the offset NIS last wrote". | [Session 7](nikon-ti2.md#session-7--a-40-scan-of-cells-into-nis-pfsoffset-as-written-without-a-plate-no-offsets), #737, #621 |

What no session has seen: **a lock at the 40× in water**, from smc or from
NIS. Every 40× scan ran with PFS off (sessions 5, 6, 7).

Session 3's plate was long described as plastic-bottomed. Its section in
`docs/hardware/nikon-ti2.md` now says glass, as the owner corrected (#402).
m2 §12.13.1 still says "a plastic-bottom plate".

## 6. The protocol for the stand (session 8)

A block for `/hardware-session nikon-ti2 before`, to paste into the
checklist after its registration and calibration steps. **At most 45
minutes**, in the order of what each step unblocks: P1–P2 answer whether
PFS locks the 40× in water at all and at which offset (#539), P3 whether smc
can make that lock itself, P4 whether a 40× scan holds it, P5 #621's table
with a plate. **Dropped first if time runs out**: P5's heights, then P5,
then P4. P1 and P2 are never dropped: without them the visit answers
nothing of #742.

**Before the block** (the checklist's own steps, not counted in the 45
minutes):

- A Greiner SensoPlate (`greiner-662892-24-well`) with **water or medium in
  two wells with something on the glass** (cells or beads), C3 and C2
  below; the checklist names the wells the owner gives at its step 1.
- The plate registered at the 10× (`plate-walls`) into `%SC%\run.json`, and
  a 40× camera calibration in `%SC%\calibrations\position-3.json` (measured
  or reused).
- The 40× in place over C3, the condenser at N2, **PFS off**, focused by
  eye on the **first sharp plane met coming up from below** (*Before* §10 of
  the skill). Expected: 23–130 µm under the 10×'s focus at the same field
  (sessions 5, 6, 7), Z about 4150–4175 µm. **A 40× focus above the 10×'s
  is a stop**, not a question (session 7, #731).
- **No Z move is sent above the by-eye focus**, at any step (m2 §12.13.3).
  What PFS drives itself is bounded by smc's guards: 5 µm of rise for a
  first lock (P3), and a band of 50 µm for a relock at a seen offset (P4),
  where PFS takes Z to the same offset's plane, the focus of the next well.
- No smc process holds the stand: the page is disconnected and closed.

**The console** (one console, C1, for every step):

```bat
chcp 65001
title C1 PFS
set SMC_PROFILE=nikon-ti2
set S=local\surveys\nikon-ti2\session8
set SC=local\scans\session8
if not exist %S% mkdir %S%
```

`SC` is the folder the checklist registered the plate into; if the
checklist names another one, it uses the same line here.

### P0 — the state (2 min)

```bat
smc objective get
smc autofocus get
smc autofocus offset
smc z get
```

Expected: `'3-Plan Apo LmbdD0.25 40x'`; `autofocus off; in range: yes`
(sessions 6 and 7 at 17794 over a wet well); `offset 17794 PFSOffset units,
soft limits [0, 20000]`; Z near the by-eye focus. Write down **Z_eye40**.
**Stop** if the autofocus reads anything but off: `smc autofocus
disengage`, and nothing else until the guide says go.

### P1 — a lock made in NIS-Elements (10 min)

The operator makes the lock the way the lab makes it for its own
experiments, in NIS-Elements, with the guide reading over their shoulder:

1. Open NIS-Elements. The 40× stays in place; Z stays at Z_eye40 (NIS and
   smc read one Z scale, session 7). PFS is off.
2. **Read the Ti2-E pad**: the PFS offset shown, the PFS mirror (In or Out),
   and whether a carrier pull-down (glass slide, plastic dish) stands next
   to the PFS button, with its value ([§1](#1-the-principle), NIS-DEV).
   Write the three down. A pull-down set to *plastic dish*: set it to
   *glass slide* (the SensoPlate's bottom is glass) and write that down.
3. **Switch PFS on with *Find PFS Offset***, not with the main PFS button
   and not with the stand's button: both apply the stored offset, and Z
   jumps to its plane (sessions 1 and 2). **Watch Z in NIS**: if it moves by
   more than 30 µm, or upward by more than 5 µm, switch PFS off with the
   stand's button at once (it stops a PFS-driven move, session 1) and write
   both Z values down; P1 ends there.
4. No lock within about 10 s: write down NIS's PFS state and offset, switch
   PFS off. If step 2 changed the carrier, P1 ends there; if not, and the
   pull-down exists, try the other value once with *Find PFS Offset*.
5. Locked: bring the cells sharp **with PFS on**, by the knob or by NIS's
   offset box (under lock the knob moves the offset, session 1). Write down,
   as NIS shows them: the PFS state, **the PFS offset (O_NIS)**, and **Z
   (Z_NIS)**.
6. In NIS, add the current point to the XY position list and save the list
   as `local\surveys\nikon-ti2\session8\nis-pfs-point.xml`. Its
   `dPFSOffset` and `bPFSEnabled` say what NIS stores for a point taken
   under lock (m3 §14).
7. Close NIS-Elements **without switching PFS off** (NIS leaves it on,
   session 7, F18).

### P2 — smc reads NIS's lock (3 min)

```bat
smc objective get
smc autofocus get
smc autofocus offset
smc z get
smc stage get
```

Expected: `autofocus locked; in range: yes`; the offset equal to O_NIS if
NIS shows PFSOffset's own units (the question); Z within 0.5 µm of Z_NIS.
Write down the offset as **O**, Z as **Z_lock** and XY as **XY_lock**. No
smc command reads the 16 bits of `PFS Status`: the lock's state is smc's
off, on or locked, and NIS's own display, written in P1.
If it reads `on, not locked`: write it down, `smc autofocus disengage`, and
go to P5 (P3 and P4 need a lock).

### P3 — the same lock from smc alone (8 min)

smc engages only at an offset it has seen locked in its own process, or at
or below the floor (m2 §12.2 D1, §12.10 D4). So, as m2 §12.13.3 step 6
does, the stand's copy of the profile sets the floor at O for the length of
one engage, and `git checkout` restores it at once.

```bat
smc autofocus disengage
smc z get
smc autofocus get
```

Expected: `autofocus off`; Z within 0.5 µm of Z_lock (switching off moves
no Z); `in range: yes`. The guide then gives the `[safety]` line of
`profiles\nikon-ti2.toml` with O written in, `autofocus_offset_soft_limits
= [O, 20000.0]` (O above 20000: skip P3); the operator edits it and shows:

```bat
git diff profiles
smc autofocus offset --floor
smc -v autofocus engage --timeout-s 30
smc z get
git checkout -- profiles/nikon-ti2.toml
git status --short profiles\nikon-ti2.toml
```

Expected: `--floor` reads back O (a read-back of O + 1 is #621's: D16
refuses it, write it down and skip the engage); the engage locks with the
INFO line `autofocus engage: locked and settled in <t> s`; Z within 1 µm of
Z_lock. The first lock's guard applies (a rise of 5 µm toward the sample,
the Z soft limits below): a trip is written down and not retried (FM-232).
`git status` prints nothing for the profile (the stand's checkout may hold
other local changes, session 7).

### P4 — a scan of a few fields with PFS on (10 min)

PFS must be locked when the scan starts (from P3, or from P2 if P3 was
skipped): the scan reads the lock at its start, which makes the offset seen
in its process, and engages it again at each well's first field after the
wall (#416).

```bat
smc run scan-plan --run-doc %SC%\run.json --param wells=C2,C3 --param rows=3 --param columns=3 --param calibration=%SC%\calibrations\position-3.json
cmd /v:on /c "echo !time! & smc -v run scan --run-doc %SC%\run.json --param autofocus=required > %S%\scan-pfs40-1.log 2>&1 & echo !time!"
```

The plan visits the wells in the plate's order, C2 then C3, whatever order
they are typed in: the scan leaves C3, where the lock was made, crosses to
C2, and relocks there, then again in C3. Expected: 18 fields, every one
locked; each relock within the band (50 µm); about 0.35 s a field at a
fixed Z (session 7) plus the locks (0.54–0.57 s a field at the 10× with
PFS, session 6). Read the end of the log, not the console. A relock out of
the band ends the scan by design; write the line down. The scan ends at a
field of C3, not at XY_lock.

### P5 — #621's table with a plate in water (8 min)

```bat
smc autofocus disengage
smc z get
```

Then `smc stage move` to XY_lock, and `smc z move` to Z_lock, the numbers
the guide gives from P2 (Z_lock is the focus there, so no move goes above
it), and `smc z get`. At Z_lock, PFS off, for each V in this order —
**direct** 17794, 0, 1, 17794; then **down**, a shorter descent than
session 6's, 14000, 10000, 6000, 2000, 1000, 0, 1; then O; then 17794:

```bat
smc autofocus offset --to 17794
smc autofocus get
```

(the same two lines with each V). Write down the read-back and `in range`
of each. Then `smc z get`. Expected: Z within 1 µm of where it started; in
range `yes` at 17794 and at O, `no` from 14000 down (session 6). **Stop** if
a write moves Z by more than 1 µm: `smc autofocus disengage`, `smc z get`,
end of P5.

**If time is left — in range against the height, at O** (passive, Z goes
down only): `smc autofocus offset --to` O; then, for d = 10, 20, 40, 80 µm,
`smc z move` to Z_lock − d (the guide gives each number) and `smc autofocus
get`. It gives the 40×'s capture range at the offset that locks, which m2
§12.13.1 only infers (about 80 µm).

### The put-back (2 min)

```bat
smc autofocus disengage
smc autofocus offset --to 17794
smc autofocus offset
git status --short profiles\nikon-ti2.toml
```

Expected: `offset 17794`; `git status` prints nothing for the profile. Whoever
comes next finds the 40× at the stand's own offset. **If P1 changed the
carrier pull-down**, NIS-Elements is opened once more and it is set back to
the value written down, PFS off.

### What to write down

P0's four reads; P1's O_NIS, Z_NIS, NIS's PFS state and the saved list;
P2's five reads; P3's read-backs, the engage's outcome, `t` and Z; P4's log;
P5's (V, read-back, in range) rows and the heights' rows.

## 7. What it would change (questions)

Questions for the design session once session 8 has answered, not
designs. Each names what it would touch.

1. **The first lock at the 40×** (#539, m2 §12.13). If *Find PFS Offset*
   locks where the floor never did, is smc's first lock from the floor the
   wrong model for a dry objective on a glass bottom? Would a lock made by
   the operator (in NIS or at the stand), then read by smc, be the
   procedure, or should smc learn the offset for the focus itself, which
   needs a call the `Autofocus` Protocol does not have (an ADR)?
2. **A floor per objective** (m2 §12.10 D4's later change). If the 40×
   locks only from offsets near 17794, one floor for every objective cannot
   serve both the 10× and the 40×.
3. **The carrier's material.** If the pull-down decides the lock, is it a
   property the adapter can read or set, a profile entry per objective, or a
   line of the operator's checklist?
4. **The scan at the 40×** (`autofocus` of m3 §8). If P4 holds the lock over
   two wells, can the 40× scans of sessions 6 and 7 run `required`, and what
   does the relock at each well cost against 0.34 s a field at a fixed Z?
   Does the band of 50 µm hold the glass plane's spread across a well (8.6
   to 36 µm under the 10× lock, session 6)?
5. **The focus on the cells** (m3 §21, §21.12). Over a 40× lock, is the
   per-field sweep still needed, or does the offset under lock (the 40×'s
   factor, never measured above 6973 nor in water) replace it? Does a 40×
   lock make the 10× focus map unnecessary for the 40×?
6. **The NIS export** (`z_mode`, m3 §14). If NIS's experiment runs with PFS
   on, should a 40× list carry `pfs_offset` per position (`z_mode
   pfs-offset`, `bPFSEnabled` true) rather than Z? What P1's saved point
   holds in `dPFSOffset`, and whether NIS drives each point to its offset,
   decide it. Today every 40× list carries Z or nothing. Answered in part by
   #973's reference (2026-12-11): a point's `dPFSOffset` is the offset of that
   point, and with PFS on NIS-Elements wrote no Z (`bIncludeZ` false); whether
   NIS drives each point to its offset is still the check at the stand.
7. **The offset's unit.** If NIS shows the same number as `PFSOffset`, the
   profile's `offset_unit` stays; if not, the relation between the two is a
   profile entry, measured.
