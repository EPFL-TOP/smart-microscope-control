# M1 design — the hardware layer, proven on the simulator


- **Status**: design for issues #5, #6, #7, #8, #9, #10, #11, #30 and #54
  (§13, added 2026-09-23, revised 2026-09-24; §9 revised 2026-09-30;
  §8 revised 2026-10-01 and 2026-10-07; §8's replay stand added
  2026-12-03, #741; its survey source added 2026-12-11, #865)
- **Owner**: the design session. **Executors**: `/develop` sessions, one per issue.
- **Rule**: this document is the contract between issues that are built in
  parallel. Names, module paths and signatures below are fixed; an executor
  who needs to change one stops and comments on its issue instead.

Read first: [ADR-0002](../adr/0002-pymmcore-plus-as-the-hardware-core.md),
[ADR-0003](../adr/0003-capabilities-roles-and-profiles.md),
[ADR-0005](../adr/0005-testing-strategy.md).

## 0. Scope and non-goals

M1 delivers, on Micro-Manager's demo devices: five capabilities
(`XYStage`, `ZStage`, `Camera`, `Shutter`, `Properties`) implemented over
`CMMCorePlus`; role resolution; TOML profiles; the `Microscope` facade with
safety guards and dry-run; a contract test suite with a `FakeCore`; a
stage-aware synthetic sample; CLI commands; and a read-only hardware
inventory command (`smc discover`) so the microscope PCs can be surveyed
now.

Not in M1: `Autofocus`, `ObjectiveTurret`, `LightSource`, `Channels`
(M2 — their semantics need Nikon/Zeiss quirks the demo cannot show), the
plugin API (M3), any UI beyond the CLI, unicore Python devices (M4).

## 1. Module map

```
src/smc/
  hardware/
    __init__.py
    core.py            (exists) open/close a core; MM install status
    errors.py          HardwareError hierarchy                        (seeded by the design PR)
    capabilities.py    value types + Protocols                          #5
    roles.py           Role, DeviceInfo (seeded) · RoleMap, resolve(), core helpers   #6
    profile.py         Profile (pydantic) + TOML loading                #7
    safety.py          Safety checks + Executor (lock, dry-run)         #5
    microscope.py      Microscope facade + capability registry          #8
    backends/
      __init__.py
      mm.py            MM* capability classes, loaded_devices, core_roles  #5
  discovery/
    __init__.py        inventory() — OS sections, hints, then the MM child  #30
    models.py          Inventory (pydantic)                              #30
    os_inventory.py    serial / USB-PnP / PCI, per OS                    #30
    mm_inventory.py    system section, adapter listing, optional probe   #30
    _mm_child.py       child process that loads adapters (crash-isolated) #30
    vendors.py         VID/PID and name → vendor → likely adapters       #30
    report.py          text rendering + UTF-8 files for --out            #30
  testing/
    __init__.py
    fakes.py           FakeCore                                          #9
    fixtures.py        pytest plugin: demo_core, demo_microscope, fake_*  #9
    synthetic.py       PlateSample renderer + SampleCamera               #10
    sample_stand.py    [sample] of a profile: the demo-sample stand      #260
    replay_stand.py    [replay] of a profile: a recorded run's frames    #741
    replay_survey.py   a probe's grid of TIFFs and its index.json        #865
  cli.py               (exists) + profiles/devices/stage/z/snap/discover  #11 #30
tests/
  conftest.py          loads smc.testing.fixtures (which adds --profile) and pytester
  contracts/           one file per capability, parametrised backends     #9
  unit/                pure logic (roles, profile, safety, synthetic)
  test_*.py            existing simulator/CLI tests
profiles/demo.toml     example profile the loader must accept             #7
```

## 2. Conventions

- **Units in names.** `_um`, `_ms`, `_s`, `_deg`, `_px`. Stage coordinates
  are Micro-Manager's: µm, X right, Y up, Z up.
- **Methods, not properties**, for anything that talks to hardware
  (`exposure_ms()` / `set_exposure_ms()`), because a hardware read can be
  slow or fail and a property hides that.
- **Mutating calls return the readback** (`move_to_um` returns the position
  read after the move). In dry-run they return the *commanded* value.
- **Errors** live in `smc.hardware.errors`:

  ```python
  class HardwareError(RuntimeError): ...


  class CoreError(HardwareError): ...  # re-exported from core.py


  class CapabilityMissingError(HardwareError):
      capability: str
      role: Role | None
      available: tuple[str, ...]


  class SafetyRefusedError(HardwareError):
      reason: str
      how_to_force: str  # "" when it cannot be forced


  class DeviceTimeoutError(HardwareError): ...


  # §13 (#54)
  class MotionInProgressError(SafetyRefusedError):
      moving: tuple[str, ...]  # "xy_stage XY"


  class MicroscopeHaltedError(HardwareError): ...  # not a SafetyRefusedError (§13)


  class MotionStoppedError(HardwareError):
      device: str


  class MicroscopeBusyError(HardwareError):
      holder: str  # the description of the call holding the lock
      held_s: float
  ```

  Messages say what to do next (`how_to_force`, the CLI command, the
  profile key), never just what went wrong.
- **A device fault is a `HardwareError`** (#93, FM-79). Micro-Manager reports
  a device fault (a serial timeout on a read, a camera timeout on a snap)
  as a bare `RuntimeError`. No capability lets one through: it raises a
  plain `HardwareError` that names the role and the call, with the original
  exception chained (`from exc`), so the CLI prints `✗ <message>` and exits
  1, and the operator checks the device instead of filing a bug. There is no
  subclass: a tool that skips a target because a guard refused it catches
  `SafetyRefusedError`, never `HardwareError` (FM-64). What passes through
  untouched is every `HardwareError` (a callback inside a command may raise
  `MicroscopeHaltedError` or `MotionStoppedError`), `KeyboardInterrupt` and
  every exception that is not a `RuntimeError` (a `TypeError` from a wrong
  argument is a bug, and stays one). §6 says where the translation sits.
- **Logging**: `logging.getLogger("smc.hardware.<module>")`. Every mutating
  call logs at INFO: `xy_stage: move_to (1234.0, -56.0) µm`; dry-run logs
  `[dry-run] xy_stage: move_to …`. No `print` outside `cli.py`.
- **Threading**: a `Microscope` owns one `threading.RLock`; every backend
  call goes through `Executor`. An *action* (a mutation, `snap`)
  holds the lock from its first check to its readback, **including the wait
  of a move**. Reads, `stop()` and closing a shutter never take it (§13).
  No action runs while a movement has not finished. Capabilities are
  therefore safe to call from a UI thread and a worker at once; actions are
  still *sequential*.
- **Timeouts**: `core.setTimeoutMs(profile.micromanager.device_timeout_ms)`
  (default 60 000 — a plate traverse exceeds MMCore's 5 s default).
  `waitForDevice` errors surface as `DeviceTimeoutError`.
- **Typing**: `mypy --strict`; Protocols are `@runtime_checkable`; value
  types are frozen dataclasses (`slots=True`); configuration is pydantic v2.
- Python 3.10 compatible: no `StrEnum` (use `class Role(str, Enum)`), no
  `match` needed, `tomllib` behind `sys.version_info` with `tomli` fallback.

## 3. Capabilities — `smc/hardware/capabilities.py` (#5)

```python
@dataclass(frozen=True, slots=True)
class XY:
    x_um: float
    y_um: float


@dataclass(frozen=True, slots=True)
class Limits:
    low_um: float
    high_um: float


@dataclass(frozen=True, slots=True)
class PropertyInfo:
    device: str
    name: str
    value: str
    read_only: bool = False
    allowed: tuple[str, ...] = ()
    lower: float | None = None
    upper: float | None = None
    # helpers: .numeric (both limits set), .number (float(value) or None), .describe()


@runtime_checkable
class XYStage(Protocol):
    def position_um(self) -> XY: ...
    def move_to_um(self, x_um: float, y_um: float) -> XY: ...
    def move_by_um(self, dx_um: float, dy_um: float, *, force: bool = False) -> XY: ...
    def wait(self, timeout_s: float | None = None) -> None: ...
    def is_busy(self) -> bool: ...
    def stop(self) -> None: ...  # §13 (#54)
    def limits_um(self) -> tuple[Limits, Limits] | None: ...  # (x, y); None = unknown


@runtime_checkable
class ZStage(Protocol):
    def position_um(self) -> float: ...
    def move_to_um(self, z_um: float) -> float: ...
    def move_by_um(self, dz_um: float, *, force: bool = False) -> float: ...  # #84
    def wait(self, timeout_s: float | None = None) -> None: ...
    def is_busy(self) -> bool: ...
    def stop(self) -> None: ...  # §13 (#54)
    def limits_um(self) -> Limits | None: ...


@runtime_checkable
class Camera(Protocol):
    def snap(self) -> np.ndarray: ...  # 2-D, native dtype
    def exposure_ms(self) -> float: ...
    def set_exposure_ms(self, value_ms: float) -> float: ...
    def image_shape(self) -> tuple[int, int]: ...  # (height, width)
    def bit_depth(self) -> int: ...
    def pixel_size_um(self) -> float: ...  # 0.0 = unknown; never guessed


@runtime_checkable
class Shutter(Protocol):
    def is_open(self) -> bool: ...
    def set_open(self, open_: bool) -> bool: ...
    def auto_shutter(self) -> bool: ...
    def set_auto_shutter(self, on: bool) -> bool: ...


@runtime_checkable
class Properties(Protocol):
    def devices(self) -> list[str]: ...  # without "Core"
    def describe(self, device: str) -> list[PropertyInfo]: ...
    def get(self, device: str, name: str) -> str: ...
    def set(self, device: str, name: str, value: str | float | int) -> str: ...
```

Semantics every implementation must honour (these are the contract tests):

- `move_by_um` on `XYStage` refuses `max(|dx|, |dy|) > safety.max_jog_um`
  with `SafetyRefusedError` unless `force=True`. Absolute moves are never
  jog-guarded (crossing a plate is legitimate travel).
- `move_by_um` on `ZStage` refuses `|dz| > safety.max_z_jog_um` the same
  way (#84, owner 2026-10-01): a typo in a focus jog (`1000` for `10`)
  drives the objective into the sample. The check depends only on the
  distance, so it runs before the action: a refused jog takes no lock,
  reads nothing and is refused in dry-run too. `force=True` passes the
  jog guard only; the soft limits still apply to the target and still
  cannot be forced. A non-finite distance is refused and cannot be forced.
- Absolute and relative moves refuse a target outside the profile's soft
  limits (`SafetyRefusedError`, not forceable). No limits configured → no check.
- A move returns when the device has arrived (there is no `wait=False` in
  M1, §13). `wait(timeout_s)` is a lock-free poll: it returns when the
  device reports not busy, raises `DeviceTimeoutError` after `timeout_s`
  (default: the core timeout), and never stops anything. To ask "is it done
  yet", use `is_busy()`.
- While a device the layer moved is still moving, every mutation (except
  closing a shutter) and every `snap()` raises `MotionInProgressError`;
  reads and `stop()` are allowed (§13).
- `stop()` sends the device's stop at once, without waiting for the
  microscope lock, even in dry-run (§13).
- `Camera.pixel_size_um()` returns MMCore's value when it is finite and > 0,
  else the profile's value for the current objective label (at binning 1 and
  a magnification factor of 1.0, so times the binning and divided by the
  factor, m2 §8.10), else `0.0`.
- Every reader tolerates a device that answers slowly but never swallows a
  failure silently: a failure propagates, as a `HardwareError` naming the
  role and the call when the device faulted (§2, #93); the *facade's*
  `state()` is the tolerant layer.

M2 extends both Z moves with `keep_autofocus: bool = True` (a keyword
with a default is a compatible extension) and adds `Autofocus`:
[m2-nikon.md §3](m2-nikon.md).

## 4. Roles — `smc/hardware/roles.py` (#6)

```python
class Role(str, Enum):
    camera = "camera"
    xy_stage = "xy_stage"
    focus = "focus"
    autofocus = "autofocus"
    autofocus_offset = "autofocus_offset"
    objective_turret = "objective_turret"
    shutter = "shutter"
    light_source = "light_source"
    light_path = "light_path"
    filter_turret = "filter_turret"
    condenser = "condenser"  # m2 §14 (#628)


@dataclass(frozen=True, slots=True)
class DeviceInfo:
    label: str
    type: str  # DeviceType name without "Device": "XYStage", "Stage", "Camera",
    # "State", "Shutter", "AutoFocus", "Hub", "Generic", …
    library: str = ""
    name: str = ""
    description: str = ""


Source = Literal["profile", "core", "heuristic"]


@dataclass
class RoleMap:
    assigned: dict[Role, str]
    sources: dict[Role, Source]
    candidates: dict[Role, list[str]]  # best first; includes the assigned one
    warnings: list[str]

    def get(self, role: Role) -> str | None: ...
    def missing(self) -> list[Role]: ...
    def ambiguous(self) -> dict[Role, list[str]]: ...  # roles with > 1 candidate
    def describe(self) -> list[str]: ...  # one aligned line per role


def devices_from_core(core) -> list[DeviceInfo]     # skips "Core"; type = DeviceType(...).name without "Device"
def core_roles(core) -> dict[Role, str]              # camera, xy_stage, focus, autofocus, shutter — non-empty only

def resolve(
    devices: Iterable[DeviceInfo],
    *,
    core_roles: Mapping[Role, str] | None = None,  # from MMCore's own slots
    overrides: Mapping[Role, str] | None = None,  # profile [roles.assign]
    exclusions: Mapping[Role, Sequence[str]] | None = None,  # profile [roles.exclude]
) -> RoleMap: ...
```

Algorithm (pure; no core import):

1. **Candidates** per role from the type table, minus devices whose
   normalised name (`[a-z0-9]` only) contains a built-in or profile
   exclusion substring; ranked by the first matching name hint, then label.
2. **Assignment**, first source that yields a device:
   1. `overrides[role]` — if the label is not loaded, a warning and fall
      through.
   2. `core_roles[role]` — if excluded for that role (e.g. a `.cfg` that
      still names a TIRF positioner as the XY stage), a warning and fall
      through — this is the case that reads like dead hardware.
   3. Best heuristic candidate.
3. Record `sources`, `candidates`, `warnings`. A role with several
   candidates is not an error, but `describe()` shows the runner-ups.

Type table and built-in rules (generalised from `nikon-control/scope/stand.py`):

| Role | Type | Must contain | Exclude | Hints (rank order) |
|---|---|---|---|---|
| camera | Camera | | | |
| xy_stage | XYStage | | tirf | xystage, xydrive, stage |
| focus | Stage | | pfs, offset, tirf | zdrive, focus, z |
| autofocus | AutoFocus | | | |
| autofocus_offset | Stage | pfs \| offset | | pfsoffset, offset |
| objective_turret | State | nose \| objective \| turret | filter, condenser, reflector | nosepiece, objective, turret |
| shutter | Shutter | | | epishutter, epi, diashutter, dia, tl |
| light_source | Shutter \| State \| Generic | lamp \| led \| light \| laser \| colibri | shutter-only names | lamp, led, laser |
| light_path | State | lightpath \| sideport \| port \| eyepiece | | lightpath, sideport |
| filter_turret | State | filter \| reflector | objective, nose | filter, reflector |
| condenser | State | condenser | | condenser |

Unit tests use synthetic `DeviceInfo` lists copied from
`docs/hardware/inventory.md`: the Ti2's four `XYStage`-typed devices, the
Ti-E's three `Stage`-typed devices, the demo configuration.

## 5. Profiles — `smc/hardware/profile.py` (#7)

TOML shape (this replaces the draft `profiles/demo.toml`):

```toml
[microscope]
name = "demo"
vendor = "Micro-Manager"
description = "DemoCamera adapter: simulated camera, XY, Z, turret, shutter, autofocus."

[micromanager]
config = ""                    # "" = demo configuration; relative paths resolve against this file
device_timeout_ms = 60000
adapter_search_paths = []      # extra adapter directories, searched before pymmcore-plus's (§7)

[roles.assign]                 # overrides only; keys are Role values
# xy_stage = "XY"

[roles.exclude]                # extra name substrings per role
# focus = ["piezo"]

[safety]
max_jog_um = 5000.0
# max_z_jog_um = 100.0         # omitted: 100 µm, assumed and labelled as such (§12)
# z_soft_limits_um = [-1000.0, 1000.0]
# xy_soft_limits_um = [[-60000.0, 60000.0], [-40000.0, 40000.0]]
turret_requires_confirm = true

[camera]
pixel_size_um = { "Nikon 10X S Fluor" = 0.65, "Nikon 40X Plan Fluor ELWD" = 0.1625 }

[quirks]                       # free-form, consumed by backends; documented per key in M2

# [sample]                     # the demo configuration only: a synthetic plate under the camera (§8, #260)
# plate = "96-well"
```

Model:

```python
class MicroscopeSection(BaseModel):
    name: str
    vendor: str = ""
    description: str = ""


class MicroManagerSection(BaseModel):
    config: str = ""
    device_timeout_ms: int = 60_000
    adapter_search_paths: list[str] = []


class RolesSection(BaseModel):
    assign: dict[Role, str] = {}
    exclude: dict[Role, list[str]] = {}


class SafetySection(BaseModel):
    max_jog_um: float = 5000.0
    max_z_jog_um: float | None = None  # None: not set; Safety assumes 100 µm (§7, §12)
    z_soft_limits_um: tuple[float, float] | None = None
    xy_soft_limits_um: tuple[tuple[float, float], tuple[float, float]] | None = None
    turret_requires_confirm: bool = True


class CameraSection(BaseModel):
    pixel_size_um: dict[str, float] = {}  # at binning 1, magnification factor 1.0


class Profile(BaseModel):
    microscope: MicroscopeSection
    micromanager: MicroManagerSection = MicroManagerSection()
    roles: RolesSection = RolesSection()
    safety: SafetySection = SafetySection()
    camera: CameraSection = CameraSection()
    quirks: dict[str, Any] = {}
    sample: SampleSection | None = None  # §8, "The demo-sample stand" (#260)
    source: Path | None = Field(default=None, exclude=True)  # where it was loaded from

    @classmethod
    def demo(cls) -> Profile: ...  # built in code; no file needed
    @classmethod
    def load(cls, source: str | Path) -> Profile: ...
    def config_path(self) -> Path | None: ...  # None for the demo configuration
    def adapter_search_dirs(self) -> list[Path]: ...  # resolved like config_path


def search_paths() -> list[
    Path
]: ...  # $SMC_PROFILES (os.pathsep-separated) → ./profiles → .
def list_profiles() -> list[tuple[str, Path]]: ...
```

Rules: `load("demo")` returns `Profile.demo()` unless a `demo.toml` is
found first; a bare name resolves to `<dir>/<name>.toml` over the search
paths; a path is read as given. Validation errors are re-raised as
`ProfileError(HardwareError)` naming file, key and fix. Limits must be
ordered; `max_jog_um` and `max_z_jog_um` must be positive and finite
(`ProfileError` naming `safety.max_z_jog_um`); unknown role keys list the
allowed values; a non-empty `config` must exist at load time, and every
`adapter_search_paths` entry must be a directory at load time
(`ProfileError` naming `micromanager.adapter_search_paths` and the entry,
#77). `adapter_search_dirs()` expands `~` and resolves a relative entry
against the profile file's directory, exactly as `config_path()` does,
and keeps the file's order. A `[sample]` table is refused unless `config`
is `""` (the demo configuration): synthetic frames over a real stage
would look like a working stand (§8, "The demo-sample stand").

**Text encoding (#93).** A profile is UTF-8, with or without a byte-order
mark: Notepad before Windows 10 1903 writes the mark for "UTF-8", and
`tomllib` refuses a text that starts with it (measured 2026-10-13: `not
valid TOML: Invalid statement`, which sends the operator to a line that is
fine). Text that is not UTF-8 (cp1252 or UTF-16, which Notepad also offers)
is a `ProfileError` that names the file and the line of the first byte that
does not decode, and says to save it as UTF-8. It never reaches a caller as
a `UnicodeDecodeError`; `smc profiles` therefore needs no case of its own
for it.

## 6. Micro-Manager backend — `smc/hardware/backends/mm.py` (#5)

The core inventory helpers (`devices_from_core`, `core_roles`) live in
`roles.py` (#6); this module holds only the capability implementations.

```python
class MMXYStage:  # implements XYStage
    def __init__(self, core, label: str, executor: Executor, safety: Safety): ...


class MMZStage:  # implements ZStage
    def __init__(self, core, label: str, executor: Executor, safety: Safety): ...


class MMCamera:  # implements Camera
    def __init__(
        self,
        core,
        label: str,
        executor: Executor,
        pixel_sizes_um: Mapping[str, float],
        objective_label: Callable[[], str | None],
    ): ...


class MMShutter:  # implements Shutter
    def __init__(self, core, label: str, executor: Executor): ...


class MMProperties:  # implements Properties
    def __init__(self, core, executor: Executor): ...
```

Core calls per method:

| Method | MMCore |
|---|---|
| `XYStage.position_um` | `getXPosition(label)`, `getYPosition(label)` |
| `XYStage.move_to_um` | `setXYPosition(label, x, y)`, then the wait, then the readback: one action under the lock (§13) |
| `ZStage.position_um` / `move_to_um` | `getPosition(label)` / `setPosition(label, z)`, waited like XY |
| `wait` / `is_busy` | polls `deviceBusy(label)`, lock-free, never stops / `deviceBusy(label)`, lock-free |
| `XYStage.stop` / `ZStage.stop` | `stop(label)`, through `Executor.stop` (no lock, §13) |
| `Camera.snap` | `snapImage()` then `getImage()` (the core's current camera must be `label`); an action under the lock (§13) |
| `Camera.exposure_ms` / `set_exposure_ms` | `getExposure()` / `setExposure(ms)` |
| `Camera.image_shape` / `bit_depth` | `getImageHeight()`, `getImageWidth()` / `getImageBitDepth()` |
| `Camera.pixel_size_um` | `getPixelSizeUm()`, fallback profile map by `objective_label()`, times the binning, divided by `getMagnificationFactor()` (m2 §8.10) |
| `Shutter.*` | `getShutterOpen(label)`, `setShutterOpen(label, b)` (closing is a safe call, §13), `getAutoShutter()`, `setAutoShutter(b)` |
| `Properties.*` | `getLoadedDevices`, `getDevicePropertyNames`, `getProperty`, `setProperty`, `isPropertyReadOnly`, `hasPropertyLimits`, `getPropertyLowerLimit/UpperLimit`, `getAllowedPropertyValues` |

**Faults (#93).** Each class above reaches the core through
`as_hardware_errors(core, role)`, a thin proxy that forwards every call and
turns the `RuntimeError` MMCore raises for a device fault into the
`HardwareError` of §2. It is one place, so a call added later is covered
without a decorator, and the `Executor` is unchanged: a failed command still
sends the stop (FM-17), a busy state that cannot be read still counts as
moving (FM-19), and `Motion.is_busy` / `Motion.stop` are built from the
proxied core. The message is
`<role>: <method>(<args>) failed (<original message>); check the device: …`,
where `role` is the profile's role name (`xy_stage`, `focus`, `camera`,
`shutter`, `objective_turret`; `properties` for `MMProperties`, which has
none). The original message is re-encoded with `errors="replace"`, because
an adapter's bytes may not be UTF-8 (FM-05). The facade's one other core
read at action time, `getStateLabel` for the pixel-size map, goes through
the same proxy. Not translated: what `Microscope.__init__` reads from the
core (the registry of devices and slots, no device I/O; a failure there
already closes the stand), `close()` (logged), and `smc.discovery`.
`smc doctor --config`, which has no profile and so no role, reads its raw core
through the same proxy under the name `core` (#120).

Mutations go through `executor.do(description, action, dry_result=…)`
(moves and moving `Properties.set` pass `motion=`, §13); reads through
`executor.read(action)`, which takes no lock. The internal `Executor`
methods may change shape in #59's fix round; §13 fixes their behaviour. `objective_label` is a callable
supplied by the facade (`getStateLabel` of the `objective_turret` role, or
`lambda: None`).

## 7. Safety and the facade — `safety.py` (#5), `microscope.py` (#8)

```python
class Safety:
    # plain arguments, so #5 does not depend on the profile model (#7); the
    # facade (#8) builds it from profile.safety
    def __init__(self, *, max_jog_um: float, z_soft_limits_um: tuple[float, float] | None = None,
                 xy_soft_limits_um: tuple[tuple[float, float], tuple[float, float]] | None = None,
                 max_z_jog_um: float | None = None): ...   # #84
    max_z_jog_um: float          # the limit in force: the profile's, else DEFAULT_MAX_Z_JOG_UM
    z_jog_assumed: bool          # True when the profile set none
    def check_jog_um(self, dx_um: float, dy_um: float, *, force: bool) -> None
    def check_z_jog_um(self, dz_um: float, *, force: bool) -> None   # #84
    def check_xy_target_um(self, x_um: float, y_um: float) -> None
    def check_z_target_um(self, z_um: float) -> None

class Executor:
    def __init__(self, *, dry_run: bool, lock: threading.RLock, logger: logging.Logger,
                 lock_timeout_s: float = 60.0): ...
    def halt(self) -> None; def resume(self) -> None
    def hold_log(self, run: Callable[[], T]) -> T   # §13: several stops, then their lines
    halted: bool
    def moving(self) -> tuple[str, ...]
    dry_run: bool
    # internal (actions, reads, safe calls, stops): shape owned by #59, behaviour fixed by §13
```

`DEFAULT_MAX_Z_JOG_UM = 100.0` (in `safety.py`) is used when the profile
omits `max_z_jog_um`, and it is labelled as assumed wherever it shows
(§12): the refusal reads `Z jog 150.0 µm exceeds the Z jog limit of
100.0 µm (assumed: the profile sets no [safety] max_z_jog_um)`, with
`how_to_force="pass force=True"`. A non-finite `dz` is refused with an
empty `how_to_force`. The facade passes `profile.safety.max_z_jog_um` to
`Safety` as it is (`None` included), and when the `focus` role is filled
and the key is omitted it logs one WARNING at open naming the profile,
the key and the assumed 100 µm.

A focus drive may declare the frame its Z is read in (a `Frame` property): while
it says the frame is in doubt, `Safety.z_soft_limits_um` reads `None`, an
absolute Z move is refused and never forceable, and a jog stays allowed within
`max_z_jog_um` (m4 §15, #968; the Zeiss's Z before the first turn after a
power-on). A drive that declares none is absolute, as before.

`Executor.do` acquires the lock, logs `description` (prefixed `[dry-run]`
when dry), calls `action()` unless dry-run, and returns its result or
`dry_result`. Reads always reach the hardware, so a dry-run session shows
real positions and never moves. Motion, stop, halt and the lock timeout:
§13.

```python
CAPABILITY_ROLES: dict[type, tuple[Role, ...]] = {
    XYStage: (Role.xy_stage,), ZStage: (Role.focus,), Camera: (Role.camera,),
    Shutter: (Role.shutter,), Properties: (),
}

class Microscope:
    profile: Profile
    roles: RoleMap
    devices: list[DeviceInfo]
    dry_run: bool
    core: CMMCorePlus          # escape hatch; using it from a plugin is a review failure

    @classmethod
    def open(cls, profile: Profile | str | Path = "demo", *, dry_run: bool = False) -> Microscope
    @classmethod
    def from_core(cls, core, profile: Profile, *, dry_run: bool = False) -> Microscope   # tests, FakeCore
    def close(self) -> None
    def __enter__ / __exit__

    def has(self, capability: type[T]) -> bool
    def get(self, capability: type[T]) -> T | None
    def require(self, capability: type[T]) -> T          # CapabilityMissingError
    def available(self) -> list[type]
    def override(self, capability: type[T], implementation: T) -> None   # testing hook (synthetic camera)

    def state(self) -> MicroscopeState
    def describe(self) -> str

    def stop(self) -> None      # §13: stop every stage, then halt
    def resume(self) -> None    # §13: clear the halt

@dataclass
class MicroscopeState:
    xy: XY | None = None; z_um: float | None = None
    exposure_ms: float | None = None; image_shape: tuple[int, int] | None = None
    pixel_size_um: float | None = None; shutter_open: bool | None = None
    moving: tuple[str, ...] = ()   # Executor.moving(), §13
    halted: bool = False
    roles: dict[str, str] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)   # "z: <exception>" per failed read
```

`state()` is read for every frame of a live view and by every open tab's tick (m5 §5), so a read that fails is written to the log (DEBUG) when it *starts* to fail, not on every call: the facade remembers which of its reads failed on the previous call, per read and per facade. `errors` still lists every failed read on every call; a read that succeeds is forgotten, and nothing is logged for a recovery (FM-62, FM-148).

`open()` = `Profile.load` →
`open_core(config, adapter_search_paths=profile.adapter_search_dirs())` →
`setTimeoutMs` →
`loaded_devices` → `resolve(devices, core_roles=core_roles(core),
overrides=profile.roles.assign, exclusions=profile.roles.exclude)` → log
each warning. `require()` builds the capability once from
`CAPABILITY_ROLES` and caches it; a missing role raises
`CapabilityMissingError(capability, role, available=roles.assigned)` whose
message lists what *is* available and points at `[roles.assign]`.
`close()` stops the stages if anything is still moving (§13), then unloads
all devices (one connection per stand), and is idempotent. The `Executor` gets
`lock_timeout_s = profile.micromanager.device_timeout_ms / 1000`.

**What `close()` could not do (#305).** An `unloadAllDevices` that raises is
logged as an ERROR and `close()` returns, with the facade closed: the stand may
still be connected, and a second `close()` is a no-op (measured). The text of the
failure (`repr` of the error, never the error: FM-92) is kept in the read-only
`Microscope.unload_error: str | None`, `None` until an unload has failed. It is
for a caller that must tell the operator whether the stand is free, as the plate
page's Disconnect does (m5 §7.2). `close()` still does not raise for it, so no
command's exit code changes: a run that did its work does not exit 1 because a
driver would not let go. `close()` raises only `MicroscopeBusyError` (nothing was
unloaded, and `close()` may be called again) and, from inside an action,
`HardwareError`. The facade's reads (`state()` and every capability read) take no
lock and are not waited for by `close()`: a caller that reads while another thread
closes waits for its own reads (m5 §7.2, *Reads in flight*).

**Adapter search paths (#77).** `core.py` gains a keyword-only argument:

```python
def open_core(
    config: str | Path | None = None,
    *,
    adapter_search_paths: Sequence[str | Path] = (),
) -> CMMCorePlus: ...
def opened(
    config: str | Path | None = None,
    *,
    adapter_search_paths: Sequence[str | Path] = (),
) -> Iterator[CMMCorePlus]: ...  # passes it through
```

Before it loads the configuration, `open_core` sets the core's adapter
search paths to the given directories, in order, followed by the ones the
fresh core already has, with later duplicates dropped. Then it logs the
effective list at INFO. It raises `CoreError` naming
`[micromanager] adapter_search_paths` and the entry when an entry is not a
directory. That check runs before any core is built, and it also covers a
`Profile` built in code, which never passes through `Profile.load`. The
demo branch keeps its `find_install()` check, because pymmcore-plus finds
`MMConfig_demo.cfg` in its own install directory, not on the search path.
What was measured (2026-10-09, pymmcore-plus 0.18.1, pymmcore 12.5.0.75.0,
macOS):
- A fresh `CMMCorePlus()` has one search path, the install that
  `find_micromanager()` returns.
- `setDeviceAdapterSearchPaths` replaces that list; it does not add to it.
- MMCore accepts a directory that does not exist without a word. The demo
  still loads when the missing directory comes first, and with only that
  directory, it fails with "Failed to load device adapter".

pymmcore-plus's override of `setDeviceAdapterSearchPaths` also prepends
each directory to `PATH`, because a Windows adapter loads its own DLLs
through `PATH` (pymmcore#28). But it skips a directory whose string occurs
anywhere in `PATH`, so `C:\MM-2.0` is skipped when `C:\MM-2.0.3\bin` is
on it. `open_core` therefore makes every given directory an exact `PATH`
entry (compared with `os.path.normcase`). A test that adds a directory
restores `PATH` with `monkeypatch` (FM-46).

**`PATH` is not restored when the core closes (#110).** The change lasts for
the whole process, like pymmcore-plus's own, and `close_core` does not undo
it. This is decided, not forgotten. Measured on the demo (2026-10-13,
pymmcore-plus 0.18.1, macOS):
- Constructing a `CMMCorePlus` already puts the install on `PATH`, and the
  override only prepends. A restore would need a snapshot taken before the
  constructor, and a count of the open cores that use each directory:
  without the count, closing one core removes a folder from under another
  that is still open, and that core's next vendor DLL fails to load (FM-09).
- `Microscope.close()` calls `core.unloadAllDevices()` itself and never
  `close_core`, so a restore inside `close_core` would not run on the main
  path. Putting it in the facade's `close()` means changing the shutdown
  sequence that §13 describes, for a state that only matters to a process
  that opens several stands.
- What a later open sees is bounded. Every open puts its own directories
  first: after an open with extras and a later open without, the install
  comes before the earlier extras. An earlier open's folder can only supply
  a DLL that none of the later stand's own folders holds.

One stand per process, as the CLI runs it, is not affected. A process that
opens stands one after another and wants a clean `PATH` saves
`os.environ["PATH"]` before the first open and restores it after the last
close. If that becomes the normal way to use the library (a UI, a lab
service), a scope that counts the cores using each directory is a new
issue, not a patch of `close_core`.

**A directory whose name contains `os.pathsep`** (`;` on Windows, `:` on
POSIX, both legal in a folder name) cannot be one entry of `PATH`: written
as it is, it reads back as two entries, and every later open added them
again (measured: `PATH` grew by two entries per open). `open_core` leaves
such a directory off `PATH`, logs a WARNING that names it, and MMCore still
searches it. The WARNING text is `adapter search path <dir> contains <sep>,
so it cannot be an entry of PATH; MMCore still searches it, but a vendor DLL
beside an adapter in it will not be found through PATH`. pymmcore-plus's
own override has already prepended the pieces it reads the string back as
(the part before the separator is a real folder, the rest a relative entry)
before `open_core` runs, and they stay on `PATH` after `close_core`:
matching them back would also remove an entry that happens to read the
same. With one odd directory the next open finds them and adds nothing, so
`PATH` is bounded (measured 2026-10-14, pymmcore-plus 0.18.1, macOS: 24
entries after one open and after four, and after `close_core`). It is
**not** bounded when an ordinary search path equals the first piece (`a`
beside `a<sep>b`): moving `a` to the front breaks the odd string apart,
and the override writes the pieces again on every open (24, 25, 26, 27, 28
entries over five opens). The relative piece is resolved against the
current working directory, not against the odd folder, which is a second
reason that only a change of who writes `PATH` fixes this. That change
(`pymmcore.CMMCore.setDeviceAdapterSearchPaths` called directly, so that
`_put_on_path` is the only writer) is an owner decision (#119), not part
of this section.

**A core is released by unloading, then detaching its relay (#311).** MMCore
delivers its callbacks on a thread of its own, a moment after the call that
caused them (measured 2026-11-02, macOS, py3.13, pymmcore 12.5.0.75.0,
pymmcore-plus 0.18.1: `setExposure` returns and `exposureChanged` arrives
0.1 ms later on a `Dummy-N` thread), and pymmcore-plus's relay runs Python
there. A core in a reference cycle (FM-92) can therefore be freed by a
garbage collection that starts on that thread while a notification of its own
is still being delivered, and the process aborts: `CMMCorePlus.__del__`
unregisters the callback, the C++ destructor does it again and throws `CMMError:
Cannot call registerCallback from within an MMEventCallback handler` out of a
destructor (FM-179). Both release paths therefore end with
`detach_callbacks(core)`, after `unloadAllDevices()`, which queues
notifications of its own: `close_core`, and `Microscope.close()`, which still
does not call `close_core` but calls the guard itself. It is
`pymmcore.CMMCore.registerCallback(core, None)` from the releasing thread,
called through the base class because `CMMCorePlus.registerCallback` is
overridden to refuse. It blocks until the handler in flight has returned
(measured: 313 ms against a handler that took 0.3 s) and releases the GIL while
it waits. In `Microscope.close()` it stays under the microscope lock and
before `_closed = True`, so "closed" still means released; no smc handler takes
that lock, so the wait cannot deadlock on it. A core that is not an MMCore (a
`FakeCore`) is left alone, and a failure is a WARNING and never raised: the one
case is a `close()` from inside a callback of the same core, which no smc path
does. The detach is in a `finally` after the unload, so a second Ctrl-C inside
the unload (not an `Exception`) still detaches (FM-49). A wrapper that
delegates to a core is not an MMCore and is not detached: its owner releases
the core it wraps through `close_core`. The wait has no limit of its own, so a
subscriber to `core.events` that blocks would hang `close()`, and a Ctrl-C
does not end it: it is one native call (measured: two interrupts sent during
the wait took effect only once the handler returned, after 5.0 s). The signal
handler's `stop()` never gets here (FM-70), but a Ctrl-C that unwinds a `with
Microscope.open()` block or `opened()` does. Not verified at a stand: a real
stand's adapters may deliver notifications from their own threads for longer
than the demo's.

**A core nobody released is detached at exit (#538).** A core still open when
the process ends (an `smc` command, `smc ui` quit while connected, a child that
exits with its stand open) is freed while the interpreter finalizes, and
`CMMCorePlus.__del__` calls `registerCallback(None)`, which waits for the
notification MMCore's thread is delivering; that thread can no longer take the
GIL once finalization has begun, so the process never ends (FM-246). Measured
on CI 2026-11-17 (PR #543, the MTB session's exit child, 300 runs four at a
time): 15 and 10 hangs in 300 on Linux py3.13, 3 in 300 on Windows py3.14,
none in 1000 on macOS; `faulthandler` named `__del__` each time, after the
child's last `atexit` handler had run. `smc.hardware.core` therefore keeps a
weak set of the cores `_new_core` built and registers, when it is imported,
an `atexit` handler that calls `detach_callbacks` on each one still alive:
from `atexit` the delivering thread can still run, so the wait ends when its
handler returns, and MMCore calls no Python afterwards (0 hangs in 300 on
Linux with the detach). Registered at import, so before any MTB login: `atexit`
runs last in, first out, and the MTB session's handler (darken, LEDs off,
logout, m4 §8) runs before it. Only a detach: the C++ destructor still unloads
the devices, as before. A core built elsewhere (`status()`'s throwaway core,
the discovery children, which end with `os._exit`) is not tracked. Each
core is tried whatever the others do; a Ctrl-C that lands during one wait is
raised after the last (FM-49). Not verified at a stand: on the Zeiss PC,
pythonnet registers its own `unload` at `atexit` when MTB connects, after this
module's import, so the CLR shuts down before the detach runs; the detach is a
pymmcore call and touches no device, but an exit of an `smc` command that ends
with the stand open is to be watched at the next Zeiss session.

**A failed load leaves nothing loaded (#132).** `open_core` does not call
`unloadAllDevices()` when `loadSystemConfiguration` raises, because MMCore
has already unloaded what it loaded. Measured 2026-10-19 on macOS
(the tests below also pass on the CI runners of Linux and Windows, English
locale; the two pymmcore versions were run on macOS only), with pymmcore
12.5.0.75.0 (MMCore 12.5.0, device interface 75) and with the oldest the
project allows, 11.10.0.74.0 (MMCore 11.10.0, interface 74), on a file that
loads two demo devices and then fails at a `Device` line (adapter missing),
at `Property,Core,Initialize,1` (`Utilities` `DA Z Stage`, with no DA device
to drive) or at a `Property` line after the devices were initialized:
`getLoadedDevices()` reads `['Core']` right after the exception, and the
`unloadAllDevices` of `CMMCorePlus` is not called, so the unload is MMCore's
own. A Ctrl-C reaches Python only when the call into MMCore returns, so an
interrupted open can hold a fully loaded core: `KeyboardInterrupt` leaves
`open_core` as it is (only `Exception` becomes `CoreError`), and the core is
freed by reference count once the handler is done with the exception, whose
traceback holds it; MMCore's destructor then unloads the devices (measured
in its log). A caller that keeps the exception object keeps the core, and the
stand's connection, with it.
`test_a_config_that_fails_after_loading_devices_leaves_none_loaded` (the
`.cfg` branch), `test_a_demo_configuration_that_fails_after_loading_devices_leaves_none_loaded`
(the demo branch, which has its own handler) and
`test_an_interrupt_during_open_is_not_a_core_error_and_frees_the_core` pin
this. If one of the first two turns red on a later MMCore, the fix is one handler in
`open_core`: `except BaseException` around both loads calls
`unloadAllDevices()`, logs a failure of its own at ERROR without raising over
the original (FM-49), and re-raises the original.

## 8. Testing — `smc/testing/` and `tests/` (#9, #10)

**Revised 2026-10-01** for the plan of #9. These facts were measured on
the demo that day (pymmcore-plus 0.18.1, pymmcore 12.5.0.75.0), and the
fake copies them:
- The demo's `DHub` has no properties, so the first version's case "at
  least one property per device" failed on the demo.
- MMCore ignores a set on a read-only property: it raises nothing and the
  value does not change. Only the backend's own check refuses it.
- An unknown label raises `RuntimeError('No device with label "X"')`. An
  unknown property raises `RuntimeError('Cannot get value of property "X"')`.
- `getDeviceType` returns a `DeviceType` member, and `str()` of it gives
  `"XYStage"`.
- `unloadDevice` clears the core slot that named the device, and calling
  `unloadAllDevices` twice is harmless.
- XY and Z start at 0. The XY stage reads busy right after a move, for
  about 1 s per 10 mm; Z reads idle at once. A fresh core's timeout is
  5000 ms.
- A Z move on the demo leaves continuous focus enabled. The Nikon quirk
  exists only in the fake.

### FakeCore (`smc/testing/fakes.py`)

`FakeCore` is an in-memory stand-in for `CMMCorePlus`. It covers what the
simulator cannot show: a stuck device, a device that fails, a vendor
quirk. It does not subclass `CMMCorePlus`. It implements the calls the
layer makes (§6, `roles._InventoryCore`, and the facade's `setTimeoutMs`,
`getStateLabel` and `unloadAllDevices`), with MMCore's names, argument
order and errors. It lives in the package, not under `tests/`, so that
plugins and M2's quirk tests can use it.

```python
@dataclass(slots=True)
class FakeProperty:
    value: str
    read_only: bool = False
    allowed: tuple[str, ...] = ()
    lower: float | None = None
    upper: float | None = None


@dataclass(slots=True)
class FakeDevice:
    label: str
    type: DeviceType  # pymmcore_plus.DeviceType
    library: str = "FakeCore"
    name: str = ""
    description: str = ""
    properties: dict[str, FakeProperty] = field(default_factory=dict)
    state_labels: tuple[str, ...] = ()  # State devices: one label per position


class FakeCore:
    def __init__(
        self,
        devices: Iterable[FakeDevice] = (),
        *,
        camera: str = "",
        xy_stage: str = "",
        focus: str = "",
        autofocus: str = "",
        shutter: str = "",
    ) -> None: ...  # a slot naming no device: ValueError
    @classmethod
    def demo_like(cls) -> FakeCore: ...

    log: list[str]  # every mutating call, e.g. "setXYPosition('XY', 20.0, -10.0)"
    # called with (x_um, y_um, z_um) at each snap; None gives a zero frame
    frame_source: Callable[[float, float, float], np.ndarray] | None
    busy_devices: set[str]  # labels that read busy until removed; stop() leaves them
    failing: dict[str, BaseException]  # label -> raised by every call on that device
    pixel_size_um: float  # what getPixelSizeUm() returns
    image_shape: tuple[int, int]  # (height, width)
    bit_depth: int
    quirk_z_move_disables_autofocus: bool = True  # FM-12, kept for M2
```

Behaviour. Each point is either the measured MMCore behaviour above or
labelled as assumed:
- **Log.** Every mutating call appends `name(args)`, with its arguments
  as `repr`. The mutating calls are: positions, `stop`, exposure,
  shutter, auto-shutter, properties, state, the slot setters,
  `setTimeoutMs`, continuous focus, `snapImage` and the unloads. Reads
  are not logged.
- **Calls.**
  - Inventory: `getLoadedDevices` (with `"Core"` last, as on the demo),
    `getDeviceType`, `getDeviceLibrary`, `getDeviceName`,
    `getDeviceDescription`.
  - The getter and setter of each of the five slots.
  - `setTimeoutMs` / `getTimeoutMs` (5000 at construction).
  - Stages: `getXPosition`, `getYPosition`, `getXYPosition`,
    `setXYPosition`, `getPosition`, `setPosition`, `deviceBusy`, `stop`.
  - Camera: `snapImage`, `getImage`, `getExposure`, `setExposure`,
    `getImageHeight`, `getImageWidth`, `getImageBitDepth`,
    `getPixelSizeUm`.
  - Shutter: `getShutterOpen`, `setShutterOpen`, `getAutoShutter`,
    `setAutoShutter`.
  - Properties: `getDevicePropertyNames`, `hasProperty`, `getProperty`,
    `setProperty`, `isPropertyReadOnly`, `hasPropertyLimits`,
    `getPropertyLowerLimit`, `getPropertyUpperLimit`,
    `getAllowedPropertyValues`.
  - State devices: `getState`, `setState`, `getStateLabel`,
    `getStateLabels`.
  - Continuous focus: `enableContinuousFocus`,
    `isContinuousFocusEnabled`, `isContinuousFocusLocked` (locked when
    enabled; assumed).
  - `unloadDevice`, `unloadAllDevices`.
- **One store.** The camera's `Exposure` (written `f"{ms:.4f}"`, as the
  demo does) and `Binning`, and a State device's `State` and `Label`, are
  properties. The dedicated calls read and write those same properties,
  so `Properties` and the capabilities agree.
- **Motion is instant.** A set changes the position at once. A device
  reads busy only while it is in `busy_devices`. The demo has real
  motion; the fake has stuck devices, and an XY that travels only where
  one is asked for (`make_xy_travel`, D23 below).
- **Frames.** `snapImage()` calls `frame_source(x, y, z)` with the
  positions of the devices in the XY and focus slots (0.0 for an empty
  slot) and keeps the frame for `getImage()`. With no source, the frame
  is zeros of `image_shape`: `uint8` up to 8 bits, else `uint16`.
  `getImage()` before any snap raises `RuntimeError`.
- **Errors.**
  - An unknown label or property raises, with the measured message.
  - A set on a read-only property is ignored.
  - A value outside `allowed` raises
    `RuntimeError('Cannot set property "Binning" to "3"')` (measured).
  - A label in `failing` makes every call that names it raise its
    exception. If it is the camera's label, the current-camera calls
    raise it too.
- **The quirk.** With `quirk_z_move_disables_autofocus`, a `setPosition`
  on the focus slot's device disables continuous focus, as moving the Z
  drive does with PFS on the Nikon stands.
- **M2 additions** (the autofocus offset, `autofocus_lockable`, the
  errors of an empty AutoFocus slot): [m2-nikon.md §3.12](m2-nikon.md).
- **Unloading** removes the devices and clears the slots that named them.

`FakeCore.demo_like()` mirrors the demo configuration:
- the demo's labels, types, libraries, names and descriptions;
- the five slots;
- the State devices' labels and positions;
- `pixel_size_um = 1.0`;
- a 512 × 512, 16-bit camera with an exposure of 10 ms and binning 1;
- every position at 0, the shutter closed and auto-shutter on. The demo's
  White Light Shutter starts open on some opens (FM-47); the fake always
  starts closed.

Its properties are a subset of the demo's:
- `Name` and `Description` (read-only) wherever the demo has them;
- the camera's `Binning` (`1 2 4 8`), `Exposure` (0–10 000), `PixelType`,
  and `CameraName` and `CameraID` (read-only);
- each State device's `State` and `Label`.

A demo test keeps the inventory and the slots identical. It also checks
that every property the fake declares exists on the demo, with the same
read-only flag. Where the fake and the demo disagree, the fake is wrong.

### Fixtures (`smc/testing/fixtures.py`, a pytest plugin)

`tests/conftest.py` loads the plugin with
`pytest_plugins = ["smc.testing.fixtures", "pytester"]`, and a plugin's
repository loads it the same way. The plugin imports `pytest`, so
`smc.testing/__init__.py` exports only the fake. `import smc.testing`
then works without the dev extra.

| Fixture | Scope | What it gives |
|---|---|---|
| `mm_available` | session | Whether the adapters are installed. Fails under `SMC_REQUIRE_MM=1` when they are not. |
| `demo_core` | function | `open_core(None)`, released afterwards. Skips without the adapters. |
| `demo_microscope` / `demo_microscope_dry` | function | `Microscope.open(Profile.demo())`, live or with `dry_run=True`, closed afterwards. Skips without the adapters. |
| `demo_microscope_with_sample` | function | A factory, `(sample=None, *, pixel_size_um=None, shape=None, camera_rotation_deg=0.0, mirrored=False) -> Microscope`: the `demo_microscope` stand with its camera replaced by a `SampleCamera` (#10, below). Skips without the adapters. |
| `fake_core` | function | `FakeCore.demo_like()` |
| `fake_microscope` | function | `Microscope.from_core(fake_core, Profile.demo())`, closed afterwards |
| `hardware_microscope` | function | `Microscope.open(<--profile>)`, closed afterwards |

The plugin also adds the option `--profile <name or path>`.

`hardware_microscope` **fails** a test that is not marked
`@pytest.mark.hardware`, and it does so before it opens anything. A stand
is therefore never reached by a test that the default run selects. It
**skips** when `--profile` is not given, with the message "hardware tests
need --profile <name>; run them only at the microscope (ADR-0005)".
`--profile demo` rehearses a hardware run on the simulator.

The demo fixtures use `Profile.demo()` rather than `"demo"`, because
`Profile.load("demo")` picks up whatever `demo.toml` the working directory
has.

### Contract suite (`tests/contracts/`)

Fixtures in `conftest.py`. The contract tests never import a backend
class; they only go through `Microscope`.
- **`backend`** is parametrised over `fake`, `demo` (marked `demo`) and
  `hardware` (marked `hardware`). The default run therefore deselects
  `hardware`, and `pytest -m hardware --profile X tests/contracts`
  selects only it.
- **`stand`** is the backend's facade on its own profile:
  `fake_microscope`, `demo_microscope` or `hardware_microscope`, fetched
  with `request.getfixturevalue`. It owns the core and closes it.
- **`envelope`** records where the stand started: XY, Z, exposure,
  shutter and auto-shutter, each `None` when the stand lacks the
  capability, all read through `stand`. It also holds the contract's
  `[safety]`:
  - `max_jog_um = 50`;
  - `max_z_jog_um = 1` (#84): below the 2 µm a contract may move Z, so
    the forced jog stays inside the envelope;
  - XY soft limits at the start ± 100 µm on each axis;
  - Z soft limits at the start ± 3 µm.
- **`microscope`** and **`dry_microscope`** are
  `Microscope.from_core(stand.core, …)`, built with the stand's profile
  whose `[safety]` is replaced by the envelope's: one live, one with
  `dry_run=True`. Neither closes the core; `stand` does.
  - At teardown, `microscope` puts back what the contracts change: XY,
    Z, exposure, shutter and auto-shutter.
  - If the facade is halted, or something is still moving, it calls
    `stop()` instead.
- **`xy`, `z`, `camera`, `shutter`, `properties`** (and `dry_xy`,
  `dry_z`) are that capability of `microscope`.
  - On `hardware`, a stand without the capability skips the test.
  - On `fake` and `demo`, the capability is fetched with `require()`, so
    a broken role resolution fails the test instead of skipping it.

**What a contract may move.** Every target a contract sends lies within
the envelope:
- the XY stage moves at most 60 µm from the start;
- Z moves at most 2 µm, and only below the start, which is away from the
  sample on an inverted stand.

Every target outside the envelope is one the layer must refuse, so none
of them is ever sent. The stand ends where it started.

Required cases. Each case is one test, and every method of every
capability Protocol runs on every backend.
- **XY**:
  - an absolute move lands within 0.5 µm, and returns only once
    `is_busy()` is false;
  - a relative move adds to the position;
  - a jog above `max_jog_um` raises `SafetyRefusedError` with a
    `how_to_force` and sends nothing; with `force=True` it passes;
  - a target outside the soft limits raises with an empty
    `how_to_force`, for an absolute or a relative move, forced or not;
  - `wait()` returns on an idle stage;
  - `stop()` on an idle stage is harmless;
  - `limits_um()` reports the envelope;
  - in dry-run, a move returns the commanded value and the stage does not
    move.
- **Z**: the same cases. The jog guard (#84): a jog of 1.5 µm down
  (above `max_z_jog_um`) raises `SafetyRefusedError` with a `how_to_force`
  and sends nothing; with `force=True` it passes. The relative soft-limit
  case jogs with `force=True`, so that the soft limit, not the jog guard,
  is what refuses it.
- **Camera**:
  - `snap()` is 2-D, matches `image_shape()`, and has a dtype wide
    enough for `bit_depth()`;
  - the exposure round-trips within 1 %;
  - `pixel_size_um()` is `0.0` or a positive finite number;
  - on the fake only, the pixel size falls back to the profile's value
    for the current objective, scaled by the binning and divided by the
    magnification factor (m2 §8.10).
- **Shutter**: open and close round-trip; auto-shutter round-trips.
- **Properties**:
  - `devices()` is not empty and excludes `Core`;
  - `describe()` answers for every device, each entry names its device,
    and at least one device has a property (the demo's `DHub` has none);
  - a read-only property refuses `set()` with `HardwareError` and keeps
    its value. The test is skipped on a stand with no read-only property.
- **Facade**:
  - `state()` of a healthy stand lists no errors;
  - on the fake only, `require()` for a missing role raises
    `CapabilityMissingError` naming the role;
  - on the fake only, `state()` fills what it can when one device fails
    (Z in `failing`).

### Synthetic sample (`smc/testing/synthetic.py`, #10)

**Revised 2026-10-07** for the plan of #10, from what was measured that day
on the demo (pymmcore-plus 0.18.1) and with `useq-schema` 0.9.2 and numpy
2.5.3:
- `WellPlatePlan.a1_center_xy` is in µm, but `plate.well_size` and
  `plate.well_spacing` are in **mm**. Rows run towards −Y and columns
  towards +X: with A1 at (1000, 2000) µm, A2 is at (10000, 2000) and B1 at
  (1000, −7000).
- `rotation` is in degrees, counter-clockwise with Y up, about A1:
  `world = A1 + R(+θ) · (col · pitch_x, −row · pitch_y)`. At 90°, A2 is at
  (1000, 11000) and B1 at (10000, 2000); at 30°, A2 is at (8794.2, 6500).
- 6-, 12-, 24- and 96-well plates have circular wells (96-well: 6.4 mm at a
  9 mm pitch), 384- and 1536-well plates have square ones. `well_size` is
  below `well_spacing` on every registered plate. An unknown name raises a
  pydantic `ValidationError` ("Unknown plate name 'glass'"), a `ValueError`.
- Rounding to the nearest well in plate coordinates, then comparing the
  offset with `well_size`, agrees with `useq`'s own well positions on 6-,
  24-, 96- and 384-well plates at 0°, 90°, 30°, −17.5° and 180°. It
  classifies a 512 × 512 frame in 1.6 ms.
- The demo camera is 512 × 512, `uint16`, 16-bit, 1.0 µm per pixel, 10 ms.
  Its frame mean scales linearly with the exposure (3276 at 10 ms, 6553 at
  20 ms) and does not depend on the stage. Its XY stage rounds a command:
  `move_by_um(10, 0)` reads back 10.005 µm. A test compares frames with the
  readback, never with the command.
- A texture of hashed 4 µm tiles costs 1.8 ms per 512 × 512 frame, and an
  FFT Gaussian blur of a padded 560 × 560 frame 3.2 ms. An FFT
  cross-correlation of two textures 10 µm apart recovers 20, 10 and 5 px
  exactly at 0.5, 1 and 2 µm per pixel.

```python
REFERENCE_EXPOSURE_MS = 10.0  # the demo's exposure: the levels are the counts at this exposure

@dataclass(frozen=True)
class Blob: x_um: float; y_um: float; radius_um: float; intensity: float

class PlateSample:
    def __init__(self, plate: str | WellPlate = "96-well",
                 a1_center_xy_um: tuple[float, float] = (0.0, 0.0),
                 rotation_deg: float = 0.0, *, well_level: float = 3000.0, plastic_level: float = 800.0,
                 blobs: Sequence[Blob] = (), texture_std: float = 40.0, noise_std: float = 20.0,
                 seed: int = 0): ...
    def well_at(self, x_um: float, y_um: float) -> str | None   # "B3", or None on plastic: the ground truth
    def render(self, x_um: float, y_um: float, z_um: float, *, shape: tuple[int, int],
               pixel_size_um: float, camera_rotation_deg: float = 0.0, mirrored: bool = False,
               exposure_ms: float = REFERENCE_EXPOSURE_MS) -> np.ndarray   # uint16

class SampleCamera:   # implements Camera; snap() renders at the stage's current position
    def __init__(self, microscope: Microscope, sample: PlateSample, *, pixel_size_um: float,
                 shape: tuple[int, int] = (512, 512), camera_rotation_deg: float = 0.0,
                 mirrored: bool = False): ...
```

Well geometry comes from `useq.WellPlatePlan` (never re-derived: the pitch
and size are read from it, converted from mm to µm). The sample is **flat**:
one plane at z = 0, plate coordinates equal stage coordinates.
*Amended by #926* (m5 §30.13 D66, D67): a stand's `[sample]` may give a well's cells
their own plane (`well_plane_um`) and make its autofocus hold Z at the offset's plane
(`lock_follows_offset`); with neither, the sample is as above.

**Frame axes** (what the camera↔stage calibration will later measure):
- The stage position is the plate point imaged at the **centre of the
  frame**. For an `H × W` frame at `ps` µm per pixel, pixel (row `r`,
  column `c`) is at the camera-frame offset `dx = (c − (W−1)/2) · ps`,
  `dy = −(r − (H−1)/2) · ps`: columns grow with +X and rows with −Y, so row
  0 is the +Y side.
- `world = (x_um, y_um) + R(camera_rotation_deg) · (±dx, dy)`, `−dx` when
  `mirrored` (the image is flipped left-right first), `R` counter-clockwise.
- So at 0°, a +10 µm X move shifts the content 10 / `ps` columns left, and
  a +10 µm Y move shifts it 10 / `ps` rows down. Blobs east of the centre
  appear right of it at 0°, below it at `camera_rotation_deg=90`, and left
  of it when mirrored.

**What a frame is made of**, in this order:
1. The level: `well_level` inside a well, `plastic_level` elsewhere,
   with a hard edge sampled at the pixel centres. Outside the plate is
   plastic.
2. `+ texture_std ·` the texture: a hash of the world-space tile
   `(floor(X / 4 µm), floor(Y / 4 µm))` and of `seed`, mapped to zero mean
   and unit variance. It is a function of the world position only, so two
   frames of the same plate point agree, and phase correlation between
   overlapping frames works. The hash is the SplitMix64 finaliser on
   `uint64` **arrays** (a scalar `uint64` product warns on overflow), so it
   is bit-identical on every platform; a test pins its first values.
3. `+` the blobs: `intensity · exp(−d² / 2σ²)`, `σ = radius_um / 2`,
   computed in the box ±2 · `radius_um` around each blob.
4. A Gaussian blur of `σ_px = min(|z_um| / 10, 32)` over steps 1–3, none at
   z = 0 (a stand-in for defocus: sharp at z = 0, symmetric, no sign). It
   runs on a frame padded by `4 σ_px` and cropped afterwards, so the frame's
   edges do not wrap.
5. `× exposure_ms / REFERENCE_EXPOSURE_MS`: the signal scales, as the
   demo's frame does.
6. `+` Gaussian noise of `noise_std`, from a generator the sample owns,
   seeded with `seed`. It is **not** position-locked: successive frames
   differ, and a new sample with the same seed repeats the sequence. A test
   that compares frames sets `noise_std=0`.
7. Clipped to [0, 65535] and rounded to `uint16`.

`render` raises `ValueError` for a `pixel_size_um` that is not finite and
positive (a pixel size of 0 is reported, never defaulted), a `shape` that
is not two positive integers, a non-finite position or an `exposure_ms`
that is negative or not finite. `PlateSample` raises it for a level or a
standard deviation that is negative or not finite, a blob with a
non-positive radius or a non-finite field, and a plate whose `well_size`
exceeds its `well_spacing`: the nearest-well search assumes each well lies
in its own pitch cell.

`SampleCamera.snap()` reads the XY position from `microscope.require(XYStage)`
and Z from `microscope.get(ZStage)` (0.0 without one), and renders.
`exposure_ms()` starts at `REFERENCE_EXPOSURE_MS`; `set_exposure_ms` stores
the value, and raises `ValueError` for one that is negative or not finite.
`image_shape()` is `shape`, `bit_depth()` is 16 and `pixel_size_um()` is the
given value, which must be finite and positive. It is installed with
`microscope.override(Camera, …)` and therefore bypasses the `Executor` (§7):
no lock, no dry-run, no halt, no motion guard, and it is not thread-safe (it
owns a random generator). It works on any `Microscope`, the fake's included.
The `microscope` argument is held weakly: the facade holds the camera as its
`Camera`, and a strong reference both ways was a cycle through the core
(FM-92); `snap()` raises `HardwareError` once that facade is gone (#148).

**What it is not.** There is no optics beyond the z blur (no PSF, no
shading, no illumination), no z-stack realism, no sub-pixel stage
resolution, and a texture meant for pixel sizes up to 4 µm (above that a
tile is smaller than a pixel and the texture is aliased noise: only
whole-pixel shifts correlate).

**Fixture.** `demo_microscope_with_sample` (table above) reads the demo
camera's shape and pixel size *before* replacing it, and uses them for the
`SampleCamera` unless the call gives its own; the default sample is
`PlateSample()`, which puts A1's centre at the demo stage's origin. It
raises if the camera reports no pixel size and the call gives none. Calling
it again replaces the camera. On `fake_microscope`, a test builds the
`SampleCamera` itself.

**Tests.** Frames follow the stage: the mean drops when the stage crosses a
well wall; the texture shifts by `Δ / ps` pixels for a stage move `Δ`; a
blob appears where its stage position says; and the geometry is checked
against `useq`'s own well positions, not against the sample's arithmetic.

### The demo-sample stand (`smc/testing/sample_stand.py`, #260)

The synthetic sample above is reached only through the fixture, so the
plate tools could not be seen working on images outside `pytest`. A
profile with a `[sample]` table (`profiles/demo-sample.toml`) is the demo
stand whose camera images that sample: `smc run <tool> -p demo-sample`,
`smc ui plate -p demo-sample` and `Microscope.open("demo-sample")` in a
notebook all get the same stand, because the facade builds it from the
profile, as it builds every other capability.

**Measured 2026-10-29** (pymmcore-plus 0.18.1, useq-schema 0.9.2, numpy
2.5.3, scikit-image 0.26.0, pydantic 2.13.5, Python 3.13.0), on throwaway
prototypes that are not committed:
- The demo opens with `Nikon 10X S Fluor` in place and the stage at
  (0, 0); its camera reports **1.0 µm per pixel** (MMCore's `Res10x`,
  which wins over the profile's 0.65, §6), 512 × 512, 10 ms. Every device
  comes from the `DemoCamera` library except `LED Shutter` (`Utilities`).
- With the 96-well plate centred on the stage origin, A1 is at
  (−49 500, 31 500) µm (384-well: (−51 750, 33 750)); a frame at the
  origin is plastic (mean 800), one at A1 is well (mean 3000).
- Rendering costs 6, 12 and 21 ms per 512 × 512 frame with 5 000, 20 000
  and 40 000 blobs; a snap through the wrapper below, with 4 967 blobs,
  18 ms.
- On the demo with the wrapper below and a 96-well `[sample]` at its
  defaults, `plate-registration` → `scan-plan` (`B2,B11`, `coverage=0.4`,
  72 fields) → `scan` (18 s) → `cells` with the blob detector of m3 §9.1
  (0.6 s) → `density` → `route` → `report` all end `done`; the cells
  found grow with the column as `scatter_cells` makes them (B2: 7, B11:
  16 in the middle 40 %). `plate-finding`
  at its defaults (centred on the stage, 1 120 survey points) took 407 s
  and put A1 at (−49 465, 31 723) µm, turned −0.32°, for the sample's
  (−49 500, 31 500) and 0°; `scan` of B2 at `coverage=0.4` then took 5 s.
- The trained model of m3 §9.1 does **not** see the sample's cells: on
  frames of 7 single and 7 paired Gaussian spots (radius 4, 6 and 10 µm,
  bright or dark, at 0.1625 and 0.65 µm per pixel) it returns at most 2
  `single` at a score of 0.5, the rest `debris` or nothing (torch 2.13,
  torchvision 0.28). Hence the blob detector.

```python
# smc/hardware/profile.py (the profile cannot import smc.testing)
MAX_SAMPLE_CELLS = 50_000  # cells_per_well x wells; about 50 ms per frame at the bound


class SampleSection(_Section):
    plate: str = "96-well"  # a useq name ending in "-well"
    # None: the plate centred on the stage origin
    a1_center_xy_um: tuple[float, float] | None = None
    rotation_deg: float = 0.0  # [-45, 45], the plate's, as PlateSample
    camera_rotation_deg: float = 0.0  # [-180, 180]
    mirrored: bool = False
    cells_per_well: int = 40  # [0, 500]; the mean over the columns
    doublet_fraction: float = 0.3  # [0, 1]
    cell_radius_um: float = 5.0  # (0, 50]
    seed: int = 0  # >= 0
    # dark discs of embryo size, drawn from seed + 1 (timelapse §4.4 D50, #1068)
    embryos_per_well: int = 0  # [0, 10]
    embryo_radius_um: float = 350.0  # (0, 1000]
    embryo_intensity: float = -2500.0
    # turret label -> [x, y] µm: under it a feature is centred at its position
    # plus this; empty: no objective is offset (m3 §20.8, #380)
    objective_shift_um: dict[str, tuple[float, float]] = Field(default_factory=dict)


# smc/testing/sample_stand.py
CELL_INTENSITY = 3000.0  # counts above the level at REFERENCE_EXPOSURE_MS
CELL_REACH = 0.85  # a cell's centre lies within this fraction of the well's half-size
# a doublet's two spots lie this many radii either side of its centre
DOUBLET_OFFSET = 0.8


def centred_a1_um(plate: str) -> tuple[float, float]: ...
def scatter_cells(section: SampleSection) -> tuple[Blob, ...]: ...
def scatter_embryos(
    section: SampleSection, *, mirrored: bool = False
) -> tuple[Blob, ...]: ...
def sample_of(section: SampleSection) -> PlateSample: ...
def sample_lines(section: SampleSection) -> tuple[str, ...]: ...


class StandSampleCamera:  # implements Camera
    def __init__(
        self,
        microscope: Microscope,
        sample: PlateSample,
        inner: Camera,
        *,
        camera_rotation_deg: float = 0.0,
        mirrored: bool = False,
        objective_shift_um: Mapping[str, tuple[float, float]] | None = None,
    ) -> None: ...


def install_sample(
    microscope: Microscope, section: SampleSection
) -> StandSampleCamera: ...
```

**The profile.** `[sample]` is optional (`Profile.sample is None` on every
stand but this one; `Profile.demo()` and `profiles/demo.toml` do not
change). It forbids unknown keys like every section, refuses a boolean
where a number goes (`_no_boolean`) and a number that is not finite or is
out of the bounds above (FM-32), a plate that `useq.WellPlate.from_str`
does not know or whose name does not end in `-well`, and
`cells_per_well × rows × columns > MAX_SAMPLE_CELLS`. A `field_validator`
on `Profile.sample` refuses `[sample]` with a `micromanager.config` other
than `""`: synthetic frames over a real stage would look like a working
stand. It reads the validated `micromanager` from `info.data` (fields are
validated in their order, and one that failed is absent: then the other
error stands alone), so the error is located at `sample`; a root
`model_validator` would print an empty key (measured, pydantic 2.13.5). Each is a
`value_error` whose message says what to change, so `ProfileError` names
the key (`sample.plate`).

**The cells.** `scatter_cells` is deterministic in `seed`
(`numpy.random.default_rng(seed)`, draws in a fixed order). Wells are
visited row by row (A1, A2, …, B1, …) from `useq.WellPlatePlan(plate,
a1_center_xy, rotation).all_well_positions`. A well in column index `c`
(0-based) of `C` holds `round(cells_per_well × (0.5 + c / (C − 1)))`
cells (`cells_per_well` when `C = 1`): from half the mean in the first
column to one and a half times it in the last, so density and route have
something to tell apart, and the mean over the columns is
`cells_per_well`. A cell's centre is uniform over the disc of radius
`CELL_REACH × well_size[0] / 2` (a circular well) or over the square of
half-sides `CELL_REACH × well_size / 2`, turned with the plate (a square
well); it is a doublet with probability `doublet_fraction`, two spots
`DOUBLET_OFFSET × cell_radius_um` either side of the centre along a
uniform angle, else one spot. Every spot is a `Blob(x, y,
cell_radius_um, CELL_INTENSITY)`, so a cell is brighter than the well
around it and lies inside it (`PlateSample.well_at` says which).

**The camera.** `StandSampleCamera` keeps the stand's own camera
(`inner`, the `MMCamera`) and replaces only the pixels: `snap()` calls
`inner.snap()` first, so the halt, the motion guard and the lock of the
`Executor` apply as on any stand (a frame during a move is refused, a dry
run snaps), then reads `inner.pixel_size_um()`, the XY position, Z (0.0
without a Z stage) and `inner.exposure_ms()`, and renders the sample at
the shape of the frame it got, under a lock of its own (the sample's
random generator is not thread-safe). So the objective, the binning and
the exposure the stand has are the ones the frame shows. It raises
`HardwareError`, never `ValueError`, when the facade is gone (held weakly,
FM-92), when the frame is not 2-D, when the pixel size is not finite and
positive (it names the objective and `[camera] pixel_size_um`: a sample
is never rendered at a guessed scale), and when `render` refuses (its
message kept). Above `TEXTURE_TILE_UM` it logs one WARNING per camera:
the texture aliases there (above). Every other method is `inner`'s. A
move by another thread between the snap and the position read is
rendered at the new position: the page and `smc run` run one tool at a
time, and that is the limit of an overlay over a demo device.

**The install.** `Microscope.from_core` (so `open` too) calls
`install_sample(microscope, profile.sample)` when the profile has one,
importing `smc.testing.sample_stand` there, inside the call, so that no
real stand imports it; a failure closes the facade and is raised.
`install_sample` raises `ProfileError` when no device fills the camera
role, or when that device's library is not `DemoCamera` (the profile's
`config = ""` already says so; this is what was loaded), then wraps
`microscope.require(Camera)` with `sample_of(section)` (A1 at
`centred_a1_um(plate)` when `a1_center_xy_um` is `None`), puts it in with
`Microscope.override(Camera, …)` and logs at INFO that the frames are
rendered from a synthetic plate. The fixture `demo_microscope_with_sample`
does not change: a test that needs exact pixel sizes or shapes keeps
`SampleCamera`.

**What the operator sees.** `smc doctor -p demo-sample` prints
`sample_lines(section)` after the role table:

```text
Sample: a synthetic 96-well plate, A1 at (-49500.0, 31500.0) µm, turned 0°; 40 cells per well on average, 30 % of them doublets (seed 0)
  frames are rendered where the stage is, not imaged: one flat plane at z = 0 (Z only blurs), no optics
  pixel sizes up to 4 µm (the texture aliases above); the cells are bright round spots: run cells with detector=blobs
```

The run document records the profile's name (`demo-sample`) on every
stage, so a result made on it says so.

**Tests.** The section's bounds, the config refusal and the plate check
(unit); `scatter_cells`: the count per column, every spot inside its well
(`well_at`), the same seed giving the same spots; `StandSampleCamera` on
`fake_microscope` with an inner stub of a non-square frame (FM-73): the
shape is the inner frame's, a blob east of the centre lies right of it,
and the pixel size of 0 is a `HardwareError`; on the demo: a frame changes
when the stage moves onto a well, a snap is refused while halted (it went
through the `Executor`), and a profile with `[sample]` over a library
other than `DemoCamera` is refused and leaves no core loaded; through the
CLI, `smc snap -p <demo-sample.toml>` writes a plastic frame where
`-p demo` writes the demo camera's; `smc doctor` prints the sample lines.

### The replay stand (`smc/testing/replay_stand.py`, #741)

The demo-sample stand images a synthetic plate. A **replay stand** is the
demo stand whose camera serves the frames of recorded runs, at the stage
positions they were taken at, so that the page, `scan`, `cells`, a
selection algorithm or a future acquisition loop runs on real frames with
no microscope. It is the demo-sample stand's pattern with another source
of pixels: a profile with a `[replay]` table, installed by
`Microscope.from_core`, over the demo configuration only, reached by
`smc ui plate -p replay-<set>`, `smc run <tool> -p …` and a notebook alike.
Nothing outside `smc.hardware` and `smc.testing` learns that the stand is
a replay: the run document records the profile's name on every stage, and
`smc doctor` says what the frames are. `smc.ui` reads no `[replay]` (it
reads `[sample]` for the known references of §8.2 of m5; a replay has
none, so the page asks for captures as on a stand).

**Measured 2026-12-03** (pymmcore-plus 0.18.1, numpy 2.5.3, tifffile
2026.9.20, pydantic 2.13.5, Python 3.13.0), on throwaway scripts that are
not committed, over the demo configuration and session 7's plate 1
(`local/scans/2026-12-01`, not in git):
- The demo's XY stage reaches the recording's coordinates: (−31 132.4,
  11 439.1) reads back (−31 132.395, 11 439.105) and (−36 727.4,
  −17 837.5) reads (−36 727.395, −17 837.505). A move of 37 mm from the
  origin exceeds MMCore's 5 s default (`Velocity` 10): the profile's
  `device_timeout_ms = 60000`, as on demo-sample.
- The demo's Z stage (`DStage`) refuses every position beyond **±300 µm**
  (bisected: 299.998), with no property to widen it. The recording's Z is
  4 196 to 4 204 µm at 10× and 4 221.2 to 4 221.4 µm at 40×.
- The demo turret (`Objective`, `DObjective`) has 6 positions and opens at
  state 1. `defineStateLabel` relabels a position; a label already held
  by another position **corrupts the map** (`getStateLabels` then raises
  "Cannot get position label at index 1"), so every position is first
  given a temporary label and then its own. After a relabel the label of
  the current state reads back at once; the demo's pixel-size presets are
  bound to its labels (`Res10x` to `Nikon 10X S Fluor`), so under any other
  label `getPixelSizeUm()` reads 0.0.
- Session 7's two scans: 10× (`run-10x.json`, `2-Plan Fluor 10x`, 218
  frames of B5 and C5, 1.1255 µm per pixel, 1 412 × 1 412, the camera
  turned 178.46°) and 40× (`run.json`, `3-Plan Apo LmbdD0.25 40x`, 169
  frames of C5, 0.2776 µm per pixel). The 10× grid covers each well to
  ±8 128 µm along the axes, the well's radius being 7 830 µm. A frame's
  recorded position (the readback) lies **0.10 µm** from its plan's target
  at the median, **0.33 µm** at most (both scans); the nearest two frames
  of a scan are 1 466 µm (10×) and 362 µm (40×) apart.
- A recorded frame reads in 1.9 ms (4 MB, uint16) and four are composed by
  slicing in 6 ms; the synthetic sample's FFT blur (`_gaussian_blur`) on a
  1 412 × 1 412 frame padded by 4σ (reflect) takes 35 to 71 ms for σ from 1
  to 32 px. The demo camera's own snap takes 12 ms.

```python
# smc/hardware/profile.py (the profile cannot import smc.testing)
class ReplaySection(_Section):
    # Run documents whose `scan` frames are replayed, as typed; a relative
    # one follows the profile file (Profile.replay_runs()). At least one.
    runs: tuple[str, ...]
    # (0, 100]: a position this close to a recorded frame's gets it as recorded
    match_um: float = 1.0
    z_origin_um: float | None = None  # finite, |v| <= 1e6; None: the median recorded Z
    # [0, 1000]: this close to a frame's recorded Z, the frame is served sharp
    z_tolerance_um: float = 10.0


class Profile:
    sample: SampleSection | None = None
    replay: ReplaySection | None = None  # after `sample`: its validator reads it

    # One rule for every path in the profile (_resolve_entry).
    def replay_runs(self) -> tuple[Path, ...]: ...


# smc/testing/replay_stand.py
@dataclass(frozen=True, slots=True)
class ReplayFrame:
    run: str  # the run document as [replay] names it, never resolved (FM-50)
    scan: Scan  # smc.data's: Scan.image(frame) reads and checks the file
    frame: ScanFrame


@dataclass(frozen=True, slots=True)
class ReplayObjective:
    objective: str
    pixel_size_um: float
    matrix_um_per_px: Matrix2
    image_shape_px: tuple[int, int]
    wells: tuple[str, ...]  # in the order first recorded
    frames: tuple[ReplayFrame, ...]  # in `runs` order, then each scan's order


@dataclass(frozen=True, slots=True)
class ReplaySet:
    runs: tuple[str, ...]  # as typed
    objectives: Mapping[str, ReplayObjective]  # in the order first recorded
    match_um: float
    # The section's, or the median recorded Z (0.0 when no frame has one).
    z_origin_um: float
    z_tolerance_um: float


# A frame the recording does not cover; the camera raises HardwareError from it.
class ReplayGap(Exception): ...


# A ProfileError on every refusal, naming the run as typed.
def load_replay_set(profile: Profile) -> ReplaySet: ...
# Pure: the frame at (x_um, y_um), and the nearest recorded frame.
def compose(
    objective: ReplayObjective,
    x_um: float,
    y_um: float,
    *,
    match_um: float,
    read: Callable[[ReplayFrame], npt.NDArray[Any]],
) -> tuple[npt.NDArray[Any], ReplayFrame]: ...
def label_turret(core: CMMCorePlus, objectives: Sequence[str]) -> None: ...
def replay_lines(replay: ReplaySet) -> tuple[str, ...]: ...


class ReplayCamera:  # implements Camera
    replay: ReplaySet

    def __init__(
        self, microscope: Microscope, replay: ReplaySet, inner: Camera
    ) -> None: ...


def install_replay(microscope: Microscope, replay: ReplaySet) -> ReplayCamera: ...
```

**Where it lives (question 1).** In `smc.testing`, as the demo-sample
stand, not as a backend: everything a replay needs but the pixels (the
stages, the turret, the guards, the lock, the halt, dry run) is the demo
configuration's, and the backends are for hardware (ADR-0002, ADR-0007).
The profile reaches it: `[replay]` is optional, refused with a
`micromanager.config` other than `""` (recorded frames over a real stage
would look like a working stand) and refused with a `[sample]` (both
replace the camera's pixels), each a `field_validator` on `Profile.replay`
located at `replay`, as `_sample_only_on_the_demo` is. Its numbers refuse a
boolean (`_no_boolean`) and a value that is not finite or is out of the
bounds above (FM-32). The paths are checked when the stand opens, not when
the profile loads: a replay profile in `profiles/` loads (and is listed)
on a machine that does not hold the recording. `_resolve_entry` takes the
full dotted key for its messages (`micromanager.config`,
`replay.runs[1]`).

**The set (question 6).** A replay set is the `scan` records of the run
documents `runs` names, read with `smc.data.load_scan` as they were written
and where they lie: never copied, converted or committed (`local/`, the lab
share). `load_scan`'s refusals stand (a scan not `done`, stale, a dry run,
an unreadable document) and become `ProfileError`s that name the run as
typed. The frames are grouped by the scan's `objective`; a scan whose
objective is `None` is refused (its frames could not be told apart from
another objective's). Two scans of one objective must have the same
`image_shape_px` and matrices whose entries differ by at most 1e-3 times
the largest entry; otherwise they are two cameras and the set is refused,
naming both runs. Only the scans' frames are replayed: the frames of
`plate-walls`, `camera-calibration`, the wall walks and the cell-focus
sweeps are not. A test gets a small set by recording one: a
`plate-registration`, `scan-plan` and `scan` on the demo-sample stand into
a temporary folder (the fixture `replay_set`), which is also the case where
a replayed chain must give back the recorded frames exactly.

**The turret.** `label_turret` runs in `from_core` **before** the facade
resolves its roles, as the demo condenser loads (m2 §14.7): on the
`DemoCamera` device labelled `Objective` it gives every position a
temporary label `replay-<p>`, then the position in place (the demo opens at
1) the first objective of the set, the next positions the next objectives
in order (wrapping past the last position), and every position left
`Empty-<p>`. More objectives than positions, or no such device, is a
`ProfileError`. It sets labels and moves nothing, so it runs in a dry run
too. The objective in place at open is therefore the first one recorded,
and a turn to another recorded objective serves that objective's frames.
The profile's `[camera] pixel_size_um` may name the recorded objectives;
an entry that differs from the recording's pixel size by more than 0.1 %
is refused at open (the turret's `pixel_size_um(label)` and the camera's
would disagree); an absent one is unknown (0.0), as on any stand.

**What a position returns (question 2).** `compose` takes the frames of
the objective in place, nearest first by the distance from their recorded
position to the request (ties: the earlier in `frames`). A frame within
`match_um` is returned whole, as recorded, and nothing else is read: the
default 1.0 µm is three times the largest readback-to-target distance
measured (0.33 µm) and far below the nearest two frames (362 µm), so a
replayed scan of the recorded fields gets the recorded pixels. Otherwise
the frame is cut from the recorded ones: since all of them come from one
camera with one matrix, a frame at `p` is a frame at `q` translated by
`pixel_of_stage`'s `M⁻¹ (p − q)` pixels, rounded to whole pixels, so no
pixel is interpolated or invented; each pixel comes from the nearest frame
that has it (painted nearest first). The placement error is at most half a
pixel. **A frame with any pixel that no recorded frame covers is refused**
(`ReplayGap`, then `HardwareError` at the snap) with the position, the
objective, the share covered and the wells the set holds at that
objective: half a recorded frame next to an invented fill would show an
edge that is not on the plate, and a tool would read it (a wall finder
does). So a live view, a calibration or a wall walk works where the
recording covers its frames whole, and is refused elsewhere: a replay is a
map of what was recorded, not a plate.

**Z and focus (question 3).** One plane per field is recorded. The demo's
Z reaches ±300 µm only, so the replay's Z is the recording's minus
`z_origin_um` (default: the median recorded Z, so the stand opens in
focus), and the results record the demo's Z; `smc doctor` says so. A frame
is served sharp within `z_tolerance_um` of its recorded Z (default 10 µm,
which covers the 8 µm spread of session 7's 10× Z, so every recorded
frame is served unchanged at the open's Z); beyond it, it is blurred by the
synthetic sample's rule on the excess, σ = min((|Δz| − tolerance) / 10,
`MAX_BLUR_PX`) pixels, labelled *assumed* in the doctor's lines. The blur
uses the nearest frame's Z for the whole composed frame, pads by 4σ with
reflection, and rounds and clips back to the recorded dtype. A frame with
no recorded Z is never blurred: its Z is unknown, not guessed. A focus
sweep on a replay therefore finds the recorded plane, within the
tolerance, and nothing sharper: no Z-stack is recorded today.
`smc.testing.synthetic` exposes its blur as `gaussian_blur` for this.

**The camera.** `ReplayCamera` keeps the demo camera (`inner`) as
`StandSampleCamera` does: `snap()` calls `inner.snap()` first, so the halt,
the motion guard, the lock and dry run apply as on any stand, then reads
the turret's label, the XY position and Z, and returns `compose` at that
position, blurred when the Z says so. Held weakly (FM-92). Under an
objective the set does not hold, `snap()` raises `HardwareError` naming the
objectives it holds, and `image_shape()` and `pixel_size_um()` are
`inner`'s; under one it holds, they are the recording's (`image_shape_px`,
`pixel_size_um`): a frame and its shape never disagree (FM-73), and the
pixel size is the stand's own, not the demo's. A file that cannot be read
(`DatasetError`) is a `HardwareError` naming the frame and the run.
`exposure_ms`, `set_exposure_ms` and `bit_depth` are `inner`'s: the
exposure, the binning and the time do not change the frames.
`install_replay` refuses, as `install_sample`, a camera that is not
`DemoCamera`'s, puts the camera in with `Microscope.override(Camera, …)`
and logs at INFO that the frames are replayed from the set's runs.
`from_core` loads the set, labels the turret, builds the facade and
installs the camera; any failure closes the core (before the facade
exists) or the facade (after), keeps the refusal (FM-49) and raises it.

**Time and faithfulness (questions 4 and 5).** Not in this build: a
replayed time lapse, a decision rule run on the past and compared with what
was acquired, and the stand's timings (a move and a snap take the demo's
time; `timing`'s records are not replayed). They need a recorded time
lapse, which smc's own acquisition loop (#556) will write; they are #757.
`/ui-check` on a replay set is #756. What is faithful: every guard and refusal of
the layer (the demo's `Executor`), the recorded pixels at the recorded
positions, the recorded pixel size, shape and camera matrix, and the
refusals of the recording itself (a frame not covered, a file not read).
What is deliberately not: the exposure, the binning, the light, the
condenser, the autofocus (the demo's, which measures nothing), and any
optics between two recorded planes.

**What the operator sees.** `smc doctor -p <replay profile>` prints
`replay_lines(replay)` after the role table, ASCII but `µ` (FM-20), never
as markup (FM-36), the runs as typed (FM-50):

```text
Replay: 387 recorded frames from local/scans/2026-12-01/run-10x.json, local/scans/2026-12-01/run.json
  '2-Plan Fluor 10x': 218 frames of B5, C5, 1.1255 µm per pixel, 1412 x 1412
  '3-Plan Apo LmbdD0.25 40x': 169 frames of C5, 0.2776 µm per pixel, 1412 x 1412
  frames are recorded, not imaged: within 1 µm of a recorded position the frame is as recorded; elsewhere it is cut from recorded frames in whole pixels, and refused where any pixel was not recorded
  Z is the recording's minus 4204.28 µm; within 10 µm of a frame's Z it is as recorded, beyond it is blurred (assumed); exposure, binning and time do not change the frames
```

**The data and the profiles.** `profiles/replay-2026-12-01.toml` replays
session 7's plate 1 from `../local/scans/2026-12-01/run-10x.json` and
`run.json` (relative to the profile, so only a checkout that holds the
recording opens it; elsewhere the open is refused naming the file). It is
`demo-sample.toml`'s tables without `[sample]`, with `[holder]` copied from
`nikon-ti2.toml` (the recording's stage), `[camera] pixel_size_um` with the
recording's two sizes, and `z_soft_limits_um = [-250.0, 250.0]`.

**Tests.** The section's bounds and refusals (unit); `compose` on frames
built in memory with a non-square shape and a turned, non-symmetric matrix
(FM-73): a recorded position within `match_um` gives that frame
unchanged, a position between two frames gives the right pixels of each
(a known pattern, checked at both sides), a position half covered is a
`ReplayGap` that names the share; `load_replay_set` refuses each case
above; `label_turret` on the demo: the labels, the objective in place, a
set whose first objective has a demo label already; `ReplayCamera` on
the demo through the facade: a snap at every recorded position of the
`replay_set` fixture returns the file's pixels exactly, a snap while halted
is refused (it went through the `Executor`), a snap off the recording is a
`HardwareError`, a Z beyond the tolerance blurs; the `replay` stand in the
contract suite (`tests/contracts/conftest.py`), opened on the fixture's set
with the stage on its centre field; a replayed chain (`plate-registration`
with the recording's references, the same `scan-plan`, `scan`, `cells
detector=blobs`) on the fixture's set finds the recording's counts per
well, on the same frames; `smc doctor` prints the replay lines, and a
profile whose recording is missing is refused at open naming the run as
typed.

### A survey as a source of frames (`smc/testing/replay_survey.py`, #865)

The replay of #741 replays run documents. The Zeiss's first recording of
embryos is not one: Zeiss session 2 (#966) took an 8 × 8 grid of well B4 with
the probe `zeiss_probe.py tile`, which files one TIFF per field and an
`index.json` of the fields, and writes no `scan-plan`, no `scan` and no
calibration. A **survey** is a recording of that kind. Turning one into a run
document would write a scan that no `scan` ran (a plate plan, focus states
and timings made up, a profile name given), which `load_scan` would trust and
every consumer of the document would read as measured. So `[replay]` takes a
survey as it is, as a second kind of source beside `runs`, over the demo
configuration as the runs are. The Zeiss-shaped stand (`demo-zeiss`) is not
its base: `[replay]` stays refused beside a `.cfg`, and the fake's turret
has the 10× and the 40× only (the Zeiss-like demo stand, below); a replay over
it is a decision of its own, not made here.

**Measured 2026-12-11** (Python 3.13.0, numpy 2.5.3, tifffile 2026.9.20,
scipy 1.18.1, scikit-image 0.26.0), on throwaway scripts that are not
committed, over `local/surveys/zeiss-observer7/session2/well1/` (private,
176 MB, not in git) and the existing `compose`, unchanged. The camera, the
shift and the well were measured again on 2026-12-16 (#1040; numpy 2.5.5,
scipy 1.18.1, scikit-image 0.26.0, tifffile 2026.12.12) and replace the
first reading; the items below say which:
- The index is a JSON **list** of 64 records: `file`, `row`, `col`,
  `target_um`, `xy_um`, `z_before_um`, `z_um`, `exposure_ms`, `objective`,
  `move_s`, `field_s`, `mean`. Each file is one 1 200 × 1 200 `uint16` TIFF
  (2 880 000 bytes) whose `ImageDescription` repeats its record. `xy_um` is
  the stage's readback and lies on `target_um` to the nm; the 8 × 8 centres
  run X from −15 683.69 to −1 683.69 (a column is +X) and Y from 11 179.27 to
  −2 820.73 (a row is −Y), 2 000 µm apart; one objective (`Fluar 5x/0.25
  M27`), one Z (6 256.68 µm) and one exposure (20 ms) everywhere.
- A frame as recorded reads in 2 ms; `compose` at the well's centre (four
  frames) takes 8 ms. A position as recorded returns the file's pixels
  exactly.
- **The camera is mirrored** in the layer's convention (m3 §3.1), which the
  session's report did not say. The pair it measured (500 µm along X only)
  gave −241.65 and −242.00 columns, +6.89 and +8.91 rows, so 2.066 µm per
  pixel and "about 1.9°": a size that was **3 % low** (see the next item) and
  an angle that one axis cannot hold. One axis also could not show the
  handedness: that needs the second. The grid's own neighbours give it.
  Refitted 2026-12-16 (#1040; 748 patches of 80 px found again by normalised
  cross correlation after a high pass, in the 45 of the 112 neighbouring
  pairs that gave a match, 528 kept after a trim at 3 median absolute
  deviations): a +X step of 2 000 µm moves the content by **−936 to −941
  columns** and +37 to +43 rows (417 patches), and a −Y step of 2 000 µm by
  **+938 to +942 rows** and +39 to +41 columns (111 patches): the content
  goes *down* as the stage goes towards −Y, where an upright camera sends it
  up. A circle fitted to the wall of the 64 frames (below) through the matrix
  has an rms residual of 10 to 16 µm mirrored and 920 to 980 µm upright. A
  composite of the four frames around a larva shows it continuous across
  their seams.
- In `camera-calibration`'s terms (`fit`, m3 §4.4), the overlaps give `M =
  ((2.1261, −0.0900), (0.0904, 2.1242))` µm per pixel: `pixel_size_um`
  **2.1271**, `rotation_deg` **−177.57**, `mirrored` true (median residual
  1.4 µm, rms 2.3 µm). Zeiss session 3's `camera-calibration` at the stand
  read 2.1271 and −177.48° on a grid sticker (#1036), and `zeiss-observer7`
  types 2.127. The replay types **2.127 and −177.6**, that is `M = ((2.1251,
  −0.0891), (0.0891, 2.1251))`: the camera is turned **+2.4°**, not about
  1.9°. `fit` reads that triple back from the shifts the matrix makes (round
  trip measured on four cases, mirrored or not). Under it a +X step of
  2 000 µm moves the content by (−939, +39) px and a −Y step by (+39, +939)
  px, where the grid's neighbours gave (−936 to −941, +37 to +43) and (+39 to
  +41, +938 to +942). The first typing, 2.066, predicted (−967, +41): 27 px
  (58 µm) too far at every seam between two fields.
- **The shift is rigid at the wall and the bottom, and is not in the middle
  of the well** (#1040; #865 read both as one camera and offered the lens's
  distortion, or the depth of the features, as the cause of the spread). The
  pairs whose overlap holds the wall or the bottom of the well give (−939,
  +40) and (+40, +940) to within a pixel and a half, which one matrix of
  2.127 µm per pixel fits to 2.3 µm rms. A few pairs inside the well (frames
  whose mean is above about 12 000 grey levels) give −948 to −962 columns or
  +965 rows, and so does the 500 µm pair of session 2, in the middle of the
  well: −243 columns where 235 are expected, which is 2.056 µm per pixel on
  80 patches. What those match is not isolated: a larva above the plane of
  the wall, or something that moved between two snaps 0.5 to 1.3 s apart
  (hypotheses, not measured). So the size of session 2 was got on features
  that are not at the plane of the plate, and the matrix needs no distortion
  term for what is at that plane: a composite is right to a pixel and a half
  for what lies at the wall and the bottom, and wrong by up to about 26 px
  (55 µm) for what floats above them. Each frame also has its own
  illumination fall-off, so a composite has steps of brightness at its
  seams.
- **The well**, through the refitted matrix (#1040): a circle fitted to the
  sharp step between the dark outside (100 to 180 counts) and the well's rim,
  on each frame smoothed at 2 px, with a threshold from 250 to 800 counts,
  the boundary pixels within 6 px of a frame's border left out and a robust
  trim of the outliers (the dark objects inside the well), gives the centre
  **(−7 003, 3 282) µm** (−7 001 to −7 005 and 3 281 to 3 286 over the
  thresholds; 8 µm at most when any sector of 60° is left out) and a radius
  of **7 826 µm** (7 812 to 7 833): **the maker's 7 830 µm at the bottom**,
  which #865's 7 470 µm was 5 % short of. The rms residual is 10 to 16 µm
  through the matrix, 25 to 30 µm through session 2's 2.066 and 920 to 980 µm
  through an upright camera, the control that fails. #865's first fit
  (centre (−7 080, 3 336) µm, radius 7 470 µm, rms 265 µm) used a boundary
  that was not kept and does not reproduce; a threshold of 2 000 counts lands
  on the illumination ramp that follows the rim, where the radius reads 7 697
  µm with an rms of 75 µm, and above about 4 000 counts the dark objects
  inside the well are the boundary and there is no circle. The grid covers
  95.6 % of the well's area, but its right edge (X above about −410 µm) and
  its bottom (Y below about −4 100 µm; the well reaches −4 544 µm). A frame
  needs every pixel recorded: of a lattice of 1 800 µm centred on the well,
  the 61 nodes whose field centre lies in the well (counted 2026-12-16 with
  `load_replay_set` and `compose` on the profile's own camera, replacing
  #865's 52 of 69, whose lattice its text does not define), 48 are served
  whole and 13, at the right and the bottom of the well, are refused with a
  `ReplayGap`.

```python
# smc/hardware/profile.py (the profile cannot import smc.testing)
class ReplaySurveySection(_Section):
    # The probe's index.json, as typed: a relative path follows the profile file
    # (Profile.replay_surveys()). A file, never a folder.
    index: str
    well: str  # the label of its frames, as "B4": normalise_well'd, not blank
    # (0, 100] µm per pixel. A survey's frames carry no camera: this is the
    # profile's, and the replay serves it as the camera's.
    pixel_size_um: float
    # [-180, 180]: camera-calibration's convention (the `rotation_deg` of its
    # result and `[sample] camera_rotation_deg`): M = ps * R(rotation) *
    # diag(-1 if mirrored else 1, -1), m3 §3.1.
    camera_rotation_deg: float = 0.0
    mirrored: bool = False
    # Required, one line: when and how the three numbers above were got, an
    # estimate said to be one (as `[holder] measured`).
    measured: str


class ReplaySection(_Section):
    runs: tuple[str, ...] = ()  # was required
    surveys: tuple[ReplaySurveySection, ...] = ()  # [[replay.surveys]]
    # ... match_um, z_origin_um, z_tolerance_um as before
    # A model validator: at least one run or one survey.


class Profile:
    def replay_surveys(self) -> tuple[Path, ...]: ...  # the indexes, `_resolve_entry`'d


# smc/testing/replay_survey.py: the file format, no camera, no profile
@dataclass(frozen=True, slots=True)
class SurveyFrame:
    file: str  # relative to the index's folder, POSIX
    x_um: float  # the readback (`xy_um`), never `target_um`
    y_um: float
    z_um: float | None  # `z_um` (after the move), None when the record has none


@dataclass(frozen=True, slots=True)
class Survey:
    folder: Path
    objective: str
    image_shape_px: tuple[int, int]  # (height, width), from the first file's header
    frames: tuple[SurveyFrame, ...]  # the index's order

    def image(self, frame: SurveyFrame) -> npt.NDArray[Any]: ...


def load_survey(index: Path) -> Survey: ...  # DatasetError, naming the file


# smc/testing/replay_stand.py
@dataclass(frozen=True, slots=True)
class ReplayFrame:  # narrowed: a run's frame and a survey's are the same thing
    run: str  # the source as [replay] names it, never resolved (FM-50)
    well: str
    x_um: float  # the stage's readback
    y_um: float
    z_um: float | None  # None: not recorded, never blurred
    image: Callable[[], npt.NDArray[Any]]  # the pixels; raises DatasetError


@dataclass(frozen=True, slots=True)
class ReplaySurvey:  # what replay_lines says of a survey
    index: str  # as typed
    well: str
    objective: str
    frames: int
    pixel_size_um: float
    camera_rotation_deg: float
    mirrored: bool
    measured: str


class ReplaySet:
    surveys: tuple[ReplaySurvey, ...] = ()  # after the existing fields


def survey_matrix(pixel_size_um: float, rotation_deg: float, mirrored: bool) -> Matrix2:
    """ps * R(rotation) * diag(-1 if mirrored else 1, -1): what camera-calibration's fit reads back as (pixel_size_um, rotation_deg, mirrored)."""
```

**Rules.**

1. **Why a section of the profile and not the frames' own numbers.** A
   survey's frames carry no camera: the index has a position and a file, and
   the pixel size and the camera's turn are what someone measured
   afterwards. They are written in the profile with `measured` (as
   `[holder]`'s), labelled an estimate when they are one, and the replay
   serves them as the camera's: `pixel_size_um()`, the matrix of the
   objective, what `camera-calibration` finds on the replay. `smc doctor`
   says they are typed and not measured from the frames. `[camera]
   pixel_size_um` for the objective, when it has an entry, must be the
   survey's to 0.1 %, as for a run (`_require_pixel_size`).
2. **The index** is read with `encoding="utf-8"` and refused, as a
   `DatasetError` that names the file first, when it cannot be read, is not
   JSON, is not a non-empty list of objects, or when a record has no `file`,
   no `xy_um` of two finite numbers (a position that is not a number never
   gets in, FM-32), a `z_um` that is present and not a finite number, or no
   `objective` (the objective tells frames apart, as for a scan). Every
   record names **one** objective; two are two surveys. Other keys are
   ignored: the probe may add some. A path that is a folder is refused with
   the hint of `load_scan` (name the file).
3. **The files** are the index's folder's: `file` goes through
   `resolve_in_run`, so that a record cannot read a file elsewhere on the PC.
   Every file named must exist **at load**: a folder copied from the stand
   with a file lost is refused, naming the first three missing and how many,
   before a scan reaches a field that is not there (a scan's frames are
   checked when read; a survey is a hand copy). The shape is the first file's
   header (two dimensions, `(height, width)`, read with `tifffile.TiffFile`,
   the retry of `retry_on_permission_error`); a file read later whose shape
   differs is a `DatasetError` naming the frame, which the camera makes a
   `HardwareError` (FM-73).
4. **One camera per objective, whatever the source.** A survey and a run that
   hold the same objective must have one frame shape and a matrix that
   agrees to `_MATRIX_AGREEMENT`, or the set is refused naming both, as two
   runs are. The frames of a survey come after the runs', each in its own
   order; `ReplaySet.runs` lists the runs and then the indexes, as typed.
5. **Nothing else of `compose`'s rules changes.** A position within
   `match_um` of a recorded one gets the file's pixels as recorded; elsewhere
   the frame is cut from the nearest frames in whole pixels and refused where
   any pixel was never recorded; Z only blurs, by the rule of `[replay]`.
   What a survey adds to the limits of §8 is said by `replay_lines` and in
   the profile: the camera is typed, a composite has seams (brightness steps
   and a misfit of a pixel and a half for what lies at the wall and the
   bottom, up to about 26 px for what floats above them, measured above), and
   a field on a recorded position is exact.
6. **The Zeiss's profile** `profiles/replay-zeiss-2026-12-10.toml`: the demo
   devices as `replay-2026-12-01.toml` has them (`config = ""`,
   `z_soft_limits_um = [-250.0, 250.0]`, no `[autofocus]` key, no `[recipe]`:
   the tool of #848 adds what it needs), `[camera] pixel_size_um =
   { "Fluar 5x/0.25 M27" = 2.127 }` and one `[[replay.surveys]]`:
   `index = "../local/surveys/zeiss-observer7/session2/well1/index.json"`,
   `well = "B4"`, `pixel_size_um = 2.127` (the one `zeiss-observer7.toml`
   holds: session 3's calibration at the stand and the refit of the survey's
   own overlaps, 2.1271 both; #865 typed session 2's 2.066, 3 % low, #1040),
   `camera_rotation_deg = -177.6`, `mirrored = true`, and a `measured` that
   says: typed and not read from the frames; the size and the angle are
   session 3's `camera-calibration` at the 5× (2.1271 µm per pixel, −177.48°)
   and the refit on the overlaps of the 64 frames (2.1271, −177.57°, 528
   patches, rms 2.3 µm); the mirror is read from the grid's own neighbours
   along both axes (#865). `[holder]` is **by construction**, as
   `demo-sample`'s: `plate_centre_xy_um = [-16753.0, -6468.0]`, which
   `holder_estimate("greiner-662892-24-well", centre, "not-turned")` turns
   into B4 at (−7 003, 3 282) µm, the well the wall fit found (radius
   7 826 µm); `back` and `right` unset (the Zeiss's sides were not
   recorded), `measured` saying so. A page whose plate is turned 180° names
   the same place C3. The
   recording is private and lives in `local/surveys/zeiss-observer7/
   session2/well1/` of a checkout that holds it, as session 7's does in
   `local/scans/2026-12-01/`; elsewhere the profile loads and is listed, and
   the open is refused naming the index as typed.
7. **What a scan of B4 on this replay gives.** `camera-calibration` run on
   the replay reads the declared matrix back (the frames are composed with
   it, so it cannot disagree). A `scan` whose fields fall on the recorded
   ones gets whole frames; its other fields are composites with seams, and a
   field in the part of the well that was not recorded (the right of the
   well, the bottom strip) fails with the replay's refusal, as a failed field
   of the scan's own record, naming B4 as the well the set holds. The walls
   on the right and at the bottom were not recorded, so a wall registration
   of B4 reads the left and the top only.

**Tests** (FM-289, FM-73: the synthetic survey's numbers are none of the
defaults, its frames are not square, its camera is mirrored and turned). The
section's bounds and refusals, and its absence of `runs`; `load_survey` on a
folder built in a temporary directory (the readback and not the target, the
order, a record with no Z, a missing file named, a path out of the folder, an
index that is not a list or has a position that is not a number, two
objectives, a file cut short, a shape that is not the first's);
`survey_matrix` read back by `camera_calibration.algorithm.fit` for the four
combinations of a rotation's sign and a mirror, from shifts that
`pixel_of_stage` gives; a scene rendered through a mirrored, turned,
non-square camera and composed back at a position that is not on a recorded
one, against the scene rendered there directly, which a camera typed upright
fails; `load_replay_set` on a survey, on a survey and a run of one objective
(one camera, or refused), with a pixel size that disagrees with `[camera]`;
the demo stand on the synthetic survey: every recorded position snaps the
file's pixels, a snap off the survey names the well, a missing index is
refused at open naming it as typed and leaves no core, `camera-calibration`
reads the declared camera, a chain (`camera-calibration`, `plate-registration`,
`scan-plan`, `scan`) serves recorded fields whole and fails the others, a
stopped scan resumes from its checkpoint; `smc doctor` says the camera is
typed; the shipped profile loads without its recording, names the grid, types
the size of `zeiss-observer7` to half a percent, and its holder puts B4 on
(−7 003, 3 282) µm. On a machine that holds the recording, one test (skipped
elsewhere, since the frames are private, and when the copy is partial) lays
the overlaps of four pairs of neighbouring fields on each other through the
profile's camera and asks `measure_shift` for what is left, which must be
under 2 px with a response of 0.6, where session 2's 2.066 and the mirror
flipped must fail; a second one reads the frames for B4's rim at the
holder's centre and radius 7 826 µm (the dark outside under 300 counts 40 µm
out, the rim over 600 counts 40 µm in, on 9 points of 10 at least), where
#865's circle and an upright camera must fail (#1040). What no
test reaches (the owner or the develop session walks it, once, with the
recording): the real grid through the chain and its mosaic.

### The Zeiss-like demo stand (`profiles/demo-zeiss.toml`, #867)

`demo` and `demo-sample` behave like the Ti2-E: an autofocus that engages
and holds (the demo's `DAutoFocus`), one light source. The Zeiss differs
where the tools were written for the Nikon: Definite Focus 2 holds focus one
shot at a time (m4 §11), the Colibri lights one LED chosen by wavelength
(m4 §7.6), and #583 shows tools and the page treating DF2 as PFS. A second
demo stand, shaped like the Zeiss, lets CI prove that a tool runs on both
kinds of stand, not only on the Nikon's.

**The stand is the Zeiss's own Python devices over `FakeMTB`, with the demo
camera** (decided by `/plan 867`, 2026-12-08). Not a new fake autofocus or a
new fake light source in `smc.testing`: the tools then meet
`MMFocusStabilizer`, `MTBDefiniteFocus` and `MTBColibri` as they will meet
them at the Zeiss, and a fake that re-implemented DF2's rules would drift
from them. The camera is the demo's `DCam`, so that `[sample]` renders the
synthetic plate over it as on `demo-sample`.

**Measured 2026-12-08** (pymmcore-plus 0.18.1, Python 3.13.0, macOS), on a
throwaway profile and `.cfg` that are not committed, the fake entered by
hand with `session.use_api_factory`, `[sample]` installed by hand:
- A `.cfg` with `Device,DHub,DemoCamera,DHub`, `Device,Camera,DemoCamera,DCam`,
  `Parent,Camera,DHub` and the ten `#py pyDevice` lines of
  `zeiss-observer7.cfg` opens as a `UniMMCore` in 0.02 s, 12 devices; the
  roles are the Zeiss profile's, the condenser by heuristic.
- `#py Property,Colibri,LED,475nm` after `Property,Core,Initialize,1` leaves
  the Colibri on `475nm` (its default is `None`, which refuses to light,
  m4 §7.6). `Property,Camera,OnCameraCCDXSize,1200` and `...YSize,1200` give
  1200 × 1200 frames; `PixelType` set to `16bit` gives a depth of 16.
- `engage()` raises `AutofocusUnsupportedError`; `learn_reference()`, a Z
  move of −2 µm, then `stabilize_now()` bring Z back from 998 to 1000 µm. In
  dry run, `learn_reference()` returns a reference with `data=""`.
- The fake's focus starts at 1000 µm (m4 §9.1), and the sample's plane is
  z = 0: with the focus axis put at 0, a frame over B4 of a centred 24-well
  plate has a mean of 3000, one at the origin 800. A 1200 × 1200 snap
  through `StandSampleCamera` takes 0.22 s (a 512 × 512 one on
  `demo-sample`, 18 ms).
- `camera-calibration`, `plate-registration` (A1 and D6 given),
  `scan-plan wells=B2 rows=2 columns=2`, `scan`, `cells detector=blobs`,
  `density`, `report`, `goto-well well=B3` and `timing` end `done` in under
  0.4 s each. `plate-finding` at its defaults took 103 s. `timing
  with_autofocus=true` says `refocus 400 ms is assumed: the autofocus was
  off, and the plugin does not switch it on: engaging drives Z`: #583's
  defect, seen on this stand.

```python
# smc/hardware/profile.py (the profile cannot import smc.testing)
#: The fake's focus travel (FakeMTB's MTBFocus axis); smc.testing.fake_mtb imports it.
FAKE_MTB_FOCUS_RANGE_UM = (-14_000.0, 14_000.0)


class FakeMtbSection(_Section):
    #: Where the fake's focus axis starts, in µm; within FAKE_MTB_FOCUS_RANGE_UM.
    focus_um: float = 1000.0
```

```python
# smc/hardware/profile.py, in Profile: declared before ``sample``, which
# ``_sample_only_on_the_demo`` validates against it.
fake_mtb: FakeMtbSection | None = None
```

```python
# smc/testing/fake_mtb.py
class FakeMTB:
    def __init__(self, *, move_s: float = 0.0, focus_um: float = 1000.0) -> None: ...


def fake_mtb_session(section: FakeMtbSection) -> AbstractContextManager[FakeMTB]:
    """A new FakeMTB(focus_um=section.focus_um), served by session.use_api_factory while the block runs."""


def fake_mtb_lines(section: FakeMtbSection) -> tuple[str, ...]:
    """What smc doctor says of the fake: no Zeiss stand is reached, and where the focus starts."""
```

Rules:

1. **The profile.** `[fake_mtb]` is refused with `[micromanager] config = ""`
   (the demo configuration has no Python device to serve), and with
   `[zeiss] mtb_api_dll` or `mtb_runtime_config` set (a profile that names a
   stand's MTB would then show the fake as that stand). `[sample]` with a
   `.cfg` is accepted when `[fake_mtb]` is present, and refused otherwise as
   before; the camera check at install (`require_demo_camera`) is unchanged,
   so a `.cfg` whose camera is not the demo's is still refused at open.
   `[replay]` keeps `config = ""` (a Zeiss replay is #865's, on the demo
   configuration: "A survey as a source of frames", above).
2. **The open.** `Microscope.open` enters `fake_mtb_session(profile.fake_mtb)`
   before `open_core`, since unicore initialises the Python devices, and the
   first one logs in, while the `.cfg` loads. `_hand_over_mtb_settings`
   returns at once for a `[fake_mtb]` profile: it names no DLL, and the
   defaults it would set back would be logged as a refused change of the DLL
   that a failed real login had loaded (#902). The facade keeps the block and
   `close()` exits it after the unload and `detach_callbacks`, in the same
   `finally`, so that a failed unload or a second Ctrl-C still logs the fake
   out (FM-49, FM-179). An
   open that fails exits it once the core is closed. `from_core` never enters
   one: a test that builds a facade on a core it loaded enters
   `use_api_factory` itself, as `zeiss_fake_microscope` does. Each open gets
   a new `FakeMTB`: a Disconnect and a Connect on the page start from the
   fake's start, as the demo's devices do after a reload.
3. **One per process, and never served to a real stand.** The MTB session is
   the process's (m4 §6). A second open of a `[fake_mtb]` stand while one is
   open, or beside a test's `use_api_factory` block or a Zeiss login, is
   refused by `Microscope.open` with a `CoreError` that names the stand that
   holds the session (the profile's name, kept as text in a module variable
   of `microscope.py` beside a weak reference to the block's stack, never the
   facade), before anything is loaded, and the first stand is untouched;
   `use_api_factory`'s own `MTBSessionError` is its cause. (`smc` prints a
   `CoreError` as one line; a bare `MTBSessionError` read "unexpected ... file
   an issue".) A fake whose facade is never closed holds the session as long as
   the facade lives (a facade dropped without `close()` releases it when the
   collector frees its stack, and the holder with it, measured), so
   `Microscope.open` of a profile that names an MTB (`[zeiss] mtb_api_dll` or
   `mtb_runtime_config` set, or a `.cfg` with a `#py pyDevice` line of the
   `smc.hardware.backends.zeiss_mtb` package) while a `[fake_mtb]` stand is
   open is refused the same way, naming it, before `_hand_over_mtb_settings`:
   its Python devices would log in to the fake. A `.cfg` that is missing is
   left to `open_core`'s own message; one that exists and cannot be read at
   that moment is refused too, since `open_core` could read it a moment later.
   A test's own block is not a held stand: it still serves such a profile, as
   `zeiss_fake_microscope` does (#902).
   `use_api_factory`'s exit gives the DLL and runtime state back as it found it
   (m4 §6), so a `[fake_mtb]` stand's close does not erase what a failed real
   login set (FM-315).
4. **`smc doctor -p demo-zeiss`** prints `fake_mtb_lines` after the roles, as
   it prints `sample_lines`, and passes.

**`profiles/demo-zeiss.cfg`** (ASCII, m4 §10): the Zeiss `.cfg`'s ten
`#py pyDevice` lines and its three `#py Property,Core,...` lines, the PVCAM
camera replaced by the demo's three lines above, then `Property,Camera,
OnCameraCCDXSize,1200`, `...YSize,1200`, `Property,Camera,PixelType,16bit` and
`#py Property,Colibri,LED,475nm` (one of `FakeMTB`'s six, the LED
`zeiss_fake_microscope` chooses). A test keeps its `#py pyDevice` lines equal
to `zeiss-observer7.cfg`'s, so the demo follows the stand.
Since #1073 it ends with a `Channel` group, `BF` and `GFP`, in `FakeMTB`'s labels
([timelapse](timelapse.md) §4.10 D93).

**`profiles/demo-zeiss.toml`**: `[roles.assign]`, `[light_source]` and
`[safety]` copied from `zeiss-observer7.toml`, plus demo-sample's
`z_soft_limits_um = [-1000.0, 1000.0]`; `[fake_mtb] focus_um = 0.0` (the
sample's plane); `[camera] pixel_size_um` for `"Fluar 10x/0.50"` = 1.1 and
`"Plan-Apochromat 40x/0.95"` = 0.275, the Prime 95B's 11 µm pixels through
each, labelled assumed until #862 measures them; `[holder]` as
`demo-sample`'s (the plate centred on the origin, by construction); `[recipe]`
`map_objective = "Fluar 10x/0.50"`, `scan_objective =
"Plan-Apochromat 40x/0.95"`; `[sample] plate = "24-well"`, the other keys
`demo-sample`'s; `[suggest.cells] detector=blobs` and a `[suggest.scan-plan]`
whose coverage keeps a well's scan at the 40× to at most 25 fields. Since #1073
a `[suggest.timelapse]` too (timelapse §4.10 D94). The
objective labels are `FakeMTB`'s; the stand's 5× (#882) waits for #862.

**Tests.** The section's refusals and the `[sample]` rule (unit); the open
and close of `demo-zeiss` leave no MTB session (`use_api_factory` enters
again after), a failed open too, and a second open while one is open is
refused with a `CoreError` that names the first, which is untouched; a held
fake is refused to a profile that names an MTB, and forgotten when its stand
closes or its open fails; a failed real login's DLL state survives an open and a
close of the stand; the `demo-zeiss` stand in the contract
suite (`tests/contracts/conftest.py`), beside `zeiss-fake`; every
registered tool run on `demo-sample` and on `demo-zeiss`
(`tests/test_tool_contracts_demo.py`); the recipe's walk on both;
`smc doctor -p demo-zeiss` passes. A tool that fails on `demo-zeiss` because
it assumes an autofocus that engages is marked
`xfail(strict=True, reason="#583: ...")`, so that #583's fix turns it red
until the mark goes.

### The rough demo-sample stand (`profiles/demo-sample-rough.toml`, #1066)

`demo-sample` is kind: Z always lands, every read is fresh, a turn leaves Z
and the offset alone, a stop stops. The Ti2-E does none of that, and the
recipe went from version 5 to version 10 on the kind stand before session 10
(#1049) found one p0 and three p1 at first contact. Each misbehaviour measured
at the Ti2-E already has a knob on `FakeCore`, one test at a time. The
**rough stand** switches every one of them on at once, under the same launcher
as `demo-sample`, so that a person, `/ui-check` and the recipe's walk meet them
together before a visit does (the skeleton of #1054's form A). It models
nothing new: #912's rejection of a faithful simulated Ti2-E (2026-12-09) holds;
the misbehaviours that no knob shows yet are #1070's, the second part below
(D7 to D14): a 40x sharp only near the plane, an offset constant that moves
from plate to plate, a lock that does not come once. The Zeiss's rough stand,
on `demo-zeiss`, is the third part, below (D15 to D22, #1069).

**Decided by `/plan 1066` (2026-12-18):**

- **D1. A profile of its own**, `profiles/demo-sample-rough.toml`: a copy of
  `demo-sample.toml` with its own `[microscope]`, a `[rough]` table and the
  Ti2-E's stop refusal in `[safety]` (D5). `smc ui -p demo-sample-rough`,
  `smc run ... -p demo-sample-rough` and `smc doctor -p demo-sample-rough`
  reach it as they reach `demo-sample`, and `demo-sample.toml` does not
  change. A test keeps the copy equal to `demo-sample.toml` but for those three
  tables (and, by D13, the keys of `[autofocus]` and `[safety]` that the offset
  law needs). Rejected: a table in `demo-sample.toml` switched by a key or an
  environment variable (the kind stand's file and tests would change, and a
  person would edit a file to walk the rough one); an `extends` key (new
  profile machinery for one stand).
- **D2. Over `FakeCore.demo_like()`, not the demo adapters.** The knobs live in
  `FakeCore`'s own read and write paths; a wrapper around a `CMMCorePlus` would
  re-model each of them and drift from the fake the unit tests use. A
  `[rough]` profile's `Microscope.open` builds the core with
  `smc.testing.rough_stand.rough_core` (imported inside the branch, as
  `[sample]`'s and `[fake_mtb]`'s modules are) in place of `open_core`, and
  hands it to `from_core`, which loads the demo condenser and installs the
  sample as on `demo-sample`. `demo_like()` is the demo's copy, kept equal to
  it by `tests/test_fake_core_demo.py`; its moves take no time and its XY has
  no `Velocity` property, so a caller that hurries the demo's stage sets it
  only where the device has it (the rough stand's XY has one since D23, which
  `rough_core` adds and `demo_like()` does not). No adapter is loaded: the stand
  opens where Micro-Manager is not installed.
- **D3. One catalogue, the one place each misbehaviour is named.**
  `smc.testing.rough_stand.NIKON_TI2` is a tuple of `Misbehaviour` entries,
  each with its name, what the stand does, where it was measured (the session
  and the issue) and what of its shape is assumed. `rough_core` starts from
  `demo_like()` with the Nikon quirk off (the demo's own behaviour) and applies
  every entry the profile does not name in `off`.
- **D4. How often, not only what.** Measured on 2026-12-18 (below): with a late
  Z read and a stale one both owed after **every** Z move, each move reads
  wrong twice and `well-planes` loses all 31 planes of its sweep, which no
  session ever saw; at the stand they were 1 move in 8 and 1 in 504. So
  `make_landings_off` and `make_positions_stale` gain `every`: only every
  `every`-th set of the device, counted from the call, owes the misbehaviour.
  It is a shape of the existing knobs, not a new behaviour.
- **D5. The profile declares what the Ti2-E's profile declares** for a
  misbehaviour it switches on: `stop_refused_by = ["xy_stage", "focus"]`,
  `max_segment_um = 5000.0` and `max_z_segment_um = 100.0`, as
  `nikon-ti2.toml` has them (its `autofocus_offset` is left out: the demo has
  no such role). Nothing else of the Ti2-E's profile is copied but what D13
  adds for the offset law: the rough stand is `demo-sample` that misbehaves,
  not a second Ti2-E profile.
- **D6. `[rough] off`** names entries left off, for a walk that isolates one
  misbehaviour or a rehearsal that needs one gone; the shipped profile leaves
  it empty.

**Decided by `/plan 1070` (2026-12-21), the second part** (what #1066's plan left
to it: the three behaviours that no knob showed, measured below; each is a knob
that a test switches on alone and an entry that `[rough] off` names, D7):

- **D7. Three entries more**, appended to the catalogue in this order, eleven in
  all: `forty-sharp-near-plane`, `offset-constant-per-plate`,
  `lock-refused-once` (the table below). Their knobs are D9, D11 and D12; none
  changes what the first eight do.
- **D8. The demo's scale is the base, not an entry.** `FakeCore.demo_like()`
  reads **1.0 µm per pixel at every position of the turret** (measured below):
  the rough stand's 40x frame was rendered at the 10x's scale, where the demo
  reads 0.25 at the 40x, 1.0 at the 10x, 0.5 at the 20x and 0.0 (no
  calibration) at the other three. `rough_core` makes the camera follow the
  turret as the demo does, through `FakeCore.make_pixel_size_follow(device,
  sizes)`, for every stand, and `[rough] off` cannot name it: it is the demo's
  own behaviour, which D2 said `demo_like()` already kept (it kept the devices,
  not the pixel size). `demo_like()` itself is not changed: tests that read its
  1.0 would break.
- **D9. A depth of field per objective, in `[sample]`.** `depth_of_field_um`:
  turret label → µm, each finite, above 0 and at most 1000, a boolean refused
  (FM-32); empty by default. A frame under a named objective is blurred by
  `|z − plane| / (depth / SHARP_BLUR_PX)` pixels with `SHARP_BLUR_PX = 2.0`, capped
  at `MAX_BLUR_PX`: at the stated distance the blur is 2 px, and `plane` is the
  well's (`well_plane_um`, 0 when none). An objective with no entry keeps today's
  10 µm per pixel, so `demo-sample` and every other table are unchanged.
  `PlateSample.render` gains `um_per_blur_px: float = 10.0` (today's
  `|z| / 10`, to the bit at the default); `StandSampleCamera` gains
  `depth_of_field_um` and reads the turret for it as it does for
  `objective_shift_um`, and only when the table is not empty; `sample_lines`
  gets a line. The 40x's value is **3.0 µm, chosen**: its depth was never
  measured. Rejected: a blur in µm scaled by the pixel size (a second formula
  for a pixel size that is the objective's own), and a blur that depends on the
  objective's name in code.
- **D10. The entries reach `[sample]` through the catalogue.** `Misbehaviour`
  gains `sample: Mapping[str, object]` (the `[sample]` keys it sets, empty for
  the others) and `apply` takes `(core, section)`. `rough_profile(profile) ->
  Profile` returns the profile with the `sample` keys of every entry not in `off`
  merged into its `[sample]` and validated as the table is (a table key is
  merged per entry of the table, an objective at a time, and the catalogue's
  value wins over the file's for the same objective: `[rough]` says what the
  stand does). `Microscope.open`
  calls it once for a `[rough]` profile, after `rough_core` and before
  `from_core`, so that `Microscope.profile.sample` is the sample the stand has;
  a caller that hands `from_core` a core of its own gets the profile's `[sample]`
  as written (as D2). The shipped TOML does **not** carry `depth_of_field_um`: a
  key in the file could not be switched off by `[rough] off`.
- **D11. A lock that follows the law, moved by the plate.**
  `FakeCore.make_autofocus_follow_a_law(intercept_um, um_per_unit, *, shift_um=0.0)`
  sets `autofocus_target_um`: locked, Z reads `intercept + shift + um_per_unit ×
  offset` (the AutoFocus slot's own offset). `rough_core` gives it the Ti2-E's
  law of the 10x (m2 §12.14: 3020.3 µm and 0.1575 µm per unit) **moved into the
  demo's Z by −4200 µm**, the Ti2-E's cells lying at 4126 to 4260 µm on the
  plates of #1047 and the demo's at 0: `LAW_INTERCEPT_UM = -1179.7`,
  `LAW_UM_PER_UNIT = 0.1575`. The profile declares the same law as the *kept*
  one (D13), and a test pins the two equal. The plate's shift is the catalogue's
  `PLATES["nikon-ti2"]`: plate 1 is 2026-12-15, C3, −66.0 µm; plate 2 is
  2026-12-10, B3, +57.0 µm (the two extremes of #1047's four reads). `[rough]
  plate: int = 1` (at least 1) says which is on the stage; one above the
  catalogue's is refused at open, listing them. The plate is per open, never per
  run: the layer keeps a constant "this plate and this opening of the stand at
  most" (#1047), and two plates are two opens.
- **D12. A lock refused once.** `FakeCore.refuse_locks(times)`: the next `times`
  switch-ons of the autofocus from off never read locked, as with no reference
  in range, and the one after reads as ever; `times` is a whole number, not a
  boolean, and 0 is the default. The count is of switch-ons from off, not of
  calls, and a switch-off ends the refused one. `engage()` then ends False after
  `[autofocus] lock_timeout_s` with the autofocus off and Z where it was
  (measured below); the entry is `refuse_locks(1)`.
- **D13. The profile declares the Ti2-E's autofocus keys that the law needs**
  (beyond D5; each with `nikon-ti2.toml`'s own comment, or "chosen" where the
  stand's is not copied): in `[safety]`, `max_autofocus_offset_jog = 50.0`,
  `autofocus_offset_soft_limits = [0.0, 20000.0]`, `max_engage_excursion_um =
  50.0`, `first_lock_max_rise_um = 5.0` and `z_away_from_sample = "decreasing"`;
  in `[autofocus]`, `offset_unit = "PFS offset units"`, `engage_drives_z_to_offset
  = true`, `lock_timeout_s = 2.0` (**chosen**: a refusal costs 2 s in a walk; the
  Ti2-E's is the 5 s default, assumed), `[autofocus.offset_per_um]` `"Nikon 10X S
  Fluor" = 5.9` (the Ti2-E's, the smallest measured), and the kept law
  `[autofocus.offset_law."Nikon 10X S Fluor"]`: `intercept_um = -1179.7`,
  `um_per_unit = 0.1575`, `z_range_um = [-1181.2, 59.7]` (the Ti2-E's range,
  moved), `below_um = 10.0`, `probe_below_um = 80.0`, and a `measured` that says
  where it comes from. `z_soft_limits_um` stays `demo-sample`'s: the seed's plane
  lies inside it (measured below). With these the layer seeds the first lock and
  makes the two locks of m2 §12.14.4 as at the stand; without them the offset
  law would be a knob that nothing reads. Nothing else of the Ti2-E's profile is
  copied (D5). The equality test of D1 lists each key that differs from
  `demo-sample.toml`, not the tables.
- **D14. The rough walks' operator does what a person does, in the page's own
  calls.** After a refused lock it presses *Lock the autofocus* again; the
  question of B3's plane is read as a sentence whose `dz` is a number (the sweep
  finds the plane within its 2 µm step, where the kind stand's is exactly `+0.0`);
  at the 40x's question it focuses, by the Z buttons, onto the first well's plane
  (the profile's `well_plane_um`, 0 when none) before it answers, reading Z until
  two reads agree so that an owed late read is spent first. A walk with no such
  focus stops at `calibrate-scan` in the recipe's own words (measured below), and
  the next click after the focus goes on: both are tests. The `[demo-sample]`
  walks do none of it and assert what they asserted.

**Decided by `/plan 1156` (2026-12-24)**, what the walks of the rough stands left
(D24, the Zeiss's, is in the third part):

- **D23. The rough Ti2-E stand's XY takes time to travel.**
  `FakeCore.make_xy_travel(label, *, velocity_mm_s=10.0, clock=time.monotonic)`,
  off on every `FakeCore` until asked: `demo_like()` moves at once, as before. It
  gives the XY stage the demo's `Velocity` property (mm/s, writable, read at each
  move, at least 0.1 as the demo holds it). A `setXYPosition` then goes in a
  straight line from where the stage reads: position reads and snaps see the point
  on the line, `deviceBusy` is true until it arrives, a new set starts from where
  it reads, and `stop()` holds it there; a label in `stop_refused` raises and goes
  on to its target, as the Ti2-E does. `rough_core` switches it on for every rough
  Ti2-E stand, as D8's pixel size: the demo's own XY, not a catalogue entry, so
  `[rough] off` cannot name it, and a caller that hurries the demo's stage hurries
  this one through the same property. The speed is the demo's 10 mm/s, **chosen**:
  the Ti2-E's `Speed` was set to 25 (docs/hardware/nikon-ti2.md), and what the
  walk needs is a scan long enough to be stopped, at the speed the walk was written
  on. The tool's focus screen shows no Z, so the browser walk presses *Z +1*
  `below_um` times (D13: 10) at the 40x's question, where D14's walk reads Z.
  **Measured 2026-12-24** (pymmcore-plus 0.19.0, Python 3.13.0, macOS): the demo's
  `Velocity` reads 10.0000; a 30 000 µm move read 10 051 µm at 1.01 s, `stop()`
  held it there, not busy; a diagonal read a straight line at 10 mm/s; a set of 0
  or -1 read back 0.1000. With a throwaway prototype `/ui-check` on
  `demo-sample-rough` reached 42 of its 43 states (33 before): the STOP caught the
  map's scan in a move (`MotionStoppedError`, the refused stop), *Resume* scanned
  on, and ten presses took Z from -10.11 to -0.11 before the camera check.

**Measured 2026-12-18** (pymmcore-plus 0.19.0, Python 3.13.0, macOS), by
`/plan 1066`, with `tests/test_recipe_demo.py`'s `_open` replaced by a
`Microscope.from_core(FakeCore.demo_like(), ...)` of `demo-sample.toml`:

- The recipe's walk (`test_the_recipe_runs_from_connect_to_the_nis_file_with_five_answers`,
  every assertion) passes over `FakeCore.demo_like()` in 4-5 s; over the demo
  adapters it takes 22.8 s. The walk makes 32 Z moves, 132 XY moves (243 with
  the segments of D5), 5 turns and 161 snaps, and writes no device property.
- Each knob alone, on every move: the walk passes, but for a landing two reads
  off on every Z move, where `well-planes` ends with "only 0 of 31 planes of
  the sweep landed on their target, fewer than 9". The late and the stale Z
  read together on every move end the same way.
- With the catalogue below (the late read every 8th Z move, the stale one every
  31st, emulated by a subclass) and D5's declarations, the walk and six other
  walks of the module (the stop in the map's scan and its resume, the map's
  copy refused and scanned again, the missing kept calibration, the dry run,
  the operator who did not lock, the shift and a stop in it) pass. Today's
  recipe, after the fixes of #1044, #1045 and #1046, breaks nowhere on the
  misbehaviours that have a fake.

**Measured 2026-12-21** (the same versions), by `/plan 1070`, with throwaway
monkeypatches of the three behaviours on `demo-sample-rough` (nothing
committed):

- **The camera has no scale of its own.** The demo reads 0.25 µm per pixel at
  the 40x, 1.0 at the 10x, 0.5 at the 20x and 0.0 at the three positions with no
  calibration; `FakeCore.demo_like()` reads 1.0 at all six. So the rough stand's
  40x frame is the 10x's field at the 10x's scale, and a blur there does the
  same to both: D8.
- **The 40x is sharp wherever the stage is today.** The Brenner score of a
  frame at B2 for a Z distance of 0, 5, 10, 20 and 50 µm from the plane falls
  0.00026, 0.00021, 0.00015, 0.00010, 0.00009 under the 10x, and 0.00013,
  0.00012, 0.00011, 0.00010, 0.00009 under the 40x at 0.25 µm per pixel (the
  blur is a fixed `|z| / 10` pixels, a quarter of the field's span under the
  40x).
- **A blur of 2 px at 3 µm** (D9) lets the walk's `calibrate-scan` read its
  field with the plane 1.5, 3 and 4.5 µm from Z, and refuses it at 6 µm ("the
  check could not read this field (its peaks stand 1.2 and 1.5 times the next,
  1.5 asked)"); a measuring `camera-calibration` at 0.25 µm per pixel passes at
  5.3 px of blur and fails at 6.7. The 3 µm is a value the walk survives when the
  operator focuses (D14), not a measure of the 40x.
- **The first lock on the rough core**, with the Ti2-E's 10x law moved into the
  demo's Z (D11, D13) and `autofocus_target_um` reading it: with the plate at
  −66 µm the probe lock reads Z −146.04 µm (constant −1245.70), the second lock
  offset 7845 and Z −10.11; at +57 µm, Z −23.04 (constant −1122.70), offset 7064,
  Z −10.12. Both end about `below_um` (10 µm) under the focus, as the layer's two
  locks at the Ti2-E do.
- **A lock refused once**: `engage()` ends False after `lock_timeout_s`, the
  autofocus is off and Z has not moved; the page says "autofocus engage:
  autofocus did not lock; it is off", *go on* is then refused with "the
  autofocus does not read locked: lock the autofocus on the cells in B2 at
  Nikon 10X S Fluor, then go on; smc locks it again only where you locked it",
  and the second press says "autofocus engage: autofocus locked".
- **The walk with all eleven on, on both plates**, passes in 8.8 s with every
  assertion of the end-to-end test, once its operator (a) locks again after the
  refusal, (b) reads the well-plane sentence by pattern (the sweep finds
  `+9.4` and `+9.7` µm where the kind stand's is `+0.0`), and (c) at the 40x's
  question jogs Z onto the plane by the page's `jog_z` (Z −10.1 to 0, the
  autofocus off after the turn, offset 17794). Without (c) the recipe stops at
  `calibrate-scan`: "Camera calibration failed: ... the check could not read
  this field (its peaks stand 1.0 and 1.1 times the next, 1.5 asked) ... then
  press Try again", and after the jog *Try again* goes on to the choice and
  done. The jog is the 35th Z set of the walk (34 before it; a late read is owed
  at every 8th and a stale one at the 31st), so its own read was true here; D14
  reads Z until two reads agree all the same, because the count moves with any
  step the recipe gains and the camera renders at the Z it *reads*: an owed late
  read blurs the frame it falls on.

```python
# smc/hardware/profile.py
class RoughSection(_Section):
    """The Ti2-E's misbehaviours that have a fake, on at once (m1 §8, "The rough demo-sample stand")."""

    #: The catalogue: the stand whose measured misbehaviours are switched on.
    like: Literal["nikon-ti2"]
    #: Entries of the catalogue left off, by name; each name at most once.
    off: tuple[str, ...] = ()
    #: D11: which plate of the catalogue's is on the stage, from 1 (a whole
    #: number, a boolean refused); one above the catalogue's is refused at open.
    plate: int = 1


# in Profile, after ``replay``: ``_rough_only_on_the_sample_stand`` reads
# ``micromanager``, ``fake_mtb``, ``sample`` and ``replay`` from ``info.data``.
rough: RoughSection | None = None


# in SampleSection (D9): empty by default, one key per objective that has a depth
#: Turret label -> the Z distance from the well's plane (um) at which a frame is
#: blurred by SHARP_BLUR_PX; each finite, above 0, at most 1000; a boolean refused.
depth_of_field_um: dict[str, float] = {}
```

```python
# smc/testing/fakes.py: one keyword more, None keeps every call as it is
def make_landings_off(
    self,
    label: str,
    offset_um: float,
    *,
    reads: int | None,
    sets: int | None = None,
    every: int | None = None,
) -> None: ...
def make_positions_stale(
    self, label: str, *, reads: int, every: int | None = None
) -> None: ...


# and three knobs (#1070), each off at construction
def make_pixel_size_follow(self, device: str, sizes: Mapping[str, float]) -> None:
    """D8: getPixelSizeUm reads sizes[<state label of device>], 0.0 for a label not in it."""


def make_autofocus_follow_a_law(
    self, intercept_um: float, um_per_unit: float, *, shift_um: float = 0.0
) -> None:
    """D11: sets autofocus_target_um: intercept + shift + um_per_unit * the slot's offset."""


def refuse_locks(self, times: int) -> None:
    """D12: the next ``times`` switch-ons of the autofocus from off never read locked."""
```

```python
# smc/testing/synthetic.py and sample_stand.py (D9)
SHARP_BLUR_PX: float = 2.0  # sample_stand: the blur at the depth of field
# PlateSample.render(..., um_per_blur_px: float = 10.0): blur_px = min(|z| / um_per_blur_px, MAX_BLUR_PX)
# StandSampleCamera: um_per_blur_px = depth_of_field_um[objective] / SHARP_BLUR_PX
#   when the turret's label is in the table, 10.0 otherwise; z is the Z read minus the plane
```

```python
# smc/testing/rough_stand.py
@dataclass(frozen=True)
class Misbehaviour:
    name: str  # kebab-case: what [rough] off names
    does: str  # what the stand does, one line
    measured: str  # where, at the stand: the session and the issue
    assumed: str  # what of the knob's shape is the test's; "" when nothing
    apply: Callable[[FakeCore, RoughSection], None]  # the section: D11's plate
    #: D10: the [sample] keys the entry sets, empty for the others
    sample: Mapping[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class Plate:
    name: str  # "2026-12-15 C3": the session and the well of #1047's read
    shift_um: float  # the offset constant's change from the kept law's (D11)


LAW_INTERCEPT_UM: float = -1179.7  # the Ti2-E's 10x law, moved into the demo's Z (D11)
LAW_UM_PER_UNIT: float = 0.1575
NIKON_TI2: tuple[Misbehaviour, ...]
NIKON_TI2_PLATES: tuple[Plate, ...]  # plate 1 = -66.0, plate 2 = +57.0
CATALOGUES: Mapping[str, tuple[Misbehaviour, ...]]  # {"nikon-ti2": NIKON_TI2}
PLATES: Mapping[str, tuple[Plate, ...]]  # {"nikon-ti2": NIKON_TI2_PLATES}


def rough_profile(profile: Profile) -> Profile:
    """The profile with the [sample] keys of every entry not in [rough] off merged in (D10)."""


def rough_core(section: RoughSection) -> FakeCore:
    """FakeCore.demo_like(), the Nikon quirk off, then every entry not in section.off.

    Raises:
        ProfileError: section.off names no entry of the catalogue (the message lists them).
    """


def rough_lines(section: RoughSection) -> tuple[str, ...]:
    """What smc doctor says: no adapter is loaded, each entry on or off with its source, what is not faked yet."""
```

**The catalogue** (`NIKON_TI2`, in this order; `TEN` and `FORTY` are the demo
turret's `Nikon 10X S Fluor` and `Nikon 40X Plan Fluor ELWD`):

| name | knob | measured at the Ti2-E | assumed |
|---|---|---|---|
| `z-move-unlocks` | `quirk_z_move_disables_autofocus = True` | a Z move switches PFS off: FM-12, session 2 (#330) | |
| `z-lands-off` | `make_landings_off("Z", 8.0, reads=2, every=8)` | end reads 7.28-8.06 µm off on 19 moves of 163, some 40-60 s late: session 8 (#838 F5, F6, F21); one sweep move of 32: session 10 (#1044) | one Z move in 8, two reads |
| `z-read-stale` | `make_positions_stale("Z", reads=1, every=31)` | one read in 504 moves gave the plane before: session 6 (#622 F17) | one move in 31, so that a walk of 32 Z moves meets it once |
| `turn-reads-500` | `move_z_on_turn(label, 0.0, escape_um=500.0, escape_reads=1)` for `TEN` and `FORTY` | a turn's return read 500 µm, the next read the start: session 2 (#330), session 3 (#401), FM-188 | Z itself does not move: the stand's parfocal step (-47.5 µm to the 40x) keeps the focus there, and the synthetic plate is one plane (the step is not faked yet, see below) |
| `turn-sets-offset` | `set_offset_on_turn(TEN, 9370.0)`, `set_offset_on_turn(FORTY, 17794.0)` | session 3 (#405 F3, #407) | |
| `offset-whole-units` | `hold_whole_units("Autofocus")` | 7927.5 read back 7927: session 1 (#207), FM-119 | |
| `stop-refused` | `stop_refused = {"XY", "Z"}` | "Unsupported device command (11)": session 1 (#208), m2 §11.8 | |
| `property-read-stale` | `make_reads_stale("Camera", "Exposure", reads=1)` | DiaLamp `Intensity` read 210 9 ms after a set of 501: session 2 (#330), FM-188 | the demo has no lamp intensity: the camera's exposure, which the tool writes, stands in |
| `forty-sharp-near-plane` | `[sample] depth_of_field_um = {FORTY: 3.0}` (D9, D10) | the 40x frame blurred out of the plane, the operator's focus by eye the only way in: session 10 (#1049 F11, F15), #1046 | the 3 µm: chosen, never measured |
| `offset-constant-per-plate` | `make_autofocus_follow_a_law(LAW_INTERCEPT_UM, LAW_UM_PER_UNIT, shift_um=<the plate's>)` (D11) | the constant of the offset law moved by -66 to +57 µm between four plates of the same objective: #1047 (2026-12-09 B2 +52, 2026-12-10 B3 +57, 2026-12-15 B3 -57, 2026-12-15 C3 -66) | the law moved into the demo's Z by -4200 µm by construction; the two plates are the extremes of the four reads |
| `lock-refused-once` | `refuse_locks(1)` (D12) | a lock that never read locked, the operator went on without it: session 10 (#1045 F19) | the first lock is the one that does not come |

**Not here, and why:** `busy_devices` (the Ti2-E never reads busy, #334; the
fake's default already is the stand's); `failing` (a device that fails every
call; the Ti2-E's failed loads, #411 F10, are intermittent and have no fake);
`autofocus_lockable` (the refusal is `refuse_locks`, which counts switch-ons: a
lockable flag would refuse every one), `[sample]`'s `well_plane_um` (the
wells of the demo plate stand at one plane; the Ti2-E's, at their own, #926) and
`lock_follows_offset` (`FakeCore`'s `autofocus_target_um` does the lock's Z
here, as D11 sets it); `[sample] objective_shift_um` (no measured value yet,
see #1043); a turn that lands Z 47.5 µm under the 10x's focus (#988) and a 40x
whose focus is 12 µm from the 10x's (#1049): the stand's parfocal steps, which a
fake that moves Z on the turn would carry, are not measured well enough to
state; `setConfig`'s 7.1 s (no fake). `rough_lines` says each of the three
named by an issue that measured it, so that a person reading `smc doctor` knows
what the rough stand does not show.

Rules:

1. **The profile.** `[rough]` is refused unless `[micromanager] config = ""`
   (D2 builds the demo's copy) and `[sample]` is present (the camera renders
   the plate), and refused beside `[replay]` or `[fake_mtb]`. A name twice in
   `off` is refused at load; a name that is no entry, or a `plate` beyond the
   catalogue's, is refused at open by `rough_core` (D11), before anything is
   built, with the catalogue's names (the plates' numbers).
2. **The open.** `Microscope.open` calls `rough_core(loaded.rough)` in place of
   `open_core` and passes the core to `from_core` (cast to `CMMCorePlus`, as
   `smc.testing.fixtures` does), with the profile that `rough_profile` returns
   (D10), so that the sample the stand renders is the one `Microscope.profile`
   states. A failure of `from_core` closes it as any
   core (`close_core`; `detach_callbacks` leaves a `FakeCore` alone). Each open
   gets a new core: a Disconnect and a Connect start from the knobs' start, the
   refused lock and the late reads' counts included. It
   logs one INFO line naming the stand, its plate and the entries on.
3. **`smc doctor -p demo-sample-rough`** prints `rough_lines` after the
   sample's lines, and passes.
4. **The launcher and `/ui-check`.** `smc ui -p demo-sample-rough` serves the
   operator's tool on it. `scripts/dev/ui_snap.py` accepts
   `--stand demo-sample-rough` and treats it as `demo-sample` (the same plate,
   the same dark copy for the scan server); its `seed` and the recipe walk's
   `_open` set the demo XY's `Velocity` only where the device has the property.
   On the rough stand its walk of the tool does what D14 says of an operator:
   it presses *Lock the autofocus* once more when the page says the lock did not
   come, and at the 40x's question it presses the Z buttons onto the plane
   before it answers. A state it can no longer reach there is named, not
   dropped (`plan_states`).
5. **A break is red, never silent.** Where a walk on the rough stand fails, the
   step is a strict `xfail` that names the open issue, so that the fix turns it
   red until the mark goes; no failure is skipped or caught.

**Tests.** The `every` keyword on both knobs (unit); the profile's refusals and
the copy kept equal to `demo-sample.toml` but for D1's three tables (unit);
each catalogue entry observable on `rough_core`'s core, each left off by its
name, an unknown name refused (unit); `Microscope.open` of the shipped profile
with `open_core` made to raise (no adapter is loaded); `rough_lines` and
`smc doctor -p demo-sample-rough`; the recipe's end-to-end walk, the stop in the
map's scan and its resume, and the map's copy refused and scanned again, each on
`demo-sample` and on `demo-sample-rough` (`tests/test_recipe_demo.py`).

**Tests of the second part (D7 to D14).** The three knobs (unit: the pixel size
follows the turret and reads 0.0 for a label not listed, compared with the real
demo's; the lock follows the law and a plate's shift moves the constant by
exactly that shift; the lock is refused `times` switch-ons from off and then
comes, `engage()` ending False with the autofocus off and Z unmoved); the depth
of field (unit: the blur is 2 px at the stated distance on the 40x and
`|z| / 10` bit for bit on an objective with no entry; the section's refusals);
the catalogue's eleven entries, each alone with the others off, each sourced to
the issues D7 names; the first lock on the rough stand through the facade, on
both plates, ending about `below_um` under the focus; the lock refused once
through the facade and the recipe's *go on* refused until the second press; the
profile's declarations equal to the kept law (D13); the walks of D14, on both
plates, and the two that do not focus nor lock, each stopping in the recipe's
own words (`tests/test_recipe_demo.py`).

### The rough demo-zeiss stand (`profiles/demo-zeiss-rough.toml`, #1069)

The Zeiss's sessions 2 and 3 (#966, #1036) found four behaviours that no demo
stand shows together: the plate's rows run toward +Y (#1037), XY restarts at each
power-on (#1038), a login to a stuck MTB server waits for ever (#1039) and Z is in
a frame of its own until the first turn after a power-on (#968). `demo-zeiss` is
kind about three of them: since #1037 it lays its rows toward +Y as the stand
does, but it starts in the absolute Z frame, never hangs and has its plate where
its profile says. The third part of the rough stand does for the Zeiss what the
first two did for the Ti2-E: **`demo-zeiss-rough` switches all four on at once**,
under the launcher of `demo-zeiss`, so that the January checklist of the Zeiss
(the tool at `/`: two wells scanned whole, the objects proposed, a click that
lands the embryo in the field, #1054, #1071) is rehearsed on a stand that is not
kind. It models nothing new (#912's rejection holds): each behaviour is one that
a fake or a key of a table shows today.

**Measured 2026-12-21** (pymmcore-plus 0.19.0, Python 3.13.0, macOS), by
`/plan 1069`, with throwaway patches of `FakeMTB` and of `Profile.load` over
`profiles/demo-zeiss.toml` (nothing committed):

- **Rows.** `demo-zeiss` has `holder.stage_mirrored` `True` (#1037) and no
  `[sample] a1_center_xy_um`. Its `FakeMTB` has every knob the Zeiss's four
  behaviours need except the XY's: `login_hangs` and `login_released` (#1039),
  `focus_origin_um` and `first_turn_origin_um` (#968).
- **Z in doubt.** With `FakeMTB` patched to `focus_origin_um=0.0` (as
  `tests/test_z_frame_demo_zeiss.py` does), the time-lapse recipe's walk on
  `demo-zeiss` (the page's own calls, the `zeiss-embryos` preset) reaches the marks
  question in 25 s, as on the absolute stand. The press that drives to the first
  mark ends `Go to a mark failed: Z move to -3.0 µm refused: the frame of Z is in
  doubt (Focus reports Frame = 'in doubt'). Until the first objective turn after
  the stand's power-on, the Zeiss counts Z from where it stood at power-on. Make
  one objective turn with nothing on the stage (from smc or the touch screen),
  then start smc again: a process that was open during the turn, the page
  included, keeps the old frame, and Disconnect then Connect is not enough. Jogs
  ... stay allowed ...`; Z stays at -3.0 µm. `Microscope.state().errors` is empty,
  so `smc doctor` still passes.
- **XY restarted.** `[sample] a1_center_xy_um` is the centred A1 of the mirrored
  24-well plate, (-47500.0, -28500.0) µm, moved by (+8688.8, -4152.5) µm (D18), the
  holder's centre still (0, 0): the same walk ends at its first step, in 4 s: `Run
  the recipe stopped at The plate registered at Fluar 10x/0.50: Registration from
  the walls failed: plate-walls: no registration: 0 of 2 wells measured, 5 passed
  over: check that the light is on and the plate lies in its holder, then run
  again. Started where the holder puts each well and searched within 3900 µm of
  that; passed over: A1 (no wall on the +X side); ... If it fails again, an expert
  registers the plate on the bench.` The words do not say that the holder's
  position may be older than the stand's last power-on. The holder's centre moved
  the other way with the plate unmoved ends the same, in the same words.
- **A login that hangs.** `login_hangs` set on the second of three opens of
  `demo-zeiss`, `LOGIN_TIMEOUT_S` cut to 0.3 s: the second `Microscope.open` raises a
  `CoreError` after 0.32 s, whose text holds unicore's own error for the `.cfg`'s
  last line (`Property,Colibri,LED,475nm`) and then `MTB STUCK: MTB's login did not
  return within 0.3 s ... paste these lines as they are ...` with the recovery
  block; the third open connects (12 devices, one login), and no `mtb-login` thread
  is left once the hung fake's `login_released` is set. Through the page (Connect,
  Disconnect, Connect, Connect) the second Connect ends `connect: CoreError: could
  not load ...; MTB STUCK: ...` with the block on its own lines (#1102; it was one
  line when this was measured), and the third connects.
- **A turn does not change the frame in the process** (#968: the `FakeMTB`'s
  `next_process()` is the next process's): no turn of the walk brings the absolute
  frame to the page that made it.

**Decided by `/plan 1069` (2026-12-21), the third part:**

- **D15. One `[rough]` table, two catalogues.** `RoughSection.like` is
  `Literal["nikon-ti2", "zeiss-observer7"]`, the name of the real stand's
  microscope: #1071's `rehearse.py rough` finds a microscope's rough stand by it
  (that plan's note of 2026-12-21) and needs no edit. `CATALOGUES["zeiss-observer7"]`
  is `ZEISS_OBSERVER7`, four entries (the table below). The stand's profile is
  `profiles/demo-zeiss-rough.toml`: `demo-zeiss.toml` copied, with its own
  `[microscope] name = "demo-zeiss-rough"`, the `[holder] measured` text of D18,
  `[sample] a1_center_xy_um` (D18) and `[rough] like = "zeiss-observer7"`, `off =
  []`. `demo-zeiss.toml`, `demo-zeiss.cfg`, `FakeMTB`'s defaults and every test of
  `demo-zeiss` do not change. The rough stand is a stand of its own for the kept
  measurements (`demo-zeiss-rough`). Rejected: a table in `demo-zeiss.toml` (D1's
  reason).
- **D16. Over the Zeiss's own devices, not over `FakeCore`.** The login and the
  frame of Z are `FakeMTB`'s and the unicore devices' (§8, "The Zeiss-like demo
  stand"); a `FakeCore` copy would re-model them. `Microscope.open` enters
  `rough_mtb_session` in place of `fake_mtb_session` for a `[rough]` profile that
  has a `[fake_mtb]`, loads the `.cfg` as it does for `demo-zeiss`, and keeps the
  loaded profile as the stand's. `FakeMTB` does not change. The stand needs
  Micro-Manager's demo adapters (the camera), as `demo-zeiss` does.
- **D17. Where each entry lives, and what `[rough] off` can name.** Two entries are
  keys of the file and two are knobs of the fake:

  | entry | lives in | switched off by |
  |---|---|---|
  | `rows-toward-plus-y` | the file: `[holder] back`, `right`, `directions_measured` | removing the keys |
  | `xy-restarts-at-power-on` | the file: `[sample] a1_center_xy_um` | removing the key |
  | `login-hangs` | `FakeMTB.login_hangs` on a counted open (D19) | `[rough] off` |
  | `z-frame-in-doubt` | `FakeMTB(focus_origin_um=0.0, first_turn_origin_um=6251.949)` | `[rough] off` |

  Why the two are the file's: the page reads **its own** profile's `[holder]` and
  `[sample]` (`StandSession._profile`, `PlatePage`'s `session.profile`: the layout
  of the recipe's facts, the A1 corner, the known references), not the facade's.
  A key merged by `Microscope.open` (as D10 merges `depth_of_field_um`, which only
  the camera reads) would be seen by the camera and not by the page, and the page
  would lay the rows and draw the known references on the other plate. So the keys
  are in the file, and **`[rough] off` naming one of those two is refused at open**
  with the keys to remove. `rough_stand.isolate(profile, name)` is how a test or a
  rehearsal switches one entry on alone: the profile with the two fake entries
  other than `name` in `off` and the file's keys of the other file entry removed;
  the same profile goes to the page and to `Microscope.open`.
- **D18. The XY restart is a plate that is not where the profile says.** Session 3
  (#1036 F8, #1038): the first XY read after a power-on was (5.1, 26.8) µm in
  session 2 and in session 3, though session 2 had left the stage at (-8683.69,
  4179.27) µm; C4 minus B4 fits "XY is counted from where the stage stands at
  power-on" to 0.3 mm. So after a power-on the plate lies, in the new frame,
  `-(x0, y0) + (5.1, 26.8)` = **(+8688.8, -4152.5) µm** (`XY_RESTART_SHIFT_UM`) from
  where it lay in the old one, and what was written down in the old frame (the
  profile's `[holder] plate_centre_xy_um`, a registration of an earlier run) is
  that far off, with no message. `[sample] a1_center_xy_um` (an existing key) is the
  centred A1 plus that shift: **(-38811.2, -32652.5) µm** for the mirrored 24-well
  plate, a number a test derives from `centred_a1_um("24-well", mirrored=True)` and
  pins. `[holder] plate_centre_xy_um` stays (0, 0), with a `measured` that says it
  is the centre in the frame before the power-on. Assumed, and labelled so:
  session 2's last position is the shift's source, and the holder's centre is the
  one written before the power-on. Not known: why (#1038 waits for the stand). The
  real profile leaves `plate_centre_xy_um` unset, and the time-lapse recipe is
  refused for it before its first step (#1067); the rough profile sets it, so that
  the walk reaches the first step that meets the shift. **Amended by timelapse §4.5
  (#1153)**: the entry is also the key `[holder] xy_restarts_at_power_on`, which the
  real profile sets too, and the centre written is then not used; the walk with all
  four on reaches the marks from the well the operator shows, and D21's strict
  `xfail` on #1038 comes off. Removing the entry removes both keys.
- **D19. The login hangs on every second open of a process.** The stand's own
  rate is 2 in 70 connections (#1039); a rehearsal that opens the stand once
  would never meet it, and one that hung the first open would hang every command
  of a 60-line checklist for a minute. `LOGIN_HANGS_EVERY = 2`, assumed: a page
  that connects, disconnects and connects meets it once; a command line, which
  opens once, never does. `rough_mtb_session` counts the opens of each stand name
  in module state (`reset_open_counts()` clears it; `tests/conftest.py` clears it
  after every test, as it forgets the MTB session's state), sets
  `FakeMTB.login_hangs` on the counted open, and sets `login_released` when its block
  ends, so that no `mtb-login` thread outlives the open (FM-44). The result is
  `LOGIN_TIMEOUT_S`'s (60 s, #1039 D1), unchanged: a `CoreError` whose text holds
  `MTB STUCK` and the recovery block, and the next open starts clean. A test cuts
  the bound to a fraction of a second **only where it hangs the login** (#1039's
  lesson), and the build measures the real 60 s once. A walk that opens the stand
  before the open it studies (the kept calibration) clears the count after it.
- **D20. Z in its own frame.** `FakeMTB(focus_um=section.focus_um,
  focus_origin_um=0.0, first_turn_origin_um=6251.949)`: the stand after a power-on
  and before its first turn, and the value the next process reads after it (#1036).
  The layer then refuses an absolute Z move in its own words (measured above). The
  words say to turn and **start smc again**, which a page cannot do: the world after
  that turn is `[rough] off = ["z-frame-in-doubt"]`, which the walks and a rehearsal
  use for "a turn with nothing on the stage before smc starts" (the January
  checklist's first line, #1067).
- **D21. The walks, and what they are for.** The recipe is the time-lapse one, as
  `demo-zeiss`'s (#1067, version 3). (1) All four on: the walk ends at the plate's
  registration (D18, measured above), in the recipe's own words; the walk that must
  reach the marks and a click that goes is a strict `xfail` naming #1038, whose
  second acceptance criterion (a position kept before the last power-on is not used
  as current) is what the words would say, and a second test pins where it stops.
  (2) The XY entry removed: the walk reaches the marks; the click to a mark at the Z
  the stand reads moves XY and sends no Z, and after a Z jog the same click is
  refused in the layer's words, Z and XY unmoved (m4 §15.4 D11, #1096). (3) The XY entry removed and
  `z-frame-in-doubt` off: the walk reaches the marks and the click lands. (4) The
  hang through the page and through `smc doctor`, each ending in a result with the
  diagnosis in the bound. The page's Connect outcome keeps the recovery block's
  line breaks (#1102, a strict `xfail` until then). A walk of the tool's states by
  `ui_snap.py --stand demo-zeiss-rough` is not part of this: the shipped stand
  stops at the plate, so the states after it are unreachable until #1038 is
  answered, and the isolated stands (D17) are the walk's.
- **D22. What `smc doctor` says.** `rough_lines(section, profile=None)` prints the
  catalogue's header, each entry on or off with its source (the entry whose file
  keys are not in the profile given reads `off`, with the keys named), the
  `LOGIN_TIMEOUT_S` the hang ends at, and what is not faked: the first XY read of
  (5.1, 26.8) µm and the cause of the restart (#1038), the cause of the hang and the
  logout that hangs with the note a stuck process leaves (#967, #1039:
  `FakeMTB.logout_hangs`), and the absolute frame that the next process reads after
  the first turn (#968: `FakeMTB.next_process`). ASCII apart from `µ` (FM-20).
- **D24. `/ui-check` walks `demo-zeiss-rough` as shipped** (#1156; it replaces
  D21's last sentence, the plate being answered since #1153). `ui_snap.py --stand
  demo-zeiss-rough` serves it with all four entries on. Its sample is
  `demo-zeiss`'s plate moved by `XY_RESTART_SHIFT_UM`; `plate-to-nis` is refused
  there as on `demo-zeiss`; the time-lapse recipe is walked to the marks, and its
  `find-plate` is answered with the page's arrows, as the recipe's walk brings B2
  with jogs. What the stand refuses is not listed in the script: the run names the
  state with the page's words (today `tool-mark-driven`, the click's Z move refused
  because the frame is in doubt, D20). **Measured 2026-12-24** with a throwaway
  prototype: 22 of 43 states, no server or browser error line; the login's hang
  (D19) is not met, each server opening the stand once.

```python
# smc/hardware/profile.py
class RoughSection(_Section):
    like: Literal["nikon-ti2", "zeiss-observer7"]  # D15
    off: tuple[str, ...] = ()
    plate: int = 1  # the Ti2-E's plates (D11); the Zeiss's catalogue has none: 1 only
```

```python
# smc/testing/rough_stand.py, beside the Ti2's (Misbehaviour gains two fields)
@dataclass(frozen=True)
class Misbehaviour:
    ...
    #: D16: switch it on on the FakeMTB the stand serves; the argument is the open's number
    #: (D19). None for an entry that is a FakeCore knob or a key of the file.
    apply_mtb: Callable[[FakeMTB, int], None] | None = None
    #: D17: the profile tables' keys that are the entry, by table: ("holder", (...)). Empty
    #: for the entries that are a knob; `[rough] off` cannot name one that is not empty.
    file_keys: Mapping[str, tuple[str, ...]] = field(default_factory=dict)


XY_RESTART_SHIFT_UM: tuple[float, float] = (8688.8, -4152.5)  # D18
LOGIN_HANGS_EVERY: int = 2  # D19, read at call time
FIRST_TURN_ORIGIN_UM: float = 6251.949  # D20: what the next process reads (#1036)
ZEISS_OBSERVER7: tuple[Misbehaviour, ...]  # the four, in the table's order


def rough_mtb_session(profile: Profile) -> AbstractContextManager[FakeMTB]:
    """D16, D19, D20: a new FakeMTB with the entries not in [rough] off on, served by
    session.use_api_factory while the block runs; login_released is set when it ends.

    Raises:
        ProfileError: [rough] off names no entry, or names one that is a key of the file
            (D17), or plate is above 1; nothing is entered, nothing is counted.
    """


def reset_open_counts() -> None:
    """D19: forget how many times each rough stand was opened in this process."""


def isolate(profile: Profile, name: str) -> Profile:
    """D17: the profile with only the entry ``name`` of its catalogue on."""


def rough_lines(
    section: RoughSection, profile: Profile | None = None
) -> tuple[str, ...]: ...
```

**The catalogue** (`ZEISS_OBSERVER7`, in this order):

| name | where | measured at the Zeiss | assumed |
|---|---|---|---|
| `rows-toward-plus-y` | `[holder] back = "-Y"`, `right = "+X"` (the sample is drawn by them) | C4's back wall, on row B's side, read the lower Y (10999.99 against 25926.71 µm), and the owner confirmed column 6 at the operator's right with row A at the back: session 3 (#1036 F9, #1037) | |
| `xy-restarts-at-power-on` | `[sample] a1_center_xy_um` moved by `XY_RESTART_SHIFT_UM` (D18) | the first XY read after a power-on was (5.1, 26.8) µm twice, the stage having been left at (-8683.69, 4179.27): session 3 (#1036 F8, #1038) | the shift's source is session 2's last position; the holder's centre was written before the power-on; the cause is not known |
| `login-hangs` | `FakeMTB.login_hangs` on every second open (D19) | a login to a server stuck in an earlier client's logout waited more than 2 min: 2 hangs in 70 connections, session 3 (#1036 F11, #1039), session 2 (#966, #967) | every second open, so that a page that reconnects meets it once |
| `z-frame-in-doubt` | `FakeMTB(focus_origin_um=0.0, ...)` (D20) | the screen's Z is smc's Z minus `GetMeasurementOrigin`, which reads 0.0 until the first turn after a power-on: session 2 (#966 F6, #968), session 3 (#1036 F4) | the stand starts in that state at every open |

Rules:

1. **The profile.** `[rough] like = "zeiss-observer7"` needs `[fake_mtb]` (so a
   `.cfg` that has Python devices) and `[sample]`, and is refused beside `[replay]`;
   `like = "nikon-ti2"` keeps its rules (the demo configuration, no `[fake_mtb]`).
   Each refusal names `[rough]` and the key to change. A name twice in `off` is
   refused at load; a name that is no entry, a name that is a key of the file (D17)
   or a `plate` above 1 for the Zeiss, at open, before anything is entered.
2. **The open.** `Microscope.open` enters `rough_mtb_session(loaded)` in place of
   `fake_mtb_session` and builds the core with `open_core` as for every
   `[fake_mtb]` stand; the Ti2's `FakeCore` branch is the `[rough]` profile with no
   `[fake_mtb]`. A failed open leaves the session and releases the login (FM-46,
   FM-49). Each open gets a new `FakeMTB`; one INFO line names the stand, the
   open's number and the entries on.
3. **`smc doctor -p demo-zeiss-rough`** prints `rough_lines(section, profile)` after
   the sample's lines and before `fake_mtb_lines`, and passes on a stand opened
   once; on an open that hangs it ends exit 1 with the diagnosis.
4. **The launcher.** `smc ui -p demo-zeiss-rough` serves the operator's tool on it,
   as for `demo-zeiss`.

**Tests.** The Zeiss catalogue's four entries, each with its sources; the two file
entries' keys in the shipped profile and the profile equal to `demo-zeiss.toml` but
for its name, its `[holder] measured`, the plate and `[rough]` (unit); the count of
opens, the release of the login, the frame, `off`, `isolate`, the lines (unit); the
profile's rules by catalogue; the open on the demo adapters: the frame in doubt and
the move refused in the layer's words, the second open that gives up within the
bound with the diagnosis and the third that connects, no session and no thread left;
`smc doctor` on the stand once and on an open that hangs; the walks of D21, each on
its own profile (`tests/test_recipe_rough_zeiss_demo.py`).

## 9. CLI — `smc/cli.py` (#11)

*Revised 2026-09-30* (plan of #11), after measuring typer 0.27 and
rich 15: the first version made `--profile` a root option, which Click
accepts only before the command (`smc -p X devices`, not the
`smc devices -p X` used in #11 and #16), and it did not say that a
negative number (`smc stage jog -100 0`) parses as an unknown option.

**Options.**

- `--profile/-p NAME_OR_PATH` belongs to each command that opens a
  microscope (`doctor`, `devices`, `stage …`, `z …`, `snap`) and goes
  after it: `smc devices -p nikon-ti2`. Default: `$SMC_PROFILE`, else
  `demo`.
- `--dry-run` belongs to each command that moves something (`stage move`,
  `stage jog`, `z move`, `z jog`). The move is logged and not sent; the
  command prints the commanded target and the position read afterwards.
  It does not cover what opening the configuration applies (#78).
- Root options go before the command: `--verbose/-v` (INFO log on stderr,
  one line per command sent) and `--debug` (DEBUG log, and the traceback
  instead of the one-line error).
- While a command runs, a root logger that has no handler gets the CLI's own
  (WARNING, `LEVEL name: message`, only for a record that no other handler of
  its chain prints), so that a library's module-level `logging.debug()` cannot
  configure the root (`basicConfig()` printed every `smc` line twice, then every
  library's DEBUG, #624) and a library's warning still reaches the console once.
  A root that already has handlers is left alone; the undo removes only what the
  command added and never sets the root's level (FM-266).
- **Negative numbers.** The move commands set Click's
  `ignore_unknown_options`, so `-100` is a number, not an option. A
  misspelt option (`--dryrun`) then fails as a bad number or an extra
  argument, which is a usage error: exit 2, nothing opened, nothing sent.

| Command | Does |
|---|---|
| `smc profiles` | one line per profile found on the search paths (name, path or `(built in)`, and the error of one that does not load), then the search paths |
| `smc doctor [-p]` | MM status, then open the profile and print `RoleMap.describe()` and the role warnings; `--config CFG` keeps the raw `.cfg` check, and a device fault in its reads is one `✗ core: <call>(<args>) failed (…)` line under the role table, exit 1 (#120) |
| `smc devices [-p]` | one line per device (label, type, library/name, roles), then `RoleMap.describe()` and the warnings |
| `smc stage get` / `stage move X Y` / `stage jog DX DY [--force]` | `XYStage` |
| `smc z get` / `z move Z` / `z jog DZ [--force]` | `ZStage`; `z jog` is guarded by `safety.max_z_jog_um` (#84), and the soft limits apply |
| `smc snap [--out frame.tif] [--exposure-ms MS] [--channel NAME]` | `Camera` (and `Channels` with `--channel`, m4 §13.5); one TIFF via `tifffile` (new dependency) |
| `smc discover …` | §10 |

**Output.** Plain aligned text, never parsed as rich markup (FM-36) and
never wrapped to the console width (FM-37). Positions have two decimals:
`XY (1234.50, -56.25) µm`, `Z 12.50 µm`. JSON output comes later.

**Exit codes.**

| Code | Meaning |
|---|---|
| 0 | done |
| 1 | a hardware, profile or file error (a device fault and a profile that is not UTF-8 included, #93), or an unexpected exception, which is a bug (one line naming its type; `--debug` for the traceback) |
| 2 | refused, nothing sent: a guard (`SafetyRefusedError`, `MotionInProgressError` included) or a bad argument (Click's usage errors exit 2 as well) |
| 130 | interrupted (Ctrl-C): the Executor sent a stop to any move under way (FM-17) and the line says what each stop did, since a stand may refuse it (M2 §11.6), and the stand was released |

Errors print one line, `✗ reason — how to force / fix`; for a jog, the
fix is `--force`, not the API's `force=True`. Every command opens the
microscope in a `with` block, so the stand is released before the line is
printed. No signal handler: Ctrl-C is the `KeyboardInterrupt` for which the
Executor already sends a stop (FM-70). No `smc stop`: a second process cannot
connect to a stand that the first one holds.

**`smc snap`.** `--out` must end in `.tif` or `.tiff`, and its folder must
exist; both are checked before the stand is opened (FM-30). `--exposure-ms`
must be finite and in (0, 60 000] ms, because a snap cannot be interrupted
(FM-32). A 2-D `uint8` or `uint16` frame is written in its own dtype and
never rescaled; the demo and the Hamamatsu give `uint16` (measured on the
demo, 2026-09-30). Any other frame is refused. The TIFF's description holds
tifffile's JSON metadata: profile, camera, `exposure_ms`, `pixel_size_um`
(`0.0` means unknown, as the camera reports it), `xy_um`, `z_um`,
`time_utc`, `smc_version`. A failed write still prints the frame summary
(FM-34). `--channel NAME` (m4 §13.5, #862) selects a channel first and adds
`channel` to the metadata.

**`Camera.snap` and a Python shutter** (m4 §13.2, #862). MMCore's auto-shutter
reaches C++ devices only, so on a stand whose core shutter is a Python device
(the Zeiss's Colibri and TL shutter) `MMCamera.snap` itself opens that shutter
for the exposure and closes it after, in a `finally`, inside the same
acquisition; a C++ shutter, auto-shutter off, a core with no `isPyDevice` and a
dry run send the layer's own nothing.

**`smc profiles`** skips a TOML file without a `[microscope]` table without
a word, since `./pyproject.toml` is on the search path. It prints the search
paths, so a profile that is not found can be diagnosed.

Tests use `typer.testing.CliRunner` with `COLUMNS=200` on the demo profile;
the fake through `SMC_PROFILE` comes with #9.

## 10. Discover — `smc/discovery/` (#30, pulled into M1)

Read-only survey of a PC, run on each microscope computer following
`docs/hardware/microscope-pc-setup.md` — one folder per PC:

```
smc discover                                   # text report on screen
smc discover --out local\surveys\nikon-ti2     # also writes inventory.json + inventory.txt there (UTF-8)
smc discover --all-adapters                    # devices of every installed adapter (slow: loads every DLL)
smc discover --probe-adapter NikonTi2          # opt-in: initialise each device of ONE adapter in a throwaway core
smc discover --no-os                           # skip serial / USB / PnP / PCI
```

Sections: **system** (host name, UTC time, OS, Python, `smc`,
`pymmcore-plus`, MM install dir, device interface version; other
Micro-Manager installs found on disk, names only); **adapters** (every
installed adapter's *name* — listing names loads no DLL — and the devices
of the adapters in `vendors.LAB_ADAPTERS` plus those the hints suggest, or
of all of them with `--all-adapters`; an enumeration error is recorded as
the finding); **serial** (`pyserial`: device, VID:PID, manufacturer,
description, serial number); **usb / pnp** (Windows: `Get-PnpDevice
-PresentOnly` as JSON, with the console output encoding set to UTF-8;
macOS: `system_profiler SPUSBDataType -json`; Linux: `lsusb`); **pci**
(Windows: PnP entries whose `InstanceId` starts with `PCI\`; Linux:
`lspci -nn`); **hints** (vendor IDs and name fragments → vendor → adapters,
from `vendors.py`, e.g. FTDI → Märzhäuser/ASI/Sutter candidates, PCI `1B6B`
→ Photometrics → `PVCAM`, PCI `1093` → National Instruments → `NIDAQ`, PCI
`10EE` + `CZMI` → Zeiss realtime card); **notes** (one line per thing that
could not be collected).

**Isolation.** Everything that loads a device adapter — the device lists
and the probe — runs in a child process (`python -m
smc.discovery._mm_child`) that prints ASCII JSON, under a timeout (180 s,
`--timeout-s`). Loading a vendor DLL can hang or crash the process; that
must cost one section, not the survey — the lesson behind
`nikon-control`'s one-device-per-throwaway-core probe. A crash or a
timeout becomes a note; the OS sections are still reported.

**Output.** `--out DIR` creates DIR and (over)writes `inventory.json` (the
`Inventory` model) and `inventory.txt` (the text report), both UTF-8 and
written by the tool itself — never through shell redirection. They contain
serial numbers and the host name, so they stay in the git-ignored
`local/`; the design session publishes a redacted version.

**Redirected output.** When stdout or stderr is not UTF-8 (a redirected
stream on Windows is cp1252), the CLI reconfigures it with
`errors="replace"`, so redirected output degrades instead of crashing
(#42).

Every OS call has a 20 s timeout and degrades to a note; nothing is
initialised unless `--probe-adapter` is given; no network access. New
dependency: `pyserial`.

## 11. Sequencing

| Wave | Issues | Parallel? | Notes |
|---|---|---|---|
| 1 | #30 discover (+ #42) · #7 profiles · #6 roles · #5 capabilities + safety + MM backend | yes — separate `git worktree`s | `errors.py` and `Role`/`DeviceInfo` are seeded by the design PR; #5 takes labels from the core's own slots until #8 exists; only #30 touches `cli.py` in wave 1 |
| 2a | #54 motion guard, stop, lock timeout (§13) | after 5 | `errors.py`, `capabilities.py`, `safety.py`, `backends/mm.py` only |
| 2b | #8 facade | after 5, 6, 7, 54 | wires everything; adds `from_core`, `override`, `stop`/`resume` |
| 3 | #9 FakeCore + fixtures + contracts · #10 synthetic · #11 CLI | after 8, parallel | #11 also extends `doctor`; #10 needs `override()` from #8 |

Each wave-1 executor adds its own tests under `tests/unit/` or against
`demo_core` and does **not** touch the other wave-1 modules.

## 12. Decided defaults (so nobody re-decides them)

- Profiles are TOML, not YAML; the demo profile exists both as code
  (`Profile.demo()`) and as `profiles/demo.toml` (loader test).
- `Camera.snap()` returns the raw MMCore array (no copy, no flip); display
  orientation is the UI's job with the camera calibration (M3).
- Dry-run is a property of the `Microscope`, not of individual calls.
- `Microscope.core` stays public for the CLI and tests; a plugin importing
  `pymmcore_plus` or touching `.core` fails review.
- Role names are the ADR-0003 glossary names; `Role` values are also the
  TOML keys.
- The Z jog guard (#84, plan 2026-10-07): a profile that omits
  `[safety] max_z_jog_um` gets 100 µm, labelled as assumed in the refusal
  and in a WARNING at open. It is not required, since a profile does not
  know at load time whether a focus drive will resolve, and it is not
  derived from `z_soft_limits_um`, since the travel range says nothing
  about a sensible jog. `force=True` has no ceiling of its own: the soft
  limits are that ceiling, so a stand with a focus drive should set
  `z_soft_limits_um`. The autofocus offset jog (#13) gets its own key in
  device units, never `max_z_jog_um`: `[safety] max_autofocus_offset_jog`
  ([m2-nikon.md §3.9](m2-nikon.md)).
- No action while a movement has not finished (owner, 2026-09-23): the
  guard refuses, it does not queue. An action holds the lock through its
  wait; reads, `stop()` and closing a shutter never take it (§13, revised
  2026-09-24).

## 13. Motion, stop and the lock (#54)

**Rule (owner, 2026-09-23): no action on a microscope whose movement has
not finished.**

**Revised again 2026-09-28** after the second `/code-review` of #59 (15
more findings, 9 reproduced): almost all came from `wait=False` — a motion
that outlives its action needs an owner, a later `wait()` that must learn
how it ended, and side records keyed by device and thread, and each fix
round closed one path while the next review found another. **M1 has no
`wait=False`**: every move waits inside its action. A UI stays responsive
by moving from a worker thread; reads and stops never wait for the lock.

**Revised 2026-09-24**, after the design review of #59, where `/code-review`
reproduced 15 races. The first version of this section released the lock
during the wait that follows a move, to keep readers and stops responsive.
As a result, waiters, stops and other callers had to find "the" motion of a
device by its label while other threads acted in between. A stop was lost,
a stopped move reported an arrival, a stale waiter stopped someone else's
move, and a readback returned another move's position. This version gets
responsiveness the other way round. **An action holds the lock from its
first check to its readback, wait included. Reads and the safe calls
(stop, closing a shutter) never take the lock.** Only the thread inside an
action sends commands and waits, so these races cannot happen.

The earlier first design held the lock through the wait too, but it took
the lock for reads and stops as well. That gave the three failures #54 was
opened for:
- a plate traverse blocked every reader for up to 60 s, and no stop could
  get through;
- a move that timed out left the stage moving;
- a hung `snapImage` froze every capability (FM-15).

**Measured on the demo** (2026-09-23, pymmcore-plus 0.18.1, pymmcore
12.5.0.75.0):
- pymmcore releases the GIL during a device call: a Python thread ran freely
  through a 2 s `snapImage`.
- MMCore serialises calls per adapter module. During that snap,
  `getXPosition`, `deviceBusy` and `stop` on the demo XY stage (same
  `DemoCamera` module as the camera) waited 1.7 s for it, while `deviceBusy`
  on the `Utilities` LED shutter and `getProperty("Core", …)` answered at once.

So MMCore, not smc, is what keeps concurrent calls to one device safe, and
a read or a stop that skips smc's lock is safe. Such a stop reaches a stage
driven by another adapter than the camera even while a snap hangs, which is
the case on the Ti2 (a `NikonTi2` stage, a Hamamatsu camera). On a stand
where one adapter drives both, the stop waits for the camera call inside
MMCore; nothing in Python can change that.

### Kinds of call

| Kind | Calls | Microscope lock | While another thread's action holds the lock | While a motion outlived its action | While halted | Dry-run |
|---|---|---|---|---|---|---|
| read | `position_um`, `is_busy`, `wait`, `limits_um`, `exposure_ms`, `image_shape`, `bit_depth`, `pixel_size_um`, `is_open`, `auto_shutter`, `Properties.devices/describe/get`, `state()` | **never taken** | runs | runs | runs | runs |
| action | moves, `set_exposure_ms`, `set_open(True)`, `set_auto_shutter`, `Properties.set`, `snap` | held from the first check to the readback, including the wait of a move | if that action is waiting for a motion, **refused at once** (`MotionInProgressError`); otherwise waits for the lock up to `lock_timeout_s` | **refused** | **refused** | mutations logged and skipped; `snap` runs |
| safe | `XYStage.stop`, `ZStage.stop`, `Microscope.stop`, `set_open(False)` | **never taken** | runs | runs | runs | runs (sent to the device) |

Refusals raise at once; motion is never queued. A UI that wants to snap
after a move waits for the move, then snaps.

### The lock

- **One section per action.** An action runs, under the lock and in this
  order:
  1. the halt check;
  2. the guard (below);
  3. its timeout, resolved from the core;
  4. its stop-generation check (below);
  5. the command;
  6. for a move or a moving `Properties.set`, the wait;
  7. the readback.

  A relative move reads the position, checks the soft limits and moves
  inside that section, so its target and its readback are its own.
- **A caller that finds the lock held by an action waiting for a motion is
  refused at once**, with `MotionInProgressError` naming the motion. The
  `Executor` knows because the holder records "waiting for `<motion>`" under
  the registry lock. Any other contention, such as another thread's `snap`
  or a slow set, waits for the lock up to `lock_timeout_s`. Then it raises
  `MicroscopeBusyError`, naming the holder and how long it has held the
  lock.
- **Nothing between `acquire()` and `try`.** Acquire the lock in the frame
  whose `try`/`finally` releases it, with no generator-based context manager
  and no Python call in between. A `KeyboardInterrupt` in that window would
  leave the lock held for good; #59 reproduced this with
  `_thread.interrupt_main()`. The holder's description and start time are
  recorded inside the `try`, under the registry lock, so a caller that times
  out reads a consistent pair.
- `lock_timeout_s` must be finite, positive and at most
  `threading.TIMEOUT_MAX`.
- **Re-entry.** A thread that already holds the lock re-enters it: a
  callback that runs inside `snap` and moves the stage is part of the outer
  action and waits inside it.

### The guard

- **Motions.** An XY or Z move is a motion, and so is a `Properties.set` on a
  `State` device (a turret, a filter wheel, a light path). A property of a
  `Stage` or `XYStage` device set through `Properties` is **not** a motion:
  moving a stage through `Properties` bypasses every guard, and a plugin
  that does it fails review.
- A motion waits inside its action, so normally nothing is left when the
  action returns. **A motion outlives its action** only when the action
  gave up (deadline, interrupt, error) and the device still reads busy, or
  its busy state cannot be read. Such a motion is **registered**, and until
  the device reports idle every action is refused with
  `MotionInProgressError` ("stop it (`stop()`), or `resume()` after
  checking the stand").
- **The guard** runs at step 2 of every action: it asks each registered
  motion `is_busy()` and drops the idle ones.
- **Unreadable busy state** (`is_busy()` raises) counts as moving; the
  refusal names the error.
- **The way out.** `stop()` on a stage drops its registration once the stop
  is sent (a device still reading busy after that stays: it is moving).
  **`resume()` drops every registration**, with a WARNING naming each, so a
  `State` device that cannot be stopped, or a stage that keeps answering
  busy, never locks the stand for good: the operator checks the stand and
  resumes.

### Waiting and giving up

- The wait polls `is_busy()` every `POLL_INTERVAL_S`, holding the lock. Its
  deadline is resolved at step 3, before the command is sent.
- **One `try`** covers the command, the wait and the readback: nothing
  unprotected runs between the command returning and the wait starting, so
  a Ctrl-C landing there still sends the stop.
- **Idle**: if the device's stop generation moved since the action was
  called, raise `MotionStoppedError`; otherwise read back and return. A Z
  move whose profile sets a landing wait is still waited for while its end
  is read and read again (m2 §16.8 D19).
- **Giving up** (the deadline, `KeyboardInterrupt`, any other exception):
  send the device's stop **first**, register the motion if the device still
  reads busy (or cannot be read), then log, then re-raise.
  `DeviceTimeoutError` says whether the stop was sent, failed, or is
  impossible (a `State` device). A give-up does **not** advance the stop
  generation: it cancels nobody else's action.
- **A give-up stops waiting before it stops the device.** It registers the
  motion before it sends the stop (unknown counts as moving), and from
  then on the holder no longer records "waiting for" it: the registry names
  the motion in `moving()`. A caller that finds the lock held during the
  give-up therefore waits for the lock, and the guard decides once the lock
  is free: refused if the device still reads busy or cannot be read, run
  if it is idle. Otherwise whether a queued action is refused would depend
  on how long the stop, the busy check and the log line take (#101).
- **`wait(timeout_s)`** is a read (above): it polls, takes no lock, and
  never stops anything.

### Stop and halt

- **Stop generation.** Every device has a counter, which only an explicit
  `stop()` increments, before it sends the stop. An action records its device's
  counter when it is called, before it waits for the lock.
  - If the counter has moved by step 4, the command is never sent, and the
    action raises `MotionStoppedError` ("stopped before it started"). A stop
    pressed while a move waits for the lock therefore cancels that move.
  - If the counter moves during the command or the wait, the stop is sent
    again after the command, which may have reached the device first. The
    action then raises `MotionStoppedError` once the device is idle. It does
    so even when the stop command itself failed: the caller asked for a
    stop, so the move did not end as planned.
- **`XYStage.stop()` / `ZStage.stop()`** increment the counter, send MMCore's
  `stop(label)`, and only then log at WARNING. They never take the
  microscope lock, are never refused, and run in dry-run too. The registry
  lock, which is never held across a device call, is the only lock they
  take.
- **The registry lock is an `RLock`** (FM-70, #76). Python runs a signal
  handler on the thread it interrupts, between two bytecodes, so a Ctrl-C
  handler that calls `Microscope.stop()` or `close()` can land while that
  thread is inside a registry section, and a plain `Lock` then blocks the
  stop for ever. Re-entry means a stop can run at any point of a registry
  section on the same thread, even inside one statement such as a
  comprehension, so every section stays correct when it does: it iterates
  a snapshot taken in one call (`list(registry.values())`), and a drop
  tolerates an entry that is already gone.
- **`set_open(False)`** is a safe call like stop. Closing a shutter never
  waits for the lock and is never refused, so the light can always be cut:
  a laser shutter during a traverse, or a cleanup in a `finally` block.
  Opening the shutter is an action; a close requested while an open is
  being sent is sent again after it, and the open raises
  (`MicroscopeHaltedError` when halted, else `HardwareError` "closed while
  opening"), so the shutter never ends open after a close that reported
  success.
- **Every stop path**, whether `stop()`, a give-up in a wait, or the stop
  re-sent after a command, sends the device's stop before it writes a log
  line. A blocked console (a QuickEdit selection on Windows) or a second
  Ctrl-C can then delay or cut the log line, not the stop. One helper sends
  every stop, so the order lives in one place.
- **Several stops in a row** (the emergency stop, and `close()` when
  something moves) send **every** stop before **any** of their log lines,
  the halt's included. Otherwise a blocked console holds the Z stop behind
  the line of the XY stop: on the demo (measured 2026-10-01) the order was
  `microscope: halted`, stop XY, its line, stop Z, its line. The facade
  runs the stops inside `Executor.hold_log(run)`, which holds every line
  the `Executor` writes on the calling thread while `run` runs and writes
  them, in order, once it has returned or raised. Lines that other threads
  write meanwhile are not held, and a `hold_log` nested in another on the
  same thread leaves the writing to the outer one (#76).
- **Logging an action**: its INFO line is written after the halt, guard and
  generation checks, just before the command, so the log never shows a move
  that was not sent.
- **Releasing the lock**: release first, then clear the holder record (only
  if it is still this thread's), so a second Ctrl-C in the `finally` cannot
  keep the lock.
- **`Microscope.stop()`** (#8) is the stand's emergency stop:
  1. it halts first;
  2. it calls `stop()` on every stage, continuing past failures;
  3. only then are the log lines written, `microscope: halted` first, then
     one per stop (both steps above run inside `hold_log`);
  4. it raises one `HardwareError` listing the failures, if any.

  While halted, every action raises `MicroscopeHaltedError`. The halt never
  waits for the microscope lock, so it can land at any moment. Actions check
  it at step 1 and again immediately before their command or acquisition. `resume()` clears
  the halt, drops every registered motion (above), and starts nothing. A
  capability's own `stop()` does not halt.
- **`MicroscopeHaltedError` derives from `HardwareError`, not
  `SafetyRefusedError`.** A plugin that skips a target on
  `except SafetyRefusedError` (the soft limits) must not swallow the
  emergency stop.
- **`Microscope.close()`**: when anything is registered as moving, it calls
  `stop()` on every stage before it unloads the devices.

### Lock timeout (FM-15)

`lock_timeout_s` bounds the **wait for the lock**, not the action that
holds it:
- a hung `snap` makes other actions fail after `lock_timeout_s` with
  `MicroscopeBusyError` ("camera: snap has held the microscope for 61.0 s;
  the camera driver may be hung");
- reads and safe calls are not affected;
- a move holds the lock for its whole traverse, and other actions are
  refused at once (`MotionInProgressError`) rather than timing out.

When no holder is recorded (the lock was taken outside the `Executor`), the message says so and gives the time as "at least" this caller's wait: an assumed figure is labelled. The facade passes `device_timeout_ms / 1000`; the default is 60 s. `snap`
itself stays unbounded, because a thread inside a driver call cannot be
cancelled.

### What #8 relies on

The facade uses only the capabilities' public methods and:
- `Executor(dry_run=..., lock=..., logger=..., lock_timeout_s=...)`;
- `halt()`, `resume()`, `halted`, `moving()` and `hold_log()`;
- the four errors in §2.

The internal methods (`do`, `read`, `wait`, `stop` and their helpers) may
change shape in #59's fix round, provided the behaviour above holds.

### Not verified (M2, #16)

- That each stand's stages report busy as soon as the command is sent. If
  one reports idle for a moment first, the wait returns early and the
  readback is wrong. The Ti2 session checks it: after a 10 mm move, the
  readback must equal the target.
- That `stop()` reaches the Ti2 stage while a Hamamatsu snap is running
  (different adapters, as measured above on the demo).
- That closing the shutter during a snap with auto-shutter leaves the
  camera and MMCore in a usable state (the frame is cut short).
