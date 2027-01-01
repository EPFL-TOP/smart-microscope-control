# M4 design — the Zeiss Axio Observer 7

- **Status**: design for issue #25 (§0 to §10, 2026-11-16, with the owner);
  §11 is #26's (Definite Focus 2), fixed by `/plan 26` on 2026-11-18; §12
  lists what the first session at the stand (#27) measures; §13 is #862's
  (a lit frame, the stand's channels and its profile after session 2), fixed
  by `/plan 862` on 2026-12-11; §14 is #1013's (*Light off* and the page's
  STOP close every shutter the gate may open), fixed by `/plan 1013` on
  2026-12-14; §15 is #968's (the frame of the focus's Z), fixed by `/plan 968`
  on 2026-12-17; §16 is #969's (the Colibri's manual mode), fixed by `/plan 969`
  on 2027-01-01.
- **Owner**: the design session. **Executors**: `/develop` sessions, one per issue.
- **Rule**: as in M1 and M2, this document is the contract between issues
  that are built in parallel. Names, module paths and signatures below are
  fixed; an executor who needs to change one stops and comments on its issue
  instead. Where this document extends M1 or M2, it says which section, and
  their rules still hold everywhere else.

Read first: [ADR-0007](../adr/0007-non-micromanager-hardware.md) (accepted
2026-11-16), M1 §2, §6, §7, §8 and §13, M2 §11.12 (a stand that refuses
`stop()`), [`docs/hardware/inventory.md`](../hardware/inventory.md) (the
Zeiss rows) and [`zeiss-observer7.md`](../hardware/zeiss-observer7.md).

## 0. Scope

#25 brings the Observer 7's MTB components into the layer as pymmcore-plus
unicore Python devices, in the same core as the PVCAM camera, so that roles,
capabilities, guards, `useq` MDA and every plugin work unchanged (ADR-0007
point 1). It delivers: the core opener's choice of `UniMMCore` (§3); a
narrow seam over MTB (§4) with its .NET implementation (§5); the
process-wide session owner (§6); the devices (§7); the light on every exit
path (§8); the fake MTB and a contract stand on it (§9); the profile and the
`.cfg` (§10).

Not in #25: Definite Focus 2, the generalised Z interlock and
`stabilize_now` (§11, #26); the TL halogen lamp's intensity (never
controlled by the predecessor either; the TL shutter gates it); `smc doctor`
and `smc discover` checks for MTB; channel presets that switch the core's
shutter (pymmcore-plus#635, §1.3); darkening on `Microscope.stop()` (a
layer-wide question for every stand, not a Zeiss one); anything run at the
stand (#27).

## 1. What is known

### 1.1 The stand (inventory, 2026-09-24, and the predecessor)

From `docs/hardware/inventory.md` and `lightsheet-live-tracking-tool`'s
`tracking_tools/microscope_interface/mtb.py` (HEAD f476600, used daily on
this stand):

- One assembly, `MTBApi.dll` (`C:\Program Files\Carl Zeiss\MTB 2011 -
  2.12.0.7\MTBApi\`), loaded with `clr.AddReference`; everything else is in
  the `ZEISS.MTB.Api` namespace. `MTBConnection().Login("en", "")` returns
  a client id (as the return value or in a tuple, by pythonnet version);
  `GetRoot(client_id)` initialises **all** the hardware (it fails when the
  stand is off: "Error while finishing initialization of component Piezo
  Focus … hardware switched on"); `root.GetComponent(id)` returns `None`
  for an absent component.
- **One login per process.** `Logout` tears down the realtime subsystem and
  a second `Login` in the same process fails with `MTB could not be
  initialized ConnectToRtSystem() … (0x80000004 = E_NOINTERFACE)` (observed
  2026-09-04). ZEN's MTB client competes with ours: ZEN is closed.
- Components are concrete `ZEISS.MTB.MicControl.MTBCtrl*` objects whose
  members appear only after an interface cast, `getattr(ZEISS.MTB.Api,
  "IMTBxxx")(obj)`: `IMTBContinual` (axes, LED intensity), `IMTBChanger`,
  `IMTBObjectiveChanger`, `IMTBFluorescenceLEDControl`,
  `IMTBFluorescenceLED`.
- Component ids: `MTBStageAxisX`, `MTBStageAxisY`, `MTBFocus`,
  `MTBPiezoFocusCan`, `MTBObjectiveChanger`, `MTBReflectorChanger`,
  `MTBSideportChanger`, `MTBCondenserContrastChanger`, `MTBTLShutter`,
  `MTBFLLEDController` (Colibri), `MTBFocusStabilizer2` (DF2, #26),
  `MTBTLHalogenLamp` (not used).
- **Every move is synchronous**: `SetPosition(value, unit, mode, timeout_ms)`
  with `mode = MTBCmdSetModes.Synchronous` blocks until the move ends.
  There is **no axis stop and no axis busy** in the predecessor's use of
  MTB. A synchronous move and its readback cost about 0.05 s for a short
  move.
- **pythonnet ≥ 3 refuses int → Enum**: `MTBCmdSetModes.Synchronous` is
  taken as the member (`getattr(MTBCmdSetModes, "Synchronous")`), never as
  an int. `SetOnOff` on an LED failed on the stand with three guessed
  argument shapes; the predecessor builds its arguments from the overload's
  reflected signature (`_args_for`, mtb.py:538-608).
- Axes: the unit string is found among `GetPositionUnit(i)` (the focus
  offers µm and nm). Ranges: X/Y ±350 000 µm (step 0.25), focus ±14 000 µm
  (step 0.010), piezo 0 to 500 µm (step 0.010). A zero-distance
  `SetPosition` returns `False` ("nothing to do"); the piezo dithers above
  its step width, so `False` with a readback within `max(step,
  TypicalDeviation)` of the target is an arrival. The predecessor clamps
  targets to the range; this layer refuses them instead (§7.3).
- Changers: `Position`, `MinPosition`, `MaxPosition` are 1-based Int16;
  `GetElement(n)` is **0-based**, so a position's name is
  `GetElement(position - 1).Name` (reading `GetElement(position)`
  mislabelled every objective, with the wrong magnification and pixel size).
  An empty objective slot has `ElementType == "None"`. Sideport 1 "VIS
  100%", 2 "Sideport 100% Left" (the camera), 3 right; reflector and
  condenser 6 positions; objectives: 2 Fluar 10x/0.50, 4 Plan-Apochromat
  40x/0.95.
- The TL shutter is a two-position changer; the predecessor finds *open*
  by an element named "open" and takes the other position as closed. If the
  names do not match, its `set_open` raised every time and the caller
  swallowed it, so the TL light "would never be gated at all, for a whole
  overnight run" (`tools/light_check.py`).
- Colibri: six LEDs, 385, 430, 475, 511, 567, 630 nm (`NumberOfLEDs`,
  `LED[i]`). Each LED casts to `IMTBFluorescenceLED` (`Wavelength`,
  `GetOnOff`/`SetOnOff`) and to `IMTBContinual` (intensity, unit "%", 0 to
  100). Manual mode is `SetOperationMode(LEDLight, Continuous, mode,
  timeout)`. The predecessor lights one LED at a time and switches every
  other one off.
- **Phototoxicity.** "A real overnight experiment killed the embryos … The
  setup dose was the experiment." Light outside the exposure is ~300× the
  dose needed. The predecessor gates the LEDs to the exposure, switches the
  light off on every exit path (end of live, run start and stop, atexit,
  browser session end), and shows a failed switch-off as "LIGHT MAY STILL
  BE ON".
- Timeouts: axes and LEDs 10 000 ms, changers and objective 30 000 ms.

### 1.2 unicore in pymmcore-plus 0.18.1 (measured 2026-11-16)

Measured in a one-off script against `.venv`'s pymmcore-plus 0.18.1
(pymmcore 12.5.0.75.0), the latest release:

- `UniMMCore.loadSystemConfiguration` runs lines prefixed `#py ` as normal
  commands; `#py pyDevice,<label>,<module>,<Class>` imports the module and
  calls `Class()` **with no arguments**. Pre-init properties, `Property`
  lines, `Label` and `ConfigGroup` lines work with the prefix. A plain
  `CMMCorePlus` reads the same file **without a word** and loads nothing but
  `Core`. `#py Property,Core,Focus,Z` and `#py Property,Core,Shutter,Sh`
  fill the slots.
- The file is read with `path.read_text()`, without an encoding: cp1252 on
  Windows.
- Base classes and their abstract methods: `StageDevice`
  (`set_position_um`, `get_position_um`, `home`, `stop`, `set_origin`),
  `XYStageDevice` (`set_position_um(x, y)`, `get_position_um`, `home`,
  `stop`, `set_origin_x`, `set_origin_y`), `StateDevice` (`get_state`,
  `set_state`; positions and labels passed to `__init__`), `ShutterDevice`
  (`get_open`, `set_open`). `Device.busy()` defaults to `False`;
  `initialize()` and `shutdown()` default to no-ops.
- **Every core call on a Python device holds that device's own
  non-reentrant lock** (`with dev:`): set, get, `deviceBusy`, properties,
  every poll of `waitForDevice`, and `unload`. `stop` and `home` do not.
  So a synchronous `set_position_um` blocks `getPosition` and `deviceBusy`
  for the whole move, and a device method that calls the core on its own
  label deadlocks (and hangs the interpreter's exit).
- An exception raised by `set_position_um` reaches the caller of
  `setPosition` unchanged (a `RuntimeError` stays a `RuntimeError`); one
  raised by `busy()` ends `waitForDevice` with that exception (after
  0.208 s for a 0.2 s worker).
- A failing `initialize()` is **only logged**:
  `initializeAllDevices()` returns, and
  `getDeviceInitializationState(label)` reads `InitializationFailed`.
- A `StateDevice` built with one placeholder position can be given its
  positions in `initialize()`: `assign_label_to_position(i, label)` for
  each, then `get_property_info(Keyword.State).allowed_values =
  list(range(n))`; `getNumberOfStates`, `getStateLabels`, `setState`,
  `setStateLabel` then see exactly those, and the placeholder label is
  refused.
- `@pymm_property` shares one `PropertyInfo` across every instance of a
  class; `register_property` is per instance.
- `core.stop(label)` reaches the device's `stop()` while a blocking set
  runs.

### 1.3 What 0.18.1 lacks

- **pymmcore-plus#635**: `getProperty("Core", "Shutter")` (and `Focus`,
  `XYStage`) reads `""` for a Python device, and `setProperty("Core",
  "Shutter", <python device>)` raises `ValueError` — so a channel preset
  that sets `Core,Shutter` to the Colibri or the TL shutter fails on
  `setConfig`. The `.cfg`'s slot lines and `setShutterDevice` work.
- **pymmcore-plus#629**: after a Python `StateDevice` moves, the core's
  property *cache* keeps the old `State` and `Label`; the live
  `getState`/`getStateLabel` are right. MMCore's pixel-size match reads the
  cache, so the pixel size after an objective change is stale.

Both are merged upstream, unreleased. ADR-0007 point 5: #25 is built and
tested on 0.18.1 against the fake MTB; #27 needs the release.

## 2. Module map

```
src/smc/hardware/core.py                     (edit) §3: UniMMCore when the .cfg has #py lines
src/smc/hardware/backends/zeiss_mtb/
    __init__.py                              (new)  docstring; re-exports nothing that imports .NET
    api.py                                   (new)  §4: the seam — Protocols, value types, MTBError
    dotnet.py                                (new)  §5: the seam over MTBApi.dll (pythonnet); imported lazily
    session.py                               (new)  §6: the process-wide session owner
    devices.py                               (new)  §7: the unicore devices
src/smc/testing/fake_mtb.py                  (new)  §9: FakeMTB, the fake stand's .cfg
src/smc/testing/fixtures.py                  (edit) §9: zeiss_fake_microscope
profiles/zeiss-observer7.toml, .cfg          (new)  §10
pyproject.toml                               (edit) mypy override for clr, System, ZEISS
tests/contracts/conftest.py                  (edit) §9: the zeiss-fake backend
```

Issue #26 adds (§11):

```
src/smc/hardware/capabilities.py             (edit) §11.5: FocusReference, FocusStabilized, two Autofocus methods
src/smc/hardware/errors.py                   (edit) §11.5: AutofocusUnsupportedError
src/smc/hardware/backends/mm.py              (edit) §11.5, §11.7: MMAutofocus refuses the one-shot mode; ZInterlock runtime-checkable
src/smc/hardware/backends/mm_stabilizer.py   (new)  §11.6: MMFocusStabilizer
src/smc/hardware/microscope.py               (edit) §11.7: the build, the slot, the interlock
src/smc/hardware/backends/zeiss_mtb/         (edit) §11.3, §11.4: the seam, the .NET adapter, MTBDefiniteFocus
src/smc/testing/fake_mtb.py                  (edit) §11.3: FakeFocusStabilizer
profiles/zeiss-observer7.toml, .cfg          (edit) §11.7
```

Nothing outside `smc.hardware.backends.zeiss_mtb` imports `clr`, `System`
or `ZEISS`, and only `dotnet.py` does, inside functions. `smc.testing`
imports `api` and `session`, never `dotnet`.

## 3. The core opener — `core.py` (extends M1 §6)

```python
def declares_python_devices(config: Path) -> bool:
    """Whether a line of ``config``, stripped of leading spaces, starts with ``#py ``."""


def _new_core(
    adapter_search_paths, *, python_devices: bool = False
) -> tuple[CMMCorePlus, str]: ...
```

- `declares_python_devices` reads the file's **bytes** (`b"#py "` at a line's
  start, after `lstrip(b" \t")`), never text: a `.cfg` saved in cp1252 has
  bytes that UTF-8 refuses (FM-05, FM-80).
- `open_core(config, …)` resolves `config` first, then builds the core
  with `python_devices=declares_python_devices(path)`. `UniMMCore` is
  imported from `pymmcore_plus.experimental.unicore` inside `_new_core`,
  only when asked: the Nikon stands and the demo never import unicore
  (ADR-0007 point 2). `new_core()` (public, `smc config build`) and
  `status()` stay plain.
- After a `UniMMCore` has loaded the file, the opener reads
  `getDeviceInitializationState(label)` for every loaded device; any that is
  not `InitializedSuccessfully` makes the open fail: the core is closed
  (`close_core`) and a `CoreError` names every such device, in load order,
  and says that the device's own ERROR line in the log carries the cause.
  unicore only logs a failing `initialize()` (§1.2), so without this the
  stand opens with a device that does nothing.

## 4. The seam over MTB — `zeiss_mtb/api.py`

The devices speak to MTB only through these Protocols. `dotnet.py`
implements them over `MTBApi.dll`; `smc.testing.fake_mtb` implements them
in Python. Every call is synchronous and may block; every failure is an
`MTBError`.

```python
class MTBError(RuntimeError):
    """MTB refused a call or failed in it; the text names the component and the call."""


class MTBSessionError(MTBError):
    """The process's session cannot serve: logged out, or a second session refused."""


@dataclass(frozen=True)
class AxisInfo:
    min_um: float
    max_um: float
    step_um: float
    typical_deviation_um: float
    max_deviation_um: float


@dataclass(frozen=True)
class ChangerElement:
    position: int  # MTB's, 1-based
    name: str
    element_type: str  # "None" for an empty objective slot


class MTBAxis(Protocol):
    mtb_id: str

    def info(self) -> AxisInfo: ...
    def position_um(self) -> float: ...
    def measurement_origin_um(self) -> float: ...  # §15 D8
    # returns MTB's own return value
    def move_um(self, target_um: float, timeout_ms: int) -> bool: ...


class MTBChanger(Protocol):
    mtb_id: str

    # MinPosition..MaxPosition, in order
    def elements(self) -> tuple[ChangerElement, ...]: ...
    def position(self) -> int: ...  # 1-based
    def move(self, position: int, timeout_ms: int) -> bool: ...


class MTBLED(Protocol):
    wavelength_nm: int

    def is_on(self) -> bool: ...
    def set_on(self, on: bool, timeout_ms: int) -> None: ...
    def intensity_pct(self) -> float: ...
    def set_intensity_pct(self, pct: float, timeout_ms: int) -> None: ...


class MTBLEDController(Protocol):
    mtb_id: str

    def leds(self) -> tuple[MTBLED, ...]: ...  # in MTB's order
    def operation_mode(self) -> tuple[str, str]: ...  # operation, trigger (§16)
    def set_manual_mode(self, timeout_ms: int) -> bool: ...  # MTB's answer (§16)


class MTBApi(Protocol):
    def login(self) -> None: ...
    def logout(self) -> None: ...
    def axis(self, mtb_id: str) -> MTBAxis: ...  # MTBError naming the id when absent
    def changer(self, mtb_id: str) -> MTBChanger: ...
    def led_controller(self, mtb_id: str) -> MTBLEDController: ...
```

`MTBError` is a `RuntimeError` so that the layer's `as_hardware_errors`
turns it into a `HardwareError` naming the role and the call (FM-79); a
device never raises anything else out of a core call except `ValueError`
for a value outside a property's range, which unicore raises itself.

Timeouts, decided (§1.1 and FM-10): `AXIS_TIMEOUT_MS = 60_000` (a traverse
of the plate; the predecessor's 10 s was for short moves),
`CHANGER_TIMEOUT_MS = 30_000`, `LED_TIMEOUT_MS = 10_000`, constants in
`api.py`.

## 5. The .NET seam — `zeiss_mtb/dotnet.py`

```python
DEFAULT_MTB_API = Path(
    r"C:\Program Files\Carl Zeiss\MTB 2011 - 2.12.0.7\MTBApi\MTBApi.dll"
)


def connect(
    dll: Path = DEFAULT_MTB_API, runtime_config: Path | None = None
) -> MTBApi: ...
```

- `connect` imports `clr` (pythonnet) and `ZEISS.MTB.Api` inside the
  function; a missing pythonnet, a missing DLL or a failing load is an
  `MTBSessionError` that says which (`pip install smc[zeiss]`, the path
  tried). It returns a `DotNetMTB`, not yet logged in.
- Ported from mtb.py **with its tests**: the login (client id from the
  return value or the tuple), `GetRoot`, `GetComponent` with `None` as
  absent, the interface casts, `resolve_mode` (the enum member, never an
  int), the µm unit found among the units offered (a component that offers
  none is an `MTBError`), `GetElement(position - 1)`, the LED arguments
  built from the reflected overload signature (`_args_for`), and the
  out-parameters taken from the returned tuple.
- Every .NET call is wrapped: any exception becomes an `MTBError` naming the
  component id and the call, chained `from exc` (pythonnet raises .NET
  exceptions that are no `RuntimeError`, FM-113).
- The adapters take the .NET objects and a namespace object for the enums
  as arguments, so the tests drive them with duck-typed fakes on any OS, as
  the predecessor's `tests/test_mtb.py` does; only `connect` needs Windows.
- No clamping and no tolerance logic here: `move_um` returns MTB's bool and
  the device judges it (§7.3).
- **The profile names the DLL** (#873). The Observer 7's PC runs MTB 3.14
  since 2026-12-01, which has no `MTBApi\` folder, so a stand's profile may
  name its `MTBApi.dll`: `[zeiss] mtb_api_dll`, resolved like every path key
  and not looked for at profile load. `Microscope.open` hands it to
  `session.set_api_dll` before `open_core`, since the first Python device
  logs in while the `.cfg` loads; the session's default factory passes it to
  `connect`. A path set once the DLL is loaded (a login, or a login that
  failed after `connect` returned: .NET does not unload an assembly) is a
  WARNING naming both and changes nothing (one login per process, §1.1). A
  profile without the key sets the default back, in a process that imported
  the Zeiss session already; a Nikon profile imports nothing of it. `connect` logs
  `MTB API: <path>` at INFO before the load, and a missing file names the
  key to fix, never falls back to the default. `DEFAULT_MTB_API` stays 2.12's:
  a profile without the key changes nothing for a PC that runs 2.12.
- **The profile names the .NET runtime** (#878). MTB 3.14 is a .NET 8 stack,
  while pythonnet loads .NET Framework 4.8.1 by default on Windows, which has
  no `System.IAsyncDisposable`: every device failed at `MTBConnection()` with
  a `TypeLoadException` (Zeiss session 1, 2026-12-08). `[zeiss]
  mtb_runtime_config` names the `MTBService.runtimeconfig.json` that ships
  next to `MTBApi.dll` (not a file of ours: it follows the MTB install), and
  `connect(dll, runtime_config=...)` loads `pythonnet.load("coreclr",
  runtime_config=...)` **before** the first `import clr` of the process, which
  `connect` alone does. It reads the runtime first, since `pythonnet.load`
  returns at once when one is loaded, and remembers the file it set coreclr up
  from (`get_runtime_info()` cannot say, and answers coreclr after a load that
  failed halfway, since pythonnet sets its runtime before it initialises
  `Python.Runtime.dll`): coreclr it loaded goes on (the page's reconnect), or
  is loaded again when it had not finished; another file is a WARNING naming
  both, since the process keeps the first (FM-315, applied to the runtime);
  coreclr that something else set up (`PYTHONNET_RUNTIME`) is left alone. Any
  other runtime, a missing file or a load that fails is an `MTBSessionError`
  naming the file and the key, never a fall back to .NET Framework. The key
  travels as `mtb_api_dll` does: `Microscope.open` hands it to
  `session.set_runtime_config`, the default factory passes it to `connect`,
  another file once a DLL is loaded is a WARNING there too, and a profile
  without the key changes nothing (.NET Framework, MTB 2.12). `connect` logs
  `MTB .NET runtime: coreclr, <path>` at INFO; without the key it logs the
  runtime read back from pythonnet after `import clr` (`.NET Framework (not set
  by the profile)`), `netfx (default)` only when it cannot be read.

## 6. The session owner — `zeiss_mtb/session.py`

```python
class MTBSession:
    def axis(self, mtb_id: str) -> MTBAxis: ...
    def changer(self, mtb_id: str) -> MTBChanger: ...
    def led_controller(self, mtb_id: str) -> MTBLEDController: ...
    def register_darkener(self, label: str, darken: Callable[[], None]) -> None: ...
    def unregister_darkener(self, label: str) -> None: ...


LOGOUT_TIMEOUT_S: float  # 20.0
LOGIN_TIMEOUT_S: float  # 60.0 (#1039)
MTB_STUCK: str  # "MTB STUCK": the words every text about a stuck MTB starts with
MTB_RECOVERY_LINES: tuple[str, ...]  # PowerShell, one command a line, pasted as it is
MTB_RECOVERY: str  # a header line ending with a colon, then MTB_RECOVERY_LINES


def shared() -> MTBSession: ...
def use_api_factory(factory: Callable[[], MTBApi]) -> AbstractContextManager[None]: ...
def take_unreachable_diagnosis() -> str | None: ...
```

- **One session per process (ADR-0007 point 3).** `shared()` returns the
  process's session, creating it and logging in on the first call, under a
  module lock, so two devices initialised in parallel (unicore initialises
  on a thread pool, §1.2) log in once. The default factory is
  `dotnet.connect`. Components are looked up once and cached by id.
- **Logged out only at process exit.** The first login registers an
  `atexit` handler that runs every registered darkener (§8), switches off
  every LED of every LED controller the session handed out, then logs out.
  Nothing else logs out: not `Microscope.close()`, not a device's
  `shutdown()`, not *Disconnect*. After the logout, `shared()` and every
  component call raise `MTBSessionError("MTB was logged out; it cannot log
  in twice in one process")`.
- **The logout is bounded (#967).** On 2026-12-10 one process of 46 never came
  back from MTB's `Logout` (its `DisconnectFromRtSystem`, 1.83 s when it
  returns): Ctrl-C did nothing for 4 min, and once the process was killed MTB
  accepted no client until its server process was stopped by hand (F8 of #966).
  So the logout runs on a daemon thread that the exit handler waits for, for
  `LOGOUT_TIMEOUT_S` (20 s: a whole process takes about 15 s, its open 12 s, so
  a normal logout takes no more than about 3 s). A logout that has not returned
  is one ERROR, which says that MTB is stuck in it and accepts no client until
  it is restarted, whether the light was cut, and the recovery
  (`MTB_RECOVERY`, below). The ERROR starts with `MTB STUCK` (`MTB_STUCK`), as
  does every text an operator reads about a stuck MTB, so that a search of a
  command's output finds it however many lines follow (#1039: the first ERROR was
  missed, 20 s after a correct result, as the last of many lines). Every path that logs
  out is bounded, a fake stand's close included; only the handler registered for
  the interpreter's exit (`_at_interpreter_exit`) ends the process, through
  `os._exit(1)`, after the log and the streams are flushed. It does skip the
  other `atexit` handlers (the core's detach, pythonnet's unload), which would
  wait behind the stuck .NET thread: the camera's driver is released by the OS,
  and the light was cut first. The command's own exit code is lost on that
  path, and 1 says why. The wait is made of slices of 0.5 s, so that a Ctrl-C
  is heard on Windows (FM-83). A Ctrl-C met in the wait is raised after the
  ERROR (which then says "may be stuck": a healthy logout can be interrupted
  too), and the process still ends. An interpreter that refuses a new thread at
  shutdown gets a WARNING and the logout on the calling thread, without a bound.
  The darkeners and the LED switch-offs that run before the logout are not
  bounded (follow-up of #967).
- **The login is bounded too (#1039).** The next command after a stuck logout
  connected to the pipe, which still existed, and waited for more than 2 min each
  time with no message, until Ctrl-C (Zeiss session 3, F11). `shared()` still
  holds the module lock while it logs in, so that devices that initialise at
  the same time log in once, but `api.login()` runs on a daemon thread
  (`mtb-login`) that it waits for, in slices of 0.5 s (FM-83), for
  `LOGIN_TIMEOUT_S` (60 s: a normal open takes about 12 s, 24 s was seen once,
  so 2.5 times the slowest seen; read at call time). The bound covers the whole
  of `api.login()` (the connection, `Login`, `GetRoot`, which initialises the
  stand), not the factory's local DLL load. A failure the thread kept is raised
  on the calling thread and classified as before (a refused login stays one
  line). A thread that cannot be started is a WARNING and the login runs inline,
  without a bound. The hand-over between the thread and the caller is decided
  under one small lock: a login that returns at the instant of the bound is
  adopted, and one that returns later is logged out again by its own thread
  (best effort, a WARNING), never adopted and never lost.
- **A login that did not return is final for the process.** `shared()` sets the
  one line `MTB STUCK: MTB's login did not return within 60 s ...`, leaves a note
  (below), registers `_end_process_after_stuck_login` with `atexit`, and raises it
  as an `MTBSessionError`; every later `shared()` of the process raises the same
  line at once, with no wait and no new login, so that a load of ten devices
  waits one bound and not ten (a refused login keeps its ten retries: it is
  quick, and a stand that comes back during the load is reached). The page's next
  *Connect* fails at once too, and needs a new `smc ui` after the recovery: that
  is the price of a thread still in .NET, and a retry on top of it would wait out
  a second bound for nothing. At interpreter exit the process ends through
  `os._exit(1)` after the log and the streams are flushed, as a stuck logout's
  does (the same `_end_process`, with `"login"` in its ERROR): a daemon thread
  stuck in .NET is what hung a stuck logout's finalisation for 4 min, and the
  same is assumed here (not measurable offline). Nothing was lit: no device
  initialised. A Ctrl-C into the wait is raised after the same state is set
  (`MTB STUCK (not confirmed)`: a healthy login can be interrupted, and no note
  is left for it; its text says that this process makes no other login, to run the
  command again in a new one, and the recovery only if that one hangs too); a
  Ctrl-C met after the login returned is raised once the session exists (FM-71).
  A fake stand opened with `use_api_factory` starts with a clean state, and its
  exit gives back the state it found, so that a fake stand never ends pytest
  (FM-46) and never forgets, or inherits, a real login that is stuck.
- **The recovery is a block.** `MTB_RECOVERY_LINES` is a tuple of ASCII PowerShell
  lines, plain literals, to be pasted as they are into an administrator
  PowerShell on the stand's PC: take the running `MTBService*`, stop
  `ZISProtocolServerx64` and the service, loop until the service, the process and
  the pipe `MTBServer` are all gone (`Get-Service` reads `Stopped` about 15 s
  before the old process and its pipe, #1036: 2 min instead of the 5 of the hand
  recovery; one dot a turn shows that it waits), start the service. `MTB_RECOVERY`
  is a one-line header that ends with a colon (it says to check first that no
  other client uses the stand, since the block stops MTB under it, and never
  `Restart-Service`), then those lines and nothing after them. The diagnosis (`take_unreachable_diagnosis`, for a stuck login or a
  refused one) is a first line that starts with `MTB STUCK`, then the block, so a
  `CoreError` is more than one line: the CLI's `_fail` prints it as it is, and the
  page's `pre-wrap` panes keep the breaks, since the Connect outcome alone is not
  made one line (#1102). The page says "run the command again" as "restart smc":
  a login that did not return is final for the process. The same lines are in
  `docs/hardware/zeiss-observer7.md`, and a test compares them.
- **A note of a stuck MTB (#1039).** The only thing that tells a stuck server from
  a healthy one before connecting is what the process that left it knew (MTB's pipe
  is there while MTB is healthy). A process whose logout, or whose login, did not
  return (not a Ctrl-C) writes `<stand data>/zeiss-mtb-stuck.json` (`stuck_note`:
  `kind`, `at_utc`, `pid`, `process`), where `<stand data>` is the folder the
  calibrations are kept in (`$SMC_STAND_DATA`, else `~/.smc/stand-data`; the rule
  is copied from `smc.plugins.kept` and a test pins that they agree), which a
  stand's PC sets for both accounts. It is written to a sibling file and replaced
  into place (FM-38), and never raises (FM-49). The next login of a process says it
  once, before it connects, as a WARNING that starts with `MTB STUCK`, with the
  block; the command is **not refused** (the login is bounded, and the operator may
  have done the recovery already). A login that returns clears the note; one that
  fails keeps it. A note that cannot be read is said with its path. Only the real
  connection reads, writes or clears it (a fake stand, even on the stand's own PC,
  never does). On a PC where `SMC_STAND_DATA` is set for one account only the hang
  is read only by that account.
- A login that fails leaves no session: the next `shared()` tries again (the
  stand was off; it is now on). Only a logout, and a login that did not return,
  are final.
- **A login MTB refuses with `Not possible to connect to MTB server`** (its
  service is not running, or an earlier client is stuck in its logout) is one
  line: .NET's text is about 100 lines per attempt and ten devices try, so the
  full text goes to DEBUG and the `MTBError` is the first line, not chained.
  `take_unreachable_diagnosis()` returns, once, the diagnosis of the last login
  when it failed that way (cause, `MTB_RECOVERY`), and `None` otherwise or after a
  later login; `Microscope.open` appends it to the `CoreError` of the failed
  load, so that the CLI's one `✗` line and the page carry it once. Each device's
  own `did not initialise` line stays, and each still tries the login, so a
  stand that comes back during the load is reached.
- **For tests, and the `[fake_mtb]` stand**: `use_api_factory(factory)` makes
  `shared()` build its session from `factory` inside the block. It refuses to
  enter (`MTBSessionError`) while a session made by another factory exists. On
  exit it runs that session's exit handler (darken, logout), unregisters it
  from `atexit`, and forgets the session, so the next block starts clean
  (FM-46); the DLL and the .NET runtime the process was set to, and the "a DLL
  was loaded" that a login which failed after the load leaves, go back to what
  they were when the block was entered, so that a block loading none does not
  erase a failed real login's (FM-315, #902). The one production caller is
  `Microscope.open` for a profile with a `[fake_mtb]` table (m1 §8), which turns
  the refusal into a `CoreError` naming the stand that holds the session.

## 7. The devices — `zeiss_mtb/devices.py`

### 7.1 Classes and labels

| Class | Base | MTB id(s) | Label in the `.cfg` | Role |
|---|---|---|---|---|
| `MTBXYStage` | `XYStageDevice` | `MTBStageAxisX`, `MTBStageAxisY` | `XYStage` | `xy_stage` |
| `MTBFocus` | `StageDevice` | `MTBFocus` | `Focus` | `focus` |
| `MTBPiezo` | `StageDevice` | `MTBPiezoFocusCan` | `Piezo` | none |
| `MTBObjectiveChanger` | `StateDevice` | `MTBObjectiveChanger` | `Objective` | `objective_turret` |
| `MTBReflectorChanger` | `StateDevice` | `MTBReflectorChanger` | `Reflector` | `filter_turret` |
| `MTBSideportChanger` | `StateDevice` | `MTBSideportChanger` | `Sideport` | `light_path` |
| `MTBCondenserChanger` | `StateDevice` | `MTBCondenserContrastChanger` | `Condenser` | none |
| `MTBTLShutter` | `ShutterDevice` | `MTBTLShutter` | `TLShutter` | none |
| `MTBColibri` | `ShutterDevice` | `MTBFLLEDController` | `Colibri` | `shutter`, `light_source` |

The MTB id is a class attribute (`MTB_ID: ClassVar[str]`), since unicore
builds a device with no arguments; one class per changer, sharing a private
base `_MTBChanger`, and `MTBFocus` and `MTBPiezo` sharing `_MTBZAxis`. The
Colibri is a `ShutterDevice`, not the `GenericDevice` the issue first named
(decided with the owner, 2026-11-16): the layer switches a light source
only when it is `Shutter`-typed (`MMLightSource.set_on`), and Micro-Manager's
auto-shutter, which limits the light to the exposure, opens the core's
shutter.

### 7.2 Rules every device follows (ADR-0007 point 6)

1. **The session is found in `initialize()`**, through `session.shared()`;
   nothing reaches MTB in `__init__`. `initialize()` raises an `MTBError`
   with a diagnosis (absent component, stand off, pythonnet missing) and
   logs it at ERROR first, since unicore only logs it and the opener (§3)
   names the device.
2. **A device never calls the core** (no `self.core.…`): unicore's device
   lock is not reentrant (§1.2).
3. **A move returns at once.** `set_position_um` and `set_state` validate
   the target, start the synchronous MTB call on a worker thread owned by
   the device, and return; `busy()` is `True` while that worker runs. This
   is what keeps reads from waiting behind a move: unicore holds the
   device's lock for the length of the set call. A shared private helper,
   `_Mover`, holds the worker, its own `threading.Lock`, and the outcome.
4. **A move that failed is raised once, by the next `busy()`** once its
   worker has ended (`MTBError` naming the device, the target and MTB's
   answer), and logged at ERROR when it happens; `waitForDevice` then
   raises it (§1.2). A new move while one runs is refused with an
   `MTBError` ("… is moving"); the layer never asks for one.
5. **Reads go to MTB live**, without the mover's lock:
   `get_position_um` and `get_state` read MTB's position while a move runs
   (a position between the start and the target is the truth then, FM-195).
   Whether MTB answers a read while a synchronous move of the same
   component runs is not known; #27 measures it (§12).
6. **`stop()` cannot stop what MTB is doing**: MTB has no axis stop (§1.1).
   It cancels what the device has not yet sent (the Y leg of an XY move,
   §7.3) and logs at WARNING that the move sent runs to its end. The
   profile declares `stop_refused_by = ["xy_stage", "focus"]`, so the layer
   cuts long moves into segments (M2 §11.12) and its stop contract holds.
7. **`home()`, `set_origin()`, `set_origin_x()`, `set_origin_y()` raise
   `MTBError`**: smc never homes or redefines the stand's origin.
8. **Errors**: only `MTBError` (or unicore's own `ValueError`) leaves a
   device; every other exception from the seam is wrapped, chained.
9. **Shutters are synchronous.** `set_open` of the TL shutter and of the
   Colibri runs in the call (a switch takes milliseconds to a fraction of a
   second); only the shutter's own reads wait behind it. Micro-Manager's
   auto-shutter does not reach them, since it acts on C++ devices only: the
   layer's snap opens them for the exposure (§13.2, session 2's P2).

### 7.3 Axes

- **Units**: µm, as MTB reports them in its µm unit; no conversion.
- **Range**: a target outside `[info.min_um, info.max_um]` is refused with
  an `MTBError` naming the range; never clamped (a clamp reads as success).
- **Arrival**, a pure function in `devices.py`:
  `arrived(target_um, read_um, info) -> bool` is `abs(read_um - target_um)
  <= max(info.step_um, info.typical_deviation_um, 1e-6)`. A target already
  arrived at is not sent (MTB returns `False` for a zero-distance move). A
  `move_um` that returns `False` is an arrival if the readback has arrived,
  otherwise a failure; one that returns `True` is checked the same way,
  with `info.max_deviation_um` as the bound, and a readback beyond it is a
  failure (FM-167).
- **`MTBXYStage`** moves X, then Y, as two synchronous MTB moves in one
  worker; an axis already arrived is skipped. The soft limits are a
  rectangle, so both legs of the L stay inside it. `get_position_um()`
  returns `(x, y)` read live. `stop()` during the X leg cancels the Y leg.
- **`MTBFocus`, `MTBPiezo`**: one axis each. `is_continuous_focus_drive()`
  stays `False`.

### 7.4 Changers

- **States are MTB positions minus `MinPosition`** (0-based for
  Micro-Manager, 1-based for MTB).
- **Positions and labels are set in `initialize()`** (§1.2): the device is
  built with `{0: "Position-1"}`, then reads `elements()` and assigns every
  position. **A label is the element's name, stripped**; an empty name is
  `"Position-<n>"`; a name that two positions share (the condenser's and
  the reflector's "none") becomes `"<name> (<n>)"` for each of them, with
  `<n>` MTB's 1-based position.
- `set_state` is a move (§7.2 rule 3) with `CHANGER_TIMEOUT_MS`; a `False`
  from MTB with the position unchanged is a failure. The objective turret's
  confirmation is the layer's (`turret_requires_confirm`), unchanged.
- The magnification of an objective is not read in #25 (no pixel size is
  derived from it: §10).

### 7.5 TL shutter — `MTBTLShutter`

- **Open is found by name, or the device does not initialise.** The changer
  must have exactly two positions and exactly one element whose stripped,
  case-folded name is `"open"`; closed is the other position. Anything else
  is an `MTBError` in `initialize()` that lists the element names: a TL
  shutter that cannot be gated is a failed connect, never a swallowed error
  at every exposure (§1.1).
- `set_open(open)` moves to that position synchronously and checks the
  readback; `get_open()` reads MTB's position live.

### 7.6 Colibri — `MTBColibri`

One LED at a time (decided with the owner, 2026-11-16).

- Properties, registered per instance with `register_property` (§1.2):
  - `LED`: allowed values `"None"` and one `"<nm>nm"` per LED in MTB's
    order (`"385nm"`, …, `"630nm"`), set in `initialize()`; default
    `"None"`.
  - `Intensity`: float, limits 0 to 100 (%), default `0.0`; the intensity
    the selected LED is lit at. `[light_source] intensity_property =
    "Intensity"` points the layer's knob at it.
- `set_open(True)`: refused with an `MTBError` when `LED` is `"None"`;
  otherwise manual mode (read first, sent only when MTB does not read it:
  §16), every other LED off, the selected LED's intensity, the selected LED
  on, then a readback. A failure in any step switches every LED off (each
  tried) and raises.
- `set_open(False)`: **every** LED off, not only the selected one, each
  tried even when one fails (FM-49); the failures are raised together in
  one `MTBError` after the last attempt.
- `get_open()`: `True` when any LED reads on, so light from any LED reads
  as open.
- Setting `Intensity` while open applies it to the lit LED at once; setting
  `LED` while open lights the new LED and switches the old one off; setting
  `LED` to `"None"` while open closes.

## 8. The light on every exit path

The phototoxicity lesson (§1.1), as code. Each step is idempotent:
switching a light off can only ever be safe.

1. **`initialize()`** of `MTBColibri` and `MTBTLShutter` darkens first (every
   LED off; the TL shutter closed), so a stand left lit by ZEN or a crash
   starts dark. A failure there fails the initialise.
2. **`shutdown()`** (every unload: `Microscope.close()`, *Disconnect*,
   `close_core`, the end of `with Microscope.open(…)`) darkens, then
   unregisters the device's darkener. It never raises, since the unload of
   the other devices must go on; a failure is logged at ERROR as
   `LIGHT MAY STILL BE ON: <label>: <cause>`. If a move's worker still runs
   (an axis or a changer), `shutdown()` waits for it up to its MTB timeout,
   then logs and returns.
3. **Process exit**: each lit device registers a darkener with the session
   in `initialize()`; the session's `atexit` handler runs every darkener
   still registered, then switches off every LED of every controller it
   handed out, then logs out (§6). Each step is tried whatever the others
   do; each failure is logged at ERROR with the same `LIGHT MAY STILL BE
   ON` text. The logout is bounded and the light is cut before it, never
   behind it: a logout that does not return (#967) ends the process after the
   ERROR of §6, with the light already off. That ERROR says so only when every
   darkener and every LED went off; otherwise it points at the `LIGHT MAY STILL
   BE ON` lines above it.
4. **During imaging**, the core's shutter slot (the `.cfg`'s `Core,Shutter`
   line, then each channel's) is the device that lights a frame, and the
   layer's snap opens it for the exposure and closes it after (§13.2).
   *Corrected 2026-12-11:* this item said that Micro-Manager's auto-shutter
   lights it and that nothing was new in the layer. Session 2 measured that a
   snap does not light the Colibri (P2): MMCore's auto-shutter acts on C++
   devices only, and these are Python devices.

Not covered, and said so in the PR: a process killed without its `atexit`
(a hard crash, a kill from the task manager) leaves the light as it was;
`Microscope.stop()` does not darken (§0). *Added 2026-12-14:* the page's STOP
and *Light off* (and `smc light off`, in a new process too) close every
shutter the snap's gate may open (§14); `Microscope.stop()` itself is unchanged.

## 9. The fake MTB and the contract stand

### 9.1 `smc/testing/fake_mtb.py`

```python
class FakeMTB:  # implements api.MTBApi
    def __init__(self, *, move_s: float = 0.0) -> None: ...

    axes: dict[str, FakeAxis]
    changers: dict[str, FakeChanger]
    colibri: FakeLEDController
    logins: int
    logouts: int


def fake_stand_config(profile_cfg: Path, out_dir: Path) -> Path: ...
```

- The stand as §1.1 describes it: the four axes with their ranges, steps
  and deviations (X, Y at 0.0; focus at 1000.0 µm; piezo at 250.0 µm), the
  five changers with the stand's element names (TL shutter: `"Open"`,
  `"Closed"`), six LEDs.
- A synchronous move sleeps `move_s` and moves in a straight line, so a
  read from another thread during it sees a position between start and
  target. Knobs on each fake component, for the failure tests:
  `refuse_next` (returns `False`, does not move), `fail_next` (raises
  `MTBError`), `deviation_um` (the readback's offset), `absent` (on
  `FakeMTB`: ids that `axis`/`changer` refuse), and on an LED `fail_off`.
  Every call is recorded in order (`calls`).
- Three knobs on `FakeMTB` reproduce what the stand did on 2026-12-10 (#967):
  `unreachable` (every `login` raises `MTBError(UNREACHABLE_TEXT)`, MTB's
  `Not possible to connect to MTB server` in .NET's `ToString()` layout: not
  one-shot, since every device of a load tries the login, and it counts no
  login), and `logout_hangs` with its `logout_released`, a `threading.Event`
  (`logout` records its call, then blocks until the event is set; it counts a
  logout only when it returns). A test that sets `logout_hangs` sets
  `logout_released` in a `finally`, so that no thread outlives it, and patches
  `session._hard_exit` and `session.LOGOUT_TIMEOUT_S` before it reaches the
  exit handler: unpatched, the handler ends pytest with `os._exit`.
- Two more for the next command's side of the same hang (#1039): `login_hangs`
  with its `login_released`, a `threading.Event` (`login` records its call, then
  blocks until the event is set, and goes on as it does otherwise: a released
  login succeeds and counts one). A test that sets `login_hangs` sets
  `login_released` in a `finally` and joins the `mtb-login` thread, so that a late
  login logs nothing into the next test, and patches `session._hard_exit`,
  `logging.shutdown` and `session.LOGIN_TIMEOUT_S` (and captures what
  `session.atexit` is given) before it reaches a stuck login: the handler a stuck
  login registers ends pytest with `os._exit` too. The note is tested through a
  fake served as `session._default_factory`, with no `use_api_factory` block
  (the real connection's path); a block is a fake stand, which never reads,
  writes or clears it.
- `fake_stand_config` writes the profile's `.cfg` with every line that is
  not a `#py` line or a `Property,Core,Initialize` line dropped: the
  contract stand runs **the profile's own device lines**, without the PVCAM
  camera, so it needs no Micro-Manager adapter and runs on every CI job.
  It writes UTF-8 (ASCII content, §10).
- The frame of the focus (#968): `FakeAxis.origin_um` and `origin_fails`,
  `FakeMTB`'s `focus_origin_um` and `first_turn_origin_um`, and
  `FakeMTB.next_process()`, as §15 D8 fixes them.

### 9.2 `zeiss_fake_microscope` (`smc.testing.fixtures`)

Inside `session.use_api_factory(lambda: fake)`, it opens a `Microscope` on
`Profile.load("zeiss-observer7")` with `[micromanager] config` replaced by
`fake_stand_config(...)` in `tmp_path`, yields it, and closes it. It is
added to `tests/contracts/conftest.py`'s `backend` params as `zeiss-fake`
and to `_STANDS`. The stand has no camera and no autofocus; the contracts
skip what a stand lacks, as they do already.

A contract that fails on `zeiss-fake` **only** because of pymmcore-plus#629
or #635 (§1.3) gets `pytest.mark.xfail(strict=True, reason=…)` under a
condition on `pymmcore_plus.__version__` being 0.18.1 or older, so that the
release turns it red until the mark goes; the Report lists each such mark.
Any other failure is a defect of #25.

### 9.3 The Zeiss-like demo stand (#867)

The same Python devices over `FakeMTB`, with the demo camera and a
synthetic 24-well plate, opened from a profile: `profiles/demo-zeiss.toml`
and its `[fake_mtb]` table, so that `smc run`, `smc ui` and `smc doctor`
reach it as they reach `demo-sample`. Decided in M1 §8, *The Zeiss-like
demo stand*. `FakeMTB` gains `focus_um` (where its focus axis starts; 1000.0
by default, as above). The contract stand `demo-zeiss` runs beside
`zeiss-fake`, which keeps no camera and the stand's own profile.

## 10. Profile and configuration

`profiles/zeiss-observer7.cfg` — **ASCII only** (unicore reads it as cp1252
on Windows, §1.2):

```
# Zeiss Axio Observer 7: MTB 2011 components as pymmcore-plus unicore
# Python devices (ADR-0007, docs/design/m4-zeiss.md); Prime 95B on PVCAM.
# ASCII only: UniMMCore reads this file without an encoding.
Property,Core,Initialize,0
Device,Camera-1,PVCAM,Camera-1
#py pyDevice,XYStage,smc.hardware.backends.zeiss_mtb.devices,MTBXYStage
#py pyDevice,Focus,smc.hardware.backends.zeiss_mtb.devices,MTBFocus
#py pyDevice,Piezo,smc.hardware.backends.zeiss_mtb.devices,MTBPiezo
#py pyDevice,Objective,smc.hardware.backends.zeiss_mtb.devices,MTBObjectiveChanger
#py pyDevice,Reflector,smc.hardware.backends.zeiss_mtb.devices,MTBReflectorChanger
#py pyDevice,Sideport,smc.hardware.backends.zeiss_mtb.devices,MTBSideportChanger
#py pyDevice,Condenser,smc.hardware.backends.zeiss_mtb.devices,MTBCondenserChanger
#py pyDevice,TLShutter,smc.hardware.backends.zeiss_mtb.devices,MTBTLShutter
#py pyDevice,Colibri,smc.hardware.backends.zeiss_mtb.devices,MTBColibri
Property,Core,Initialize,1
Property,Core,Camera,Camera-1
#py Property,Core,XYStage,XYStage
#py Property,Core,Focus,Focus
#py Property,Core,Shutter,Colibri
```

*Revised 2026-12-11 (#862, §13):* the listing above is the first version.
The stand's `.cfg` now ends with `#py Property,Core,Shutter,TLShutter` (the
slot a frame is lit by, in place of the Colibri) and a `Channel` group of two
presets, `BF` and `GFP`, as `#py ConfigGroup,Channel,...` lines (§13.4). It
has no `#py Property` line on a Python device other than the slots (§13.1,
fact 4). The pixel sizes are in the profile (§13.6).

`profiles/zeiss-observer7.toml` — no new key (ADR-0007 point 1):

```toml
[microscope]
name = "zeiss-observer7"
vendor = "Zeiss"
description = "Axio Observer 7: MTB 2011 through pythonnet as unicore devices, Prime 95B on PVCAM (ADR-0007)"

[micromanager]
config = "zeiss-observer7.cfg"
device_timeout_ms = 60000
adapter_search_paths = []

[roles.assign]
xy_stage = "XYStage"
focus = "Focus"
objective_turret = "Objective"
filter_turret = "Reflector"
light_path = "Sideport"
shutter = "Colibri"
light_source = "Colibri"

[light_source]
intensity_property = "Intensity"

[safety]
max_jog_um = 5000.0      # the layer's default, not chosen for this stand
max_z_jog_um = 100.0     # the layer's default, not chosen for this stand
turret_requires_confirm = true
# MTB 2011 has no axis stop: a synchronous SetPosition runs to its end
# (lightsheet-live-tracking-tool, mtb.py). Not measured with smc (#27).
stop_refused_by = ["xy_stage", "focus"]
max_segment_um = 5000.0  # chosen as m2 §11.12 D1: equal to max_jog_um; not measured
max_z_segment_um = 100.0 # chosen as m2 §11.12 D1: equal to max_z_jog_um; not measured
# z_soft_limits_um, xy_soft_limits_um and z_away_from_sample: measured at #27,
# before any move beyond the jog limit.
```

*Revised 2026-12-11:* what #27's sessions 1 and 2 measured, and what the profile
holds of it, is §13.6.

## 11. Definite Focus 2 (#26)

Fixed by `/plan 26` (2026-11-18) on ADR-0007 point 4 (option F1). It
extends M2 §3 (the `Autofocus` capability) and §4 to §9 of this document,
whose rules still hold.

### 11.1 What is known

From the predecessor (`lightsheet-live-tracking-tool`, branch `zeiss`:
`mtb.py`'s `MTBDefiniteFocus`, `mtb_backend.py`, `tools/df2_test.py`) and its
run at the stand on 2026-09-11:

- Component `MTBFocusStabilizer2`; its members appear after the cast
  `IMTBFocusStabilizer2`. Learn: `InitOnCurrentFocusPosition(None, timeout)`,
  the overload with a `Byte[]&` out-parameter, which pythonnet returns as
  `(bool, Byte[])`. Restore: `InitWithStabilizingData(mode, data, timeout)`.
  One shot: `StabilizeNow(mode, timeout)`. `Stop(mode, timeout)`. Continuous:
  `StabilizePeriodically(MTBOnOff, period)`, with a period whose unit MTB
  does not document; `GetStabilizePeriodicallyOnOff()` returns a tuple, the
  on/off first. `GetOperationMode`/`SetOperationMode` take
  `MTBFocusStabilizer2OperationMode.{Exact, Balanced, Fast}`: a precision
  setting, not one shot versus continuous. `GetPiezoFocusUsage()`. `mode` is
  `MTBCmdSetModes.Synchronous`. The predecessor's timeout was 30 000 ms (the
  Micro-Manager wiki recommends 25 s).
- **A reference is an opaque blob**: 9 bytes on the stand, learned in 0.4 s
  (Balanced, with the Fluar 10x/0.50, which `ObjectiveSuitability` called
  "Suitable"). The predecessor kept one per position, as base64, keyed by
  nothing else.
- **DF2 holds a distance from the coverslip, not from the sample**, and on
  this stand it **corrects through the focus drive** (`GetPiezoFocusUsage`
  is Off): disturbed by +5.009 µm on the piezo, `StabilizeNow` moved the
  focus drive by −5.398 µm and the piezo by +0.019 µm, a residual of
  −0.370 µm on the total. The first run looked failed because it watched
  the piezo alone.
- `SignalQuality` read 0 after a successful recovery: it is no health signal.
- **Not measured**: how long `StabilizeNow` takes; whether it answers `False`
  on a success; whether `Stop` ends a synchronous `StabilizeNow` from another
  thread; how far one `StabilizeNow` may move Z; whether a reference holds
  after an objective change; what happens with no coverslip;
  `StabilizePeriodically` at all.
- The predecessor ignored the answers and swallowed the failures (the visit
  then imaged at the commanded Z). This layer does neither.

### 11.2 Scope

DF2 is a unicore `GenericDevice` (§11.4), since unicore has no autofocus
type (§1.2), and the layer reaches it through a vendor-neutral `Autofocus`
implementation over its properties, `MMFocusStabilizer` (§11.6).
`Autofocus` gains `learn_reference` and `stabilize_now` (§11.5).

**One shot only.** In smc, DF2 never holds focus on its own: its periodic
mode is switched off, never on. Continuous stabilisation, as an
engage/lock, is a later issue that measures the period first.

Not in #26: `SetFocusPositionOffset` (an offset on a reference, not verified
at the stand), `FindFocus` (it finds the coverslip, not the sample),
`ObjectiveSuitability`, the tool that visits positions with references and
its "who owns Z" choice (§11.8), the web UI, and the `AutoFocusDevice`
proposal upstream (ADR-0007 point 4: in parallel, not a dependency).

### 11.3 The seam: `api.py`, `dotnet.py`, the fake

```python
STABILIZER_TIMEOUT_MS = 30_000


class MTBFocusStabilizer(Protocol):
    mtb_id: str

    # InitOnCurrentFocusPosition: the reference blob
    def learn(self, timeout_ms: int) -> bytes: ...
    # InitWithStabilizingData: MTB's own answer
    def restore(self, reference: bytes, timeout_ms: int) -> bool: ...
    # StabilizeNow: MTB's own answer
    def stabilize_now(self, timeout_ms: int) -> bool: ...
    def stop(self, timeout_ms: int) -> None: ...
    # "Exact", "Balanced" or "Fast"
    def operation_mode(self) -> str: ...
    def set_operation_mode(self, mode: str) -> None: ...
    def piezo_focus_usage(self) -> bool: ...
    # GetStabilizePeriodicallyOnOff, its first item
    def periodic(self) -> bool: ...
    # StabilizePeriodically(Off, 0)
    def stop_periodic(self, timeout_ms: int) -> None: ...
```

`MTBApi` gains `focus_stabilizer(mtb_id) -> MTBFocusStabilizer` and
`MTBSession` the same method, cached by id as the other components are.

- `learn` returns the blob from the out-parameter; no blob, or an empty
  one, is an `MTBError`. `restore` and `stabilize_now` return MTB's answer:
  the device judges it (§11.4). `operation_mode` returns the member's name;
  `set_operation_mode` takes the member by name (`getattr`, never an int,
  §1.1), and a name that is not one of the three is an `MTBError` listing
  them.
- `dotnet.py`: `DotNetFocusStabilizer`, ported from `MTBDefiniteFocus`
  **with its tests** (the predecessor's `FakeStabilizer`, `tests/test_mtb.py`).
  The cast is to `IMTBFocusStabilizer2` only: the predecessor's fallback to
  `IMTBAutoFocus` is not ported, and a stand without DF2 fails
  `initialize()` naming the cast. The argument shapes are the predecessor's,
  tried in its order; when every shape fails, the `MTBError` names the call
  and each shape tried, chained from the last failure (FM-113). `MTBOnOff`
  is taken as the member. Out-parameters come from the returned tuple.
- `smc.testing.fake_mtb`: `FakeFocusStabilizer`, at `FakeMTB.stabilizer`,
  id `MTBFocusStabilizer2`, refused like any id in `FakeMTB.absent`. It acts
  on `FakeMTB.axes["MTBFocus"]`: `learn` returns a new 9-byte blob at each
  call and records the focus position as that blob's plane; `restore` makes
  a blob it learned the held one (any other blob: `False`); `stabilize_now`
  moves the focus axis to the held blob's plane as `FakeAxis` moves (a
  straight line over `move_s`) and answers `False` with none held; `stop`
  ends a running `stabilize_now` where the axis is. Knobs, as §9.1's:
  `refuse_next` (answers `False`, moves nothing), `fail_next` (raises
  `MTBError`), `piezo_focus_usage = False`, `periodic_on = False`,
  `stop_ignored = False` (a `stop` that ends nothing); every call is in
  `calls`.

### 11.4 The device: `MTBDefiniteFocus`

| Class | Base | MTB id | Label in the `.cfg` | Role |
|---|---|---|---|---|
| `MTBDefiniteFocus` | `GenericDevice` | `MTBFocusStabilizer2` | `DefiniteFocus` | `autofocus` (§11.7) |

Properties, registered per instance (§1.2); unicore refuses a value outside
the allowed ones and a set of a read-only one with `ValueError` (measured,
0.18.1):

| Property | Values | Read | Set |
|---|---|---|---|
| `Action` | `Idle`, `Learn`, `StabilizeNow`, `Stop` | the action whose worker runs, else `Idle` | `Learn`, `StabilizeNow`: start it on the worker; `Stop`: rule 4; `Idle`: nothing |
| `Reference` | base64 text, or `""` | the reference this device learned or restored since `initialize()`; `""`: none | a restore, on the worker; `""` is refused |
| `OperationMode` | `Exact`, `Balanced`, `Fast` | MTB's, live | MTB's, in the call |
| `PiezoFocusUsage` | `On`, `Off`; read-only | MTB's, live | — |
| `Periodic` | `On`, `Off` | MTB's, live | `Off`: `stop_periodic`; `On`: refused (`MTBError`) |

Rules, beside §7.2's:

1. **`initialize()`** finds the component, reads the operation mode (a
   failed cast fails here), and switches `periodic` off when it reads on,
   with a WARNING (another MTB client left it on). `Reference` reads `""`:
   what DF2 held before this process is not this process's to trust (FM-118).
2. **One worker at a time** (`_Mover`, §7.2 rule 3): a learn, a stabilize and
   a restore each run on it, and one is refused while another runs
   (`MTBError` naming the action that runs); `busy()` is `True` while it
   runs and raises its failure once after (§7.2 rule 4). The set returns at
   once, and reads do not wait behind the worker (measured on a unicore
   `GenericDevice`, 0.18.1: the set returned in under 1 ms, `deviceBusy` and
   `getProperty` answered during a 0.5 s worker, `waitForDevice` returned
   after 0.51 s).
3. **What counts as done.** `Learn` calls `learn(STABILIZER_TIMEOUT_MS)`;
   `Reference` then reads the blob as base64 (ASCII). A restore decodes the
   text with `base64.b64decode(text, validate=True)` in the set, before
   anything is sent (a text that is not base64 is an `MTBError` naming the
   device), then calls `restore`: a `False` is a failure, and after any
   failed restore `Reference` reads `""`, since DF2's reference is then
   unknown. `StabilizeNow` calls `stabilize_now`: a `False` is a failure
   ("DF2 answered False to StabilizeNow"), never a success, although
   whether DF2 answers `False` on a success is not measured (§12).
4. **`Stop`** is sent in the set, not on the worker, even while the worker
   runs (unicore holds the device's lock for the set only). When a worker
   runs, it logs at WARNING that whether DF2 ends a synchronous call from
   another thread is not known (§12).
5. **`shutdown()`** sends `Stop` to a running worker and waits for it up to
   `STABILIZER_TIMEOUT_MS` (`_shutdown_mover`), then switches `periodic` off
   if it reads on. It never raises; a failure is logged at ERROR. DF2 needs
   no darkener (§8).
6. **No `SignalQuality`**: it reads 0 while DF2 works (§11.1).

### 11.5 The capability: `Autofocus` gains two methods

In `smc.hardware.capabilities`:

```python
@dataclass(frozen=True, slots=True)
class FocusReference:
    """A focal plane as the autofocus records it (m4 §11.5); opaque to the layer."""

    #: The autofocus device that learned it; another device refuses it.
    device: str
    #: The device's own bytes as base64 (ASCII): a run document holds it as text.
    data: str
    #: The objective in place when it was learned; ``None``: no turret.
    objective: str | None
```

```python
@dataclass(frozen=True, slots=True)
class FocusStabilized:
    """What one ``Autofocus.stabilize_now`` did (m4 §11.5)."""

    reference: FocusReference
    #: The focus drive before and after; ``None``: the stand has no focus drive.
    z_before_um: float | None
    z_um: float | None
```

```python
class Autofocus(Protocol):
    # ... the methods of M2 §3, unchanged ...

    def learn_reference(self) -> FocusReference:
        """Record the plane in focus now as the reference; nothing moves."""
        ...

    def stabilize_now(self, reference: FocusReference | None = None) -> FocusStabilized:
        """Bring focus to ``reference`` (else the one held) once, and leave it there."""
        ...
```

`smc.hardware.errors` gains `AutofocusUnsupportedError(HardwareError)`:
this autofocus does not hold focus that way, and nothing was sent. It is not
a `SafetyRefusedError`: no guard refused a move that the stand could make,
so a tool that skips a target on a refusal must not skip on it; a tool that
can work either way catches it and uses the other way.

- `MMAutofocus` (PFS): `learn_reference` and `stabilize_now` raise it ("PFS
  holds focus continuously: engage()"). Nothing else in it changes.
- `MMFocusStabilizer` (§11.6): `engage` raises it ("it holds focus one shot
  at a time: learn_reference(), stabilize_now()").
- A pydantic model with a `dict[str, FocusReference]` field round-trips
  through `model_dump(mode="json")` and `model_validate` unchanged (measured,
  pydantic 2.13.5), so a plugin's result holds references and the run
  document stores them (§11.8).

### 11.6 `MMFocusStabilizer` (`smc/hardware/backends/mm_stabilizer.py`)

Vendor-neutral: it knows §11.4's five properties and nothing of MTB, so any
Generic device that offers them is a focus stabilizer.

```python
class MMFocusStabilizer:  # implements Autofocus and ZInterlock
    def __init__(
        self,
        core: CMMCorePlus,
        label: str,
        executor: Executor,
        safety: Safety,
        *,
        objective_label: Callable[[], str | None],
        focus: Callable[[], ZStage | None],
    ) -> None: ...
```

`objective_label` and `focus` are the facade's, as `MMAutofocus` takes them:
the objective is read live (`getStateLabel`, never the cached `Label`,
§1.3), and the focus drive is looked up at the call.

- **Reads** go through `executor.read` and never wait behind a stabilize
  (§7.2 rule 5, FM-70): `is_engaged()` is `Periodic` reading `On`;
  `is_locked()` is `is_engaged()` (smc reads no lock flag of DF2);
  `is_in_range()` is `None`.
- **No offset.** smc sets no offset on a DF2 reference, so the offset is
  zero by construction, not by assumption: `offset_native()` is `0.0`,
  `offset_unit()` `"µm"`, `offset_limits_native()` `(0.0, 0.0)`;
  `set_offset_native(0.0)` and `offset_by_native(0.0)` return `0.0` and send
  nothing, and any other value raises `AutofocusUnsupportedError`.
  `focus_by_um(dz_um, force=…)` is a Z move, as on an autofocus that is off:
  `FocusStep("z", focus().move_by_um(dz_um, force=force), None)`; with no
  focus drive, `CapabilityMissingError` for `ZStage`.
- **`engage()`** raises `AutofocusUnsupportedError` before anything is sent.
- **`disengage()`** is a safe call (`executor.safe`): never refused, run
  while halted and in dry-run. It sets `Action` to `Stop` when it reads
  anything but `Idle`, then `Periodic` to `Off` when it reads `On`; both
  are tried, and their failures raised together after the second.
- **`learn_reference()`** is one action (`executor.do`) with the motion
  below: `Action` set to `Learn`, the wait, then `Reference` read back; a
  `""` after a learn that ended without an error is a `HardwareError`. The
  reference is held from then on. In dry-run nothing is sent and it returns
  `FocusReference(label, "", objective)`.
- **`stabilize_now(reference=None)`** is one compound
  (`executor.compound`). It is refused before anything is sent
  (`SafetyRefusedError`, not forceable) when: no `reference` is given and
  none is held; `reference.device` is not this label; `reference.data` is
  `""` outside dry-run; `reference.objective` and the objective now are both
  known and differ (FM-223: DF2 learned the plane through another
  objective); `PiezoFocusUsage` reads `On` (DF2 would correct through the
  piezo, which no role reads, so the Z readback would not see the
  correction, §11.1). Then: Z is read (`z_before_um`); when `reference`
  differs from the held one, a restore action (`Reference` set to its data,
  the wait); then the stabilize action (`Action` set to `StabilizeNow`, the
  wait, Z read back). A failed restore leaves no reference held. Every
  stabilize logs its Z change at INFO. In dry-run nothing is sent and it
  returns `FocusStabilized(reference, z, z)`.
- **The Z guard reads after, it cannot stop during.** A Z change beyond
  `[safety] max_engage_excursion_um`, or a Z outside `z_soft_limits_um`,
  raises `AutofocusExcursionError(message, z_start_um=z_before_um,
  z_um=z_um)`, whose message says that DF2 has already moved Z there and
  that the layer left it there. A stand whose profile sets neither key has
  no bound (the Zeiss profile, until #27 measures one, §12).
- **The motion** of its actions: `Motion(device=label, name=f"autofocus
  {label}", is_busy=deviceBusy(label), stop=<Action set to Stop>,
  stop_refused=False)`, with the core's timeout (`device_timeout_ms`, 60 s
  on this stand). `Microscope.stop()` reaches it through `disengage()`, as
  it reaches PFS.
- **The interlock** (`ZInterlock`): `suspend(reason)` reads `Periodic`; on
  `On` (another MTB client) it switches it off with a WARNING and returns
  `False`, since smc did not switch it on and does not switch it on again;
  on `Off` it returns `False`. `relock` is never reached after a `False`,
  and does nothing.

### 11.7 The facade, the profile and the contracts

- `ZInterlock` becomes `@runtime_checkable`. `Microscope._interlock()`
  returns the autofocus when it is a `ZInterlock`, whatever its class
  (ADR-0007 point 4); `override` logs its WARNING only for an
  implementation that is not one.
- `Microscope._build`: the `autofocus` role's device type decides. A
  `GenericDevice` gets `MMFocusStabilizer`, any other `MMAutofocus`,
  unchanged. No profile key decides it (ADR-0007, *What M1–M3 taught*,
  point 2: no backend selection).
- `_point_autofocus_slot` leaves the core's AutoFocus slot alone for a
  Generic device: `setAutoFocusDevice` refuses one with `ValueError`
  (measured, 0.18.1).
- `Role.autofocus`'s rule is unchanged: the heuristics never pick a Generic
  device as an autofocus; `[roles.assign] autofocus` names it, with the note
  the role map already writes for an assigned device of another type.
- `profiles/zeiss-observer7.cfg` gains, after the Colibri line,
  `#py pyDevice,DefiniteFocus,smc.hardware.backends.zeiss_mtb.devices,MTBDefiniteFocus`;
  `profiles/zeiss-observer7.toml` gains `autofocus = "DefiniteFocus"` under
  `[roles.assign]`, and no `[autofocus]` key. `max_engage_excursion_um`
  stays unset until #27 measures a bound (§12); its docstring in
  `profile.py` adds "or a one-shot stabilize moves it (m4 §11.6)".
- The contract stand `zeiss-fake` now has an autofocus. In
  `tests/contracts/`, a case that needs `engage()` or a non-zero offset skips
  on `AutofocusUnsupportedError` on `zeiss-fake` and `hardware` (the set
  `_SKIPS_WHAT_IT_LACKS`) and fails on it on `fake` and `demo`. The cases of
  the one-shot mode skip on it on every backend, since PFS has no one-shot
  mode. One contract keeps a stand from skipping both: an autofocus holds
  focus one way or the other (`engage` or `stabilize_now`), on every stand.

### 11.8 References in the run document, and who owns Z

- A tool that visits positions keeps one `FocusReference` per position in
  its result (`dict[str, FocusReference]`), so the run document holds them
  as ASCII text (§11.5). The layer keeps the held reference for the
  facade's life only.
- **Who owns Z** (the predecessor's `df2_owns_z`) is that tool's choice, a
  param, not a profile key: after `stabilize_now`, the tool either keeps the
  Z that DF2 left (DF2 owns Z) or adds its own correction with a Z move. The
  layer offers both calls and decides neither. The param's name and default
  come with the first tool that visits positions with references, a later
  issue; the predecessor defaulted to DF2 owning Z, and called the choice a
  scientific one, to settle by running both.

### 11.9 Telling the two ways apart: `Autofocus.can_engage()` (#583)

Fixed by `/plan 583` (2026-12-09), on §11.5 and ADR-0003 (a tool reads a
capability, never a class or a label). The tools and the page were written
when every autofocus engaged. On a stand whose autofocus holds focus one shot
at a time (DF2) they offer a button that always fails, charge a lock the scan
never makes and advise one that cannot be taken. The review of #581 found it;
the Zeiss-like demo stand (`demo-zeiss`, M1 §8) shows it.

**Measured 2026-12-09** (pymmcore-plus 0.18.1, Python 3.13.0, macOS), on
`demo-zeiss`, before the change:
- `smc autofocus engage` and `--dry-run` both end `✗ autofocus DefiniteFocus:
  engage() is not supported: it holds focus one shot at a time:
  learn_reference(), stabilize_now(); nothing was sent`, exit 1.
- `timing with_autofocus=true` gives `refocus_ms` 400.0 and `refocus 400 ms is
  assumed: the autofocus was off, and the plugin does not switch it on:
  engaging drives Z`; a `scan-plan wells=B2,B3 rows=2 columns=2` after it
  reads `estimate_s` 1.05 and `estimate_without_autofocus_s` 0.25 (two locks of
  400 ms) and `estimate: the autofocus holds its lock between fields and locks
  again once in each well (2 locks)`. `demo-sample`, the same.
- A `scan` on it records `focus="off"` and `pfs_offset=None` on every frame;
  `focus-on-cells` returns `autofocus="off"`; `plate-finding`'s
  `_autofocus_lines` is `the autofocus is off after the survey; the scan never
  switches it on: lock it on the sample before the scan`.
- With the fake's `periodic_on` set (another MTB client's periodic mode),
  `is_engaged()` and `is_locked()` both read `True`, `offset_native()` `0.0`,
  `engage()` raises and `disengage()` switches it off.

**D1. The capability.** `Autofocus` (`smc.hardware.capabilities`) gains one
method, the only thing a caller needs to know before it acts:

```python
def can_engage(self) -> bool:
    """Whether ``engage()`` can hold focus on this autofocus.

    A kind, not a state: ``True`` for one that holds focus continuously (PFS),
    ``False`` for one that holds it one shot at a time (DF2), which refuses
    ``engage()`` and every offset but zero. It reads no device, so it answers
    in dry-run and while halted, and it never raises.
    """
```

`MMAutofocus.can_engage()` returns `True` and `MMFocusStabilizer.can_engage()`
`False`, both constants. It is not a profile key (ADR-0007, point 2: no
backend selection), and a caller never learns the kind by calling `engage()`
and catching `AutofocusUnsupportedError`: an engage drives Z on PFS. The one
shot way has no twin method: an autofocus that cannot engage holds focus one
shot at a time (§11.5, the contract that keeps a stand from lacking both); the
day a stand holds both ways, the issue that needs it adds what it needs.
`Microscope.override(Autofocus, x)` refuses an `x` without the method
(`TypeError`, as for every method of a Protocol), so every test double of an
autofocus gains it.

**D2. The rule for tools.** For a tool, an autofocus whose `can_engage()` is
`False` is **no lock**: it is not offered, not charged, not advised and not
recorded as one. Its readings are not a lock either: `is_engaged()` reads DF2's
periodic mode, which smc never switches on and `initialize()` switches off, and
`is_locked()` is `is_engaged()` (§11.6). What **switches the autofocus off**
before it moves the stage keeps reading `is_engaged()` and calling
`disengage()` (`plate-walls`, `plate-finding`, `plate-check`, `goto-well`,
`timing`, `objective-offsets`, the scan's wall): a periodic mode that another
program switched on is switched off, as a lock is. Their texts say "engage it
again", which is false for it; that is left (Out of scope of #583, a follow-up
if it is ever seen: the case needs another program to switch the mode on).

**D3. What each consumer does**, with `can_engage()` `False`; with it `True`
nothing changes:

| Consumer | Behaviour |
|---|---|
| `drive.engage_autofocus` (`smc autofocus engage`, the page's *Autofocus on*, the tool's *Lock the autofocus*) | Refused before anything is sent, in a dry run too: `AutofocusUnsupportedError` whose text says it holds focus one shot at a time, that nothing was sent, that smc has no command for its one shot yet, and to focus with `smc z move` or by hand. Exit 1 on the CLI, as today. `set_autofocus_offset` is unchanged: the layer's refusal of a non-zero offset already names the one shot calls. |
| the page's *Autofocus on* (the bench) | Disabled with the reason `the autofocus holds focus one shot at a time, so there is nothing to switch on`, in `drive_note` (`autofocus: <reason>`). *Autofocus off* stays enabled: it switches the periodic mode off, a safe call. The session refuses a click that gets through (`StandSession.autofocus(True)` says `autofocus engage: <reason>`, nothing starts). |
| the page's notes `RELOCK_NOTE`, `SCAN_NEEDS_A_LOCK`, `SCAN_WITHOUT_A_LOCK` | Silent: `StandStatus.autofocus_locked` is `None` (m5 §20 D1: unknown or nothing to lock), as it is on a stand with no autofocus. |
| `timing` | The lock is not timed and no refocus is assumed: `refocus_ms` is `None`, as on a stand with no autofocus, and no `assumed` line speaks of one. `describe_timings` says `refocus      not applicable: no autofocus that holds a lock`. The switch-off before the stage probe is unchanged (D2). |
| `scan-plan` | No lock is charged, whatever the timings say: `locks = 0` unless the autofocus can engage, so a run document whose `timings` came from an older `timing` does not charge one either. `estimate_s == estimate_without_autofocus_s`, and neither `estimate:` line speaks of a lock (M3 §7.4 D5, its second text). |
| `plate-finding` | Says nothing of the autofocus after the survey: `_autofocus_lines` is `[]`. |
| `scan` | The autofocus is not used and the frames read `focus="none"` and `pfs_offset=None`; `FocusState`'s `none` is "the stand has no autofocus that holds a lock". `autofocus=required` is refused at the start, before anything moves, with words that say it never locks here (run with `if-engaged` or `off`). With the periodic mode **on** (another program's), `if-engaged` and `off` are refused the same way before anything moves: the scan does not take it for a lock and would carry it over every well, and `disengage` (`smc autofocus disengage`) is the way out. A read that fails counts as on (FM-19). |
| `focus-on-cells` | `autofocus="none"`, `pfs_offset=None`, never used and never relocked. A periodic mode left on is suspended by the Z interlock at each of the sweep's moves (§11.6) and is not refused. |
| the recipe `plate-to-nis` | Not changed: it needs an autofocus that engages, and **#868** (a recipe declares what it needs of a stand) owns refusing it before its first step, with its strict `xfail` in `tests/test_recipe_demo.py`. #583 only reads: the `xfail`'s reason stops naming #583. |

**D4. Texts** (a test pins each by its words): `smc.drive.ONE_SHOT_AUTOFOCUS`
is the page's reason above; `engage_autofocus`'s text is that sentence, then
`; nothing was sent. smc has no command for its one shot yet: focus with smc z
move, or by hand`. `scan`'s refusals begin `autofocus=required, and this
stand's autofocus holds focus one shot at a time: it never locks` and `the
autofocus is on (a periodic mode that another program switched on)`.

**Not in #583:** the one shot's own CLI commands and the tool that visits
positions with references (#559), the recipe's refusal (#868), the DF2
follow-ups of the device (#584), `describe_autofocus`'s `autofocus off` for a
stand that never engages, and the "engage it again" texts of D2.

## 12. Not verified (for #27)

- A pymmcore-plus release with #629 and #635; the `[zeiss]` extra and the
  first session wait for it (ADR-0007 point 5).
- pythonnet's version on the stand's Python 3.14, and that `connect` loads
  MTB 2.12.0.7 there.
- Whether MTB answers a read of a component while a synchronous move of the
  same component runs (§7.2 rule 5), and how long it takes.
- That MTB has no stop for a move in progress (the profile's
  `stop_refused_by`); whether an asynchronous `MTBCmdSetModes` member
  exists.
- Whether ZEN can take the stand while `smc ui` holds the login, and
  whether MTB opens under the NSSM service (session 0) (ADR-0007).
- Whether an objective change moves the focus by itself (FM-195), and the
  focus direction away from the sample.
- The soft limits, the pixel sizes per objective, the TL shutter's element
  names as MTB reports them.
- Definite Focus 2 (§11.1): how long `StabilizeNow` takes, whether it
  answers `False` on a success, whether `Stop` ends it from another thread,
  how far one moves Z (then `max_engage_excursion_um`, before any
  stabilize runs unattended), whether a reference holds after an objective
  change, and the `piezo_focus_usage` reading. The stand check is the
  one-shot contracts on `hardware` (learn, a 2 µm move down, a stabilize).
- The login's bound and the hard exit that follows a stuck one (#1039), against a
  real stuck MTB server: only a visit shows them. Three assumptions stand: that a
  daemon thread stuck in .NET's `MTBConnection()` hangs the interpreter's
  finalisation as a stuck logout's did (the exit through `os._exit` assumes it);
  that pythonnet releases the GIL in that call (the logout's did, #980 at the
  stand); and that 60 s is enough for a first login after a power-on (the
  diagnosis says to wait a minute and run the command again; if a stand shows it
  is not, the bound becomes a profile key, a design change).
- That `MTB_RECOVERY_LINES` runs as it stands in Windows PowerShell 5.1 (it was
  written with no PowerShell at hand): the `-match` of an array in a boolean, the
  `$svc` of a service that was already stopped, and `Stop-Service` on a service
  that stops itself are read, not run. The first visit that needs it runs it once
  and says what changed. Also that a note written by one account is read by the
  other (`SMC_STAND_DATA` set machine-wide, `docs/hardware/microscope-pc-setup.md`).

## 13. A lit frame, the stand's channels, and the profile after session 2 (#862)

Fixed by `/plan 862` (2026-12-11) from what Zeiss session 2 measured (#966:
P1 to P3 of the checklist, the labels, the pixel size, the Z sense). It
corrects §7.2 rule 9 and §8 item 4 (which took Micro-Manager's auto-shutter
for granted), extends §10, M1 §9 (`smc snap`) and M2 §8.5 (`Channels.select`),
and says which keys of the profile are written and which stay unset. Its
rules hold with §4 to §10's everywhere else.

### 13.1 What is known

At the stand, session 2 (#966), all through smc:

- **P1**: `smc light on` is refused while the Colibri's `LED` reads `None`,
  which is every process's start.
- **P2**: a snap with `LED` `475nm`, the Colibri in the core's shutter slot
  and auto-shutter on gave a frame with the mean of a frame with no LED
  (105.8 against 105.8); the LED opened by hand gave 115.9 (a white card under
  the GFP cube).
- **P3**: the TL shutter opens through smc's device in 0.15 s; a 20 ms frame
  under TL at 4.9 % on the plate has a mean of about 17 600, and 102.6 with
  the shutter closed.
- An LED takes 10.22 s to open (#969) and 0.21 s to close.

Measured offline on 2026-12-11, in `demo-zeiss`'s `UniMMCore` over `FakeMTB`
(`MTBColibri` and `MTBTLShutter` are the stand's own classes), on
pymmcore-plus **0.19.0** and again on **0.18.1**, the oldest the project allows
(`pyproject.toml`'s `>=0.18,<0.20`), where nothing differs but the one line said
in fact 2:

1. **P2 reproduces without the stand.** A spy on `MTBColibri.set_open` saw no
   call during `Camera.snap()` with auto-shutter on and `Colibri` in the slot.
   MMCore's auto-shutter lives in the C++ `snapImage` and reaches only C++
   devices; the Colibri and the TL shutter are Python devices, and so it
   reaches neither.
2. **`setConfig` cannot apply a `Core,Shutter` that names a Python device.** A
   preset with `Core,Shutter,Colibri` (or `,TLShutter`) fails on `setConfig`
   with `ValueError: Cannot set Core property Shutter to invalid value
   "Colibri"`, on both versions; the C++ part of a preset is applied first and
   the Python devices' part only after it, so the Python settings of that
   preset were not applied either (read back: `Intensity` and `Reflector`
   unchanged). `core.setShutterDevice(label)` works on both.
   `setProperty("Core", "Shutter", label)` works on 0.19.0 and raises the same
   `ValueError` on 0.18.1, which also reads `getProperty("Core", "Shutter")` as
   `''`: pymmcore-plus#635 is half there on 0.19.0. The layer therefore uses
   `getShutterDevice()` and `setShutterDevice()`, as `MMChannels` already reads
   the slot with the first.
3. **`isPyDevice(label)`** exists on `UniMMCore` (`True` for `Colibri`, `False`
   for the demo camera) and on neither `CMMCorePlus` nor `FakeCore`.
4. **A `#py Property` line on a Python device masks the diagnosis of a load
   that MTB refused.** With `#py Property,Colibri,LED,475nm` in the profile's
   own `.cfg`, a load while MTB accepts no client (#967) fails inside
   `loadSystemConfiguration`, at that line, before `core._require_initialized`
   names the ten devices that did not initialise: the test of that diagnosis
   fails (`test_a_load_where_mtb_accepts_no_client_names_the_cause_and_the_recovery_once`),
   and so do the two that read the Colibri's default `LED`. A `#py
   Property,Core,...` slot line does not do it. So the stand's `.cfg` carries
   no startup line for a Python device's property.
5. **Opening a Colibri whose `LED` is `None` raises** `MTBError: Colibri: no
   LED is selected` (§7.6), so a gated snap with no LED chosen is refused
   before the exposure.
6. **A preset of `#py ConfigGroup,Channel,<preset>,<device>,<property>,<value>`
   lines loads in a `UniMMCore`**, `Channels.names()` lists the presets, and
   once each setting is applied one by one (`setShutterDevice` for
   `Core,Shutter`, `setProperty` for the rest) `Channels.current()` names the
   preset (`Intensity` `10` against `10.0` matches as numbers, FM-100).

### 13.2 The gate: a snap opens a Python shutter for the exposure

**D1.** `Camera.snap()` of `MMCamera` (`backends/mm.py`), inside its
acquisition's lock section, brackets `snapImage()` with the open and the close
of **the core's shutter slot's device**, exactly when all three hold:
`core.getAutoShutter()` is true, `core.getShutterDevice()` is not `''`, and
`isPyDevice(that label)` is true (read with `getattr(core, "isPyDevice",
None)`: a core without it gates nothing). In every other case the layer sends
nothing: a C++ shutter is MMCore's own to open (the Ti2-E is unchanged), and
auto-shutter off leaves the light to the operator.

**D2.** The order is: open, `snapImage()`, `getImage()`, close, the close in a
`finally`. The slot is read at each snap, so a channel that changes it
(§13.3) changes what the next snap lights. The calls go through a core proxy
of role `shutter` (`as_hardware_errors(core, Role.shutter.value)`), so a fault
reads `shutter: setShutterOpen('Colibri', True) failed (...)`, not
`camera: ...`.

**D3. Failures are findings, and none hides another (FM-49).**
- The open fails (an LED not chosen, a device fault): the exposure does not
  start; the close is still tried (a failed open of the Colibri darkens it
  already, §7.6; the TL shutter's close is idempotent); the open's error is
  raised.
- The exposure fails: the close is tried; the exposure's error is raised, and
  a failed close is added to its text.
- The close fails: ERROR `LIGHT MAY STILL BE ON: <label>: <cause>` (the words of
  §8, spelled in `mm.py`: the session module is the Zeiss backend's, and a
  Nikon stand must not import it), and a `HardwareError` naming the device
  and saying the light may still be on. **The frame is not returned**: a
  caller that was told the light may be on must not carry on as if it were
  off. §8's exit darkeners remain the last resort.

**D4. A dry run sends no shutter command.** `snap` runs in a dry run (M1
§13), and it must light nothing the layer was told not to send; the gate then
only logs `[dry-run] would open <label> for the exposure` and the frame is
taken as the stand stands.

**D5.** As MMCore's own auto-shutter does, the close comes whether or not the
shutter was open before the snap. The role's `Shutter.is_open()` reads the
role's device, which is the slot's only when the profile says so; the gate
does not change either.

**D6. The cost is one open and one close a snap**, and it is the layer's to
say: the first gate of a camera object logs one INFO line (`camera: snaps open
<label> for each exposure: MMCore's auto-shutter cannot reach a Python
device`), later ones DEBUG (FM-178). The TL shutter opens in 0.15 s (stand);
an LED opens in 10.22 s until #969 is fixed, so a fluorescence snap, a stack
plane and a live frame each pay it. This issue does not fix #969 and does not
batch the opens of a stack: a plane-by-plane stack under an LED is not usable at
the stand before #969, and §13.7 says so.

### 13.3 `Channels.select` with a Python shutter

**D7.** `MMChannels.select(name)` sends `core.setConfig(group, name)`, as
before, unless the preset has a `Core,Shutter` setting that names a Python
device (pure helper `python_shutter_setting(settings, is_python) -> str |
None` in `smc/hardware/channels.py`, no `pymmcore_plus` import). Then it
applies the settings **one by one, in the preset's order**: `Core,Shutter`
through `core.setShutterDevice(value)`, `Core,AutoShutter` through
`core.setAutoShutter(value not in ("0", ""))`, every other setting through
`core.setProperty(device, prop, value)`. A setting that raises is kept and
tried once more after the others (a state device's label may need the
property another setting sets, as unicore's own loop does); the settings that
still fail are named in **one** `HardwareError` after the last attempt
(FM-49), with the ones that were applied.

**D8.** Everything else of `select` stays: the preset is read and checked
under the lock (`forbidden_settings`: a stage, an autofocus, the objective
turret and every other `Core` setting stay refused), the motion is the busy
poll of the preset's devices, the readback compares the slot with
`getShutterDevice()`, numbers as numbers, and a dry run returns the name and
sends nothing.

### 13.4 The stand's `.cfg`: the slot at open and the channels

The `.cfg` stays ASCII, and every value of it is a label or a key that smc
read at a session (§13.6); none is typed from MTB's configuration.

- **The slot at open is the TL shutter**: `#py Property,Core,Shutter,TLShutter`
  replaces `...,Colibri`. A snap of the stand as it opens is then a
  brightfield frame lit by the lamp the stand's screen set (the TL lamp's
  intensity is not controlled by smc, §0), the use this stand is first put to
  (#848); with the Colibri in the slot and no LED chosen, the gate would
  refuse it (fact 5).
- **No startup line chooses an LED** (fact 4). P1 is answered by the channels:
  choosing a fluorescence channel chooses the LED, its intensity and the cube.
  `smc light on` (the Colibri is the `light_source` role) stays refused as
  long as no LED is chosen in the same process, and every command is its own
  process: #971 gives that refusal the right hint, and a frame under an LED is
  taken with `smc snap --channel` (§13.5), not with a light switched on by
  hand.
- **The `Channel` group has two presets**, written as one `#py
  ConfigGroup,Channel,<preset>,<device>,<property>,<value>` line per setting,
  `Core,Shutter` first, each preset a **complete** state of what it touches, so
  that going from one to the other leaves nothing of the first behind:

  | | `BF` | `GFP` |
  |---|---|---|
  | `Core,Shutter` | `TLShutter` | `Colibri` |
  | `Colibri,LED` | `None` | `475nm` |
  | `Colibri,Intensity` | (not set: no LED) | `10` |
  | `Reflector,Label` | `none` | `38 HE Green Fluorescent Prot` |
  | `Sideport,Label` | `100% L` | `100% L` |

  The labels and the key are the ones session 2 read; `Sideport` `100% L` is
  the camera's port (the stand was left on `100% VIS`, the eyepieces, at the
  end of the session, and a frame needs the camera's). `475nm` with the
  `38 HE` cube is the pair session 2 lit a card with. `10` is the intensity
  it used, **chosen, not measured for a sample**: the dose is the
  experiment's, and the owner changes the line. No exposure, no condenser
  and no other LED is in a preset: none was measured for a channel, and a
  channel that sets an exposure nobody measured would be a guess the next
  channel inherits. The other five LEDs, the other four cubes and the
  phase-contrast positions get a preset the day the owner names the pair and a
  session lights it.
- **`fake_stand_config` (`smc/testing/fake_mtb.py`) drops the `#py
  ConfigGroup,` lines** of the profile's `.cfg`, as it drops the PVCAM
  camera: `FakeMTB`'s labels are its own, and with the stand's presets
  `zeiss-fake` would gain `Channels` whose labels it lacks (measured: three
  `Channels` contracts and the facade's teardown contract fail on it). The
  cfg's channel lines are checked as text instead (§13.7), and the lit-frame
  sequence is tested on `demo-zeiss` with presets the test defines with
  `FakeMTB`'s labels.
- **`demo-zeiss.cfg` and `demo-zeiss.toml` are not changed** (amended by #1073: the
  demo has `BF` and `GFP` since, [timelapse](timelapse.md) §4.10 D93). The demo had no
  `Channel` group (the `timelapse` contract was written for that). It keeps the
  Colibri in its slot with LED `475nm`; with D1, each of its snaps opens and
  closes the fake LED.

### 13.5 `smc snap --channel NAME`

`smc snap` gains `--channel NAME`: the channel is selected before the exposure
is set (a preset may set one; `--exposure-ms` then wins), and the TIFF's
metadata gains `channel` (`null` without the option). An unknown name is a
usage error (exit 2) listing the stand's channels; a stand with no `Channels`
is refused as any capability a stand lacks is. It is the way a frame is taken
under an LED from the command line, since every command is its own process
and a channel does not outlive it. A name can be checked only against the
stand's own channels, so it is checked once the stand is open.

### 13.6 The profile after sessions 2 and 3

| Key of `profiles/zeiss-observer7.toml` | Value | Where it comes from |
|---|---|---|
| `[safety] z_away_from_sample` | `"decreasing"` | the owner, by eye, session 2 step 2c: Z increasing moved the objective up, toward the plate |
| `[camera.pixel_size_um]` `"Fluar 5x/0.25 M27"`, `"Fluar 10x/0.50 M27"` | `2.127`, `1.073` | **measured** by `camera-calibration` on a grid sticker (session 3, #1036), and for the 5× again from the overlaps of two scans. Session 2's estimate, 2.066, was 3 % low |
| `[camera.pixel_size_um]` for the 40× | not entered | not measured: unknown, never guessed |
| `[recipe] map_objective` | `"Fluar 5x/0.25 M27"` | the lowest magnification, where embryos are found (#848) |
| `[recipe] scan_objective` | `"Fluar 10x/0.50 M27"` | the time-lapse's objective: the one a clicked embryo is centred under (#848); labels as `smc objective list` read them |
| `[holder]` | not set | **#1038**: XY restarts at each power-on from where the stage stands, so no fixed position can be written |
| `[safety] z_soft_limits_um` | not set | **#968**: smc's Z is counted from its power-on position until the first turn, and is absolute after it (session 3). §15 keeps limits written in the absolute frame out of force while the frame is in doubt; their values wait for the clearance with a plate on, measured at a visit |
| `[safety] xy_soft_limits_um` | not set | the stage's travel was not measured (MTB's axis range, ±350 000 µm, is not a limit), and XY restarts at each power-on (#1038) |
| `[safety] max_engage_excursion_um` | not set | #970: at the 10× DF2 came back within 0.4 µm from 2 µm away, at the 5× it left 2 to 4 µm; how far one stabilize can move Z is not measured |
| `[safety] turret_turn_z_um`, `turn_z_step_um` | not set | one turn each way read ±14.99 µm, and nothing was learnt about the clearance under the 10× or the 40× with a plate on |
| `[condenser]`, `[focus_plane]`, `[kept]` | not set | not measured |

A key left unset is **unknown, not assumed**: a soft limit "assumed" is a
guess in a safety key, and it either protects nothing or refuses valid moves.
The profile says so in a comment at each place, with what unlocks it. The
profile's `[recipe]` labels, `[camera]` keys and the cfg's channel values are
checked as text against the labels session 2 read (§13.7), so a label that
smc never read cannot be written.

### 13.7 Tests, and what is not verified

- A pure test of the stand's `.cfg` and profile against the labels session 2 read
  (constants in the test, each with its source): every channel setting names a
  device the `.cfg` declares or `Core`; the `LED` values are `None` or one of the
  six keys; the `Reflector` and `Sideport` labels are among the ones read;
  `Core,Shutter` is `TLShutter` or `Colibri`; both presets set `Core,Shutter`,
  `Colibri,LED`, `Reflector,Label` and `Sideport,Label`; no value has a comma
  or a non-ASCII character; the `[recipe]` and `[camera]` labels are among the
  objectives read.
- A `FakeCore` test of the gate's sequence (a Python shutter in the slot, then
  not; auto-shutter on, then off; the open, the exposure and the close failing;
  a dry run) and of `Channels.select`'s per-setting path, with `FakeCore`
  learning `isPyDevice` and the `setConfig` refusal of fact 2.
- The same sequence on `demo-zeiss`'s real `UniMMCore` over `FakeMTB`: a snap
  opens the Colibri before the exposure and closes it after (the order read in
  `FakeMTB.calls` against a spy on `snapImage`), and a `BF` then a `GFP`
  preset of the test's own change the slot and the LED.
- **Seen at the stand in session 3** (#1036): `smc snap --channel BF` gives a lit
  frame (mean 28 555 at 20 ms, against 102.6 with the shutter closed);
  `smc snap --channel GFP` lights the LED for the exposure only (mean 301.9
  against 269.4 with the LED off, and `light off` after it), at the price of
  #969's 10 s; `smc doctor -p zeiss-observer7` passes with the `.cfg`.

## 14. *Light off* and the page's STOP close every shutter the gate may open (#1013)

Fixed by `/plan 1013` (2026-12-14). It extends §13.2 (the gate) and §8 (the
light on every exit path), M1 §13 (safe calls) and the STOP note of M5. It
leaves `Microscope.stop()` as M1 §13 fixes it: darkening the stand on every
emergency stop of every stand stays the layer-wide question of §0.

### 14.1 What is known

Measured on 2026-12-14 on `demo-zeiss`'s `UniMMCore` over `FakeMTB`
(pymmcore-plus 0.19.0), with the `Channel` group of `tests/channel_stand.py`:

1. **The gap reproduces.** With `BF` selected (the slot on `TLShutter`) and the
   gate's close made to fail once (the TL changer's `fail_next`, set during the
   exposure), the snap raises `shutter: closing 'TLShutter' after the exposure
   failed ...` and the TL shutter reads open. Then `drive.switch_light(m,
   False)` answers `light off` and the TL shutter still reads open;
   `Microscope.stop()` (a `StopRefusedError` on this stand, whose stages refuse
   a stop) leaves it open too. A dry run reproduces it the same way.
2. **The process's exit already closes it**: `MTBTLShutter` and `MTBColibri`
   register their darkeners with the MTB session (§8.3), and the session's
   `_close_at_exit()` moved the TL changer to its closed position (2) in the
   same open stand, and `Microscope.close()` after it returned without an
   error.
3. **A close from another thread gets through a gated exposure**: with a
   snap held inside `snapImage` (the TL shutter open by the gate), a
   `setShutterOpen("TLShutter", False)` from a second thread returned at once,
   the shutter read closed, and the snap then returned its frame and closed it
   again (idempotent). No lock of the device or the core is held across the
   exposure.
4. **The devices the gate may open are listed by the core.** `getLoadedDevices()`
   with `getDeviceType(label) == DeviceType.Shutter` and `isPyDevice(label)`
   gives `TLShutter` and `Colibri` on `demo-zeiss`; on the `demo` stand
   (`CMMCorePlus`) there is no `isPyDevice` and so none, although it has two
   C++ shutters. The role resolver already reads the type of a Python device on
   every CI job.
5. **A preset's slot is read with `getConfigData`**: on the channel copy,
   `BF`'s settings begin `('Core', 'Shutter', 'TLShutter')` and `GFP`'s
   `('Core', 'Shutter', 'Colibri')`.
6. STOP's note on `demo-zeiss` today is the refusal's text (`the stand is halted
   (Resume clears the halt) and the autofocus (DefiniteFocus) is switched off.
   XYStage and Focus refuse a stop on this stand: ...`), which ends with a full
   stop.

### 14.2 The gate's shutters

**D1. The gate's shutters are every loaded device of type `Shutter` that the
core reads as a Python device** (`isPyDevice`, read with `getattr(core,
"isPyDevice", None)` as the gate reads it, §13.2 D1), in `getLoadedDevices()`
order. They are the devices the gate may open, whatever the slot holds now:
the slot moves with each channel, a close may have failed in an earlier snap,
and a process that was killed left no record. A core without `isPyDevice` (the
Ti2-E, the Ti-E, the `demo` stands, a `FakeCore` with no `python_devices`) has
none, and nothing below changes for it.

**D2. `Microscope.close_gate_shutters(*, besides: Role | None = None) ->
GateShuttersClosed`** (`smc/hardware/microscope.py`) sends a close to each of
the gate's shutters, skipping the device that fills `besides` (the caller
closes that one through its own capability). Each close is a safe call
(M1 §13: `Executor.safe` with a `SafeCall` keyed by the device's label, log
`shutter: close <label>`, readback `getShutterOpen(label)`): it never waits for
the microscope lock, runs while halted and in a dry run, and wins over an open
of the same device that races it. **Every close is sent before any name is
built** (the cut first, as the stops of M1 §13 come before their lines). Each
is tried whatever the others do (FM-49). It **never raises** for a device that
does not close, nor for a list or a preset that cannot be read: those are
findings in the result; an interrupt (`KeyboardInterrupt`) is raised. An
offline facade returns an empty result.

**D3. `GateShuttersClosed`** (frozen dataclass, same module): `closed:
tuple[str, ...]`, the names of the devices that read closed after their close;
`failed: tuple[tuple[str, str], ...]`, `(name, cause)` for each close that raised (`cause`: the error's one line) or whose
readback still reads open (`cause`: `"still reads open"`); a failure to list
the shutters is `("the stand's shutters", cause)`. `bool(result)` is true when
either tuple holds anything. An empty result is what every stand without a
Python shutter gets.

**D4. A device is named by its roles, else by its channels, never by a label
it does not need** (pure `gate_shutter_name(label: str, roles: Mapping[Role,
str], channel_slots: Mapping[str, str]) -> str` in `smc/hardware/channels.py`,
beside `python_shutter_setting`):

1. the roles the label fills, in `Role` order, joined with `/`:
   `shutter/light_source` for the Colibri;
2. otherwise the channels whose preset's `Core,Shutter` names it, in the group's
   preset order: `the shutter of channel BF`, `the shutter of channels BF, DIC`;
3. otherwise `the shutter <label> (no role, no channel)`: a label read from the
   stand, the honest last resort (unknown beats guessed); the stand's own
   `.cfg` never comes to it, since `BF` names the TL shutter (§13.4).

`channel_slots` (preset name to its `Core,Shutter` value) is read by the facade
from `Channels`' group (`_channel_group()`, then `getAvailableConfigs` and
`getConfigData`); a read that fails is logged at WARNING and leaves the map
empty, so the names fall to rung 1 or 3: a name is never a reason not to close.

**`Microscope.gate_shutter_names() -> tuple[str, ...]`** (added in the fix round
of #1013, for D6's waiting sentence) gives the names of every gate shutter,
`besides` none, in the same order and by the same rungs, and sends nothing: it
reads the core's lists only. It never raises an `Exception`: a list that cannot
be read is one WARNING and an empty tuple, which is also what a stand with no
Python shutter and an offline facade give.

### 14.3 *Light off* and the page's STOP

**D5. *Light off* closes the gate's shutters too** (`drive.switch_light(m,
False)`, so `smc light off`, the plate page's and the operator's tool's
*Light off*): after `light.set_on(False)` (unchanged, and still first), it
calls `close_gate_shutters(besides=Role.light_source)`. Its text gains, before
the dry run's suffix:
- `; closed too: <name>, <name>` when anything closed;
- `; <name> did not close (<cause>): the light may still be on`, once per
  failure, and the result's `reached` is then `False`.

With no gate shutter besides the light source, the text is exactly today's
(`light off`, `light off (dry run: switching off is sent all the same)`): the
Ti2-E and the demo stands are unchanged. On the Zeiss, the Colibri is the light
source and the TL shutter is besides it: `light off; closed too: the shutter of
channel BF`. *Light on* is unchanged. Because the set is read from the stand
and not from a record, `smc light off` in a new process closes a TL shutter
that a killed process left open.

**A light source whose off raises still closes the gate's shutters first**
(the fix round of #1013, plan amendment A2). The Zeiss's Colibri is the light
source and a Python shutter, and its LED off does fail: when `light.set_on(False)`
or `light.is_on()` raises an `Exception`, `switch_light` calls
`close_gate_shutters()` with **no** `besides` (the light source's own shutter
close is a second way to cut its light), logs one WARNING for each device in its
`failed` (and one if the call itself raises), and re-raises the light source's
original error unchanged, so that the texts of the page and of `smc light off`
on that path are what they were. A `KeyboardInterrupt` is not caught. A `State`
light source (the demo's `LED`) raises as before, and the stand has no Python
shutter for the closes to find. The path that does not raise is D5's text.

**D6. The page's STOP closes every gate shutter, beside its stops**
(`StandSession.stop()`, the one STOP of the plate page and of the operator's
tool): inside the same `reading()` block, **before** it calls
`microscope.stop()`, it starts `microscope.close_gate_shutters()` (no `besides`:
the Colibri is one of them, so STOP on the Zeiss also switches every LED off) on
a daemon thread of its own, which takes no microscope lock (FM-70) and keeps
every `Exception` as a clause (FM-98); and after the `try/except` around
`microscope.stop()` (whatever it raised: success, `StopRefusedError`,
`HardwareError`) it waits for that thread for no longer than a bound
(`_GATE_CLOSE_WAIT_S`, 3 s, chosen: the Colibri's LEDs go off at about 0.2 s
each and the TL shutter in 0.15 s, and a Disconnect waits 5 s for the reads in
flight). *Amended in the fix round of PR #1021, the lead's option A*: the
first version sent the closes after the stops and waited for them, and two
limits showed. A close waits for a Python shutter's own device lock, which a
snap's open holds for as long as it lasts (unicore's `with shutter:`; 5.5 s
measured on `FakeMTB` for a 3 s open, 10 s for a Colibri LED until #969, for
good if an MTB call never returns, #967), so STOP held the page's loop and its
note that long; and the closes came after `microscope.stop()` had written its
held lines, so a console blocked on `microscope: halted` (FM-62) kept both
shutters open. Beside the stops, neither holds the other: the motion still gets
its stop at once, and the closes go out whatever the console does.

When the closes ended within the bound and the result is not empty, the note
gains sentences: `Closed: <name>, <name>.` when anything closed, then `<name>
did not close (<cause>): the light may still be on.` per failure. They are
joined to the note by `. `, or by a single space when the note already ends
with `.`: `stopped: the stand is halted (Resume clears the halt). Closed: the
shutter of channel BF.` When the bound ran out, the note ends instead with
`closing <names> is still waiting (a shutter's open has not returned): the light
may still be on.`, where `<names>` are every Python shutter's name (D4), built
after the bound (so never before a close was sent, D2) through
`Microscope.gate_shutter_names()`, which sends nothing and reads the core's
lists only; when they cannot be read, `<names>` is `the shutters a snap may
open`. The thread is never stopped: the close that was waiting goes on and one
line says how it ended, once the note is out (INFO when every shutter closed,
WARNING when one did not: the note is never updated and the light may be on); if
a Disconnect has unloaded the core meanwhile, its failure is that line, never an
exception. An interpreter that refuses the thread is one WARNING, written after
the stops (a line before them is one a blocked console holds them behind,
FM-62), and the closes then run after the stops with no bound. With the stand
closed nothing is called. STOP
still never raises (FM-117). A STOP that lands while a gated snap waits for its
exposure closes the shutter under it (§14.1 fact 3); the gate's own close in its
`finally` then runs again, harmlessly. The closes are sent one after the other
on that thread, in the core's device order, so a close stuck behind a snap's
open holds the ones after it back; the bound is the note's, not theirs.

**D7. What does not change.** `Microscope.stop()` (M1 §13) sends nothing to a
light; the gate (§13.2) and its exit darkeners (§8.3) are as they are, and the
process's exit already closes both devices (§14.1 fact 2), which a test now
proves on the channel copy after a snap that left one open.
`Shutter.set_open(False)` closes the `shutter` role's device only: it is the
capability of one role.

**D8. The gate's advice changes with it.** `_STILL_LIT_ADVICE` (`mm.py`), which
says that `smc light off` reaches the light-source role only, becomes: *Look at
the stand: `smc light off` or the page's Light off closes every shutter a snap
may open and says which did not close; close one that did not from the stand's
own software. This process's exit handler, where the stand has one, tries to
darken it once more.*

### 14.4 Tests, and what is not verified

- `FakeCore` (with `python_devices` and `Shutter`-typed devices): the set of
  D1 (and none without `isPyDevice`), `besides`, every close sent before a
  failure is reported, a readback that stays open, halted and dry run, the
  names of D4 on each rung, *Light off*'s text unchanged with no gate shutter.
- The channel copy of `demo-zeiss` (`tests/channel_stand.py`), with `BF` and
  with `GFP`, after a snap whose close failed: *Light off* (drive and the
  page), the page's STOP and the MTB session's exit handler each leave the
  device closed, and the texts name it as D5 and D6 say, with no label in them;
  a STOP during a gated exposure held in `snapImage` closes the TL shutter.
- **Not verified, for the next visit** (the owner at the stand): Live on `BF`
  from the bench, then *Light off*, the TL shutter read closed (the lamp off on
  the plate); the same with STOP.

## 15. The frame of the focus's Z (#968)

Fixed by `/plan 968` (2026-12-17), on the owner's decision of 2026-12-16 (on
#968). It extends §4 (the seam), §7.3 (the axes), §9.1 (the fake) and M1 §7
(the safety guards). It adds no conversion: smc reads MTB's Z as it is.

### 15.1 What is known

Measured in Zeiss sessions 2 and 3 (#966 F6, #1036 F4), with nothing on the
stage; `GetMeasurementOrigin` is a member of MTB's `IMTBAxis`, read by the
session's probe as `IMTBAxis(axis).GetMeasurementOrigin(...)` in the axis's µm
unit.

| State | smc's Z (MTB's `GetPosition`) | `GetMeasurementOrigin` |
|---|---|---|
| after a power-on, no turn yet | counted from where Z stood at power-on, as the touch screen is | 0.0 |
| the process that makes the first turn, after the turn and 2 s later | still that frame (14.991 µm) | 0.0 |
| every later process | **absolute** (6266.940 µm) | the touch screen's zero in that frame (6251.949) |

1. **screen = smc's Z − `GetMeasurementOrigin`**, at every read of both days.
2. The stand's own turn changes the frame (the nosepiece goes down, turns, and
   comes back up), whether smc or the touch screen asks for it. A jog does not;
   a second turn and an MTB restart change nothing.
3. The absolute Z comes back to 0.9 µm over a power cycle and to 4.1 µm over
   five days. The touch screen's zero is where Z stood at power-on, so it moves
   at each power-on.
4. A process logs in once (§6), so a process open during the first turn keeps
   the old frame until it exits. Whether a new login in the same process would
   see the new frame was not tried, and smc cannot try it.
5. `HasSWLimit` reads `Upper, Lower`: MTB holds limits of its own on this axis,
   whose values were not read.
6. unicore (pymmcore-plus 0.18.1 and 0.19.0, measured 2026-12-17): a read-only
   property registered with a getter is read through the getter at every
   `getProperty`, a float property comes back as a float, a getter that raises
   raises its exception out of `getProperty`, `getSystemState` skips that
   property, and `setProperty` on it is a `ValueError`.

### 15.2 Decisions

**D1. smc refuses an absolute Z move while the frame is in doubt (the owner).**
It keeps reading MTB's Z as it is and never converts it. Jogs stay allowed in
both states, under `[safety] max_z_jog_um`. The touch screen's frame was
refused: its zero moves at each power-on, so no soft limit and no stored Z
could hold from one day to the next (fact 3). Accepted cost: one turn with
nothing on the stage after each power-on, and a restart of every smc process
open during that turn, the page included.

**D2. The test lives in the device.** `MTBFocus` reads `GetMeasurementOrigin`
live, at every get, never cached: exactly `0.0`, or a value that is not finite,
is **in doubt**; any other value is **absolute**. It registers three read-only
properties in `__init__`, with getters, as `MTBDefiniteFocus` does (§11.4):

| Property | Type | Value |
|---|---|---|
| `Frame` | str, allowed `"absolute"`, `"in doubt"` | the rule above |
| `MeasurementOrigin-um` | float | MTB's origin in µm: the touch screen reads `Z - origin` |
| `FrameAdvice` | str | `Z_FRAME_ADVICE`, a constant of `devices.py` |

A read that fails raises its `MTBError` from the getter (§7.2 rule 8, fact 6).
`MTBPiezo` registers none. `Z_FRAME_ADVICE`, decided:

> Until the first objective turn after the stand's power-on, the Zeiss counts
> Z from where it stood at power-on. Make one objective turn with nothing on
> the stage (from smc or the touch screen), then start smc again: a process
> that was open during the turn, the page included, keeps the old frame, and
> Disconnect then Connect is not enough.

**D3. The layer reads the frame by property name, never by vendor.** In
`smc.hardware.safety`:

```python
@dataclass(frozen=True, slots=True)
class ZFrame:
    """What the focus drive says of the frame its Z is read in (m4 §15)."""

    absolute: bool
    #: Where the stand's own display reads 0, in the drive's frame; None: not read.
    origin_um: float | None
    #: Why it is in doubt, naming the device; "" when absolute.
    cause: str
    #: What to do, as the device words it; "" when it says nothing.
    advice: str
```

In `smc.hardware.backends.mm`: the constants `Z_FRAME_PROPERTY = "Frame"`,
`Z_FRAME_ABSOLUTE = "absolute"`, `Z_ORIGIN_PROPERTY = "MeasurementOrigin-um"`,
`Z_FRAME_ADVICE_PROPERTY = "FrameAdvice"`, and

```python
def read_z_frame(core: CMMCorePlus, label: str) -> ZFrame | None: ...
```

- `None` when the device has no `Frame` property: every stand but the Zeiss,
  whose Z is taken as absolute, as before. A future bridge that declares
  `Frame` gets the same guard, and no plugin names the Zeiss.
- `Frame` read as `"absolute"`: `ZFrame(True, origin, "", advice)`.
- Any other value, one the layer does not know included: in doubt, `cause`
  `"<label> reports Frame = '<value>'"`.
- A `Frame` read that raises: in doubt, `cause` `"<label>: its frame could not
  be read: <Type>: <text>"` (unknown beats guessed, FM-19). Logged at DEBUG
  only: the refusal carries it.
- The origin: `None` when the property is absent, its read raises, or it is
  not finite. The advice: `""` when absent or its read raises.

**D4. `Safety` holds the source; the soft limits are not in force while the
frame is in doubt.** `Safety.__init__` gains `z_frame: Callable[[], ZFrame |
None] | None = None` (last keyword). The facade passes
`functools.partial(read_z_frame, core, label)` when it has a core and a `focus`
role, and `None` otherwise (offline, no focus).

```python
class Safety:
    declared_z_soft_limits_um: tuple[float, float] | None  # the profile's, as given

    @property
    def z_soft_limits_um(self) -> tuple[float, float] | None: ...
    def read_z_frame(self) -> ZFrame | None: ...
    def check_z_absolute_target_um(self, z_um: float) -> None: ...
```

- `read_z_frame()` calls the source live; an exception from it is a `ZFrame`
  in doubt naming it (as D3), never raised.
- `z_soft_limits_um` becomes a read-only property: `None` when no limit is
  declared (no frame is read then); the declared limits when the source is
  `None` or reads `None`, or when the frame is absolute; **`None` while it is
  in doubt**. Every comparison of a Z with the Z soft limits in the layer reads
  this property, so none compares a Z read in the power-on frame with limits
  written in the absolute one: `check_z_target_um` (a jog's target, the
  autofocus's implied Z), `MMZStage.limits_um()` (unknown, not unlimited, as
  the `ZStage` docstring says), `MMFocusStabilizer`'s judge after a
  stabilize, and `MMAutofocus`'s checks (no stand has both today).
- `check_z_absolute_target_um(z_um)`: while the frame is in doubt, a
  `SafetyRefusedError` with an empty `how_to_force` (never forceable), text
  D6; otherwise `check_z_target_um(z_um)`.
- `check_z_jog_um(dz_um, *, force)`: within `max_z_jog_um` it reads no frame,
  as today. Beyond it, it reads the frame; in doubt the jog is refused whether
  forced or not, never forceable: `Z jog {dz} µm exceeds the Z jog limit of
  {limit} µm, and it cannot be forced while the frame of Z is in doubt
  ({cause}): no soft limit bounds it.` In an absolute frame, today's forceable
  refusal.

**D5. Every absolute Z goes through `MMZStage.move_to_um`, and only there is
it refused.** `move_to_um` calls `check_z_absolute_target_um` where it called
`check_z_target_um`. Every absolute Z the layer sends passes there:
`drive.move_z` (`smc z move`, the page's Z), `acquire_stack`, the turn's Z keys,
the autofocus's second-lock Z, `goto-point`, `cell-focus`, `well-planes` and
every plugin; smc runs no pymmcore-plus MDA, so no acquisition event carries a
Z of its own. **A target computed from the live Z is still absolute**: a caller
that wants a jog calls `move_by_um`, the only call the guard reads as a jog.
- `move_by_um` stays allowed in doubt within the jog limit (D4). Its target is
  not compared with the soft limits (the property is `None`), and when limits
  are declared and the frame is in doubt its log line ends with `; the frame of
  Z is in doubt: the soft limits are not compared`.
- A dry run is refused in the same places, before anything: a dry
  `move_to_um` outside the soft limits is refused today (measured on
  `demo-zeiss`, 2026-12-17), and the frame is a read, which reaches the stand
  in dry run (M1 §7).
- The objective turn is not refused: on the Zeiss it sends no Z (no turret Z
  key is set), and it is the way out. A profile that sets `turret_turn_z_um`
  gets its turn refused in doubt at the lowering, and the turn is then made
  from the touch screen (the advice says so).
- A DF2 stabilize stays allowed: it sends no Z target. In doubt its judge
  compares the excursion (relative) and not the soft limits.

**D6. The refusal says what to do.**

`Z move to {z} µm refused: the frame of Z is in doubt ({cause}). {advice}
Jogs (smc z jog) stay allowed within [safety] max_z_jog_um.`

with `{z}` by `line_coords_um`, and `{advice} ` left out when the advice is empty.

**D7. `smc z get` shows the touch screen's value.** `Microscope.z_frame() ->
ZFrame | None` returns `self._safety.read_z_frame()`. `smc.drive` gains
`z_frame_text(z_um: float, frame: ZFrame | None) -> str`, and `smc z get`
prints it in place of `z_text`; numbers by `um_text`:

| Frame | Text |
|---|---|
| `None` | `Z 12.34 µm` (`z_text`, unchanged) |
| absolute | `Z 6266.94 µm, absolute; the stand's display: 14.99 µm` |
| in doubt (cause added by D14) | `Z 14.99 µm, frame in doubt ({cause}); the stand's display: 14.99 µm. Absolute Z moves are refused. {advice}` |
| origin `None` | `the stand's display: not read` in place of the number |

**D8. The seam (extends §4, §5, §6, §9.1).**
- `MTBAxis.measurement_origin_um(self) -> float`: MTB's `GetMeasurementOrigin`
  of the axis, in µm.
- `DotNetAxis.measurement_origin_um`: the axis cast to `IMTBAxis` (`_cast`); the
  parameter list of `GetMeasurementOrigin` read once by reflection, as the
  session's probe read it (`GetType().GetInterfaces()`, the interface named
  `IMTBAxis`, `GetMethods()`, `GetParameters()`): none, called with no argument;
  one `String`, called with the axis's µm unit; anything else, no such method
  or no `IMTBAxis` cast is an `MTBError` naming what was found. The call is
  wrapped by `_net` (FM-113).
- `session._GuardedAxis.measurement_origin_um`: refused once logged out, as its
  other calls.
- `FakeAxis.origin_um: float` (0.0) is what it returns; `FakeAxis.origin_fails:
  bool` makes it raise an `MTBError`. The call is recorded in `calls`.
- `FakeMTB(*, move_s=0.0, focus_um=1000.0, focus_origin_um=6251.949,
  first_turn_origin_um: float | None = None)`. The focus's origin defaults to
  the value read at the stand (#1036), not 0.0: every existing fake and
  `demo-zeiss` flow keeps an absolute frame and keeps moving. Both are finite or
  a `ValueError`; `first_turn_origin_um` is also not 0.0.
- `FakeMTB.next_process() -> FakeMTB`: the stand as the next process finds it.
  A new fake with the same `move_s`, focus position, origin and objective
  position, and the same `first_turn_origin_um`, nothing else carried. When
  `first_turn_origin_um` is set, the focus origin read 0.0, and the objective
  changer moved to another position while it did, the new fake is in the
  absolute frame: its origin is `first_turn_origin_um` and its focus position
  is the old one plus that origin (fact 1). A second turn changes nothing.
- `smc.testing.fixtures.open_zeiss_fake(fake, tmp_path, *, z_soft_limits_um=None,
  dry_run=False)`: a context manager that opens the `zeiss-observer7` profile
  over `fake` as `zeiss_fake_microscope` does (which now uses it), with
  `[safety] z_soft_limits_um` replaced when given, so that a test opens two
  processes in turn.

**D9. Out of scope.** The soft limits' values (the clearance with a plate on is
measured at a visit; `profiles/zeiss-observer7.toml` keeps them unset, its
comment now pointing here), MTB's own `SWLimit` values, a `[fake_mtb]` profile
key for the origin, the frame in `smc doctor`, in `Microscope.state()` or on the
page, the XY frame (#1038), and any conversion of Z.

### 15.3 Tests, and what is not verified

- `Safety` with a stub source: the property in each state, no frame read when
  no limit is declared or the jog is within its limit, the absolute target
  refused in doubt and never forceable (text D6), the forced jog refused in
  doubt, a source that raises read as in doubt with its cause.
- `read_z_frame` on a stub core: no `Frame`, absolute, an unknown value, a read
  that raises, an origin absent, failing or not finite.
- The seam: `DotNetAxis.measurement_origin_um` on duck-typed .NET objects (each
  signature, a foreign one, a raise); `_GuardedAxis` after logout.
- `MTBFocus` over `FakeMTB`: each value of `Frame`, read live, a non-finite
  origin, a failing read, the piezo with none. `FakeMTB.next_process()` after a
  first turn, without one, after a second.
- The layer on `UniMMCore` over `FakeMTB` (`open_zeiss_fake`): in doubt, an
  absolute move refused with nothing sent, in dry run too; a jog moves past
  limits written in the absolute frame and says so; a forced long jog refused;
  `limits_um()` `None` then the profile's; a stabilize not judged against the
  absolute limits; the turn allowed. **The reproduction of #968**: the process
  that turns keeps refusing, and `next_process()` opens absolute, moves, and
  reads the display as `Z - origin`.
- On `demo-zeiss` with `FakeMTB` patched to `focus_origin_um=0.0` in
  `smc.testing.fake_mtb`: `acquire_stack` and `smc z move` refused, `smc z get`'s
  three texts.
- **Not verified, for the next visit** (the owner at the stand, nothing on the
  stage): after a power-on, `smc z get` says `frame in doubt` and its display
  matches the touch screen, `smc z move` is refused with the advice, `smc z jog
  20` moves; after one turn and a new process, `absolute`, and the display
  matches the touch screen; the reflection of `GetMeasurementOrigin`'s
  parameters on MTB 3.14.

### 15.4 What the guard did not reach (#1096)

Fixed by `/plan 1096` (2026-12-24), from the review of #1094 and the Report of
#1069. The rule of D1 does not change: no absolute Z is sent in doubt, and no
stored Z is reached by a jog in its place. Measured on the zeiss fake in doubt
(Z 14.991 µm, limits in the absolute frame) on 2026-12-24, at `2416c00`:

| Call in doubt | What it did |
|---|---|
| a turn with a ceiling at 6260 µm | `at or under the registration's focus`, `reached=True` |
| the same turn in dry run | `would turn to ..., no higher than 6260.00 µm` |
| a dry turn with `turret_turn_z_um` | `would turn to ...`; the real one is refused |
| `goto-point` with a Z | XY moved, then Z refused, even for the Z the drive reads |
| one engage that takes a first lock | four reads of `Safety.z_soft_limits_um` |

**D10. A plugin asks before it moves.** The facade gains

```python
class Microscope:
    def check_z_target_um(self, z_um: float) -> None: ...  # D10
    def z_limits_lacking(self) -> str: ...  # D12
```

`check_z_target_um` raises what `ZStage.move_to_um(z_um)` would raise now, in the
same words, and sends nothing: it is `Safety.check_z_absolute_target_um`. It is a
question, not the guard: the gate of D5 still judges the move when it is sent.

**D11. `goto-point` is refused whole, or goes whole.** With a Z asked, before the
autofocus is switched off and before XY moves, in dry run too:
1. the frame is read; in doubt, Z is read, and when it lies within
   `Z_ALREADY_THERE_UM = 0.5` (assumed: a drive at rest reads within it) of the
   Z asked, **no Z move is sent**: XY goes, the result's `z_um` is `None` (Z was not
   moved) and an `assumed` line says `Z was not moved: it already reads {here} µm,
   the {asked} µm asked, and the frame of Z is in doubt, so an absolute Z move is
   refused`;
2. otherwise `check_z_target_um(z_um)`: a frame in doubt or a Z outside the soft
   limits is refused with nothing moved, in the layer's words.

In an absolute frame, and on a stand that declares none, the Z move is sent even
to where Z is, as before. The comparison of point 1 is between two numbers whose
frames may differ (a mark kept from before another power-on). It is allowed because
it can only lead to *not* moving Z, which is what a click with no Z does, and the
line says what was read; it never picks a Z to send (FM-361).

Refused: reaching a mark by a relative move while in doubt. A mark does not record
the connection its Z was read in, so nothing proves that both are in one frame,
and D1 is the owner's. It would need that record first.

**D12. A refusal for limits not in force names the frame.** `z_limits_lacking()`
(on `Safety`, which the facade calls) says why `ZStage.limits_um()` is `None`:

| State | Text |
|---|---|
| none declared (no frame is read) | `the profile must set [safety] z_soft_limits_um` |
| declared, in doubt | `the [safety] z_soft_limits_um are not in force while the frame of Z is in doubt ({cause}). {advice}` |
| declared, absolute at this read | `the frame of Z could not be read a moment ago, so the [safety] z_soft_limits_um were not in force: run it again` |
| declared, on a stand that declares no frame | `the profile must set [safety] z_soft_limits_um`, as before #1170 |

The last line is only reached by a drive the layer did not build: on such a stand
`MMZStage.limits_um()` gives the declared limits and never `None`, so the text is the
one for a stand with none.

`check_sweep_bounds` (`cell_focus`, `focus-on-cells`, `well-planes`) says `{subject}
moves Z: {z_limits_lacking()}`: unchanged for the first state. In the first lock's
list of what is missing, limits declared and not in force read `[safety]
z_soft_limits_um in force (the frame of Z is in doubt)`.

**D13. A turn is judged in doubt before anything is switched off, dry run
included.** With `turret_turn_z_um` set, a focus drive and an objective to turn to,
the frame is checked at the start of the turn, before the autofocus is switched
off, and again at the lowering (a frame can stop reading in between). One text, the
one of D5's refusal.

The turn's ceiling (m2 §15.7) is not compared in doubt: the clause is `; not checked
against the registration's focus under {objective!r}: the frame of Z is in doubt
({cause})`, `reached=False`, and no Z is sent. The dry run writes no `no higher than`
and says the same clause, `reached=False` too. The turn itself is not refused: it is
the way out (D5).

**A Z that could not be read changes neither (#1203).** A turn made in doubt, whose Z
then cannot be read or reads no number, says the clause above, never `...: Z could
not be read`, and is `reached=False`: the ceiling is not compared because of the
frame, whatever the read did, so nothing says the turn reached. The Z clause before it
still says `Z could not be read around the turn`. The frame is judged before Z is
looked at. Measured on the zeiss fake in doubt on 2026-12-31, at `ddca59ca`: the real
turn said `not checked against ...: Z could not be read`, `reached=True`, and its dry
run the frame's clause, `reached=False`. In a frame that can be compared (absolute, or
a stand that declares none) an unread Z stays `reached=True` (m2 §15.10): the check
that matters runs later. Proposed by the Point of 2026-12-27 and written by `/plan
1203`; the owner's merge of its pull request is the decision.

**The dry run's words with a condenser that follows (m2 §14.8).** The frame's clause
comes after the condenser's words and before `; the turret is at`, so that `and set
the condenser to` is not read as part of the cause:
`[dry-run] would turn to '<L>' and set the condenser to '<c>'; not checked against the
registration's focus under '<R>': the frame of Z is in doubt (<cause>); the turret is
at '<T>', the condenser at '<c0>'`. Where no position follows, the clause comes right
after the turn's words. `, no higher than <c> µm (...)` keeps its place before the
condenser's words (m2 §15.7). No shipped profile declares both a frame and a condenser
map.

**D14. `smc z get` names the cause.** The line in doubt reads `frame in doubt
({cause})`, whatever the cause: `Focus reports Frame = 'in doubt'`, or `Focus: its
frame could not be read: ...`, which the turn's advice alone hid.

**D15. One engage reads the limits once.** `MMAutofocus` reads
`Safety.z_soft_limits_um` once per engage check, once per seed and once per second
lock, and hands the value to the guard, the missing list and the seed's check, so
that no first lock is allowed by limits its guard then does not have.

**D16. A jog refused inside its action says so.** When the limits were in force as
the jog was described and the frame reads in doubt inside the action, the refusal
is `Z jog {dz} µm refused: the frame of Z is in doubt ({cause}), so the soft limits
cannot judge where it would end; nothing was sent. {advice}`, never forceable,
from `Safety.check_z_jog_target_um(z_um, dz_um)`.

The time-lapse and its recipe say the doubt before they start: [timelapse](timelapse.md) §4.9 (#1233).

**Not verified, for the next Zeiss visit**, beside §15.3's list: the unit of
`GetMeasurementOrigin` where MTB 3.14 offers only the overload with no argument
(`Frame` compares with zero and does not depend on it; `MeasurementOrigin-um` and
the display of `smc z get` do).

## 16. The Colibri's manual mode is read before it is set (#969)

Fixed by `/plan 969` (2027-01-01). It extends §4 (the seam), §7.6 (the
Colibri) and §9.1 (the fake).

### 16.1 What is known

- Session 2 (#966, F11): an LED open took 10.22 s.
- Session 3 (#1036, F5) timed each MTB call over two open and close cycles of the
  475 nm LED in one process. `SetOperationMode(LEDLight, Continuous, Synchronous,
  10000)` answered `False` after 10.066 s, then after 10.046 s. Every other call
  took 1 to 55 ms; the opens took 10.21 and 10.17 s in all, the closes 0.17 and
  0.16 s. The LED lit (a GFP snap read a mean of 301.9, against 269.4 with the
  LED off).
- `SetPosition(10.0, '%')` answered `False` too, in 2 ms, with the LED already at
  10 %.
- **A hypothesis, not measured**: `False` means "nothing to change", and the mode
  call waits its whole timeout for a change that never comes. The mode was not
  read before either call.
- The read: the predecessor's smoke test calls `GetOperationMode(None, None)` on
  `IMTBFluorescenceLEDControl` (`tools/mtb_smoke_test.py`, HEAD f476600), so it
  has two out-parameters. Its answer was never recorded, and session 1's dumps of
  MTB 3.14 say which types exist, not their members: **its signature and its
  answer on this stand are not known.**

### 16.2 Decisions

**D1. The seam.** `MTBLEDController` gains `operation_mode() -> tuple[str, str]`,
the member names of the operation mode and of the trigger mode, in that order.
`set_manual_mode(timeout_ms) -> bool` gives MTB's own answer back, which was
dropped. `api.py` holds `LED_MANUAL_MODE = ("LEDLight", "Continuous")`.

**D2. The .NET read.** `GetOperationMode` is called with `(None, None)`, then with
no argument, the second only after pythonnet's `TypeError` (the rule of §11.3).
Each name is the text after the last dot, as DF2's `operation_mode` reads it.
Each of these is an `MTBError` naming what was answered, or the shapes tried and
the reflected signature, which the stand's log then carries: an answer holding
`False` (its out-parameters are then the enums' first members and say nothing),
anything but two values besides a `True`, no such member, a call that raises.

**D3. The device judges** (§5). `MTBColibri` reads the mode at every open, never
from memory, since another MTB client may change it. When it reads
`LED_MANUAL_MODE`, nothing is sent. When it reads another mode, or cannot be read
(a WARNING), `SetOperationMode` is sent with `LED_TIMEOUT_MS`, as before.

**D4. A `False` from the set is a WARNING, not a failure.** It carries the seconds
the call took (`time.perf_counter`, FM-197) and what was read before. The open
goes on: the stand answers `False` and lights the LED (§16.1), and the
`GetOnOff` readback stays the check.

**D5. `LED_TIMEOUT_MS` is not lowered** for this call: whether a real change of
mode ends within less is not measured.

**D6. The fake.** `FakeLEDController.mode` starts at `("LEDTriggerBuffer",
"Continuous")`, so that the set runs by default; `mode_unreadable` makes the read
raise; `mode_wait_s` is what a set that changes nothing waits before it answers
`False`, as the stand did; `refuse_next` answers `False` and changes nothing;
`manual` is read from `mode`. The read is recorded in `calls`.

### 16.3 Not verified (for the next Zeiss visit)

The signature and the answer of `GetOperationMode` on MTB 3.14; the mode after a
power-on; whether a set that changes the mode answers `True`, and takes effect
when it answers `False`; and the hypothesis itself. Two opens of one LED, timed,
with the log's lines, answer all of them: under a second, or a WARNING that says
what was read.
