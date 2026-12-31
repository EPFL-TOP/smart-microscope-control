# M3 design — plate tools as plugins


- **Status**: design for issue #18 (§1, 2026-10-26); the plate-scan
  workflow, §2 to §16, for issue #192 (2026-10-27); the plate from images of
  the walls, §17, for issue #328 (2026-11-05); objectives' offsets, §18,
  for issue #340 (2026-11-05); the sides of a wall, §19, for issue #327
  (2026-11-09); the focus on the cells, §21, for issue #341 (2026-11-09);
  the lab's own plate definitions, §22, for issue #400 (2026-11-10); a
  plan's calibration from another run document, §23, for issue #383
  (2026-11-10); the plate's orientation in its holder, §24, for issues #434
  and #422 (2026-11-11); a run's frames for whoever runs it, §25, for issue
  #447 (2026-11-11); the cells' plane in the route and the export, §26, for
  issue #392 (2026-11-13); a registered plate that was taken out and put
  back, §27, for issue #542 (2026-11-18); the fields a selection chose,
  scanned at another objective, §28, for issue #637 (2026-11-26); a wall's
  side that is not found keeps its frames and says what they showed, §17.8,
  for issue #732 (2026-12-02); the 40×'s start plane against the
  registration's focus, §29, for issue #731 (2026-12-03); the stand's
  measurements kept per stand and objective, §30, for issue #773 (2026-12-04);
  where each field's time goes in the scan, §31, for issue #778 (2026-12-04);
  the camera calibration that finds a field it can calibrate on, §32, for issue
  #774 (2026-12-04); the plate registered from the holder's estimate, the wells
  chosen by smc, §33, for issue #775 (2026-12-04); the gaps in what `plate-walls`
  checks before the first move, §17.11, for issue #352 (2026-12-09); the plate's
  shift between the map and the scan objectives from two wall edges, §34, for issue
  #924 (2026-12-10); that shift from the texture both frames share, §34.8, for issue
  #1043 (2026-12-16); the record's matrices and the measure's rendering the
  overlay shares, §34.9, for issue #1056 (2026-12-21); a stand whose rows run toward +Y, §35, for issue #1037
  (2026-12-16); a plate check whose walls were imaged at another Z, §27.10, for
  issue #1045 (2026-12-16), its words amended for #1090 (2026-12-31).
- **Owner**: the design session. **Executors**: `/develop` sessions, one per issue.
- **Rule**: as in M1 and M2, this document is the contract between issues
  that are built in parallel. Names, module paths and signatures below are
  fixed; an executor who needs to change one stops and comments on its
  issue instead. M1's conventions (§2), its CLI rules (§9) and its error
  taxonomy hold everywhere this document does not say otherwise.

Read first: [ADR-0004](../adr/0004-plugin-architecture.md) (tools are
plugins over capabilities), [ADR-0003](../adr/0003-capabilities-roles-and-profiles.md),
M1 §2, §7 (the facade) and §9 (the CLI).

## 0. Scope

M3 turns the plate tools of `nikon-control` into plugins: the plugin API
and the run document (#18), then one workflow on the Ti2-E, end to end
(re-scoped 2026-10-26, `docs/roadmap.md`): calibrate the camera and the
plate, choose wells, scan them at 40x, detect single and doublet cells,
count them per well, choose fields of view and the shortest route between
them, show it, and export it to NIS-Elements. §1 fixes #18. §2 to §16 fix
every interface of the workflow at once (#192), so that its issues are
planned and built in parallel; a plan may extend this document only
additively (a new optional `RunContext` method, a new optional field with
a schema bump, §1.7), and anything else comes back as a `## Plan
deviation`.

`nikon-control` had no run document in code, only the note
(`docs/acquisition-architecture.md`) and ad-hoc files: a `plate.json`
without a version, rewritten in place, and a corrupt one silently replaced
by `{}`; a `scan.json` rewritten per well. Nothing in it was atomic,
versioned, invalidated or resumable, so everything in §1.7 is new design,
not a port. Two of its facts shape §1: plate registration (#19) and plate
finding (#20) produce the same thing, which the wells read whichever
produced it (§1.3, *slots*); and timings (#24) and the camera calibration
(#22) are used by the scan when present, not required (§1.3,
`reads_optional`).

## 1. The plugin API (#18)

### 1.1 What was measured (2026-10-26, pydantic 2.13.5, typer 0.27.2, Python 3.13)

- A generic `Protocol[P, R]` with class attributes `Params: type[P]` and
  `Result: type[R]` and `run(self, microscope, params: P, ctx) -> R`
  passes `mypy --strict` with the repository's configuration when a
  concrete class sets `Params = StageReportParams` and types `run` with
  its own models, assigned to both `Plugin[StageReportParams,
  StageReportResult]` and `Plugin[Any, Any]`. ruff's `N` rules accept the
  `Params`/`Result` attribute names. `isinstance(obj, Plugin)` works at
  runtime with `@runtime_checkable` (data members included) and is
  `False` for `object()`.
- `ConfigDict(allow_inf_nan=False)` refuses `nan` and `inf` both from
  Python and from the strings `"nan"`, `"inf"`, `"NaN"` (error type
  `finite_number`).
- `Model.model_validate(raw)` in pydantic's default lax mode turns the
  strings of a command line into the field's type: `"3"` and `"3.0"` into
  `int` (`"3.5"` refused), `"1e3"` into `1000.0`, `"false"`, `"no"`,
  `"off"`, `"0"` into `False` (`"2"` refused), a `Path`, an `Enum` member
  and a `Literal` from their text; a `str` field keeps `"3"` as `"3"`. It
  does **not** turn a string into a list or tuple (`tuple_type`), and
  neither does `model_validate_strings`: a container field needs its value
  decoded first (§1.6). `extra="forbid"` refuses an unknown key
  (`extra_forbidden`).
- `model_dump(mode="json")` of a model holding a lone surrogate (an
  adapter's string, FM-05) succeeds, `json.dumps(..., ensure_ascii=True)`
  writes it as `\udc80`, and the round trip gives back an equal model;
  `model_dump_json()` of the same model raises
  `PydanticSerializationError`. A UTC `datetime` dumps as
  `2026-10-26T09:00:00Z`. A `useq.WellPlatePlan` field round-trips
  through `model_dump(mode="json")` and `model_validate`.
- `json.loads` of a file read with `encoding="utf-8"` fails on a
  byte-order mark (FM-80); `encoding="utf-8-sig"` reads it.
- `importlib.metadata.EntryPoint(name=..., value="module:Attr",
  group="smc.plugins").load()` returns the attribute of a module already
  in `sys.modules`; its `.dist` is `None`. The group is declared, empty,
  in `pyproject.toml`.
- `FakeCore.demo_like()` gives every capability; a profile with
  `[roles.exclude] xy_stage = ["XY"]` and `focus = ["Z"]` over it gives a
  facade without `XYStage` and `ZStage`, and `require(XYStage)` then
  raises a `CapabilityMissingError` whose text contains `[roles.assign]`
  (FM-36).

### 1.2 Module map

```
src/smc/plugins/
  __init__.py        re-exports the public names of api, errors, registry, params, runner
  api.py             PluginParams, PluginResult, Plugin, Progress, RunContext, StopRequested
  errors.py          PluginError and its subclasses (§1.9)
  registry.py        GROUP, PluginEntry, LoadFailure, Registry, discover(), load()
  params.py          parse_params(), describe_params()
  runner.py          check_ready(), run_plugin()
  stage_report.py    the built-in StageReport plugin (§1.11)
src/smc/run/
  __init__.py        re-exports document's public names
  document.py        SCHEMA_VERSION, StageStatus, ReadRecord, StageRecord,
                     RunDocument, RunDocumentError, write_stage()
src/smc/cli.py       `smc run` (§1.10)
```

`smc.run` imports nothing from `smc.plugins` (plugins depend on the run
document, not the reverse) and nothing from `smc.hardware`. Neither
package imports `pymmcore_plus` (TID251).

### 1.3 The protocol and its models — `smc/plugins/api.py`

```python
class PluginParams(BaseModel):
    """Base of every plugin's parameters."""

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)
```

```python
class PluginResult(BaseModel):
    """Base of every plugin's result."""

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    # What the result rests on that was assumed rather than measured.
    assumed: tuple[str, ...] = ()
```

```python
P = TypeVar("P", bound=PluginParams)
R = TypeVar("R", bound=PluginResult)


@runtime_checkable
class Plugin(Protocol[P, R]):
    name: str
    summary: str
    Params: type[P]
    Result: type[R]
    requires: tuple[type, ...]
    provides: str
    reads: tuple[str, ...]
    reads_optional: tuple[str, ...]

    def run(self, microscope: Microscope, params: P, ctx: RunContext) -> R: ...
```

- **`name`**: kebab-case, `NAME_PATTERN = r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*"`
  (full match), equal to the entry point's name. It keys the plugin's
  record in the run document and names its logger.
- **`summary`**: one line for `smc run --list`.
- **`Params`, `Result`**: subclasses of `PluginParams` and
  `PluginResult`. The bases make every float finite (FM-32: a bound the
  plugin forgot still refuses `nan`), refuse unknown keys, and freeze the
  model. Unknown is `None`, never `nan` ("unknown beats guessed"). A
  result field that says where to image is a `useq` object (ADR-0004).
- **`requires`**: capability Protocols, each a key of
  `smc.hardware.microscope.CAPABILITY_ROLES`.
- **Slots.** `provides` names the slot of the run document that the result
  fills, by the same pattern; by convention it is the plugin's name unless
  several plugins produce the same thing. #19 and #20 both provide
  `plate`, and #21 reads `plate` whichever plugin wrote it. The model of a
  slot belongs to the plugin that introduces it; another provider imports
  that `Result` (or a subclass of it) rather than redefining it.
- **`reads`**: slots the plugin needs; the runner refuses to start without
  them (§1.8). **`reads_optional`**: slots the plugin uses when they are
  usable (the scan's timings and camera calibration). The two are
  disjoint and neither holds `provides`.
- **`reuses_from`** (#626): an optional class attribute, read with
  `getattr(plugin, "reuses_from", ())` as `offline` is, so no member of the
  Protocol. It names the `Params` fields, each `Path | None`, from which the
  plugin copies **its own slot** out of another run document
  (`camera-calibration`'s `from_run_doc`). `check_run_doc` (§1.8) refuses one that
  names the document the run writes. A plugin that reads *another* stage out of
  a document (`scan-plan`'s, `plate-check`'s and `objective-offsets`'
  calibrations, §23) declares nothing: its own document is its default.
- **`run`** is the hardware loop of ADR-0004; the pure algorithm lives in
  another module and takes no `Microscope`. It returns its `Result` and
  never writes the run document itself.

The entry point names a **class**, which the registry instantiates with no
argument: `stage-report = "smc.plugins.stage_report:StageReport"`. A
plugin with an algorithm is a package, `smc/plugins/<snake_name>/` with
`algorithm.py` and `plugin.py`, registered as
`<name> = "smc.plugins.<snake_name>.plugin:<ClassName>"`.

```python
@dataclass(frozen=True, slots=True)
class Progress:
    plugin: str
    done: int
    total: int | None
    message: str
```

```python
class StopRequested(Exception):
    """A plugin's way out when ``ctx.should_stop()`` is true."""
```

`StopRequested` derives from `Exception` and from nothing in
`smc.plugins.errors` or `smc.hardware.errors`, so an `except PluginError`
or `except SafetyRefusedError` in a loop never swallows a stop (FM-64).

### 1.4 `RunContext` — what a plugin gets besides the microscope

```python
class RunContext:
    plugin: str
    logger: logging.Logger
    run_dir: Path
    run_doc: Path
    dry_run: bool
    document: RunDocument  # algorithms.md §5.8, #567

    def progress(
        self, done: int, total: int | None = None, message: str = ""
    ) -> None: ...
    def show_frame(
        self,
        image: npt.NDArray[Any],
        *,
        xy_um: tuple[float, float] | None = None,
        label: str = "",
    ) -> None: ...  # §25, #447
    def should_stop(self) -> bool: ...
    def raise_if_stopped(self) -> None: ...
    def wait_s(self, seconds: float) -> None: ...
    def upstream(self, slot: str, model: type[M]) -> M: ...
    def upstream_or_none(self, slot: str, model: type[M]) -> M | None: ...
    def save_checkpoint(self, state: BaseModel) -> None: ...
    def checkpoint(self, model: type[M]) -> M | None: ...
```

`M = TypeVar("M", bound=BaseModel)`. The constructor is the runner's
(keyword-only, not public API): a plugin is tested through `run_plugin`
with a run document under `tmp_path`, never by building a context.

- **`logger`** is `logging.getLogger(f"smc.plugins.{name}")`. The context
  adds no handler and sets no level (FM-46); the CLI's `-v` shows it.
- **`run_dir`** is the folder of the run document. A plugin that writes
  files (the scan's frames, #21) writes them under it and stores their
  paths relative to it in its result, so the folder moves as a whole.
- **`run_doc`** is the path of the run document as the runner was given it
  (added for #195, which prints the file's name in its header; the context
  already held it, privately, for `save_checkpoint`). A plugin reads its
  `.name`; it never writes the document, and never puts the path in a result
  (FM-50).
- **`dry_run`** is `microscope.dry_run`, for a plugin that must label what
  it did not do.
- **`document`** (algorithms.md §5.8, #567) is the run document as the runner
  read it before `run`, the snapshot that `upstream` reads, never read again.
  A plugin that hands records to a pure function that wants the document
  (route's `Scan`) passes it on; a read through it of a slot the plugin did
  not declare in `reads` is one that staleness does not see, so reads go
  through `upstream`.
- **`progress`** builds a `Progress` and hands it to the runner's
  `on_progress`. Not validated (a cosmetic bug must not end a scan). A
  callback that raises an `Exception` is logged once at WARNING and not
  called again in this run; the run goes on. `KeyboardInterrupt` passes.
- **`show_frame`** hands a frame the plugin has taken to the runner's
  `on_frame`, for a page to show; nothing when there is none (`smc run`).
  Never copied, never validated, never fatal, like `progress` (§25).
- **`should_stop`** is true once the runner's `stop` event is set (a UI's
  Stop, a test). The CLI has no stop event: Ctrl-C is the
  `KeyboardInterrupt` that the Executor already turns into a stop (M1 §9).
  **`raise_if_stopped`** raises `StopRequested` when it is true.
- **`wait_s`** waits up to `seconds` (finite, ≥ 0, else `ValueError`) on
  the stop event in slices of at most 0.1 s, and raises `StopRequested` if
  it is set. The slices keep Ctrl-C deliverable on Windows, where one long
  lock wait is not interrupted (CPython's documented behaviour, the cause
  of FM-83; not measured on a stand). A plugin never calls `time.sleep`.
- **`upstream(slot, model)`** returns the result of the slot's provider,
  validated by `model`, from the snapshot of the document the runner took
  before `run`. A slot not in `reads` raises `ValueError` (a plugin bug:
  the declaration is what the runner checked). A result that `model`
  refuses raises `UpstreamError` naming the slot, the provider and the
  first validation error, with the fix `run <provider> again`.
- **`upstream_or_none(slot, model)`** is the same for a slot in
  `reads_optional`; it returns `None` when the slot is not usable (§1.8),
  and a usable result that `model` refuses still raises `UpstreamError`.
- **`save_checkpoint(state)`** writes `state.model_dump(mode="json")` into
  the running record's `checkpoint` and the record to the run document
  (§1.7, atomically). A plugin calls it after each unit of work it would
  not want to repeat (a well, a field). A `RunDocumentError` from it ends
  the run.
- **`checkpoint(model)`** returns the checkpoint of the attempt being
  resumed, validated by `model`, or `None` when the run was not started
  with `resume=True` or the previous attempt saved none. A checkpoint that
  `model` refuses raises `ResumeError`.

### 1.5 The registry — `smc/plugins/registry.py`

```python
GROUP = "smc.plugins"


@dataclass(frozen=True, slots=True)
class PluginEntry:
    plugin: Plugin[Any, Any]
    target: str
    distribution: str | None
    version: str | None


@dataclass(frozen=True, slots=True)
class LoadFailure:
    name: str
    target: str
    distribution: str | None
    reason: str


@dataclass(frozen=True, slots=True)
class Registry:
    plugins: Mapping[str, PluginEntry]
    failures: tuple[LoadFailure, ...]


def discover(entry_points: Iterable[EntryPoint] | None = None) -> Registry: ...
def load(
    name: str, entry_points: Iterable[EntryPoint] | None = None
) -> PluginEntry: ...
```

`entry_points=None` reads `importlib.metadata.entry_points(group=GROUP)`;
tests pass their own `EntryPoint` objects (`value=f"{__name__}:Good"`
loads a class of the test module itself, §1.1). `target` is the entry
point's `value`; `distribution` and `version` come from `ep.dist` when it
is set.

**Failures are findings.** `discover()` never raises for a plugin: each
entry that fails one of these checks becomes a `LoadFailure` and the
others load. In order:

1. Identical `(name, value)` pairs are one entry (an editable install can
   list a distribution twice). Two entries with one name and different
   values are both failures, `registered twice: <target> (<dist>), <target>
   (<dist>)`: nothing shadows a plugin silently.
2. `ep.load()` raising any `Exception`: `could not be imported:
   <Type>: <message>`.
3. Not a class: `names a <type name>, not a class`. Instantiating it
   raising: `could not be created: <Type>: <message>`.
4. `isinstance(instance, Plugin)` false: `lacks <member>, <member>`, the
   missing members by name.
5. `name` not equal to the entry point's name, or not matching
   `NAME_PATTERN`; `provides` or a read not matching it; `reads` and
   `reads_optional` not disjoint, or `reads_optional` holding `provides`
   (`reads` may hold it since §24 D8: a tool that turns the slot it reads).
6. `Params` not a subclass of `PluginParams`, `Result` not one of
   `PluginResult`; `requires` not a tuple of classes that are keys of
   `CAPABILITY_ROLES`: `requires <name>, which is not a capability`.

`KeyboardInterrupt` and `SystemExit` raised by an import pass through.
`load(name)` imports only the entries with that name: an unknown name
raises `PluginNotFoundError` with the names of the group (read without
importing anything), and a failure raises `PluginLoadError` holding the
`LoadFailure`. `plugins` is ordered by name; `failures` by name, then
target.

### 1.6 Parameters from text — `smc/plugins/params.py`

```python
def parse_params(model: type[P], pairs: Sequence[str]) -> P: ...
def describe_params(model: type[PluginParams]) -> list[tuple[str, str, str, str]]: ...
```

`parse_params` is what `smc run --param` uses, and a future UI form posts
the same strings. Every problem is collected, then one `ParamsError`
lists them all:

1. Each item splits at its first `=`. No `=`, or an empty key: `expected
   key=value, got '<item>'`. The value may be empty, and may contain `=`.
2. A key that is not a field of `model`: `unknown key '<key>' (keys: a,
   b, c)`. A key given twice: `'<key>' given twice`. Keys are field names
   exactly (snake_case); there are no aliases.
3. The field's annotation, with `None` removed from a union, is
   *scalar* when it is `str`, `int`, `float`, `bool`, `Path`, an `Enum`
   subclass or a `Literal`. A scalar value is passed as the raw string
   (§1.1); the exact text `null` is `None` when the annotation admits
   `None`. Any other field takes JSON: the value goes through
   `json.loads`, and a decode error reads `'<key>' takes JSON, for example
   ["A1", "B2"]`.
4. `model.model_validate(raw)`: each validation error becomes
   `<key>: <pydantic message>`.

`ParamsError` says `smc run <plugin> --show-params` lists the keys.

`describe_params` gives one row per field, in declaration order: the name;
the type (`str(annotation)` with `typing.` removed, a class by its
`__name__`); the default (`repr`, `(required)` when there is none); the
constraints (`ge=1 le=100` from the field's `annotated_types` metadata,
`""` when none) followed by the field's `description`.

### 1.7 The run document — `smc/run/document.py`

One JSON file per experiment. A stage's record is keyed by the **plugin's
name**; its result fills the slot that the plugin `provides`.

```python
SCHEMA_VERSION = 1


class StageStatus(str, Enum):
    running = "running"
    done = "done"
    stopped = "stopped"
    failed = "failed"
```

```python
class ReadRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    plugin: str
    attempt: str
```

```python
class StageRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    plugin: str
    provides: str
    attempt: str
    status: StageStatus
    started_utc: AwareDatetime
    finished_utc: AwareDatetime | None = None
    profile: str
    dry_run: bool
    smc_version: str
    plugin_version: str | None = None
    params: dict[str, Any]
    result: dict[str, Any] | None = None
    checkpoint: dict[str, Any] | None = None
    reads: dict[str, ReadRecord | None] = {}
    error: str | None = None
```

```python
class RunDocument(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: int = SCHEMA_VERSION
    created_utc: AwareDatetime
    stages: dict[str, StageRecord] = {}

    @classmethod
    def new(cls) -> RunDocument: ...
    @classmethod
    def load(cls, path: Path) -> RunDocument: ...
    @classmethod
    def load_or_new(cls, path: Path) -> RunDocument: ...
    def provider(self, slot: str) -> StageRecord | None: ...
    def is_stale(self, plugin: str) -> bool: ...
    def unusable(self, slot: str, *, profile: str, dry_run: bool) -> str | None: ...
```

```python
class RunDocumentError(Exception):
    path: Path
    reason: str
    kept: Path | None
    record: StageRecord | None


def write_stage(path: Path, record: StageRecord) -> RunDocument: ...
```

**Fields.**

- `attempt` is `uuid.uuid4().hex`, new for every run of a stage, resumed
  runs included. It is what a downstream read records.
- `profile` is `microscope.profile.microscope.name`; `smc_version` is
  `smc.__version__`; `plugin_version` is the distribution's version from
  the registry, `None` when unknown. No host name, user name or serial
  number goes into the document: run documents are attached to issues
  (FM-50).
- `params` and `result` are `model_dump(mode="json")`. The document is
  plain data: it loads, and `smc run --list` works, without the plugin
  that wrote it installed; a reader validates a result with the model it
  expects (§1.4).
- `reads` maps each slot of `reads` and `reads_optional` to the provider's
  plugin and attempt at the start of the run, `None` for an optional slot
  that was not usable.
- `error` is one line, `<Type>: <message>`, for `failed` and for a
  `stopped` that came from `KeyboardInterrupt` (`KeyboardInterrupt: Ctrl-C`).
- `checkpoint` is cleared when the stage ends `done`.

**Reading.** `load` reads the bytes and decodes them as `utf-8-sig` (a
byte-order mark from Notepad is accepted, FM-80). It raises
`RunDocumentError` (and never returns a partial document) for: a missing
file; a directory; an `OSError`; bytes that are not UTF-8; invalid JSON
(with line and column); a top level that is not an object; a
`schema_version` that is not an integer, below 1, or above
`SCHEMA_VERSION` (`written by a newer smc (schema N); this smc reads
schema 1 — upgrade smc`); any validation error (its location and
message). `load_or_new` returns `RunDocument.new()` for a missing file
only, and nothing is written until a stage is: **an unreadable document is
never overwritten**, it may be the only record of an experiment.
`extra="forbid"` at every level means a document with a field this smc
does not know is refused rather than loaded and rewritten without it
(FM-107). Every change of the document's fields therefore bumps
`SCHEMA_VERSION`, and `load` migrates an older version in code.

**Writing.** `write_stage(path, record)` loads the file fresh
(`load_or_new`), sets `stages[record.plugin] = record`, and replaces the
file atomically; it returns the document written. It never writes from a
copy held in memory, so a second writer's other stages survive. Two writes
of the same file at the same instant can still lose one record: one writer
per run document is assumed and not locked (§1.13). The bytes are
`json.dumps(doc.model_dump(mode="json"), indent=2, ensure_ascii=True,
allow_nan=False) + "\n"`, ASCII only: a lone surrogate (FM-05) and `µ`
are escaped, so no console or code page can mangle the file. The
replacement follows `backends/mm.py::_write_atomically` (FM-38): a
temporary `.<name>.<token>.smc-tmp` beside the file, created with
`O_EXCL` and mode `0o666`, written, `fsync`ed, closed, then `os.replace`,
retried 5 times 0.05 s apart on `PermissionError` (antivirus or an indexer
holding the file on Windows, FM-24, as `_mm_child._write` does). A failed
write removes the temporary file and raises `RunDocumentError` saying the
document is as it was; a failed rename keeps the temporary file, names it
in `kept`, and says so. The helper is private to `document.py` (the five
existing copies are not merged in this issue).

**Slots.** `provider(slot)` is the record with the latest `started_utc`
among those whose `provides` is `slot` (ties broken by plugin name), `None`
when there is none. The latest attempt decides even when it did not finish:
a re-run of plate registration that failed leaves no usable plate, rather
than the older one silently. A **read never resolves to the reader's own
record** (§24 D8): `provider(slot, excluding=reader)` leaves it out, and
`is_stale`, `unusable(..., reader=)`, the runner and `RunContext` judge a
plugin's reads that way, which changes nothing for a plugin that does not
read the slot it provides.

**Staleness.** `is_stale(plugin)` is true when the plugin's record read a
slot whose provider has changed since: for each `(slot, read)` in its
`reads`, the current `provider(slot)` is `None` where `read` was not, or
another plugin or attempt than `read`, or is itself stale (recursively,
with a visited set). An optional slot read as `None` that now has a `done`
provider also makes the record stale. A record that never read anything is
never stale.

**Usability.** `unusable(slot, *, profile, dry_run)` returns `None` when
the slot can be read, else the reason, each with its fix:

| Condition | Reason |
|---|---|
| no provider | `the run document has no <slot>; smc run --list shows which plugin provides it` |
| provider not `done` | `the last run of <plugin> ended <status>; run it again` (`running` reads `is still running or was interrupted`) |
| provider stale | `<plugin> read its inputs from an earlier run; run it again` |
| provider's `profile` differs | `<plugin> was run on <profile>, this is <profile>` |
| provider was a dry run and this run is not | `<plugin> was a dry run; run it without --dry-run` |

A dry run may read a real result.

### 1.8 The runner — `smc/plugins/runner.py`

```python
def check_ready(
    plugin: Plugin[Any, Any],
    doc: RunDocument,
    params: PluginParams,
    *,
    profile: str,
    dry_run: bool,
    resume: bool,
) -> None: ...
```

```python
def run_plugin(
    plugin: Plugin[Any, Any],
    microscope: Microscope,
    params: PluginParams,
    run_doc: Path,
    *,
    resume: bool = False,
    on_progress: Callable[[Progress], None] | None = None,
    stop: threading.Event | None = None,
    plugin_version: str | None = None,
    on_frame: Callable[[ShownFrame], None] | None = None,  # §25, #447
) -> StageRecord: ...
```

`check_ready` touches neither hardware nor files, so the CLI calls it
before it opens the stand (FM-30), and `run_plugin` calls it again on the
document it loads. It raises `UpstreamError` for the first slot of
`reads` that is `unusable`, with that reason; and, when `resume` is true,
`ResumeError` when the plugin has no record (`nothing to resume`), its
record is `done` (`<plugin> finished; run it without --resume`), its
`params` differ from `params.model_dump(mode="json")` (`the parameters
differ from the run being resumed: <keys>`), or its profile differs.

```python
def check_run_doc(
    plugin: Plugin[Any, Any], params: PluginParams, run_doc: Path
) -> None: ...
```

**A reuse never names the document the run writes** (#626, F15). The runner
marks a stage `running` in its own document before `run`, and that replaces the
record of the same stage, the very record a reuse of the plugin's own slot would
copy: `smc run camera-calibration --run-doc A --param from_run_doc=A` found its
own `running` stage, refused with `the last run of camera-calibration is still
running or was interrupted`, and left the document's calibration `failed`
(Ti2-E session 6: the morning's calibration was lost, and survived only in a copy).
`check_run_doc` is the check that has to come first. For each field of the
plugin's `reuses_from` (§1.3) that is not `None`, it asks whether the field's path
and `run_doc` are one file, and raises `ParamsError` (exit 2, so the page says it as
text) if so: `<field> names the run document this run writes (<path as typed, with
forward slashes>), where this run replaces the <slot> it would copy: name a copy of
it or another run document (nothing was written)`.

- **One file has many names** (FM-24). Two files that exist are compared with
  `Path.samefile` (a relative and an absolute name, `a/../run.json`, a symbolic or
  a hard link, a volume that folds case). A document that is not there yet, which the
  first write would create and then read, is compared by `Path.resolve()` and
  `os.path.normcase`; a lexical `abspath` is not enough (measured: a temporary folder
  that is a symbolic link, `/var` for `/private/var` on macOS).
- **The file system may not answer** (FM-116): an `OSError` from `exists`,
  `samefile` or `resolve`, and the `ValueError` that Python 3.10 and 3.11 raise from
  `resolve` for a path with a NUL (the page's field can hold one), are answered *no*.
  The document was read a line before and is written a line after, and says so in
  its own words if the drop lasts.
- It writes nothing and touches no hardware, but it asks the file system, which
  `check_ready` never does (its contract is a document object, never a path). It
  is a function of its own for that reason, and a name in `reuses_from` that is no
  field of the parameters raises `AttributeError`: a typo would switch the guard off
  without a word.
- It is called after `check_ready` by `run_plugin` (before the requirements and
  before the first write), by `smc run` (before the stand opens, FM-30) and by the
  plate page's `_prepare` (the click's outcome, FM-169), each with the document the
  run is into.

`run_plugin`, in this order:

1. `params` not an instance of `plugin.Params`: `TypeError` (a bug).
2. `doc = RunDocument.load_or_new(run_doc)`; `check_ready(...)` with
   `profile=microscope.profile.microscope.name` and
   `dry_run=microscope.dry_run`; then `check_run_doc(plugin, params, run_doc)`
   (#626).
3. Requirements: every capability of `requires` for which
   `microscope.has()` is false. When any is missing, `RequirementsError`
   lists them all, with each `CapabilityMissingError` message that
   `microscope.require()` gives. Nothing has been written.
4. The `running` record: a new `attempt`, `started_utc` now, `reads` from
   the document (the optional slots that are `unusable` recorded as `None`
   and logged with their reason: at INFO when a provider exists and cannot be
   used, at DEBUG when nothing provides the slot, m5 §23 D8), and, when resuming, the previous
   record's `checkpoint`. `write_stage`. A `RunDocumentError` here ends the
   run before any hardware is touched. When the plugin has a `stopped` or
   `failed` record with a checkpoint and `resume` is false, the runner logs
   at INFO that `--resume` would continue it, and starts afresh.
5. `result = plugin.run(microscope, params, ctx)`, where `ctx` reads the
   snapshot `doc` of step 2.
6. The outcome, written with `write_stage`:
   - a `plugin.Result` instance: `done`, `result` dumped, `checkpoint`
     cleared, `finished_utc` set; the record is returned. Anything else:
     `failed` with `TypeError: <plugin> returned <type>, not <Result>`,
     and that `TypeError` raised.
   - `StopRequested`: `stopped`, `checkpoint` kept; the record is
     returned (a stop is an outcome, not an error).
   - `KeyboardInterrupt`: `stopped`, `error` set, `checkpoint` kept; then
     re-raised (FM-71: the operator's stop is not turned into a result).
   - any other `BaseException`: `failed`, `error` its one line,
     `checkpoint` kept; re-raised unchanged, so a `HardwareError` or a
     `SafetyRefusedError` reaches the CLI's mapping as it is.
   If the outcome's write fails while an exception is in flight, the
   write's error is logged at ERROR and the original exception is raised
   (the document then shows `running`, which `unusable` reads as
   interrupted). If the `done` write fails, `RunDocumentError` is raised
   with `record` set to the `done` record, so the caller can still show
   the result (FM-34).

The runner keeps no exception in a local or an attribute beyond its
`except` block (FM-98), and `RunContext` holds no reference to the
microscope (FM-92).

### 1.9 Errors — `smc/plugins/errors.py`

```python
class PluginError(Exception):
    """A plugin could not be found, loaded, configured or started."""
```

| Class | Attributes | Raised by | `smc run` exit |
|---|---|---|---|
| `PluginNotFoundError` | `name`, `available: tuple[str, ...]` | `load` | 2 |
| `PluginLoadError` | `failure: LoadFailure` | `load` | 1 |
| `ParamsError` | `plugin`, `problems: tuple[str, ...]` | `parse_params` | 2 |
| `RequirementsError` | `plugin`, `missing: tuple[str, ...]`, `details: tuple[str, ...]` | `run_plugin` | 1 |
| `UpstreamError` | `plugin`, `slot`, `reason` | `check_ready`, `ctx.upstream` | 2 |
| `ResumeError` | `plugin`, `reason` | `check_ready`, `ctx.checkpoint` | 2 |

All derive from `PluginError`, which is neither a `RuntimeError` nor a
`HardwareError`: a configuration problem is not a device fault.
`RunDocumentError` (in `smc.run`, exit 1) derives from `Exception` only.
Each class with its own `__init__` defines `__reduce__`, as
`smc.hardware.errors` does, so it survives a worker process. Messages name
the plugin and end with what to do (`smc run --list`, `--show-params`,
`smc run <provider> --run-doc <path>`), never only what went wrong.

The exit codes follow M1 §9: 2 when nothing was sent because of an
argument or a precondition the operator fixes with a command; 1 for a
hardware, profile or file error, a plugin that does not load, a stand that
lacks a capability (as `smc stage get` on a stand without one), and a
plugin's own exception; 130 for Ctrl-C.

### 1.10 CLI — `smc run`

```
smc run --list
smc run NAME --show-params
smc run NAME [-p PROFILE] --run-doc PATH [--param KEY=VALUE]... [--dry-run] [--resume]
```

One command, `@app.command("run")`, with `NAME` an optional argument.
`--list` with a `NAME`, or neither, is a usage error (exit 2).

- **`--list`** opens no stand. One aligned line per plugin, by name:
  `name  summary  requires XYStage, ZStage  provides <slot>  reads <slots>`
  (`-` for none; optional reads in parentheses), then one `✗ <name>
  (<target>): <reason>` line per `LoadFailure`. Exit 0, failures included:
  they are findings.
- **`--show-params`** opens no stand: `describe_params` as aligned rows,
  `none` when the model has no field. Exit 0.
- **A run**, in this order, so that nothing reaches the stand before
  every check that needs none has passed (FM-30). Steps 1 to 5 run inside
  one `with _Reported(ctx, after_report=...)`, so every error below gets
  its one line and its exit code; only step 4 holds the stand open.
  1. `load(NAME)`; `parse_params(entry.plugin.Params, params)`.
  2. `--run-doc` given (else usage error, exit 2: a run document is
     never created where the operator did not say); not a directory; its
     folder exists and is a directory (exit 2, like `smc snap --out`).
     `Path("")` is `.`, a directory, so an empty value is refused (FM-78).
  3. `Profile.load(profile)`; `RunDocument.load_or_new(run_doc)`;
     `check_ready(..., profile=<profile>.microscope.name, ...)`; then
     `check_run_doc(plugin, params, run_doc)` (a `ParamsError`, exit 2, #626). A
     document that does not load exits 1 and is left as it is.
  4. `with Microscope.open(profile_obj, dry_run=dry_run) as microscope:`
     then `run_plugin(..., on_progress=..., plugin_version=entry.version)`.
     The stand is released before any `✗` line (M1 §9), and the result of
     step 5 is printed after it is released.
  5. Done: `✓ <name> done in <s:.1f> s — <run_doc>, stage <name>`, then the
     result as `json.dumps(record.result, indent=2, ensure_ascii=False)`
     through `_say`, then one `! <plugin> read <slot> from an earlier run;
     run it again` line for each stage that this run made stale (stale
     after, not before). Exit 0.
  6. Stopped by `StopRequested` (a plugin's own stop): `✗ <name> stopped`,
     exit 130.
- **Errors** go through `_report`, which gains two branches before its
  fallback: `PluginNotFoundError`, `ParamsError`, `UpstreamError`,
  `ResumeError` print `str(exc)` and return 2; any other `PluginError` and
  `RunDocumentError` print `str(exc)` and return 1. When a
  `RunDocumentError` carries a `record` with a result, `after_report`
  prints that result as in step 5, so the work is not lost (FM-34).
  Ctrl-C keeps `_report`'s line and exit 130; the record says `stopped`.
- **Progress** goes to stdout through `_say`, plain text:
  `<name>: <done>/<total> <message>` (`<name>: <done> <message>` without a
  total). The first call is printed, then a call at least 1 s after the
  last printed one, and every call with `done == total`, so a fast loop
  prints its first and last lines and a long one a line a second.
- Everything is plain text: no markup (FM-36, the `[roles.assign]` of a
  `RequirementsError` survives), no wrapping (FM-37), and the cp1252
  handling of `main` applies (FM-20).

### 1.11 The built-in plugin — `smc/plugins/stage_report.py`

`stage-report` reads where the stage is, so that the whole path (entry
point, parameters, requirements, progress, stop, run document, CLI) is
exercised on the demo devices without moving anything.

```python
class StageReportParams(PluginParams):
    samples: int = Field(1, ge=1, le=100, description="How many readings to take.")
    interval_ms: float = Field(
        0.0, ge=0.0, le=10_000.0, description="Wait between two readings."
    )
    include_z: bool = Field(
        True, description="Also read Z when there is a focus stage."
    )
```

```python
class StageReading(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    x_um: float
    y_um: float
    z_um: float | None
```

```python
class StageReportResult(PluginResult):
    profile: str
    readings: tuple[StageReading, ...]
```

`StageReport`: `name = provides = "stage-report"`, `requires = (XYStage,)`,
`reads = reads_optional = ()`. `run` takes `microscope.get(ZStage)` when
`include_z` (else `None`); then, for each sample, `ctx.raise_if_stopped()`,
one reading (`z_um` is `None` without a focus stage), `ctx.progress(i + 1,
samples, "read")`, and `ctx.wait_s(interval_ms / 1000)` between two
readings (not after the last). Registered in `pyproject.toml`:

```toml
[project.entry-points."smc.plugins"]
stage-report = "smc.plugins.stage_report:StageReport"
```

### 1.12 Tests

Plugins in tests are classes of the test module, loaded through
`EntryPoint(value=f"{__name__}:<Class>")`. Runner tests run on
`fake_microscope` (no Micro-Manager); the demo test and the CLI tests are
marked `demo`. Every run document lives under `tmp_path`.

### 1.13 Not decided here

- **#19's guided steps** (seed, go to a well, capture an edge, calibrate)
  span several invocations and need state between them. #19's section
  decides how (a checkpoint, or a new optional record field with a schema
  bump); §1 does not preclude either. *Decided in §5*: neither; the
  references are parameters.
- **Several writers of one run document** (a UI and a CLI on one
  experiment): `write_stage` re-reads before it writes, and nothing locks
  the file. A lock comes with the UI (M5) if it is needed.
- **Detector plugins** (#23) are a second family behind their own
  protocol; their discovery is #23's. *Decided in §9*: a `Detector`
  protocol, and no discovery in M3.
- **A pipeline command** that runs several stages in order is not in M3:
  each stage is run alone, and the document says what is missing.
- **JSON output** of `smc run` beyond the result (M1 §9: later).

## 2. The plate-scan workflow (#192)

### 2.1 What was measured (2026-10-27)

Measured on the demo devices (pymmcore-plus 0.18.1, useq-schema 0.9.2,
pydantic 2.13.5, Python 3.13), on the model, and read from
`nikon-control@1aad7c9` by subagents (scripts in the design session's
scratchpad, not committed):

- **useq.** The registry holds `6-`, `12-`, `24-`, `48-`, `96-`, `384-`
  and `1536-well` and two coverslips. `WellPlatePlan` keeps the order of
  `selected_wells`: `([1, 0, 0], [0, 5, 0])` gives `B1`, `A6`, `A1`; its
  `selected_well_names` are `numpy.str_`, so code converts them with
  `str()`. A `GridRowsColumns` grid is laid in **stage axes**: with a plate
  rotated by 0.5°, the four fields of a 2 × 2 grid in `A3` share their `y`
  two by two, while the well centres follow the rotation. Inside a well
  the fields are snake-ordered from the top left. Under `mypy --strict`,
  `WellPlatePlan(plate=...)` wants a `WellPlate`
  (`useq.WellPlate.from_str(name)`, which pydantic would otherwise do from
  the string) and `GridRowsColumns(overlap=...)` a pair of percentages.
  The forward model is M1 §8's: `world = A1 + R(+θ) · (col · pitch_x,
  −row · pitch_y)`, θ in degrees, pitches in mm in `WellPlate`.
- **pydantic.** A model holding a `useq.WellPlatePlan`, nested tuples
  (a 2 × 2 matrix as `tuple[tuple[float, float], tuple[float, float]]`)
  and `dict[str, int]` round-trips through `model_dump(mode="json")` and
  `model_validate`; a `field_validator` calling `WellPlate.from_str`
  refuses `"glass"` (`value_error`). **The dump of a subclass that adds a
  field is refused when read through its base** (`extra_forbidden`): a
  second provider of a slot cannot return a subclass of the slot's model
  (§2.3). The prototype of §3's models passes `mypy --strict` with the
  repository's configuration.
- **The camera matrix** of §3.2 was checked against
  `smc.testing.synthetic`: on a 256 × 320 frame, the content shifts that
  two 20 µm stage moves produce, measured by FFT cross-correlation, give
  back the sample's pixel size, rotation and mirror (0° and 30° upright,
  30° and −12° mirrored, at 1.0 and 0.5 µm per pixel), and a blob placed
  at (30, 10) µm maps back to it within a pixel.
- **The demo**: camera 512 × 512, `uint16`, 1.0 µm per pixel (`Res10x`;
  `Res20x` 0.5, `Res40x` 0.25), a 5 mm XY move takes 0.59 s, a snap
  12 ms; objectives `Nikon 40X Plan Fluor ELWD`, `Nikon 10X S Fluor`, …;
  an `Autofocus` device exists.
- **The Ti2-E** (`docs/hardware/nikon-ti2.md`, not measured here): a
  Prime 95B of 1412 × 1412 pixels of 11 µm (datasheet), so 0.275 µm per
  pixel at 40× is **assumed** and a field is 388 µm. A 96-well well
  (6.4 mm) then takes a 19 × 19 grid at 10 % overlap, 361 fields, of which
  **305 touch the well disc** (computed). A snap costs about 100 ms at
  10 ms of exposure (readout 29 ms, clear 58 ms).
- **The model** `local/models/cell_classes_model-cat-v2.pth` (166 MB):
  keys `model_state_dict`, `classes`, `epoch`, `val_mAP@0.5`, `init_from`,
  `trainable_layers`; classes `['__background__', 'single', 'doublet',
  'debris']`; epoch 6; `val_mAP@0.5` 0.867. It loads with
  `torch.load(weights_only=True)` into torchvision's
  `fasterrcnn_resnet50_fpn(weights=None, weights_backbone=None,
  num_classes=4)` (torch 2.13, torchvision 0.28). The model resizes every
  frame to `min_size=800` (`max_size=1333`) itself, so the frame size is
  free: on an Apple M5 Pro CPU (6 threads), one frame costs **0.34 s at
  1024² and 0.38 s at 2048²**, normalisation included; MPS 0.08 s. Noise
  frames gave no detection. The microscope PC's CPU is not measured
  (#198).
- **What `nikon-control` has and has not.** It has the camera matrix
  (`camera_cal.py`), plate registration and lattice fit (`plate.py`,
  `plate_find.py`), well selection (`wells.py`), the scan loop (`scan.py`),
  the timing model (`timing.py`) and the in-frame suppression of
  overlapping boxes (`overlap.py`). It has **no** de-duplication across
  fields, **no** clipping of a grid to a round well, **no** choice of
  fields by cell count and **no** route (2-opt is a line in
  `docs/acquisition-architecture.md`). Those are new design here, not
  ports. Its `/scope` page is plain Bokeh, not Panel.

### 2.2 The stages and their slots

```text
camera-calibration ─────────────(optional)──────────┐
plate-registration ─┐                                │
plate-walls ────────┤                                │
plate-finding ──────┴─ plate ──► scan-plan ◄─────────┘ ◄── timings (optional)
                                    │
                                   scan ──► cells ──► density ──┐
                                    │         │                 │
                                    │         └────► route ◄────┼── timings (optional)
                                    │                  │        │
                                    └──────────────────┴────────┴─► report
                                                       └──────────► nis-export
```

| Plugin | Slot it fills | `reads` | `reads_optional` | `requires` | Issue | § |
|---|---|---|---|---|---|---|
| `camera-calibration` | `camera-calibration` | — | — | `XYStage`, `Camera` | #22 | 4 |
| `plate-registration` | `plate` | — | — | — | #19 | 5 |
| `goto-well` | `goto-well` | — | `plate` (#462) | `XYStage` | #19 | 5, 5.5 |
| `plate-finding` | `plate` | — | — | `XYStage`, `Camera` | #20 | 6 |
| `plate-walls` | `plate` | `camera-calibration` | — | `XYStage`, `Camera` | #328 | 17 |
| `scan-plan` | `scan-plan` | `plate` | `camera-calibration`, `timings` | `Camera` | #21 | 7 |
| `scan` | `scan` | `scan-plan` | `plate` (#542) | `XYStage`, `Camera` | #213 | 8, 27.5 |
| `plate-check` | `plate-check` | `plate` | `camera-calibration` | `XYStage`, `Camera` | #542 | 27 |
| `cells` | `cells` | `scan` | — | — | #23 | 9 |
| `density` | `density` | `scan-plan`, `scan`, `cells` | — | — | #193 | 10 |
| `route` | `route` | `scan-plan`, `scan`, `cells` | `timings` | — | #194 | 11 |
| `timing` | `timings` | — | — | `XYStage`, `Camera` | #24 | 12 |
| `report` | `report` | `scan-plan`, `scan`, `cells`, `density` | `route` | — | #195 | 13 |
| `nis-export` | `nis-export` | `route` | — | — | #196 | 14 |

The plate page (#197, §15) runs these plugins; it is not one.

Each stage is run alone, by `smc run <name>` or by the page, and the run
document says what is missing (§1.13: no pipeline command). A stage that
re-runs makes its readers stale (§1.7), so registering the plate again
after a scan makes the scan, the cells, the density, the route and the
report stale, and `smc run` says so.

### 2.3 Rules every stage follows

- **The slot models live in one package, `smc.plugins.slots` (§3),
  written first (#199).** This overrides §1.3's "the model of a slot
  belongs to the plugin that introduces it" for the workflow: plugins
  built in parallel would otherwise import modules that do not exist yet.
  A plugin imports its `Result` from there and defines only its `Params`
  and its checkpoint model.
- **A second provider of a slot returns the slot's model itself**, never a
  subclass (§2.1: a subclass's dump is refused through the base).
  `plate-finding` fills the optional `fit` of `PlateResult`.
- **A stage that ran and could not produce a usable result raises
  `PluginRunError` (§3.6)**: the record ends `failed` with the reason, its
  checkpoint is kept, and no unusable result fills the slot for a reader
  to trust. A result that is `done` is usable; it carries what it assumed
  in `assumed` (§1.3).
- **Files** a stage writes go under `run_dir / <plugin name> / <token>`
  (or `<token>.<suffix>`), where the token is new for every run of the
  stage (`smc.run.files.new_token()`) and kept across a resume through the
  checkpoint. A file that a `done` result names is never rewritten: a new
  run writes a new token. Paths in results are relative to `run_dir`,
  POSIX (FM-24), and read back through `smc.run.files.resolve_in_run`,
  which refuses one that leaves the folder.
- **No stage turns the objective turret** (FM-14). A stage that needs
  another objective refuses and says which one to put in place.
- **No stage moves Z.** Focus during the scan is the autofocus's (§8).
- **A loop between two stage moves** (camera calibration, plate finding,
  the scan, timing) calls `ctx.raise_if_stopped()` before each move,
  waits only through `ctx.wait_s`, and catches `SafetyRefusedError` and
  `HardwareError` only where this document says so, always letting
  `MicroscopeHaltedError` and `MotionStoppedError` through first (FM-64:
  the operator's stop ends the stage, it is not a failed field).
- **A return to the start position runs only after the measurement
  returned normally** (FM-88). After a stop, a halt or a fault the stage is
  left where it is, and a WARNING says so.
- **Dependencies.** `scikit-image>=0.22` becomes a core dependency (#22,
  phase correlation): a built-in plugin whose import fails would be a
  `LoadFailure` on every PC. torch is the optional extra `detect`
  (`torch>=2.2`, `torchvision>=0.17`, #23), imported only inside
  `TorchDetector`. Panel is the optional extra `ui` (`panel>=1.4`, #197),
  imported only by `smc.ui.plate_page` and the `smc ui` command. Versions
  of the extras are not measured on the microscope PC.

## 3. The foundation — slot models, geometry, files (#199)

```
src/smc/plugins/slots/
  __init__.py            re-exports every name below
  base.py                SlotValue
  plate.py               WellRef, WallTouch, LatticeFit, PlateResult, WellGeometry,
                         well_geometry(), normalise_well()
  camera_calibration.py  CameraCalibration
  scan_plan.py           PlannedField, ScanPlanResult
  scan.py                FocusState, ScanFrame, FailedField, ScanResult, load_frame()
  cells.py               Cell, CellsFile, CellsResult, load_cells()
  density.py             DensityWell, DensityResult
  route.py               RoutePosition, RouteResult
  timings.py             TimingsResult
  report.py              ReportResult
  nis_export.py          NisExportResult
src/smc/plugins/geometry.py   Matrix2, pixel_matrix(), stage_of_pixel(), pixel_of_stage(), footprint()
src/smc/plugins/errors.py     + PluginRunError
src/smc/run/files.py          AtomicWriteError, write_atomically(), retry_on_permission_error(),
                              new_token(), relative_to_run(), resolve_in_run()
```

Every model below derives from `PluginResult` (a slot's result) or from
`SlotValue`, the base for values inside a result. It is defined in
`slots/base.py` and re-exported by the package, so `from smc.plugins.slots
import SlotValue` holds: defined in `__init__.py`, below the imports of the
modules that need it, it fails with a circular `ImportError` (measured), and
above them `ruff`'s `I` and `E402` refuse it.

```python
class SlotValue(BaseModel):
    """A value inside a slot's result: frozen, strict about keys, finite."""

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)
```

### 3.1 Geometry — `smc/plugins/geometry.py`

```python
Matrix2 = tuple[tuple[float, float], tuple[float, float]]


def pixel_matrix(pixel_size_um: float) -> Matrix2: ...
def stage_of_pixel(
    x_um: float,
    y_um: float,
    col_px: float,
    row_px: float,
    *,
    matrix: Matrix2,
    image_shape_px: tuple[int, int],
) -> tuple[float, float]: ...
def pixel_of_stage(
    x_um: float,
    y_um: float,
    px_x_um: float,
    px_y_um: float,
    *,
    matrix: Matrix2,
    image_shape_px: tuple[int, int],
) -> tuple[float, float]: ...
def footprint(
    x_um: float, y_um: float, *, matrix: Matrix2, image_shape_px: tuple[int, int]
) -> tuple[tuple[float, float], ...]: ...
def fov_of(matrix: Matrix2, image_shape_px: tuple[int, int]) -> tuple[float, float]: ...
```

- **The matrix** `M` maps a pixel offset `(d_col, d_row)` from the frame
  centre to a stage offset `(dx_um, dy_um)`: `d = M · (d_col, d_row)`.
  Rows grow downwards, stage Y upwards (M1 §2), so an upright camera
  without mirror has `M = ps · R(θ) · diag(1, −1)`; a mirrored one
  `M = ps · R(θ) · diag(−1, 1) · diag(1, −1)`. This is the convention of
  `smc.testing.synthetic` (`camera_rotation_deg`, `mirrored`), checked in
  §2.1. `nikon-control` called the upright camera "mirrored" (its test: "a
  right-handed mapping is 'mirrored' in image terms"); here it is not.
- **The frame centre** is `((W − 1) / 2, (H − 1) / 2)` in `(col, row)`,
  as in the synthetic sample (`nikon-control` used `W / 2`: half a pixel
  off). The stage position recorded with a frame is the point imaged at
  that centre.
- `pixel_matrix(ps)` is `((ps, 0.0), (0.0, -ps))`: the matrix assumed when
  no camera calibration exists (rotation 0, no mirror). It raises
  `ValueError` for a pixel size that is not finite and positive (FM-104).
- `stage_of_pixel` gives the stage point imaged at pixel `(col_px,
  row_px)` of a frame taken at `(x_um, y_um)`; `pixel_of_stage` the
  inverse (pixel `(col, row)` of a stage point `(px_x_um, px_y_um)`).
  `pixel_of_stage` raises `ValueError` for a singular matrix
  (`abs(det) < 1e-12`).
- `footprint` gives the four stage corners of the frame, in the order of
  the pixel corners `(0, 0)`, `(W, 0)`, `(W, H)`, `(0, H)` (the outer edges
  of the edge pixels, `−0.5` and `W − 0.5`), a rotated rectangle.
- `fov_of` gives `(width, height)` of the frame's footprint in stage axes,
  in µm: the extent of the four corners of `footprint(0, 0, ...)`, so for a
  camera turned by the stage the bounding box of the rotated frame. It was
  defined twice, in `scan_plan.algorithm` (the grid steps by it) and
  `route.algorithm` (the candidate lattice and its counting window use it),
  and lives here since #232 (the footprints themselves stay rotated
  rectangles; only the extent is a box).

### 3.2 Plate — `slots/plate.py` (slot `plate`)

```python
class WellRef(SlotValue):
    well: str
    x_um: float
    y_um: float
```

```python
class WallTouch(SlotValue):
    well: str
    side: WallSide  # "+X", "+Y", "-X", "-Y": a stage direction, §19 (was left, ...)
    x_um: float
    y_um: float
```

```python
class LatticeFit(SlotValue):
    score: float = Field(ge=0.0, le=1.0)
    polarity: Literal[1, -1]
    runner_up: str | None
    margin: float | None
    n_samples: int = Field(ge=0)
    n_inside: int = Field(ge=0)
    notes: tuple[str, ...] = ()
```

```python
class PlateResult(PluginResult):
    plate: str
    a1_center_xy_um: tuple[float, float]
    rotation_deg: float = Field(ge=-180.0, le=180.0)
    method: Literal["seed", "references", "lattice-fit", "wall-images"]
    residual_um: float | None = Field(ge=0.0)
    scale_error: float | None
    n_refs: int = Field(ge=0)
    refs: tuple[WellRef, ...] = ()
    fit: LatticeFit | None = None
    walls: WallImages | None = None

    def to_plan(self, **kwargs: Any) -> useq.WellPlatePlan: ...
    def well_center_um(self, well: str) -> tuple[float, float]: ...
```

`method="wall-images"` and `walls` (the model is §17.2's) are #328's: the
plate fitted to the centres of wells measured from images of their walls.
Both are additive; a run document written before them validates unchanged.

- `plate` is validated by `useq.WellPlate.from_str` (an unknown name is a
  validation error). Well names are useq's (`A1`, `H12`, `AA3`), always
  normalised by `normalise_well` (below) before they reach a model.
- `residual_um` is the worst distance between a reference and the fitted
  well centre; `None` when nothing measured it (a seed, a lattice fit).
  `scale_error` is the measured spacing over the nominal, minus 1; `None`
  with fewer than two references.
- `to_plan(**kwargs)` is `useq.WellPlatePlan(plate=WellPlate.from_str(...),
  a1_center_xy=..., rotation=..., **kwargs)`. `well_center_um` raises
  `ValueError` for a well that is not on the plate.

```python
@dataclass(frozen=True, slots=True)
class WellGeometry:
    well: str
    center_um: tuple[float, float]
    size_um: tuple[float, float]
    circular: bool
    rotation_deg: float

    def contains(self, x_um: float, y_um: float, *, margin_um: float = 0.0) -> bool: ...
    def contains_many(
        self,
        x_um: npt.NDArray[np.float64],
        y_um: npt.NDArray[np.float64],
        *,
        margin_um: float = 0.0,
    ) -> npt.NDArray[np.bool_]: ...
    def to_plate_frame(self, x_um: float, y_um: float) -> tuple[float, float]: ...


def well_geometry(plan: useq.WellPlatePlan, well: str) -> WellGeometry: ...
def normalise_well(name: str) -> str: ...
```

`size_um` is `(width, height)` from `plate.well_size` in mm × 1000; the
centre comes from the forward model of §2.1 (it agrees with useq's own
`all_well_positions` to 3e-11 µm on all nine registered plates, rotated by
13°), and `rotation_deg` is `plan.rotation`, which useq leaves `None` on a plan
built without one: it is read as 0.0 (measured, useq 0.9.2). The row and
column are found in `plan.all_well_names`, never by parsing the letters. All
registered round wells have equal sizes (measured). `to_plate_frame` gives the
offset from the centre rotated by `−rotation_deg`, in which a square well
is axis-aligned. `contains` is true inside the well shrunk by
`margin_um`: a disc of radius `width / 2 − margin` (the registry's round
wells have equal sizes), or the rectangle of half-sizes minus the margin.
Density, the route, the report and the scan plan's clipping use it, and
nothing else re-derives a well's shape.

`contains_many` is `contains` over arrays (added for #193, which tests a
grid of a million points per well): `x_um` and `y_um` broadcast against each
other, so a row and a column give a grid, and the result has the broadcast
shape. It is the same arithmetic in the same order, so it agrees with
`contains` on every point, the edge and the margin's refusal included (FM-132;
125 200 points compared, none differing, measured 2026-10-28, edges
exactly on the boundary among them); a point that is not finite, or so far
that its square overflows, is outside, with no numpy warning (`np.errstate`
inside: Python's floats go to `inf` silently, numpy's warn, and `-W error`
turns that into a failure). Nothing else knows the shape either: the
rasterised area of §10 asks it, and does not re-derive it.

### 3.3 Camera calibration — `slots/camera_calibration.py` (slot `camera-calibration`)

```python
class CameraCalibration(PluginResult):
    objective: str | None
    image_shape_px: tuple[int, int]
    matrix_um_per_px: Matrix2
    pixel_size_um: float = Field(gt=0.0)
    rotation_deg: float = Field(ge=-180.0, le=180.0)
    mirrored: bool
    residual_um: float = Field(ge=0.0)
    response: float = Field(ge=0.0, le=1.0)
    return_error_um: float | None = Field(ge=0.0)
    step_um: float = Field(gt=0.0)
    reused_from: str | None = None
```

`image_shape_px` is `(height, width)` at the time of the measurement (a
binning change makes the calibration inapplicable, §7). `pixel_size_um` is
`sqrt(|det M|)`; `rotation_deg` and `mirrored` follow §3.1;
`residual_um` and `response` are §4's; `return_error_um` is the distance,
in µm, between the start and the content after the return (§4), `None`
when the measurement was reused or the frame after the return did not
correlate (unknown, not zero).

### 3.4 Scan plan and scan — `slots/scan_plan.py`, `slots/scan.py`

```python
class PlannedField(SlotValue):
    well: str
    index: int = Field(ge=0)
    name: str
    x_um: float
    y_um: float
```

```python
class ScanPlanResult(PluginResult):
    plate_plan: useq.WellPlatePlan
    wells: tuple[str, ...]
    objective: str | None
    pixel_size_um: float = Field(gt=0.0)
    matrix_um_per_px: Matrix2
    matrix_source: Literal["camera-calibration", "profile", "parameter"]
    image_shape_px: tuple[int, int]
    fov_um: tuple[float, float]
    overlap: float = Field(ge=0.0, lt=1.0)
    rows: int = Field(ge=1)
    columns: int = Field(ge=1)
    fields: tuple[PlannedField, ...]
    estimate_s: float | None = Field(ge=0.0)
    estimate_without_autofocus_s: float | None = Field(None, ge=0.0)  # #549
```

`plate_plan` holds the plate, its registration, the selected wells in
visiting order and the `GridRowsColumns`; `fields` are its image positions
that survived clipping (§7), in visiting order, `index` counting from 0 in
each well, `name` useq's (`A1_0003`, gaps included). `fov_um` is `(width,
height)`, the footprint's extent in stage axes.

*Added by #637 (§28)*: a plan made from a selection (`scan-plan`'s
`fields_from`) holds no grid: its `fields` are the selection's, `PlannedField`
gains `stop` (the route stop each came from) and `ScanPlanResult` gains
`selection`; `rows`, `columns` and `overlap` are `1`, `1` and `0.0` there, and
`plate_plan`'s points are each well's centre (§28.3).

*Added by #549 (§7.4)*: `estimate_s` is the time of the scan with the
autofocus used, and `estimate_without_autofocus_s` the same with none
(`scan`'s `autofocus="off"`). It defaults to `None`, so that every older
document loads, where `estimate_s` is the figure of its time (§7.4). A model
validator refuses a result whose second figure is not `None` while
`estimate_s` is, or is above it.

```python
FocusState = Literal["locked", "unlocked", "off", "none"]
```

```python
class ScanFrame(SlotValue):
    well: str
    index: int = Field(ge=0)
    name: str
    file: str
    x_um: float
    y_um: float
    z_um: float | None
    focus: FocusState
    pfs_offset: float | None
    t_s: float = Field(ge=0.0)
    # Added by #341 and #430, last and optional (§21.5, §8 *Refined while planning #430*):
    cell_focus: FieldFocus | None = None
    well_dx_um: float | None = None
    well_dy_um: float | None = None
```

```python
class FailedField(SlotValue):
    well: str
    index: int = Field(ge=0)
    name: str
    x_um: float
    y_um: float
    error: str
```

```python
class ScanResult(PluginResult):
    folder: str
    objective: str | None
    pixel_size_um: float = Field(gt=0.0)
    matrix_um_per_px: Matrix2
    image_shape_px: tuple[int, int]
    exposure_ms: float = Field(ge=0.0)
    frames: tuple[ScanFrame, ...]
    failed: tuple[FailedField, ...]

    def frame_index(self) -> dict[str, list[int]]: ...


def load_frame(run_dir: Path, frame: ScanFrame) -> npt.NDArray[Any]: ...
```

- A frame's `x_um`, `y_um` are the stage's **readback** after the move,
  not the target (the demo rounds a command, M1 §8); `FailedField` keeps
  the target. `z_um` is the focus stage's reading, `None` without one;
  `pfs_offset` the autofocus offset in its native unit, `None` when the
  autofocus was not used. `focus`: `locked` (used and locked when the
  frame was taken), `unlocked` (used, not locked), `off` (the stand has
  an autofocus the scan did not use), `none` (it has none). `t_s` counts
  from the end of the plate check when the attempt that took the frame
  made one (§27.5), and from the start of its loop otherwise; the check's
  time is `PlateCheck.elapsed_s` (#576). `well_dx_um`,
  `well_dy_um`: where the frame is in its well, the readback minus the
  well's centre in stage axes (§8, *Refined while planning #430*); `None`,
  both, in a scan written before they existed.
- `matrix_um_per_px` and `pixel_size_um` are the scan plan's, copied so
  that the cells need only `scan`. `frame_index()` maps a well to the
  indices of its frames in `frames`.
- `load_frame` reads `resolve_in_run(run_dir, frame.file)` with
  `tifffile.imread` and raises `FileNotFoundError` naming the file.

### 3.5 Cells, density, route, timings, report, export

```python
class Cell(SlotValue):
    well: str
    x_um: float
    y_um: float
    label: str
    score: float = Field(ge=0.0, le=1.0)
    frame: int = Field(ge=0)
    box_px: tuple[float, float, float, float]
```

```python
class CellsFile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    schema_version: int = 1
    cells: tuple[Cell, ...]
```

```python
class CellsResult(PluginResult):
    file: str
    model: str
    model_sha256: str
    classes: tuple[str, ...]
    device: str
    score_threshold: float
    merge_radius_um: float
    frames: int = Field(ge=0)
    counts: dict[str, dict[str, int]]
    merged: int = Field(ge=0)
    seconds_per_frame: float | None = Field(ge=0.0)


def load_cells(run_dir: Path, result: CellsResult) -> tuple[Cell, ...]: ...
```

- **The issue's `(well, x_um, y_um, class, score, frame)`**: `class` is a
  Python keyword, so the field is `label`. `frame` is the index of the
  frame in `ScanResult.frames`; `box_px` is `(row0, col0, row1, col1)` in
  that frame's pixels, for the report's overlays. `x_um`, `y_um` are the
  centre of the box in stage µm (§3.1).
- **The cells live in a file**, not in the run document: a 96-well well
  at 40× is about 300 frames, and thousands of cells per well would make a
  document of megabytes that every checkpoint rewrites. `file` is
  `cells/<token>.json`, a `CellsFile` written with `ensure_ascii=True` as
  the document is (§1.7). `counts` (well → label → count, every label of
  `classes` present, zeros included) stays in the result, so a reader
  that needs only counts does not open the file.
- `load_cells` decodes the file as `utf-8-sig`, validates it, and raises
  `ValueError` naming the file when it is missing, unreadable, of another
  `schema_version`, or holds a count per well and label that differs from
  `result.counts` (a file replaced behind the result). Readers turn that
  into a `PluginRunError` that says to run `cells` again.
- `model` is the weights' file name (never its full path: FM-50, run
  documents are attached to issues), or `blobs` for the blob detector of
  §9.1; `model_sha256` its SHA-256 (of the detector's identity for
  `blobs`);
  `classes` the detector's, background excluded.

```python
class DensityWell(SlotValue):
    well: str
    fields: int = Field(ge=0)
    failed_fields: int = Field(ge=0)
    area_mm2: float = Field(ge=0.0)
    counts: dict[str, int]
    outside_well: int = Field(ge=0)
    per_mm2: dict[str, float] | None
```

```python
class DensityResult(PluginResult):
    labels: tuple[str, ...]
    area_grid_um: float = Field(gt=0.0)
    wells: tuple[DensityWell, ...]
```

`per_mm2` is `None` when `area_mm2` is 0 (no frame of the well was taken:
unknown, not zero).

```python
class RoutePosition(SlotValue):
    order: int = Field(ge=0)
    well: str
    name: str
    x_um: float
    y_um: float
    z_um: float | None
    pfs_offset: float | None
    counts: dict[str, int]
```

*Amended by §26 (#392)*: `RoutePosition` gains `offset_from_focus:
OffsetFromFocus | None = None`, last, and `pfs_offset` is the offset of the
cells' plane for a stop that has one.

*Amended by algorithms.md §5.6 (#567)*: `RoutePosition` gains `score: float |
None = None` and `measures: dict[str, float] = {}`, after `offset_from_focus`,
both left out of the JSON when `None` or empty, so a route made by the default
selector is written as before.

```python
class RouteResult(PluginResult):
    objective: str | None
    matrix_um_per_px: Matrix2
    image_shape_px: tuple[int, int]
    fov_um: tuple[float, float]
    labels: tuple[str, ...]
    positions: tuple[RoutePosition, ...]
    uncovered: dict[str, int]
    distance_um: float = Field(ge=0.0)
    travel_s: float | None = Field(ge=0.0)

    def to_useq(self) -> tuple[useq.AbsolutePosition, ...]: ...
```

`to_useq()` gives `AbsolutePosition(x=x_um, y=y_um, z=z_um, name=name)` in
route order: ADR-0004's "where to image is a useq object", derived from
the one stored list rather than stored twice. `uncovered` counts, per
well, the cells of the wanted labels that no chosen field holds.

```python
class TimingsResult(PluginResult):
    move_overhead_ms: float = Field(ge=0.0)
    move_ms_per_mm: float = Field(ge=0.0)
    refocus_ms: float | None = Field(ge=0.0)
    snap_ms: float = Field(ge=0.0)
    channel_ms: dict[str, float] = Field(default_factory=dict)
    channel_switch_ms: float | None = Field(None, ge=0.0)
    samples: int = Field(ge=0)

    def move_ms(self, distance_um: float) -> float: ...
```

`move_ms(d)` is `0` for `d <= 0`, else `move_overhead_ms + move_ms_per_mm
* d / 1000` (`timing.py`'s model). `refocus_ms` is `None` on a stand
without autofocus; a value that was assumed rather than measured is named
in `assumed`, as `timing.py` did.

```python
class ReportResult(PluginResult):
    file: str
```

```python
class NisExportResult(PluginResult):
    file: str
    positions: int = Field(ge=0)
    z_mode: Literal["z", "pfs-offset", "none"]
```

### 3.6 `PluginRunError` and the run folder's files

```python
class PluginRunError(PluginError):
    """A plugin ran and could not produce a usable result."""

    def __init__(self, plugin: str, reason: str) -> None: ...
```

Attributes `plugin`, `reason`; the message is `<plugin>: <reason>`, and
the reason ends with what to do. It defines `__reduce__` (§1.9). `smc run`
maps it to exit 1 through §1.10's "any other `PluginError`" branch, which
needs no change; §1.9's docstring of `PluginError` becomes "A plugin
could not be found, loaded, configured, started, or finish with a usable
result."

```python
class AtomicWriteError(OSError):
    kept: Path | None

    def __init__(self, cause: OSError, kept: Path | None = None) -> None: ...


def write_atomically(path: Path, data: bytes, *, make_parents: bool = True) -> None: ...
def retry_on_permission_error(action: Callable[[], T]) -> T: ...
def new_token() -> str: ...
def relative_to_run(run_dir: Path, path: Path) -> str: ...
def resolve_in_run(run_dir: Path, relative: str) -> Path: ...
```

- `write_atomically` is `document.py`'s private helper moved here
  (FM-38, FM-24: `O_EXCL`, mode `0o666`, `fsync`, `os.replace`
  retried 5 times 0.05 s apart on `PermissionError`), creating the parent
  folders first **unless `make_parents=False`**: the run document passes
  `False`, because a mistyped `--run-doc` folder is refused, not created
  (`test_a_folder_that_does_not_exist_is_a_run_document_error`, measured:
  without the option that test fails). It raises `AtomicWriteError`, which
  copies `errno`, `strerror` and `filename` of its `cause` (raised `from`
  it) and sets `kept` when only the rename failed. `retry_on_permission_error`
  is `document.py`'s `_retrying` moved with the constants it uses, since the
  document's read needs it too. `document.py` calls both and turns the error
  into its `RunDocumentError` with the same two messages as before. Its
  tests pass with one mechanical change: they patch `os.replace`, `os.fsync`
  and `time.sleep` through the module that imports them (`document_mod.os`),
  which is now `smc.run.files` (`files_mod.os`); every assertion stays.
- `new_token()` is `uuid.uuid4().hex[:12]`.
- `relative_to_run` gives `path` relative to `run_dir` as POSIX text and
  raises `ValueError` when it is not inside. `resolve_in_run` refuses an
  absolute text, a drive, a `..` part, and a result outside `run_dir`
  after `resolve()`, each with a `ValueError` naming the text (a run
  document copied from elsewhere must not make a stage read or write
  outside its folder).

### 3.7 Tests (#199)

`tests/unit/test_slots.py`: every model round-trips through
`model_dump(mode="json")` and `model_validate`, refuses `nan`, refuses an
unknown key, and `PlateResult` refuses `plate="glass"`;
`test_a_subclass_of_a_slot_model_is_refused_through_the_base` pins §2.3.
`tests/unit/test_geometry.py`: `pixel_matrix` and `stage_of_pixel` against
`PlateSample.render` on a non-square frame (FM-73) at 0°, 30° and 30°
mirrored, a blob's centroid mapping back within **0.05 px** (measured worst
0.001 px; the half-pixel centre of `nikon-control`, `W / 2`, is 0.708 px
off and swapped height and width 67.9 px, so "within a pixel" would not
fail the first);
`test_pixel_of_stage_inverts_stage_of_pixel`; `footprint` corners;
`well_geometry` against `WellPlatePlan` positions on a rotated plate, round
and square wells, with a margin. `tests/unit/test_run_files.py`:
`resolve_in_run` refusals (`..`, absolute, a drive on Windows given as
text), and `write_atomically`'s kept file on a failed rename.

## 4. Camera calibration (#22)

`smc/plugins/camera_calibration/algorithm.py` and `plugin.py`; entry point
`camera-calibration = "smc.plugins.camera_calibration.plugin:CameraCalibrationPlugin"`.
A port of `camera_cal.py` with its tests, plus a return check.

### 4.1 Algorithm

```python
UPSAMPLE = 10
MIN_RESPONSE = 0.05
DEFAULT_STEP_FRACTION = 0.25
FALLBACK_STEP_UM = 50.0


@dataclass(frozen=True, slots=True)
class Shift:
    d_col_px: float
    d_row_px: float
    response: float


@dataclass(frozen=True, slots=True)
class Fit:
    matrix_um_per_px: Matrix2
    pixel_size_um: float
    rotation_deg: float
    mirrored: bool
    residual_um: float
    notes: tuple[str, ...]

    @property
    def trustworthy(self) -> bool: ...


def measure_shift(reference: npt.NDArray[Any], moved: npt.NDArray[Any]) -> Shift: ...
def fit(
    shift_x: Shift, shift_y: Shift, *, step_um: float, image_shape_px: tuple[int, int]
) -> Fit: ...
```

- `measure_shift` returns the **displacement of the content** from
  `reference` to `moved`: content rolled by +7 rows and −13 columns gives
  `d_row_px=7`, `d_col_px=-13`. It uses
  `skimage.registration.phase_cross_correlation(reference, moved,
  upsample_factor=UPSAMPLE)` on frames cast to `float64`, mean-subtracted
  and divided by their standard deviation, and negates what it returns
  (skimage gives the shift that registers `moved` onto `reference`).
  `response` is the absolute Pearson correlation of the two frames'
  overlap **after** integer alignment (the regression of
  `test_confidence_is_measured_after_alignment`), 0 when the overlap is
  under 8 pixels on an axis or either frame has no variance. A frame that
  is not 2-D, or two frames of different shapes, is a `ValueError` (the
  layer's `Camera.snap` is 2-D).
- **A shift beyond half the frame wraps.** skimage reports each axis's
  shift in `[−N/2, N/2)`: content moved by 200 rows on a 384-row frame
  reads −184 (measured, scikit-image 0.26). The response, measured at the
  wrapped shift, is then that of unrelated content (0.005, measured), so
  the fit refuses it instead of returning a wrong matrix; the plugin keeps
  its default step well inside the frame (§4.2) and says so when a step may
  have wrapped.
- `phase_cross_correlation` is not annotated in scikit-image 0.26, and
  `mypy --strict` refuses the call (`no-untyped-call`). The module binds it
  once, `_phase_cross_correlation: Callable[..., tuple[Any, Any, Any]] =
  registration.phase_cross_correlation`, which mypy accepts (measured); no
  `type: ignore`, no override in `pyproject.toml`. Importing
  `skimage.registration` costs 0.11 s (measured), so it is imported at the
  top of the module.
- `Fit.trustworthy` is `not notes`: the issue's
  `CameraCalibration.trustworthy`. A `CameraCalibration` in a `done` slot
  is trustworthy by construction (§2.3), so the property lives on the fit.
- `fit`: `S` has the columns `(d_col, d_row)` of the +X and the +Y probe,
  `J = S / step_um`, and `M = −inv(J)` (§2.1). `pixel_size_um =
  sqrt(|det M|)`, `mirrored = det M > 0`, and `rotation_deg =
  atan2(A[1][0], A[0][0])` with `A = M · diag(1, −1)`, its first column
  negated first when mirrored, in `(−180, 180]`. `residual_um` is the
  largest entry of `|M − ideal|` times `max(H, W) / 2`, where `ideal` is
  the scaled rotation (mirrored if so) of that size and angle: how far the
  frame's edge is from a rigid camera. Notes, each making the result
  unusable: `min(response) < MIN_RESPONSE` ("the frames barely correlate:
  find a field with texture"); `|det J| < 1e-12` (`PARALLEL_SHIFTS_NOTE`:
  "the two moves gave parallel shifts: the frames probably hold too little
  texture (a sparse field, a dark or flat frame): try a field with more
  structure, then the light path, then the stage", which names the frames
  before the stage as F12 at the 40x showed, #545; the plugin adds "the
  probe frames span <a> and <b> counts (1st to 99th percentile)" to the
  reason), with a zero matrix and no division (§4.4: a probe that read zero is read a
  second time, away from zero shift); and `max|M − ideal| >= pixel_size_um` ("the shifts do not fit
  a rigid camera: did each axis move its full command?"), which refuses
  an axis that moves a fraction of its command, or none plus noise
  (review of #211).
- **A frame with no signal** (#408, F8). With the light path on the
  eyepiece the camera sees its black level and its fixed pattern, which
  correlate well at a zero shift: the two probes measured a shift of zero,
  the response was high, and the only note was "parallel shifts: did the
  stage move?". `signal_spread(frame)` is the 99th minus the 1st
  percentile of the frame in counts (float64, so a frame that is not 2-D
  or not finite is a `ValueError`), and `carries_signal(frame,
  bit_depth)`, the **one** decision every caller asks (the reference and
  each probe frame), is true when that spread is `>=
  MIN_SIGNAL_SPREAD_COUNTS`, **50** at 16 bits (`signal_floor_counts`
  scales it by `2 ** (bits - 16)`, so 3.125 at 12 bits, and never above
  16: a shallower mode reads fewer counts for the same light, and the
  scaling can only let a dark frame through, the old behaviour, never
  refuse a lit one), **or** when at least `MIN_FEATURE_FRACTION`
  (`1e-4`, 20 pixels of a 384 x 512 frame, 199 of 1412 x 1412) of the
  pixels lie a floor or more from the median. The second rule is for a
  **sparse** field, a few beads or cells on a dark background: three
  beads of 2.5 px are 0.24 % of the frame, and the percentiles read it as
  dark (a spread of 10 or 11), where the base code calibrates it (found
  by the adversarial review). The two real dark frames have no such
  pixel (0 of 2 million), and a hot pixel is one in a million. Measured on the Prime 95B (16-bit):
  the two dark frames of Ti2-E session 2 (`smc snap`, 12 and 20 ms) span
  **11** counts (mean 100.5, std 2.3, `max - min` 45 to 47); of the 200
  frames of the stand's survey, the only ones under 50 are those two and
  two saturated constant frames (0), and the dimmest lit one spans
  **177**; the 4x scan fields span 395 to 1123 and B3 at the 10x 5319. It
  is the percentiles because one hot or stuck pixel makes a dark frame's
  `max - min` 65000; it is counts because a ratio to the pixel noise
  cannot tell a dark frame from a lit blank one (5.2 and 5.7, near the
  4.65 of Gaussian noise). The floor was measured on a 16-bit camera, the
  only kind on our stands, and follows the bit depth the camera reports.
  A frame at full scale (its median is `2 ** bits - 1`) is refused with
  its own remedy, "the camera's frame is saturated (...): lower the
  exposure or the light" (one message, many causes). A lit field without texture still passes (the synthetic plate
  with `texture_std=0` spans 94): it is refused later, by the fit, as "the
  frames barely correlate".
- **A probe that fits poorly** (#408, F6). `precision_reasons(fit,
  step_um, image_shape_px)` names two reasons, never refusing: the step at
  the **measured** pixel size is under `SMALL_STEP_FRACTION` (a tenth) of
  the smaller side (`18 px, under a tenth of the 1412 px frame`; 141 px on
  the Prime), and the residual is over `MAX_RESIDUAL_SHARE` (5 %) of the
  step (`residual 10.7 µm, 21 % of the step`). Session 3's four fits: 50 µm
  at the 4x with no pixel size known, 18.2 px and 21 %; 900 µm at the 4x,
  329 px and 0.1 %; 350 µm at the 10x, 311 px and 0.2 %; 100 µm at the
  40x, 362 px and 0.5 %. The synthetic plate does not reproduce the 4x's
  residual (0.000 at 18 px), so the residual rule is tested on these
  numbers and the pixel rule through the plugin.

### 4.2 Plugin

```python
class CameraCalibrationParams(PluginParams):
    step_um: float | None = Field(None, gt=0.0, le=2000.0)
    settle_ms: float = Field(0.0, ge=0.0, le=10_000.0)
    from_run_doc: Path | None = None
```

`requires = (XYStage, Camera)`, `reads = reads_optional = ()`,
`provides = "camera-calibration"`. The objective is
`microscope.get(ObjectiveTurret).current()`, `None` without a turret.

**Reuse.** With `from_run_doc`, nothing moves, and a dry run may reuse:
the other document is loaded (`RunDocument.load`, its errors become
`PluginRunError`), and `other.unusable("camera-calibration",
profile=<this profile>, dry_run=ctx.dry_run)` must be `None`: the
runner's own rule and messages (not `done`, another profile, a dry run
read by a real one). Then the objective in place (when there is a turret)
and `camera.image_shape()` must equal the result's, else `PluginRunError`
naming both values. The result is rebuilt through
`CameraCalibration.model_validate` (never `model_copy`, which skips
validation) with `reused_from` the given path's `as_posix()` text, as
typed and not resolved (FM-50: an absolute path names a user folder),
`return_error_um=None`, and `assumed` gaining `camera calibration reused
from <path>, measured <finished_utc, ISO, seconds>` after the reused
result's own lines. A result that does not validate is a `PluginRunError`
that says to run `camera-calibration` again there.

**The other document is never the one the run writes** (#626, F15).
`reuses_from = ("from_run_doc",)`, so the runner refuses a `from_run_doc` that is
`--run-doc`, spelt however, as a `ParamsError` before anything is written (§1.8):
the stage's own `running` record would replace the calibration it was to copy, and
the document would keep a failed one. The way out the text names is a copy of the
document, or another one.

**Measurement**, refused in a dry run (`PluginRunError`: "a dry run cannot
measure the camera; run it without --dry-run"):

1. The step: `step_um`, else `DEFAULT_STEP_FRACTION × min(height, width)
   × pixel size` when `Camera.pixel_size_um()` is finite and positive (the
   smaller side: a rotated camera puts the X probe on either image axis,
   and a shift beyond half a side wraps, §4.1), else `FALLBACK_STEP_UM`
   with `assumed` gaining `step of 50 µm: no pixel size was known` (a probe
   distance, not a result).
2. `xy.wait()` (FM-85: a stage still travelling from an earlier move
   reads a fraction of it); `start = xy.position_um()`; `reference =
   camera.snap()`, **judged before anything moves**: a shape other than
   the camera reports and a value that is not finite are refused with
   `nothing was moved`, and so is a frame with no signal (§4.1): `the
   camera's frame is dark or flat (the 1st to 99th percentile spans <s>
   counts, under 50): is the light on and the light path on the camera?
   nothing was moved` (`under` is the floor of the camera's bit depth; a
   frame at full scale reads `the camera's frame is saturated (...): lower
   the exposure or the light; nothing was moved`).
3. For `(dx, dy)` in `(step, 0)`, `(0, step)`: `ctx.raise_if_stopped()`,
   `xy.move_to_um(start + (dx, dy))`, `ctx.wait_s(settle_ms / 1000)`,
   `snap`, `measure_shift(reference, frame)` and `signal_spread(frame)`;
   `ctx.progress(i, 3, "+X
   probe" | "+Y probe")`. On any exception here (a stop, a halt, a fault,
   a soft-limit refusal) the stage is left where it is: a WARNING names
   where (`position_um()` read in its own `try`, "unknown" when that read
   fails too, so it never hides the first error) and the start, and the
   exception propagates (FM-88, FM-64).
4. Both probes returned normally, so the return runs (FM-88) **before the
   fit is judged**: `ctx.raise_if_stopped()`, `move_to_um(start)`,
   `ctx.wait_s(settle_ms / 1000)`. An operator who calibrated on an empty
   field gets the stage back where they chose it.
5. **A probe frame with no signal** ends the run, after the return and
   before the fit, so that "parallel shifts" follows only frames that carry
   signal: `the frame after the <+X probe|+Y probe> is dark or flat (the
   1st to 99th percentile spans <s> counts, under 50): did the light go
   off, or did the step of <s> µm leave the lit sample? the stage was sent
   back to its start` (the first such probe is named; a probe that left the
   lit sample, onto the black plastic between wells, reads the same). The
   return was sent and came back normally; where it landed is not read
   here (FM-167), so the text says what was done, not where the stage is.
   Then `fit(...)`; notes → `PluginRunError` whose reason is the notes, then
   `step <s> µm`, and, when the step was the fallback or is at least 40 %
   of the smaller side in pixels (`step / pixel size`, pixel size known),
   `a step over 40 % of the field may wrap: give a smaller step_um`.
   Nothing fills the slot. A trustworthy fit that `precision_reasons`
   names adds one line to `assumed`, after the fallback or cap line and
   before the return's: `step of <s> µm fits poorly (<reasons, "; ">): run
   again with step_um=<q>`, where `q` is `suggested_step_um`, a quarter of
   the smaller side at the measured pixel size to two significant figures
   and at most 2000 (970 for session 3's 4x), and the clause is left out
   when `q` is not larger than the step used. At most 160 characters, the
   length the page's strip keeps of the first line (FM-205).
6. `snap`; `measure_shift(reference, frame)`; `ctx.progress(3, 3,
   "return")`. When its response is at least `MIN_RESPONSE`,
   `return_error_um` is its stage length (`M` applied); otherwise `None`,
   and `assumed` gains `the return could not be checked: the frame after
   it did not correlate (<r>)`. A return error above `max(2.0, 4 ×
   pixel_size_um)` µm adds to `assumed` `the stage came back <n> µm off:
   its repeatability limits the scan's stitching` (reported, not refused).
7. `response` is the smaller of the two probes' responses. When
   `Camera.pixel_size_um()` is finite and positive and differs from the
   measured pixel size by more than 2 %, a WARNING says `the camera reports
   <r> µm per pixel for <objective>, measured <m>: update the profile's
   pixel size`.

**The issue's "`Camera.pixel_size_um` can be set from it per objective"**
is met without writing the layer: the `Camera` protocol has no setter, and
a stage that changed the stand's configuration as a side effect would be
hidden state. The scan plan takes the matrix from this slot when its
objective and shape match (§7.3), a calibration per objective is one run
per objective (or a reuse), and the step-7 WARNING tells the owner which
profile value to change.

### 4.3 Tests

Ported, `tests/unit/test_camera_calibration.py`:
`test_a_known_shift_is_recovered`, `test_confidence_is_measured_after_alignment`,
`test_a_blank_field_scores_zero`, `test_pixel_size_and_handedness_are_recovered`
(the synthetic convention: upright is not mirrored),
`test_rotation_is_recovered`, `test_a_stage_that_does_not_move_is_caught`;
new: `test_a_shift_beyond_half_the_frame_is_refused_not_returned`.
`tests/test_camera_calibration_demo.py`, on `demo_microscope_with_sample`
with a textured `PlateSample`:
`test_calibration_recovers_a_rotated_mirrored_camera` (a 384 × 512 frame,
30°, mirrored, pixel size within 2 %, rotation within 0.5°);
`test_a_featureless_field_fails_fills_no_slot_and_returns_the_stage`;
`test_a_stop_leaves_the_stage_where_it_is`,
`test_a_halt_leaves_the_stage_where_it_is`,
`test_a_fault_leaves_the_stage_where_it_is` (FM-88's three);
`test_a_dry_run_refuses_to_measure`;
`test_reuse_copies_a_done_calibration_and_says_so` (also in a dry run);
`test_reuse_refuses_another_profile_objective_or_shape`;
`test_a_misreported_pixel_size_is_logged`; and for #408
`test_a_frame_with_no_signal_is_refused_before_any_move_and_the_light_path_is_named`,
`test_a_probe_frame_with_no_signal_is_refused_after_the_return_not_blamed_on_the_stage`,
`test_a_fallback_step_of_a_few_pixels_is_named_with_a_suggested_step`.

**Failure modes**: FM-88, FM-64, FM-73, FM-75 (casts), FM-104 (finite
pixel size), FM-85 (wait before the start is read; readbacks after the
facade's move only), FM-50 (`reused_from` as typed).

### 4.4 A sparse field: the camera's own pattern wins the correlation (#625)

Fixed by #625's plan (2026-11-25). At the Ti2-E (session 6, F14, #620) *Calibrate the camera* at the
10× in phase contrast (condenser module Ph1), on a plate with cells, was refused at every field the
owner tried: `the two moves gave parallel shifts: ... the probe frames span 6674 and 6574 counts`.
The morning's calibration, on a plate of beads, had passed at once. §4.1 says that the fit cannot
tell a still background from a stage that did not move (F12, FM-222); this section measures what the
correlation surface can tell, and adds a second look at the probes the first one read as zero.
**Merging this section decides it.**

#### 4.4.1 What was measured (2026-11-25, planning #625)

Throwaway scripts, not committed, on the stand's own 10× scan of that afternoon
(`local/scans/2026-11-24/scan/f48173057fed`: 436 frames of 1412 x 1412 in B3, B4, C3 and C4, PFS
locked), scikit-image 0.26.0, numpy 2.5.5, scipy 1.18.1, Python 3.13:

- **The fields the owner tried hold almost nothing.** The six frames nearest C3's centre, where the
  owner drove (`C3_0060` is at 0 µm from it), span 6340 to 7026 counts from the 1st to the 99th
  percentile: the refused probes' 6674 and 6574. After a high-pass such a frame is a smooth vignette,
  the sensor's vertical column stripes, a few dust specks and a handful of dark specks (debris, a few
  pixels across): no cell is visible, and the selection the cells stage drew over C3 marks few
  detections in the whole well. The contrast the refusal quoted is the vignette's, not the sample's.
- **The camera's own pattern wins at zero shift.** The refused probes cannot be had again (only the
  last attempt is kept, and not its frames), so they are emulated from the scan. The camera's fixed
  pattern `F` is the pixelwise median of 24 frames of the well (1230 counts of standard deviation); a
  frame's *content* is the frame minus `F`, without its smooth part (Gaussian, 15 px) and without the
  bins of its spectrum that do not exceed three noise sigmas (so that nothing that moves with the
  content is the frame's own noise: a lower bound of what the sample shows); a probe is `F`, over the
  window the two probes share (1049 x 1049 px), plus the content moved by the morning's matrix at its
  step of 396.938 µm (+X: 10 rows up and 353 columns right; +Y: 353 rows up and 10 columns left),
  plus noise of the frame's own sigma (128 counts, a robust estimate from the Laplacian), independent
  in each probe. On the six frames nearest C3's centre `measure_shift` reads `(0, 0)` for both probes
  six times in six, and `fit` refuses with the field's own words: parallel shifts, and no "barely
  correlate" (the response at zero shift is 0.1 to 0.5). With the content smoothed by one pixel
  instead (a cruder variant, which keeps part of the frame's noise as content) the phase correlation's
  zero-shift peak stood at 0.24 to 0.27 and the sample's true peak at 0.04 to 0.08. Over 148 fields
  spread over the four wells (every third frame of each) `measure_shift` reads `(0, 0)` twice in 148.
- **It is not the cells and not Ph1.** The same emulation on the morning's plate of beads
  (`local/scans/2026-11-24-train`, C3 and C2, 74 fields spread over the wells) gives
  `(0, 0)` twice in 74: the morning's field had been chosen with beads in it (*focus by eye
  on beads in B2*). F12's field of two beads in water was the same case (FM-222), and was calibrated
  once the field held more.
- **Removing the camera's pattern first does not help.** On 26 fields (every ninth frame of C3 and
  B4): the plain estimate, a high-pass before the correlation, the pixelwise median of the three probe
  frames subtracted from each, and both together, read the shift right and pass the fit on none; the
  second look below does on 22. (The median of three frames is mostly the sample's, and a high-pass
  leaves the dust, which is sharp.)
- **The correlation surface tells them apart.** `measure_shift` keeps the highest peak, which is
  the camera's. Taking the highest peak outside a square of 12 px around zero shift gives the shift of
  the emulation (within 1 px, the sub-pixel step reading it to 0.1 px) on 124 of the 148 fields of the
  cells and 67 of the 74 of the beads, with the best peak 7.7 to 9.6 times the next one on the six frames
  nearest C3's centre. The ratio of the best peak to the highest one more than 10 px from it is the
  measure of "stands out": the fields it reads right have a tenth percentile of 2.4 (cells) and 1.4
  (beads), and the ones it reads wrong 1.0 to 1.5, except one of the cells' at 1.94 that is the right
  peak, 1 px off. At 1.5 it accepts 123 of the 148 and 60 of the 74, none at another peak. **Not a camera's
  peak**: a stage that did not move (the content where it was) gives at most 1.20 (20 emulated pairs) and a
  field with no sample at all at most 1.19 (28 pairs, with 12 px excluded; with 3 px excluded the empty
  field gave 1.7, the skirt of the zero peak). A camera aligned with the stage (the X probe on the row
  axis, the Y probe on the column stripes' ridge) is read exactly, at 2.1 to 3.9. The sub-pixel step
  written below equals `measure_shift` to 0.05 px on four synthetic shifts.
- **F12's field changes its answer.** The suite's own field of two beads over a still background
  (`_StillBackgroundCamera`, 384 x 512, 96 µm at 1 µm per pixel): both probes read `(0, 0)`, the second
  look reads `(0, -96.3)` and `(96.3, 0)` at 4.7 and 4.9 times, one bead at 19 and 24, no bead at
  1.01 and 1.06. `test_parallel_shifts_on_two_beads_over_a_still_background_name_the_frames_before_the_stage`
  asserts a refusal for it, and will assert a calibration (§4.4.4).

#### 4.4.2 Decisions

- **D1 A peak at zero shift is the camera's.** When the stage moved a probe of tens of pixels, a
  peak at zero shift is what did not move: dust, shading and the column pattern fixed to the sensor.
  `measure_shift` is not changed: it is the answer for every field that calibrates today (§4.1) and
  the return check's. A **second look** runs only where the first gave nothing.
- **D2 The second look** is `measure_shift_away_from_zero(reference, moved, *, exclude_px=12)`, in
  `algorithm.py`. It takes the frames `measure_shift` takes (float64, mean-subtracted, divided by the
  standard deviation, the same `ValueError`s), forms the cross-power spectrum with its magnitude
  normalised to 1 (floored at 100 machine epsilons, as scikit-image's `normalization="phase"` does),
  and takes the absolute value of its inverse FFT. The cells with `|row| <= exclude_px` and
  `|col| <= exclude_px` of zero shift (wrapped) are set to 0; the highest remaining cell is the integer
  peak; `peak_ratio` is its value over the highest cell outside a square of `PEAK_SEPARATION_PX` (10)
  around it. The sub-pixel shift is the matrix-product DFT around the integer peak at `UPSAMPLE`, in a
  window of `ceil(1.5 * UPSAMPLE)` samples, as scikit-image does (`//` and `int`, never `np.fix`,
  which numpy 2.5 deprecates). The shift is negated as `measure_shift`'s, and `response` is
  `_response`'s at that shift. A flat frame is `AwayShift(Shift(0.0, 0.0, 0.0), 1.0)` without a
  correlation; a frame with a side of `4 * exclude_px` or less is a `ValueError`. 12 px is the
  zero peak's skirt, which reaches 4 to 5 px and put an empty field's best "other" peak at 1.7 with
  3 px excluded.
- **D3 When.** `PARALLEL_SHIFTS_NOTE` is in the first fit's notes **and** at least one probe's first
  shift is within `FIXED_SHIFT_PX` (2.0) of zero on both axes (`reads_the_fixed_pattern`). Nothing else
  triggers it: a fit whose only note is "barely correlate", a rigid-camera refusal, a trustworthy fit
  and a dark probe keep their paths. When it runs, it runs for **both** probes, and a refusal that
  follows it says what it saw (D5).
- **D4 Accepted** when both probes' `peak_ratio` is at least `MIN_PEAK_RATIO` (1.5) **and** the two
  shifts are a rigid camera's (`shifts_of_a_rigid_camera`: lengths within `RIGID_MAGNITUDE_TOLERANCE`,
  10 %, and the angle between them within `RIGID_ANGLE_TOLERANCE_DEG`, 10°, of a right angle, for a
  mirrored camera as for the others). `fit` is then run again on the second look's shifts and judged
  as ever (its notes, the rigidity, the response, `precision_reasons`): a second look that is
  accepted and a fit that is not is a refusal with the fit's own notes. The second test guards
  independently of the first: on the 148 and the 74 emulated fields it rejected none that the ratio
  had accepted, so it costs nothing there.
- **D5 What it says.** *Accepted*: one line of `assumed`, after the step lines and before
  `precision_line`'s, at most 160 characters (FM-205): `sparse field: the camera's own pattern won at
  zero shift, so both shifts are the strongest peaks away from it (<a> and <b> times the next, 1.5
  asked)`, the ratios to one decimal. `response` is the smaller of the two second-look responses; it
  counts the camera's pattern too, so it is not evidence of the sample's texture, and the line says why
  the result was read this way. *Refused*: the reason is `<notes>; the probe frames span <a> and <b>
  counts (1st to 99th percentile); away from the camera's own pattern the best peaks are <a> and <b>
  times the next (1.5 asked); step <s> µm`, then the wrap hint when it applies.
- **D6 The reuse is offered where it can work.** A refusal for texture (`PARALLEL_SHIFTS_NOTE` or
  `the frames barely correlate`) ends with `; if this camera was calibrated at this objective before,
  reuse that calibration with from_run_doc=<its run document> (nothing moves)`. The tool cannot know
  what the stand holds (it reads no other document), so the sentence is conditional and the page does
  not add a path it does not hold. The reason stays within 600 characters (the page's card bound,
  `_CARD_TEXT_CHARS`): 566 at the longest (five-digit spreads, a 2000 µm step and the wrap hint).
- **D7 What does not change.** `measure_shift`, `fit`, `precision_reasons`, the dark and saturated
  refusals, the return check, the loop's moves and its FM-88 returns, the slot's fields, and the
  rule that nothing fills the slot on a refusal. A calibration the second look accepted is a
  `CameraCalibration` like any other, and says so in `assumed`.

#### 4.4.3 Interface

```python
# camera_calibration/algorithm.py
FIXED_PATTERN_EXCLUDE_PX = 12
PEAK_SEPARATION_PX = 10
MIN_PEAK_RATIO = 1.5
FIXED_SHIFT_PX = 2.0
RIGID_MAGNITUDE_TOLERANCE = 0.10
RIGID_ANGLE_TOLERANCE_DEG = 10.0


@dataclass(frozen=True, slots=True)
class AwayShift:
    shift: Shift
    peak_ratio: float


def measure_shift_away_from_zero(
    reference: npt.NDArray[Any],
    moved: npt.NDArray[Any],
    *,
    exclude_px: int = FIXED_PATTERN_EXCLUDE_PX,
) -> AwayShift: ...
def reads_the_fixed_pattern(shift: Shift) -> bool: ...
def shifts_of_a_rigid_camera(shift_x: Shift, shift_y: Shift) -> bool: ...
```

`plugin.py` keeps the three frames (12 MB in all at 1412 x 1412 and 16 bits), asks the second look
only on D3's condition, after the dark-probe judgement and before the error is raised, and builds
D5's two texts.

#### 4.4.4 Tests

`tests/unit/test_camera_calibration_away.py` (new: no other module has that name) on a seeded
synthetic sparse field, 384 x 512, a step of 96 px, built from what §4.4.1 saw: the camera's pattern
is a vignette `30000 - 3000 r^2` (`r^2 = ((y - H/2) / (H/2))^2 + ((x - W/2) / (W/2))^2`), a stripe of
`N(0, 150)` counts per column, and 60 discs of radius 2 at `-1500 * U(0.6, 1.4)` (a Gaussian of
1 px over them); the sample is a canvas 120 px larger on each side with 45 discs of radius 3 at
`-2000 * U(0.6, 1.4)` (the same softening); a probe is the pattern plus the canvas window moved
by `(d_row, d_col)` = `(0, 96)` for +X and `(-96, 0)` for +Y, plus `N(0, 128)` noise drawn for each
probe; `np.random.default_rng(seed)` draws the pattern, the canvas and the noise in that order.
Measured over seeds 0 to 29 (numpy 2.5.5): `measure_shift` reads `(0, 0)` on both probes for 29,
the second look reads the shifts to 1.2 px or better (0.2 to 1.2, median 0.5) with the lowest ratio
at 1.82 and the median at 2.5; a stage that did not move reads 1.00 to 1.06 and a field with no
sample 1.00 to 1.02 (seeds 0 to 4). The tests **assert this premise** (`measure_shift` reads
`(0, 0)`: FM-222's test asserts its three moves and two shifts of zero the same way), so that a
generator that drifts fails where it is, and use seeds for which it holds. And: the known shifts
recovered away from zero and agreeing with `measure_shift` to 0.05 px on a rich pair; a stage that
did not move and an empty field give no ratio of 1.5; a camera aligned with the stage is read on the
axes; a flat frame and a frame under the exclusion; the rigid check at its tolerances (both senses,
mirrored); `reads_the_fixed_pattern` on each side of 2.0 (at 1.5 and at 3.0).
`tests/test_camera_calibration_demo.py`: the F12 test becomes a calibration with D5's line whole
(and the pixel size within 2 %), a bead-free still background keeps D5's refusal whole, a stage that
did not move over the camera's pattern keeps it too, the texture refusals end with D6's sentence,
and the reason's length is bounded.

#### 4.4.5 Not verified (for the owner)

The second look at the stand: no probe frame of a refused calibration was ever saved, and the
emulation moves a real frame's content over a median of the scan's frames. A calibration at the 10× in
Ph1 on the plate with cells (or any sparse field), reading the pixel size and rotation the morning gave
(1.12432 µm per pixel, 178.33°), is the check; so is one on a field the tool must still refuse (an empty
well).

### 4.5 A stage that read its start after a probe: its own words first (#614)

Decided by #614's plan (2026-11-25), item 1 of the issue; item 2 (the signal floor beside the probe
frames' spread) waits for a real figure at the stand and is not built. `XYStage.move_to_um` returns the
stage's readback once the move is done (§4.2 step 3), and the plugin discarded it. A stage that accepts a
probe move and goes nowhere gives two shifts of exactly zero, which the fit can only call
`PARALLEL_SHIFTS_NOTE`, so the refusal named the frames first and the stage last (F12, FM-222). The
readback says what the image cannot (FM-167: a move that returns is not a move that arrived).

- **D1 Measured, then assumed.** The demo stage lands within **0.005 µm** of a command (127.995 for 128,
  1999.995 for 2000; `open_core(None)`, 2026-11-25), `FakeCore` exactly; both return to the start with an
  error of 0.0, and a stage that goes nowhere reads its start with the same read. A real Ti2-E stage's
  idle readback was not measured.
- **D2 A probe stood still** when the distance from the start to its readback, over both axes, is `<=`
  `min(1.0 µm, 5 % of step_um)`: 1 µm is two hundred times the demo's rounding and far under any step the
  tool sends; the share keeps the claim true for a step under 20 µm. The test is positive, so that a
  readback that is not a number is not the start (FM-104). The 1 µm is **assumed**.
- **D3 When.** Only on a refusal (`not fitted.trustworthy`), for the probes that stood still; a fit that
  is trustworthy is the measurement and is never refused or relabelled for its readbacks (a stale readback
  over images that followed the stage). One probe is enough: an axis that goes nowhere makes a zero column
  of the shifts and the determinant zero whatever the frames hold. The second look still runs on the
  fit's own condition (§4.4 D3 is untouched).
- **D4 What it says.** The reason is the stage's line, then the fit's notes other than
  `PARALLEL_SHIFTS_NOTE`, then `step <s> µm`. The line, both probes: `the stage read its start after the +X
  probe (0.0 µm from it) and after the +Y probe (0.0 µm from it): the moves did not arrive, so the frames
  are not the cause; check the stage (its controller on, nothing else holding it)`; one probe: `the stage
  read its start after the +Y probe (0.0 µm from it): that move did not arrive, so the frames are not the
  cause; ...`. The distance is to a tenth of a µm. What goes: `PARALLEL_SHIFTS_NOTE` (it ranks the frames
  above the stage), the probe frames' spread, the second look's ratios, the wrap hint and the reuse
  sentence (§4.4 D6: a reuse is no way out of a stage that did not obey). 291 characters at the longest
  (both probes at the tolerance, a 2000 µm step, the weak-response note kept), under the card's 600.
- **D5 What does not change.** A refusal whose probes all read a position away from the start is the
  texture refusal of §4.4 D5 and D6, byte for byte (it has 28 characters of room under the card's 600, so
  it quotes no readback), the slot's fields (the readbacks are not stored), the loop's moves and its
  FM-88 returns, the dark-probe refusal, and the rule that nothing fills the slot on a refusal.
- **Not built**: the readback of a probe that arrived is the distance the stage really moved, and the
  fit's ruler is the command. A stage that lands half way on both axes gives a rigid fit of a pixel size
  twice too large, with no refusal. Using the readback as the ruler changes the result: it needs a decision.

Tests, `tests/test_camera_calibration_demo.py` (a `_FlakyStage` with `y_fraction` and `lying`, on the
still-background camera of §4.4.4): both axes dead, a dead X axis and a dead Y axis (the reason whole),
a creep of 1.92 µm per axis (the texture text) and of 0.48 µm (the stage's line), the tolerance at its
boundary on both axes and for a small step and `nan`/`inf`, a stage that moves and reads its start
(`done`, no line), the stage's line over a weak response, its length, and no angle bracket.

## 5. Plate registration and going to a well (#19)

`smc/plugins/plate_registration/algorithm.py` and `plugin.py`
(`plate-registration`), and `smc/plugins/goto_well.py` (`goto-well`). A
port of `plate.py` with its 31 tests.

### 5.1 Guided steps without hidden state (decides §1.13)

The references are **parameters**, not state. The guided loop of
`docs/scope-bringup.md` §7 becomes:

1. Put A1 roughly under the objective; `smc run plate-registration
   --param plate=96-well --param 'refs=[{"well": "A1", "x_um": ..., "y_um":
   ...}]'`, with the position from `smc stage get`. One reference is a
   **seed**: `method="seed"`, rotation 0, and it fills `plate`.
2. `smc run goto-well --param well=H12` drives there through the latest
   `plate`; centre the well by eye (jog), read `smc stage get`.
3. Run `plate-registration` again with every reference so far. Each run
   replaces `plate`; the run document's `params` keep every reference that
   made it, which is the audit trail `nikon-control`'s `plate.json` lacked.

Wall touches go the same way: `goto-well --param side=-X`, then a
`WallTouch` per wall in `walls` (the sides are stage directions, §19). The plate page (§15) collects the
references by clicks and calls the same plugins with the same parameters.
Nothing survives between two runs that the document does not show.

### 5.2 Algorithm

```python
SCALE_TOLERANCE = 0.02
GOOD_RESIDUAL_UM = 300.0
DIAMETER_TOLERANCE = 0.10


@dataclass(frozen=True, slots=True)
class EdgeCentre:
    well: str
    x_um: float
    y_um: float
    measured_width_um: float | None
    measured_height_um: float | None
    assumed_axes: tuple[str, ...]


def calibrate(plate: str, refs: Sequence[WellRef]) -> PlateResult: ...
def centre_from_walls(
    plate: str, well: str, touches: Sequence[WallTouch]
) -> EdgeCentre: ...
def nominal_offsets(plate: str) -> dict[str, tuple[float, float]]: ...
def wall_position(result: PlateResult, well: str, side: str) -> tuple[float, float]: ...
def nearest_well(
    result: PlateResult, x_um: float, y_um: float
) -> tuple[str, float]: ...
def suggested_refs(plate: str) -> tuple[str, ...]: ...
def reachable_refs(
    plan: useq.WellPlatePlan,
    xy_limits_um: tuple[tuple[float, float], tuple[float, float]],
    *,
    margin_um: float = REACH_MARGIN_UM,
) -> tuple[str, ...]: ...
```

As `plate.py`: a rigid fit (Kabsch) with the scale fixed by the plate
definition; one reference sets A1 with rotation 0; the scale check
compares the longest baseline with the nominal and raises `ValueError`
beyond `SCALE_TOLERANCE` ("off the 96-well definition by 3.1 %: wrong
plate type, or a misidentified well"); a duplicate well (after
`normalise_well`), an unknown well and no reference raise `ValueError`.
`centre_from_walls` takes the midpoint of an opposite pair (and measures
the size) or one wall plus the nominal radius, needs one X and one Y wall,
and raises `ValueError` when an implied size is off by more than
`DIAMETER_TOLERANCE`. `nearest_well` returns the name and the distance
from its centre. `reachable_refs` is `suggested_refs` for a stand whose soft limits
cut the plate's corners (m5 §19, #512): the same three corners, of the block of wells
whose centres lie `margin_um` or more inside the limits; `()` when no well does.

### 5.3 Plugins

```python
class PlateRegistrationParams(PluginParams):
    plate: str = Field("96-well", description="A useq plate name.")
    refs: tuple[WellRef, ...] = ()
    walls: tuple[WallTouch, ...] = ()
```

`requires = ()`, `reads = reads_optional = ()`, `provides = "plate"`.
`run` turns each well's walls into a reference (`centre_from_walls`), then
calls `calibrate`. Its `ValueError`s, no reference at all, a well given
both as a reference and by walls, and a `residual_um` above
`GOOD_RESIDUAL_UM` ("<well> is <n> µm from where the others put it:
centre it again") become `PluginRunError`. An assumed axis of a wall
centre goes into `assumed`.

```python
class GotoWellParams(PluginParams):
    well: str
    side: Literal["centre", "+X", "-X", "+Y", "-Y"] = "centre"  # §19
```

```python
class GotoWellResult(PluginResult):
    well: str
    side: str
    target_x_um: float
    target_y_um: float
    x_um: float
    y_um: float
```

`goto-well`: `requires = (XYStage,)`, `reads = ("plate",)` (since #462
`reads_optional`, §5.5), `provides = "goto-well"`; one `move_to_um` to the well's centre or wall point, whose
soft limits and dry run are the layer's. Its model lives in
`goto_well.py`: nothing reads its slot.

### 5.4 Tests

The 31 ported tests (`test_plate_registration.py`), with
`test_calibration_round_trips_through_useqs_forward_model` as a hypothesis
test (plate type, A1, rotation within ±8°, 1 to 4 references with ±12 µm
of jitter; the bounds are in the block below);
`test_a_seed_fills_the_plate_slot_with_rotation_zero`;
`test_a_residual_beyond_300_um_fails_and_names_the_well`;
`test_a_well_given_twice_is_refused`; `test_goto_well_drives_to_the_wall_point_on_a_rotated_plate`
(demo); `test_goto_well_needs_a_plate`. `docs/plugins/plate-registration.md`
documents §5.1's loop.

**Failure modes**: FM-73 (anisotropic probes, a rotated plate),
FM-43, FM-121 (the rotation bound below), FM-124.

**Refined while planning #19** (measured 2026-10-28 on a prototype that
is not committed, useq-schema 0.9.2 and pydantic 2.13.5 on Python 3.13;
`useq._plate_registry` read in the 0.9.0 wheel too):

- **Two references can fit a plate turned by 90° with no residual.** A1 at
  (0, 0) and A2 at (9000, 0) µm, with A2 typed as `B1`: the fit gives
  90.0°, a residual of 3e-13 µm and a scale error of 0, and puts H12 at
  (63 000, 99 000) µm instead of (99 000, −63 000). Neither the scale check
  nor the residual can see it. `calibrate` therefore takes
  `max_rotation_deg: float = MAX_ROTATION_DEG` (keyword, `MAX_ROTATION_DEG =
  10.0`) and raises `ValueError` beyond it: `the fit turns the plate by
  <r>°, beyond ±<max>°: a reference well is misidentified (two references
  the same distance apart fit either way)`. `PlateRegistrationParams` gains
  `max_rotation_deg: float = Field(10.0, gt=0.0, le=45.0)`, for a holder
  that really holds a plate askew (FM-121: the bound is on the derived
  value, not only on the inputs).
- **Nominal offsets come from useq.** `nominal_offsets(plate)` is the
  `all_well_positions` of a plan with A1 at (0, 0) and rotation 0, keyed by
  `str(name)`: 3 ms for the 1536 wells, where one `well_geometry` per well
  takes 0.34 s. `nearest_well` uses `result.to_plan().all_well_positions`
  the same way. A fit of 3 references with no jitter gives A1 back within
  2e-11 µm and the rotation within 4e-15° on the 6-, 24-, 96-, 384- and
  1536-well plates at 7.25°.
- **The fit** (`plate.py`'s): centroids of the nominal offsets `d` and the
  measured points `m`, `θ = atan2(Σ d′ × m′, Σ d′ · m′)` of the centred sets,
  `A1 = m̄ − R(θ) · d̄`. The scale check (the longest nominal baseline among
  the references, measured over nominal minus 1, signed) runs before the
  fit and the rotation bound after it. The residual is computed from the
  fitted A1 and θ before the `PlateResult` is built: the result is
  constructed once, never `model_copy`'d (which skips validation).
- **A seed** (one reference) has `residual_um=None`, `scale_error=None`
  (§3.2: nothing measured them; `plate.py` wrote 0.0) and `assumed` gains
  `one reference well (<well>): rotation 0° assumed, not measured`.
- **The residual spreads.** One reference of three that is 600 µm off
  gives a residual of 298 µm; 700 µm gives 348 µm (A1, A12 and H1 of a
  96-well plate, H1 moved in X). The worst reference is the one named.
- **Wall touches are read per axis**, as `plate.py`: `-X` and `+X`
  (`left` and `right` before #327, §19) give X from their `x_um`, `-Y` and
  `+Y` (`bottom` and `top`) give Y from their `y_um`,
  and the other coordinate of a touch is not used, since the plate's
  rotation is not known yet when walls are touched. `+Y` is towards
  row A: rows grow towards −Y. An opposite pair gives the midpoint and a
  signed size (`+X − (−X)`, `+Y − (−Y)`, so swapped sides are
  refused by the size check); one wall gives the wall plus or minus the
  nominal half-size of that axis (`well_size[0]` for X, `[1]` for Y), and
  its axis is assumed. Touching along a stage axis from the wall point of
  a plate turned by θ errs by `r (1 − cos θ)` for one wall: 8 µm at 4°,
  49 µm at 10° for a 96-well well (computed); a pair cancels it for a round
  well. A side given twice and a touch of another well are `ValueError`s.
- **`wall_position`** is the well's centre plus `R(θ) · (∓w/2, 0)` for
  `-X` and `+X` and `R(θ) · (0, ∓h/2)` for `-Y` and `+Y`, `w` and `h`
  the well's size; any other side is a `ValueError` (`plate.py` raised a
  bare `KeyError`).
- **`refs` of the result** hold the given references, then one per well
  given by walls (its computed centre), in the order of the well's first
  touch, all normalised.
- **`goto-well` in a dry run** returns the target from `move_to_um`
  (measured: the demo's dry run returns the target and the readback stays
  where it was), so `x_um`, `y_um` are the target and `assumed` gains `dry
  run: the stage did not move; x_um and y_um are the target`. The demo's
  stage lands within 0.01 µm of a fractional target (measured:
  18123.4567 → 18123.45). A `plate` from a dry run is unusable to a real
  `goto-well` (§1.7's rule), which the plugin page says.
- **The hypothesis test's bounds** are proved, not fitted: the rigid fit
  minimises the sum of squares, so with jitter of at most `J` on `n`
  references the residual is at most `√n · J`, and each reference's true
  centre is predicted within `(√n + 1) · J` (5000 random cases: 1.39 J and
  1.27 J at worst). The rotation is drawn within ±8°: with it drawn
  within ±10°, jitter on close references gave a fit of −10.0° that the
  bound refused (measured).
- **An anisotropic plate for FM-73** is registered by the test only,
  `monkeypatch.setitem(useq._plate_registry._PLATE_REGISTRY, name, {...})`
  (the module and the dict exist in 0.9.0 and 0.9.2): every registered
  plate has equal pitches and well sizes on both axes, so an exchange of X
  and Y passes on all of them.
- **On the Ti2-E** the profile's soft limits are ±49 000 × ±29 000 µm, a
  span of 98 × 58 mm, and a 96-well plate's corner wells are 99 × 63 mm
  apart: wherever the plate sits, a `goto-well` to some corner wells will
  be refused by the layer (not measured at the stand; #198).

### 5.5 Going to a well before registration (#462)

The owner's D10 (m5 §17.2): before a plate is registered, `goto-well` drives to
a well's centre where the stand's holder puts it, the map's `estimated` pose (m5
§15 D3). Measured on `demo-sample` (2026-11-12): with no `plate` slot,
`PlatePage.goto("A1")` ends `goto-well: UpstreamError: goto-well reads plate,
but the run document has no plate; ...` from `check_ready`, and the stage
stays at (0, 0).

**D1. The plugin reads the holder from the profile, the page passes the plate
and its orientation.** Plugins already read `microscope.profile` (`cell-focus`
reads `[safety] max_z_jog_um`, `scan-plan` the stand's name), so the holder's
centre is never a parameter: the map and the drive read the same `[holder]
plate_centre_xy_um`, and nobody copies a number by hand. What the profile
cannot know is which plate type lies in the holder and which way round: those
are parameters, the page's *Plate* and *Plate lies* choices.

```python
class GotoWellParams(PluginParams):
    well: str
    side: Literal["centre", "+X", "-X", "+Y", "-Y"] = "centre"
    plate: str | None = None  # a useq plate name; used only with no usable plate
    orientation: PlateOrientation = "not-turned"  # the same; the slot's otherwise
```

`reads = ()`, `reads_optional = ("plate",)`. `GotoWellResult` gains
`from_holder: bool = False` (an older record loads as registered).

**D2. One estimate, written once.** The page's arithmetic moves to
`smc/plugins/slots/plate.py`, and the page and the plugin both call it:

```python
def holder_estimate(
    plate: str,
    centre_xy_um: tuple[float, float],
    orientation: PlateOrientation,
) -> useq.WellPlatePlan: ...
```

The grid's centre offset from A1 (the mean of `useq`'s well positions for the
plate at the origin, kept per plate name in an `lru_cache`) is turned by
`ORIENTATION_DEG[orientation]` and taken from the centre; the plan has that A1
and that rotation. `useq`'s `ValueError` for an unknown plate passes. Measured
against `PlatePage.view()` on the demo with a holder at (400, -325) µm: the
96-, 384-, 6-well and Greiner 24-well plates, not turned and turned 180°, every
well within 0.0 µm.

**D3. What `run` does, in this order; nothing moves before the move.**

1. `plate = ctx.upstream_or_none("plate", PlateResult)`.
2. **A usable plate**: the path of §5.3 and §18.3, unchanged, except that a
   `plate` parameter naming another plate than the slot's is a
   `PluginRunError`: `the registered plate is a <slot's>, not a <param>: leave
   plate out, or register the <param>`. `orientation` is not read: the
   registered plate's is measured. A slot the runner judges usable whose result
   does not validate as a `PlateResult` (the ±90° orientation bound, for one) is
   **refused, not replaced by an estimate**: `upstream_or_none` raises
   `UpstreamError` "the result of <plugin> is not what goto-well expects", even
   with `plate=` given (#465). A plate that is there and unreadable is a fault to
   see, not one to drive around. The page's map draws that slot `estimated` or
   `unplaced`; its `view().problems` names the cause.
3. **No usable plate**, `why = ctx.why_not_read("plate")`:
   - no `plate` parameter: `UpstreamError(goto-well, "plate", f"{why}; or give
     plate=<a useq plate name> to drive to the estimate of the profile's
     [holder]")`;
   - no `[holder] plate_centre_xy_um`: `UpstreamError(goto-well, "plate",
     f"{why}; and this stand's profile has no [holder] plate_centre_xy_um to
     estimate the plate from")`;
   - the turret is read as on the registered path (`objective_for`; an empty
     position is refused);
   - a `side` other than `centre`: `PluginRunError`: `a wall is reached
     through a registered plate: the holder's estimate can be a few hundred µm
     off; go to the centre, and register the plate`;
   - `holder_estimate` and `well_geometry` on it: an unknown plate is
     `<useq's text>; give a useq plate name (96-well, greiner-24-well)`, an
     unknown well `<text>; give a well of the <plate> plate`
     (`PluginRunError`, raised outside the handler, FM-98);
   - one WARNING (`goto-well: driving to <well> of the <plate> estimated from
     the stand's holder, not registered`), `ctx.raise_if_stopped()`, one
     `move_to_um`, the readback as on the registered path.

`UpstreamError` keeps the CLI's exit code 2 and the text the tests and the
operator know. Raised in `run`, it is a `failed` record of `goto-well`, which
no tool reads.

**D4. The record says it was estimated.** `from_holder=True`, `objective` the
one in place, `plate_objective=None`, `shift_um=None`, and `assumed` in this
order (the strip shows the first, `_assumed_tail`):

0. *Since #454*, when `goto-well` switched the autofocus off before its move,
   §5.6 D1's line;
1. `target estimated from the stand's holder, not registered: the <plate>
   centred at stage (<x>, <y>) µm, <not turned | turned 180°>` (whole µm,
   `:.0f`);
2. `plate not read: <why>`;
3. `no objective offset applied: the holder's estimate names no objective`;
4. the dry-run line, last, as today.

**D5. `RunContext.why_not_read(slot) -> str | None`** (`smc/plugins/api.py`):
why the runner did not use a slot of `reads_optional`, in
`RunDocument.unusable`'s words, from the same snapshot, profile
(`attempt.record.profile`), dry run and reader as the runner's `_reads_of`;
`None` when it was used. A slot outside `reads_optional` is the `ValueError`
`upstream_or_none` raises. No constructor change.

**D6. The page.** `PlatePage.goto(well, side)`, in this order, each a
`ValueError` or `RuntimeError` before `current` changes and a thread starts:
`_refuse_if_busy`; `_refuse_another_registered_plate`; the pose of
`_geometries(doc)`: `unplaced` is `GOTO_UNPLACED`; `estimated` with the
placeholder plate (`not self._plate_chosen`) is `PLATE_NOT_CHOSEN`;
`estimated` with a wall side is `GOTO_WALL_NEEDS_REGISTRATION`; then the image
side's mapping as today. On `estimated` the run gets `plate=<the page's
plate>` and `orientation=<the Plate lies choice>` after `well` and `side`; on
`registered` and `seed` the parameters are today's, so no registered test
changes. `goto-well` is not added to `PAGE_PARAMS`: that would gate the
registered path on the placeholder too.

```python
#: smc/ui/guide.py
GOTO_UNPLACED = (
    "the plate is not registered, and this stand's profile does not say where its "
    "holder puts a plate ([holder] plate_centre_xy_um): register the plate, or "
    "drive with the arrows"
)
GOTO_WALL_NEEDS_REGISTRATION = (
    "a wall is reached through a registered plate: go to the centre, and register "
    "the plate"
)
GOTO_ESTIMATED = (
    "going to {well}: the holder's estimate, not registered; centre it by eye"
)
```

**D7. The answer is drawn where the operator pressed** (#431 finding 4).
`PageStatus` gains `goto: str = ""` (last field): what the last `goto` came to.
`goto` sets it under `_lock`: to the refusal's text when it refuses (then
raises), to `GOTO_ESTIMATED` or `going to <well>` before `run`, and, when `run`
returns without starting an activity (its own refusals are outcomes), to that
outcome. `_work` sets it to the outcome when an activity named `goto-well`
ends, whoever started it. `clear_outcome` (the *Refresh* button) clears it. The
view's `goto_text` (an `_outcome_line()`) follows `drive_toggle` in the drive
region and `tick` draws `status.goto` into it: every tab, plain text (FM-139,
FM-151).

**D8. What does not change.** A usable plate's path, its result and its
assumed lines; the layer's guards (soft limits, the turret, STOP, dry run); an
estimate fills no slot, and nothing but a deliberate drive acts on it (this
section's D1, m5 §15 D2, FM-217); a capture records the
well the operator clicked (m5 §15 D6). PFS carried across the walls by a move
to another well is #454's, for both paths (FM-223). *Settled by #454*
(§5.6): `goto-well` switches an engaged autofocus off before its move.

**Tests** are named in #462's plan. **Failure modes**: FM-64, FM-73 (the 96-well
and a turned plate), FM-85, FM-98, FM-125, FM-139, FM-151, FM-169, FM-203 (the
estimate's offset and rotation non-zero), FM-206 (what the page can foresee
it refuses before `run`), FM-217 (amended: a drive on an estimated map runs
`goto-well` to the estimate, and its record says so).

### 5.6 PFS across a well's wall: `goto-well` (#454)

**Merging this section decides it** (with m5 §6.6; measured on the Ti2-E fake,
`main` 26d912b, 2026-11-13). Since #416 the scan switches PFS off before every
well (§8, *Refined while planning #416*); `goto-well` sent its one move with PFS
left as it was, so a lock taken in one well was carried, locked, into the next,
and PFS followed its reference over the wall with no guard (m2 §12.2 D2, *Not
chosen*: no watchdog between actions; FM-223). Measured: PFS locked at a seen
offset in one well, an XY move of one pitch to a well whose plane lies 60 µm
toward the sample leaves PFS locked, and Z reads +60.00 µm at the next locked
read, with no word. With PFS switched off before the move, Z reads 0.00 µm of
change after it, and an `engage()` at the seen offset there trips D2's band
(`AutofocusExcursionError`, `E` = 50 µm) at +60 µm and locks at +40 µm. A
switch-off in a dry run acts (m2 §3.2): `is_engaged()` reads `False` after it.

**D1. `goto-well` switches an engaged autofocus off before its move, and
says so.** On both paths (a registered plate, the holder's estimate), after
every refusal of §5 and §5.5 D3 and after `ctx.raise_if_stopped()`, just
before the one `move_to_um`: `microscope.get(Autofocus)`; when there is one
and the run is not a dry run, `is_engaged()`; on, `disengage()` and
`is_engaged()` again. The move is then made with PFS off and Z where PFS held
it. `goto-well` never engages it again: the operator does, in the new well
(the page's *Autofocus on*, or `smc autofocus engage`), under D2's band around
where Z is, at the seen offset (m2 §12.2 D1) or as a first lock from the
floor (m2 §12.11 D9). `requires` stays `(XYStage,)`: a stand with no
autofocus moves as today.
- **Every `goto-well`, the same well's too.** No position is read before the
  move (`test_goto_well_sends_one_move_and_reads_no_position_before_it`
  stands): the target is a well's place computed from a plate that may be an
  estimate a few hundred µm off, and the start may lie in any well or on the
  plastic between. A drive to the well the stage is already in (re-centring,
  a wall point) is the operator's rare act; it costs one engage at a seen
  offset, which locked within 0.04 µm in one well (m2 §12.11.1).
- **A stop asked before the switch-off sends nothing** (`ctx.raise_if_stopped()`
  first): the lock is kept, nothing moved (#459's lesson for the scan).
- **An autofocus that is off is left off**, and nothing is said.
- **Searching counts as on** (`is_engaged()`, not `is_locked()`): PFS on and
  searching drives Z to its offset's plane the moment it finds the reference
  (m2 §12.11 D9).
- **Not in a dry run**: nothing moves, so no lock crosses a wall, and the
  switch-off would act on the stand.
- **A halted stand**: the switch-off is made (a safe call, it runs while
  halted), and the move then raises `MicroscopeHaltedError` as today. PFS off
  is the safe side; the WARNING says it was switched off.
- **A switch-off that cannot be made or read back fails the run before
  anything moves** (unknown counts as on, FM-19): a `HardwareError` from any of
  the three calls is a `PluginRunError` raised outside the handler (FM-98):
  `the autofocus could not be switched off before the move to <well> (<Type>:
  <message>): the stage did not move, and PFS may still be on: switch it off
  at the stand, then go to the well again`; `is_engaged()` still `True` after
  `disengage()`: `the autofocus still reads on after it was switched off
  before the move to <well>: the stage did not move: switch it off at the
  stand, then go to the well again`. `MicroscopeHaltedError` and
  `MotionStoppedError` pass first (FM-64). `<well>` is the well's name as
  `well_geometry` normalised it.
- **Said three ways.** One WARNING before the move: `goto-well: the autofocus
  was switched off before the move to <well>, so that no lock crosses a
  well's wall (m2 §12.2 D2): engage it again there`. The result's new field
  `autofocus_switched_off: bool = False` (an older record loads as `False`).
  And the **first** `assumed` line, on both paths, so that the page's strip
  shows it (`_assumed_tail`): `the autofocus was switched off before the move,
  so that no lock crossed a well's wall: engage it again in <well>`. §5.5 D4's
  list gains it as line 0, before the estimate's line.
- **Not chosen**:
  - *The scan's rule only when the target lies in another well than the
    start* (m5 §6.6's rule for a jog). It needs a position read before the
    move and a well test on a plate that may be an estimate, for a case the
    operator rarely makes; a jog, by contrast, is the way to look around one
    well under lock, and m5 §6.6 keeps PFS on there.
  - *Engaging it again after the move*, as the scan does at a well's first
    field. At the 40× the way into a new well is a first lock from below by
    the operator (m2 §12.11.3), whose premise is a focus by eye with PFS off;
    an engage at the seen offset would skip it, bounded by `E` only
    (m2 §12.11.5). The scan engages again because it must image the well.
  - *Refusing the move while PFS is on*: one more click for the same end
    state, and a refusal would read as a fault.
  - *Lowering Z before the move*: §8's *Not chosen* (D2's band is centred on
    where Z starts).
- **Not here**: the page's jog (m5 §6.6); the CLI's `smc stage move` and
  `smc stage jog`, which know no plate (m2 §12.11 D9, *Not chosen*: no radius;
  m2 §12.11.3 step 3 stays their procedure); the tools that move between wells
  with PFS as it is (`plate-walls` and `objective-offsets` through their shared
  loop, `scan` with `autofocus=off`): §5.7 (#478). A switch-off before a scan leaves the scan with `autofocus=
  if-engaged` running without PFS unless the operator engages it again; the
  WARNING and the strip say to (#459 weighs the scan's own word for it).

**Tests of #454** (names in the plan on the issue): on the demo with the
recording `_Autofocus` fake, the switch-off before the move on both paths and
its `assumed` line first; an autofocus that is off left alone; nothing in a
dry run; a stop before the move sending nothing; a switch-off that raises, a
state read that raises and one that still reads on, each failing with the
stage where it was; on the Ti2-E fake, Z not following into a well whose
plane lies 60 µm higher. **Failure modes**: FM-19, FM-64, FM-98, FM-129,
FM-215, FM-223.

**D2 (#1046, m5 §30.13.8 D93). `unless_inside`: no move, and no switch-off,
when the stage already stands in the well.** `GotoWellParams.unless_inside:
bool = False`. With it, after every refusal of §5 and after
`ctx.raise_if_stopped()`, the XY read is tested against the well's geometry in
the frame of the objective in place (`well_geometry(framed.to_plan(), well)
.contains(x, y)`); inside, nothing is sent: no switch-off, no move, and the
result is the read with the centre as its target, `autofocus_switched_off`
false, and its first `assumed` line `the stage was already in {well}: nothing
moved, and the autofocus was left as it was`. Outside, the run is D1's. It is
refused with a wall side (`unless_inside needs side=centre`) and with no usable
plate (`unless_inside needs a registered plate: the holder's estimate can be a
few hundred µm off`), before anything moves. The recipe's drive before a
question of an `AskFor` passes it (the plugin's lock in that well holds, Ti2-E
session 10, F8); nothing else does, so D1 holds for every other caller. The
not-chosen *scan's rule only when the target lies in another well* above stays
not chosen for those: only the recipe knows that a lock in the well was left
for the question.

### 5.7 PFS across a well's wall: `plate-walls`, `objective-offsets`, `scan` with `autofocus=off` (#478)

**Merging this section decides it** (the follow-up §5.6 names; FM-223, *Not
covered*). Measured on the demo stands, `main` f20a825, 2026-11-13, with
`tests/recording_autofocus.py`'s `RecordingAutofocus` put on the stand by
`Microscope.override(Autofocus, ...)`:
- The demo's autofocus (`MMAutofocus`) reads off at open, on the real and the
  dry-run demo: a run on the demo meets an autofocus that is off, and the
  `assumed` lines the tests assert today do not change.
- `plate-walls` with an engaged autofocus registers two wells and makes **no
  call** on it: every wall and every well is walked with PFS as it was.
- `objective-offsets` with an engaged autofocus: the layer's turret switches
  it off before a turn (`MMObjectiveTurret._switch_off_first`: one read, the
  switch-off, a WARNING, no read back), so the first turn covers the run.
  **Not when the turret already reads the first target** (`select` returns at
  once): the first move to a wall is made with PFS engaged, and it is switched
  off only at the second target's turn. An operator who ran
  `camera-calibration` at the 40× and left it in place meets that case.

**D1. `plate-walls` and `objective-offsets` switch an engaged autofocus off
once, before anything moves, and say so.** One function of the shared loop,
`plate_walls/loop.py`: `switch_off_autofocus(stage: str, autofocus: Autofocus
| None, ctx: RunContext) -> bool`, whether it switched it off, with §5.6 D1's
three calls and rules: no call without an autofocus; `is_engaged()`; on,
`disengage()` and `is_engaged()` again.
- **Where**: after every refusal that comes before anything moves (the
  checks of §17.4 and §20.6, the soft limits, the walk's size), then
  `ctx.raise_if_stopped()`, then the switch-off, before `xy.wait()` and the
  start's read; in `objective-offsets` before the first turn. Outside the
  `try` whose handler says where the stage was left: nothing has moved.
- **Once per run, never engaged again**: the walls of a well and the wells of
  the run are walked with PFS off, Z where PFS held it; nothing engages it at
  the end (FM-88). A lock in a new well at the 40× is the operator's first
  lock from below (m2 §12.11.3), which a tool cannot ask for (§5.1).
- **Searching counts as on** (`is_engaged()`), as in §5.6.
- **No dry-run branch**: both tools refuse a dry run before it (§17.4,
  §20.6).
- **A switch-off that cannot be made or read back fails the run before
  anything moves** (unknown counts as on, FM-19): a `HardwareError` from any
  of the three calls is a `PluginRunError` of `stage`, raised outside the
  handler (FM-98): `the autofocus could not be switched off before anything
  moved (<Type>: <first line>): nothing moved, and PFS may still be on: switch
  it off at the stand, then run <stage> again`; `is_engaged()` still `True`
  after `disengage()`: `the autofocus still reads on after it was switched
  off: nothing moved: switch it off at the stand, then run <stage> again`.
  `MicroscopeHaltedError` and `MotionStoppedError` pass first (FM-64); on a
  halted stand the switch-off is made (a safe call) and the first move raises
  the halt.
- **Said twice.** One WARNING on `ctx.logger`: `<stage>: the autofocus was
  switched off before anything moved, so that no lock crosses a well's wall
  (m2 §12.2 D2): engage it again after the run`. And the **first** `assumed`
  line of the result (`AUTOFOCUS_OFF_LINE` in `loop.py`), so that the page's
  strip shows it (`_assumed_tail`): `the autofocus was switched off before
  anything moved, so that no lock crossed a well's wall: engage it again on
  the sample`. No new result field: `plate` is read by every later tool, and
  the line is in the record.
- **Not chosen**:
  - *Refusing to start with PFS on*: §5.6's reason (one more click for the
    same end state, read as a fault).
  - *The scan's rule* (off before each well, engaged again at its first
    field, §8): an engage in a new well at the 40× skips the first lock from
    below (§5.6, *Not chosen*); these tools image walls, not cells.
  - *Leaving `objective-offsets` to the layer's turn*: it misses a turret
    that already reads the first target (measured above), and `plate-walls`
    turns nothing.
  - *Folding §5.6's and §8's switch-offs into this function*: their texts
    name a well and their callers differ; a refactor of its own if ever.

**D2. `scan` with `autofocus=off` refuses an autofocus that is on, before
anything moves.** In `_check_autofocus` (§8, check 3): with `off` and an
autofocus, one `is_engaged()`, nothing else. On (searching too) →
`PluginRunError`: `autofocus=off, and the autofocus is on: the scan would
carry its lock over every well's wall with no guard (m2 §12.2 D2): run with
autofocus=if-engaged to use it, or switch it off first`. A `HardwareError`
from the read → `PluginRunError` raised outside the handler (FM-19, FM-98):
`autofocus=off, and whether the autofocus is on could not be read (<Type>:
<first line>): a lock would cross every well's wall: switch it off at the
stand, then run the scan again`. `MicroscopeHaltedError` and
`MotionStoppedError` pass. No autofocus: no read, as today.
- **In a dry run too**: it only reads, and a dry run rehearses the refusal the
  run would meet.
- **On a resume too**: the check runs before anything moves on every attempt.
- **It replaces `cell_focus`'s refusal of an engaged autofocus with
  `autofocus=off`** (§21), which can no longer be reached: one text for both.
- **The parameter's description** says it: `off: never used, and refused
  when it is on (a lock would cross every well's wall)`.
- **Not chosen**: *switching it off*, before the first well or at every wall.
  `off` promises that the scan does not touch the autofocus, the operator who
  left it on may have meant `if-engaged`, and a scan switched to "no PFS"
  silently images the first well otherwise than the operator set it. A
  refusal makes the choice theirs, as `cell_focus`'s does.
- **Not here**: #459 (the scan's `if-engaged` follow-ups of #416); the CLI's
  `smc stage move` and `smc stage jog` (§5.6, *Not here*); `plate-finding`'s
  switch-off before its survey, which reads no state back (§6): a fix of its
  own if a review asks.

**D3. A run that switched the autofocus off and then fails says so in its
reason (#497).** D1 says it twice, a WARNING and the first `assumed` line of
the result, and a run that fails after the switch-off has no result: the
WARNING is the only trace, and the page's strip shows the reason, which tells
the operator to fix the walk and run again. The reason now ends with one
sentence, the family of the scan's `_FOCUS_LEFT_OFF` (§8):
- **The text**: `AUTOFOCUS_LEFT_OFF` in `plate_walls/loop.py`, appended to the
  reason after `; `: `; the autofocus was switched off before anything moved
  and was not engaged again: engage it again on the sample`. It says what this
  run did and never that PFS "is off now": nothing engages it (FM-88), but an
  operator may have engaged it since (FM-129), and a statement about the state
  the next step will find is read from the device (FM-165), which a failure
  that ends the run does not do.
- **When**: only a run for which `switch_off_autofocus` returned `True`. An
  autofocus that was off, a stand with none, a refusal before the switch-off
  (nothing moved, PFS untouched) and a switch-off that failed (its own text,
  which says PFS may still be on) get no sentence.
- **Which errors**: a `PluginRunError` raised after the switch-off, wherever
  in the run: a move or a turn the layer refused, a wall not found, a fit or a
  set of offsets refused. **Everything else passes unchanged** (FM-64):
  `MicroscopeHaltedError` and `MotionStoppedError` (the page's `stopped by
  STOP`), `StopRequested` (the record's `stopped`) and Ctrl-C (exit 130) are
  read by their type, so their text cannot carry the sentence; their trace stays
  D1's WARNING. A raw `HardwareError` that is none of those (a camera or a
  stage that did not answer) passes unchanged **for another reason**: the CLI
  gives it exit 1, as it does a `PluginError`, so its type is not what keeps it
  apart, but a `PluginRunError` raised after the handler (FM-98) would drop its
  traceback, which is the diagnosis of a device fault and what `smc --debug`
  shows. It says nothing of PFS in the strip for now: a decision of its own
  (#524).
- **How**: `run_saying_autofocus_left_off(body)` in `plate_walls/loop.py`,
  with a holder `SwitchOff` whose `switched` the tool sets where it inserts
  `AUTOFOCUS_OFF_LINE`. Each tool's `run` calls its body (`_run`, the old
  `run`) through it. It catches `PluginRunError`, keeps `exc.reason` and raises
  the new error **after** the handler (FM-98; the scan's way: `__context__` and
  `__cause__` are `None`). `switch_off_autofocus`'s signature and texts are
  D1's and do not change.
- **The refusal's own traceback is not kept**: the new error carries the
  wrapper's frames only (the scan's `_FOCUS_LEFT_OFF` makes the same trade).
  A refusal's text is its diagnosis; the frames of the walk add nothing to it.
- **Not here** (#524): `timing` (§12, #513), whose own flags
  (`left.autofocus_off` has two meanings there) and WARNING cover every exit and
  whose failure reasons are a follow-up of their own, and a device fault after
  the switch-off (above).

**Tests of #497**: on the demo stands with `RecordingAutofocus`, for each tool:
three failures from three places (`plate-walls`: a move the layer refuses, a
wall lost in the frame centred on it, a plate fit refused by the residual;
`objective-offsets`: a turn the layer refuses, wells that disagree, an offset
beyond the profile's bound) each ending with the sentence, whole, and the stored
`error` the same line; the same failures with an autofocus that was off, and a
second run that fails again with the autofocus the first one switched off,
ending with the refusal's own text (the sentence is about this run, FM-165); a
halt, a motion stop and a raw `HardwareError` after the switch-off reaching the
caller as they were; a stop ending `stopped`. A refusal before the switch-off
is #478's own tests, which carry an engaged autofocus and assert the whole
reason. **Failure modes**: FM-64, FM-88, FM-98, FM-165, FM-223.

**Tests of #478** (names in the plan on the issue): on the demo stands with
`RecordingAutofocus`, for `plate-walls` and `objective-offsets` (the latter
with the turret already at its first target): the switch-off before the first
move or turn and its `assumed` line first; one that is off left alone; a
searching one switched off; a stop before it sending nothing; a switch-off
that raises, a state read that raises, a read back that raises and one that
still reads on, each failing with nothing moved; a halted stand. For `scan`:
`off` refusing an autofocus that is on or searching, in a dry run too, and one
whose state cannot be read, with nothing moved; `off` reading `is_engaged()`
alone when it is off. **Failure modes**: FM-19, FM-64, FM-88, FM-98, FM-129,
FM-223.

## 6. Automatic plate finding (#20)

`smc/plugins/plate_finding/algorithm.py` and `plugin.py`, entry point
`plate-finding`. A port of `plate_find.py` with its tests; it fills
`plate` with `method="lattice-fit"` and `fit` set.

### 6.1 Algorithm

The four-stage search of `plate_find.py`, unchanged, with its constants
(`INSIDE_FRACTION`, `MAX_ROTATION_DEG = 4.0`, `DECISIVE_MARGIN = 0.08`,
`MIN_SCORE = 0.25`, `ROTATION_CANDIDATES = 3`, `DEFAULT_JITTER = 0.5`,
`STEP_FRACTION = 1/3`, margin 1 pitch):

```python
@dataclass(frozen=True, slots=True)
class SurveyPoint:
    x_um: float
    y_um: float
    value: float


def survey_points(
    plate: str,
    centre_um: tuple[float, float],
    *,
    step_um: float | None = None,
    margin_pitches: float = 1.0,
    jitter: float = DEFAULT_JITTER,
    seed: int = 0,
) -> list[tuple[float, float]]: ...
def suggested_step_um(plate: str) -> float: ...
def fit(
    points: Sequence[SurveyPoint], plates: Sequence[str] | None = None
) -> list[PlateFit]: ...
def decide(fits: Sequence[PlateFit]) -> tuple[PlateFit | None, tuple[str, ...]]: ...
```

`PlateFit` keeps `plate_find.py`'s fields; `PlateFit.to_result(*,
runner_up, margin) -> PlateResult` gives `residual_um=None`,
`scale_error=None`, `n_refs=0` (not `nikon-control`'s `max(2,
n_inside)`, which claimed references nobody took) and the `LatticeFit`.

### 6.2 Plugin

```python
class PlateFindingParams(PluginParams):
    plate: str = "96-well"
    plates: tuple[str, ...] = ()
    centre_x_um: float | None = None
    centre_y_um: float | None = None
    step_um: float | None = Field(None, gt=0.0, le=20_000.0)
    margin_pitches: float = Field(1.0, ge=0.0, le=5.0)
    jitter: float = Field(0.5, ge=0.0, le=1.0)
    seed: int = Field(0, ge=0)
    statistic: Literal["mean", "std"] = "mean"
    max_failed_in_row: int = Field(3, ge=1, le=100)
```

`plate` sets the survey's extent; `plates` the candidates fitted (empty:
every registered `-well` plate). The centre is both coordinates or
neither (a model validator), each within ±1 000 000 µm (FM-32); neither
is the stage's position. `max_failed_in_row` is `scan`'s (§8), and is
decided in *Refined while planning #248* below.

- **The autofocus.** It cannot lock over the plastic between wells. When
  it is engaged, the plugin calls `disengage()` (a safe call, no motion)
  before the first move, logs a WARNING, and never engages it again
  (FM-88: engaging drives Z). What the result says about it is the
  autofocus's state at the end of the survey, decided in *Refined while
  planning #248* below.
- **The loop**: per point `ctx.raise_if_stopped()`, `move_to_um`, `snap`,
  the statistic, `ctx.progress`. A `SafetyRefusedError` (a point outside
  the soft limits) and any other `HardwareError` except the halt and the
  motion stop skip the point, counted; more than 10 % skipped, or
  `max_failed_in_row` in a row, is a `PluginRunError`. The survey is the
  checkpoint (`SurveyCheckpoint`, below), saved before the first move,
  every 50 points and at the end, so a failed fit keeps it and `--resume`
  refits without moving (§1.4).
- `decide` returning `None` is a `PluginRunError` with its notes; a
  "barely beats" note goes into `fit.notes` of a usable result. A dry run
  is refused as in §4.

**Tests**: the ported `test_plate_finding.py` (synthetic surveys); new
`test_the_survey_fills_the_plate_slot_on_the_demo` with a `PlateSample`
and a coarse step; `test_an_engaged_autofocus_is_switched_off_and_not_relocked`
(fake); `test_a_failed_fit_keeps_the_survey_for_a_resume`. **Failure
modes**: FM-64, FM-88, FM-12, FM-141, FM-142.

**Refined while planning #20** (measured 2026-10-28 on a prototype that is
not committed: `plate_find.py` copied from `nikon-control@1aad7c9`, which
holds it unchanged, with useq-schema 0.9.2, numpy 2.5.3, pydantic 2.13.5,
pymmcore-plus 0.18.1, Python 3.13):

- **The original tests pass on the copy**, all 16 that do not need
  `nikon-control`'s `plate` and `wells`, also with `-W error::RuntimeWarning`.
  They take 17 s together. One `fit` over the seven `-well` plates takes
  about 2 s on a 96-well survey of 1120 points, and 7.9 s on a 1536-well
  survey of 14 800 points.
- **Units in names.** `PlateFit` has the fields `plate`, `a1_center_xy_um`,
  `rotation_deg`, `score`, `polarity: Literal[1, -1]`, `n_samples`,
  `n_inside` and `notes`, and keeps `usable` and `describe()`. The helpers
  the tests use are public: `plate_pitch_um`, `plate_shape` (rows, columns),
  `well_size_um`, `survey_bounds_um`, `grid_points`, `inside_mask`,
  `lattice_score` and `fit_one`. The search's numbers (spans, step counts,
  the order of the stages) do not change. The geometry may be computed once
  per `fit_one` instead of once per score (about 0.5 s of the 2.9 s is
  useq's validation), if the results stay the same.
- **The survey is walked in snake order.** `grid_points` makes the same
  points from the same seed as `plate_find.py`, row by row from the lowest Y,
  and then reverses every other row. The demo stage moves at its `Velocity`
  property, 10 mm/s by default: 3 mm takes 0.30 s and 30 mm 3.0 s. The
  original raster ends every row with a return across the whole survey, 27
  returns of 117 mm on a 96-well plate. The fit does not depend on the order.
- **A bound on the number of points**, `MAX_SURVEY_POINTS = 25_000` (FM-74,
  FM-32). `survey_points` counts the points in Python integers before it
  makes any, and raises `ValueError` beyond the bound: `the survey would take
  <n> points, more than 25000: give a larger step_um or a smaller
  margin_pitches`. At the default step and margin a plate takes 130 (6-well),
  208, 352, 616, 1120, 3952 and 14 800 (1536-well) points. At a margin of 5
  the 1536-well plate takes 21 328.
- **The extent check is a function of its own.** `survey_extent_note(points_um:
  Sequence[tuple[float, float]], plate: str) -> str | None` is
  `plate_find.py`'s check, and returns its text. `fit_one` puts that text in
  its notes, as before. The plugin calls it twice, and each time a note is a
  `PluginRunError`:
  1. **Before anything moves**, on the planned points inside the soft limits,
     for `params.plate`.
  2. **After the fit**, on the sampled points, for the winner's plate. A
     skipped edge, or a winner larger than the plate surveyed, can leave A1
     unpinned. A fit that may be whole wells off is not usable.

  A survey without margin still placed a 96-well plate within 440 µm while
  the check reported it. Whether A1 is right is exactly what such a survey
  cannot show, so it is refused, not reported.
- **Soft limits are applied before the survey.** When `XYStage.limits_um()`
  is not `None`, a planned point is kept when `low ≤ x ≤ high` on both axes,
  which is the layer's own test (`check_xy_target_um`). The rest are not
  visited, and `assumed` gains `<n> of <N> survey points are outside the
  stage's soft limits and were not sampled`. On the demo and the fake,
  `limits_um()` is `None`.
- **On the Ti2-E as profiled, every plate is refused before it moves.** The
  soft limits span 98 × 58 mm. The extent check needs the wells' span plus
  one pitch: 108 × 72 mm for the 96- and 384-well plates, 114 × 76 mm for the
  24-well plate (6 × 4 wells at a 19 mm pitch). Whether the limits can be
  widened is the owner's call at the stand (#198). At one pitch of margin, a
  96-well survey (117 × 81 mm, ± 1.5 mm of jitter) stays inside the plate's
  SBS footprint of 127.8 × 85.5 mm. A 6-well survey (156 × 117 mm) and any
  larger margin do not.
- **The checkpoint** is `SurveyCheckpoint(centre_um: tuple[float, float],
  total: int, next_index: int, skipped: int, points: tuple[SurveyPoint,
  ...])` (`total` is decided in *Refined while planning #248* below).
  `next_index` counts the planned points handled, sampled or skipped, in the
  list left after the soft limits. The centre is kept because without
  parameters it is the stage's position at the start, and on a resume the
  stage is elsewhere. **It is saved before the first move** (FM-141), then
  every 50 points and at the end: a survey stopped before its 50th point
  would otherwise leave no centre, and the resume would survey around
  wherever the stage stopped (reproduced in the review of #20: 208 points
  from −112 mm to +21 mm in x, `done`, nothing in `assumed`). A resume
  rebuilds the planned list from the parameters and the kept centre. It is
  refused when `next_index` exceeds the list's length, or `skipped +
  len(points) != next_index`, with `run plate-finding without --resume`. A
  pydantic model built from Python objects does not validate a nested
  dataclass instance again: a `SurveyPoint` holding `nan` is accepted, and
  refused only when the JSON is read back. So the loop never builds a
  `SurveyPoint` whose value is not finite. Such a point is a skipped point
  (`the frame's <statistic> is not finite`).
- **A point is where the stage says it was** (FM-142). `move_to_um` returns
  the position reached, and the `SurveyPoint` is built from it, not from the
  target. A stage that stops short of a target without an error (clamped at
  45 mm in the test) gave a survey of the 12-well plate that was `done`,
  scored 0.6, had A1 26 mm (a pitch) off and an empty `assumed`; placed
  where the stage says it was, the survey spans 90 mm and the extent check
  refuses it. A readback that is not finite is a skipped point (`the
  stage's readback is not a finite position`).
- **Bounds the plan left out** (FM-32, from the review of #20). `seed >= 0`;
  a centre coordinate within ±1 000 000 µm (no stage travels a metre: a
  centre that far out is a unit slip); a plate named twice in `plates` is
  refused (`plate-finding fits each plate once`). A survey with fewer than
  2 points inside the soft limits is refused before moving (`only <n> of
  <N> survey points are inside the stage's soft limits`). Limits that cut
  nothing say nothing, and a point exactly on a limit is visited.
- **Skips.** `skipped * 10 > total`, checked at each skip in integers, where
  `total` is the length of the planned list, saves the checkpoint and raises
  `PluginRunError`: `<k> of <N> survey points could not be sampled, the last
  at (<x>, <y>) µm: <Type>: <first line>; check the stage, then run
  plate-finding --resume`. When the survey ends, `assumed` gains `<k> of <N>
  survey points could not be sampled and were skipped` for `k > 0`.
- **The statistic** is `frame_value(frame, statistic) -> float` in the
  algorithm: `np.mean` or `np.std` with `dtype=np.float64`.
- **The autofocus line** is `the autofocus was switched off for the survey;
  engage it again before the scan`, logged as a WARNING when it is switched
  off (since #248 the result's own line is the measured one, below). The
  autofocus is switched off only when `is_engaged()` and at least one point
  is left to visit: a resume that only fits moves nothing. On the fake,
  `disengage()` logs `enableContinuousFocus(False)`.
- **The result.** `PlateFit.to_result(*, runner_up: str | None, margin:
  float | None, notes: Sequence[str], assumed: Sequence[str] = ()) ->
  PlateResult`. `notes` are `decide`'s, which include the winner's own notes
  and the "barely beats" note. The result is built once, never
  `model_copy`'d. `runner_up` and `margin` (the winner's score minus the
  runner-up's) are `None` when one plate was fitted.
- **No move after the survey.** The stage stays at the last point. Nothing
  returns, and the autofocus is never engaged again (FM-88).
- **The demo test** sets the demo stage's `Velocity` to `100000` through
  `microscope.core`. A 12-well `PlateSample` with A1 at (−40 000, 25 000) µm,
  rotated by 1.2°, imaged as 24 × 32 frames at 20 µm per pixel, and surveyed
  from a centre (700, −500) µm off: 208 points in 3.0 s, a fit in 1.5 s, the
  12-well plate identified (score 0.88, runner-up 0.60), and the worst well
  centre 0.23 of a well radius off. At the default velocity the same survey
  takes 350 s. A 96-well survey takes 16 s even at the high velocity (14 ms
  per point), too long for the default suite.

**Refined while planning #248** (2026-10-29; each behaviour below was
reproduced on the merged code with a throwaway test on the fake core, and
the pass rates of the margin on `survey_points` and `survey_extent_note`
over eight seeds):

- **A stage that fails every move ends the survey at the third.** Today
  three failed moves in a row leave a `done` survey with 205 samples, and a
  stage that fails every move ends it only at the 21st of 208 points, when
  `skipped * 10 > total`. On a 96-well survey that is 113 failures, 1.9 h at
  the 60 s move timeout of the shipped profiles. `max_failed_in_row` (default
  3, 1 to 100, as `scan`'s, §8) counts the skipped points in a row of every
  kind: a failed move, a frame whose value is not finite, a readback that is
  not finite. A sampled point resets it, and a resume restarts it at 0 (the
  operator checked the stage). It is checked first at each skip; either
  rule saves the checkpoint (`next_index = i + 1`) and raises
  `PluginRunError`: `<n> survey points in a row could not be sampled, the
  last at (<x>, <y>) µm: <Type>: <first line>; check the stage, then run
  plate-finding --resume`. The text of the rule of a tenth does not change.
- **The checkpoint keeps the survey's size.** `SurveyCheckpoint.total`
  (`int`, `ge=0`, required) is `len(kept)`, the points left inside the soft
  limits. The checkpoint's `next_index` indexes the list `kept`, which is
  rebuilt from the limits each attempt reads, and the runner compares the
  profile's name, not its `[safety]`. Reproduced: stopped at 50 of 154
  points on limits that kept 154, resumed on limits that keep 173: `done`,
  173 samples, every index shifted. A resume is refused when `total`
  differs from this attempt's, before the other two checks: `the checkpoint
  was made for a survey of <a> points inside the soft limits and this one
  has <b>: the stage's soft limits changed; run plate-finding without
  --resume`. A checkpoint without `total` (made before #248) is refused by
  `ctx.checkpoint` as any the model does not accept. The count is not a
  fingerprint: limits that move and keep the count pass it, which takes two
  edits at once and is not guarded.
- **What the result says about the autofocus is measured at the end.** A
  survey that switched the autofocus off, was stopped, and was resumed ended
  `done` with an empty `assumed` (reproduced): the line died with the first
  attempt, and the resume found the autofocus off. Recording the switch-off
  in the checkpoint would still be silent when the operator switched it off,
  and would be stale when the operator engaged it again between attempts.
  So the result says what is true when it is built: when an `Autofocus`
  exists and `is_engaged()` is false, `assumed` gains `the autofocus is off
  after the survey; the scan never switches it on: lock it on the sample
  before the scan`. Nothing is added when it is engaged or the stand has no
  autofocus (the demo and the fake do have one, switched off). The WARNING at
  the switch-off stays and the line in `assumed` made at the switch-off goes:
  one line, not two. The read at the end is made after the fit has passed
  its checks. `MicroscopeHaltedError` and `MotionStoppedError` propagate
  from it (FM-64); another `HardwareError` is a finding and not a lost
  survey: `the autofocus's state could not be read after the survey
  (<Type>: <first line>); check it before the scan`.
- **Unknown soft limits are labelled.** `limits_um()` is `None` on the
  demo, the fake and every stand whose profile has no `xy_soft_limits_um`
  (the Ti2-E's is the only one): `assumed` gains `the stage reports no soft
  limits, so the survey's moves were not checked against any travel`.
- **The order of `assumed`**: the limits line (cut points, or unknown
  limits), the skipped-points line, the autofocus line.
- **`margin_pitches` is a margin on each side, and the check is one pitch in
  all.** `survey_extent_note` asks for the wells' span plus one pitch, which
  is 0.5 of a margin on each side. Measured on the 96-, 12- and 24-well
  plates: with `jitter=0` the check passes from 0.50 and not at 0.48; with
  the default jitter it passes at 0.45 on every seed, and at 0.40 on all
  eight for the 96-well plate and 7 of 8 for the others, because the nudge
  moves the outermost points outwards. The parameter's description says: how
  far past the outer wells the survey reaches on each side, in pitches; a
  survey that spans less than the outer wells plus one pitch is refused,
  because A1 cannot be pinned down: about 0.5 here, a little less with
  jitter. The extent note's own text is a port and does not change.

## 7. Wells and the scan plan (#21)

`smc/plugins/scan_plan/wells.py`, `algorithm.py`, `plugin.py`, entry point
`scan-plan`. A port of `wells.py` and the geometry of `scan.py`, with
their tests, plus clipping to the well.

### 7.1 Wells

```python
def parse_wells(plate: str, text: str) -> tuple[str, ...]: ...
def order_wells(
    plate: str, wells: Iterable[str], *, serpentine: bool = True
) -> tuple[str, ...]: ...
```

The grammar of `wells.parse`: items separated by commas or spaces, `A1`,
`B2-B5` (a run in one row), `A1:D6` (a rectangle, corners in any order),
`C*` (a row), `*3` (a column), `all`; `a01` and `A 1` normalise to `A1`
(`normalise_well`, §3.2, `wells.normalise` ported there).
**Unlike the port**, an item that cannot be read or a well that is not on
the plate raises one `ValueError` listing every such item (the page's
regression "a nonsense range is reported, not silently ignored");
duplicates are removed. `order_wells` gives plate order by rows,
alternate rows reversed when `serpentine`; the result is what the scan
visits and the route follows.

Refined while planning #21: `B2-B5` and `A1:D6` are read alike, as the
rectangle of two corners (the port's behaviour, so `B2-D2` is a run down a
column); `all` is read in any case; a text that selects no well is a
`ValueError` ("no wells selected"). Rows and columns are found in
`plan.all_well_names` (§3.2), so `AA3` on a 1536-well plate is a well and
`C*` is the row whose names start with `C` and continue with a digit.

### 7.2 Grid and clipping

```python
def grid_size(
    fov_um: tuple[float, float],
    well_size_um: tuple[float, float],
    *,
    coverage: float,
    overlap: float,
) -> tuple[int, int]: ...
def plan_fields(
    plate: PlateResult,
    wells: Sequence[str],
    *,
    fov_um: tuple[float, float],
    footprint_of: Callable[[float, float], Sequence[tuple[float, float]]],
    rows: int,
    columns: int,
    overlap: float,
    clip_to_well: bool,
) -> tuple[useq.WellPlatePlan, tuple[PlannedField, ...]]: ...
def estimate_s(
    fields: Sequence[PlannedField], timings: TimingsResult, *, refocuses: int
) -> float: ...
def refocus_count(fields: Sequence[PlannedField]) -> int: ...  # #549
```

- `grid_size` returns `(rows, columns)`, per axis `max(1, ceil(max(0,
  size × coverage − fov) / step) + 1)` with `step = fov × (1 − overlap)`
  (`fields_for_coverage`; rows from the heights).
- `plan_fields` builds `plate.to_plan(selected_wells=..., well_points_plan=
  GridRowsColumns(rows, columns, fov_width, fov_height, overlap=(100 ×
  overlap, 100 × overlap)))` with the wells in the given order and takes
  its `image_positions`. With `clip_to_well`, a field is kept when its
  footprint (`footprint_of(x, y)`, §3.1) intersects the well shape
  (`well_geometry`): for a round well, when the distance from the centre to
  the footprint polygon is below the radius; for a square well, when the
  footprint and the rotated square overlap (separating axes). A field
  that misses the well images only plastic. `index` is renumbered from 0
  in each well; `name` stays useq's.
- Refined while planning #21 (measured, useq 0.9.2): an image position's
  name is `<well>_<index:04d>`, a 1 × 1 grid included (`A1_0000`), so its
  well is the name up to the last `_`; a position whose well is not one of
  `wells`, or whose `x` or `y` is `None`, is a `ValueError` (useq changed,
  not the plate). The corners of a footprint turn one way or the other
  with the camera's mirror, so the round well's inside test accepts both
  orientations. Measured on the Ti2-E's assumed camera (1412 × 1412 at
  0.275 µm, 10 %): 305 of 361 fields of a 96-well well are kept, whether
  the distance is compared with `<` or `≤`; with a frame of 300 × 512 at
  1 µm on a plate turned by 13°, a 25 × 15 grid keeps 299 of 375 fields,
  the same set as a 40 × 40 sampling of each footprint tested with
  `WellGeometry.contains`.
- `estimate_s` sums, over the fields in order, `timings.move_ms(distance
  from the previous field)` (the first from the first field: 0) and
  `snap_ms`, plus `refocuses × refocus_ms` once when `refocus_ms` is known,
  in seconds. *Replaced by #549 (§7.4)*: the argument was `refocus: bool`
  and the term was `refocus_ms` at **every field**. `refocuses` is a count,
  at least 0 (a negative one is a `ValueError`), and `refocus_count(fields)`
  is the number of distinct wells among the fields: the locks the scan makes
  once it has switched the autofocus off at each well's wall (§8, #416).

### 7.3 Plugin

```python
class ScanPlanParams(PluginParams):
    wells: str = Field(description="A1, B2-B5, A1:D6, C*, *3 or all.")
    serpentine: bool = True
    objective: str | None = None
    overlap: float = Field(0.10, ge=0.0, lt=0.9)
    coverage: float = Field(1.0, gt=0.0, le=1.5)
    rows: int | None = Field(None, ge=1, le=100)
    columns: int | None = Field(None, ge=1, le=100)
    clip_to_well: bool = True
    pixel_size_um: float | None = Field(None, gt=0.0, le=100.0)
```

`requires = (Camera,)`, `reads = ("plate",)`, `reads_optional =
("camera-calibration", "timings")`, `provides = "scan-plan"`. `rows` and
`columns` are both given or neither (a model validator); neither means
`grid_size`. Nothing moves, so it runs in a dry run like any other time.
*Added by #637 (§28)*: `fields_from`, a run document holding a `route`, plans
the fields that route chose in place of a grid.

- **The objective**: the parameter, else the turret's current one, else
  `None` (no turret). An objective that is not among `turret.labels()` is
  a `PluginRunError`, and so is one given on a stand without a turret
  (nothing could check it, §8).
- **The matrix**, in this order: (1) `pixel_size_um` given:
  `pixel_matrix`, `matrix_source="parameter"`, `assumed` gaining `pixel
  size given as a parameter; rotation 0 and no mirror assumed`; (2) a
  usable `camera-calibration` whose `objective` equals the plan's and
  whose `image_shape_px` equals `camera.image_shape()`: its matrix,
  `"camera-calibration"` (a calibration of another objective or shape is
  ignored, and `assumed` says why: `camera calibration not used: it is of
  <its objective>, the plan is for <objective>`, or `… it is of a frame of
  <its shape>, the camera gives <shape>`); (3) the stand's configured
  size, when finite and positive (FM-104): for the objective in place, or
  with no turret, `camera.pixel_size_um()`; for another objective,
  `turret.pixel_size_um(objective)`; then `pixel_matrix`, `"profile"`,
  `assumed` gaining `no camera calibration for <objective>: rotation 0 and
  no mirror assumed`. Since #383 (§23), a `calibration` parameter comes
  between (1) and (2), and the line of (2) for another objective names it.
  Refined while planning #21 (FM-103): the turret's size
  is the profile's **at binning 1** (`MMObjectiveTurret.pixel_size_um`),
  while the camera's includes the binning, the magnification factor and
  MMCore's own pixel calibration (m2 §8.10), so the turret's would plan a
  binned camera with fields half their size. Nothing in the `Camera`
  protocol reads the binning, so a plan for an objective that is not in
  place also gains `pixel size of <objective> from the profile, for binning
  1: the camera's binning is not applied`. On the demo (measured) the
  camera reports 1.0 µm with the 10× in place, the profile 0.65, the 40×
  0.1625 and `Objective-2` 0.0; (4) otherwise
  `PluginRunError`: "no pixel size for <objective>: run
  camera-calibration with it in place, or add it to the profile's [camera]
  pixel_size_um" (#21's "refuses to plan without a pixel size").
- `image_shape_px` is `camera.image_shape()`; `fov_um` the footprint's
  extent at the origin. When the camera's rotation makes the
  axis-aligned grid open gaps, `assumed` says so and suggests the overlap
  to use. Refined while planning #21: the angle that matters is `φ`, the
  distance from the calibration's `rotation_deg` to the nearest multiple of
  90° (a camera at 90° or 180° fills its bounding box; the unfolded
  `sin |θ|` warned at 90°); gaps are reported when `sin φ > overlap / 2`,
  and the overlap suggested is `ceil(200 sin φ) / 100`, or, when that is
  0.9 or more, none (the line says to straighten the camera). Measured on a
  square frame: at 10 % overlap the first gap opens at 3.8°, the threshold
  is 2.9°, so the warning comes early, never late. A matrix from the
  profile or a parameter assumes no rotation and never warns.
- `estimate_s` is `estimate_s(...)` when `timings` is usable, with
  `refocus` true when the stand has an `Autofocus`; else `None` (unknown,
  not guessed: the page says "run timing for an estimate"). *Replaced by
  #549 (§7.4)*: with `timings` usable, `estimate_without_autofocus_s` is
  `estimate_s(fields, timings, refocuses=0)` and `estimate_s` is
  `estimate_s(fields, timings, refocuses=refocus_count(fields))` when the
  stand has an `Autofocus`, else the same figure as the first; with no
  usable `timings` both are `None`.

**Tests**: the ported `test_wells.py` and the geometry of `test_scan.py`,
with `test_parse_rejects_and_lists_every_item_it_cannot_read`;
`test_a_96_well_at_40x_keeps_305_of_361_fields` (1412 × 1412 at 0.275 µm,
10 %); `test_clipping_a_square_well_follows_the_plate_rotation`;
`test_wells_are_visited_in_the_given_order_not_raster`;
`test_the_matrix_comes_from_a_calibration_of_the_same_objective_only`;
`test_no_pixel_size_refuses_to_plan`; `test_the_estimate_is_none_without_timings`;
a non-square camera (FM-73). **Failure modes**: FM-73, FM-104, FM-103.

### 7.4 The estimate and the autofocus (#549)

Fixed by `/plan 549` (2026-11-18) from Ti2-E session 5's numbers (F20; see
#198 and #513). It replaces §7.2's `refocus: bool` and §7.3's last bullet, as
marked above.

**What was measured.** Three scans of session 5 ran 2.7 to 3.3 times faster
than the page said. `timing` at the 10× with PFS locked gave
`move_overhead_ms` 133.8, `move_ms_per_mm` 63.3, `snap_ms` 165.7 and
`refocus_ms` 1019.5, and the old `estimate_s` added that last figure at every
field of a stand that has an autofocus:

| Scan | Fields | `autofocus` | Estimate then | Real | Moves and snaps only |
| --- | --- | --- | --- | --- | --- |
| 10×, C3 + C2, coverage 1.0 | 218 | `required` | 310.2 s | 116.3 s | 87.9 s |
| 40×, C3, 5 × 5 | 25 | `off` | 33.4 s | 10.2 s | 7.9 s |
| 10×, C2 + C3, coverage 0.3 | 32 | `off` | 46.2 s | 16.5 s | 13.6 s |

The demo does the same (m5 §17.10.1): 72 fields in two wells, `refocus_ms` 400
assumed, estimated at 42.16 s, 28.8 s of it refocus, and scanned in 18.1 s;
with one lock per well the figure is 14.16 s.

- **D1. A lock is charged once per well, where the scan makes it.** With the
  autofocus used, the scan switches it off before each well's first field and
  the first field engages it again (§8, #416): one `engage()` per well, none
  per field unless a lock is lost. Measured again on 2026-11-18, on the demo
  rig: `test_the_autofocus_is_switched_off_before_each_wells_first_field_and_engaged_there`
  passes with 3 wells of 4 fields and `engage` called 3 times; at the stand, 2
  relocks for 218 fields. `refocus_ms` is the cost of one such lock: `timing`
  switches PFS off and times `engage()`. With one lock per well the
  three scans read 89.9 s (0.77 of the real time), and 0.77 and 0.82 for the
  other two (those two make none). What is left, 18 to 23 % of the real time,
  is not modelled and not guessed (*measured beats assumed*): the result says
  the figure leaves it out (D5), and the issue that finds it opens its own.
- **D2. `autofocus="off"` charges no lock**: `estimate_without_autofocus_s`.
  `required` and `if-engaged` charge the locks of D1, `if-engaged` as if the
  autofocus were on and locked at the start, which the plan cannot know
  (it is the operator's state when `scan` starts).
- **D3. The mode enters at the page, not at `scan-plan`.** The plan is made
  before `scan`'s `autofocus` is chosen and names no mode; a parameter of
  `scan-plan` would be a second place that says what `scan` reads, free to
  disagree with it. The result carries both figures; m5 §17.10.3's `Time`
  line takes the one that the Wells screen's `autofocus` field names, so that
  it changes as the field does, with no new `scan-plan` run.
- **D4. The layer cannot tell an autofocus that refocuses at each field from
  one that holds its lock, so the estimate assumes the second and says so.**
  `Autofocus` has two kinds since #581 (PFS holds focus; DF2 stabilizes one
  shot at a time, `learn_reference` and `stabilize_now`) and no call that says
  which without acting: on DF2 `learn_reference` records a plane and
  `stabilize_now` moves Z, on PFS both are refused before anything is sent.
  The scan uses no one-shot autofocus yet (DF2's `engage()` is refused and
  `is_engaged()` reads its periodic mode, off, so `required` refuses and
  `if-engaged` does not use it). *Revised 2026-12-09 (#583):* the flag that
  tells the kinds apart is `Autofocus.can_engage()` (M4 §11.9): `timing`
  gives `refocus_ms=None` on an autofocus that cannot engage, and the plan
  charges no lock there whatever its timings say (D1), so the Observer 7's
  figure no longer carries the assumed 0.4 s per well that the scan does not
  make. The issue that lets the scan use `stabilize_now` (#559) owns the
  per-field charge, `estimate_s(..., refocuses=len(fields))`: `refocuses` is
  the hook it needs.
- **D5. `assumed`**, after the timings' lines (the page puts the word
  `assumed` and a colon before each), when `estimate_s` is not `None`:
  1. when the stand has an `Autofocus`, `refocus_ms` is known and `refocus_count`
     is not 0: `estimate: the autofocus holds its lock between fields and locks
     again once in each well (<n> locks); one that refocuses at each field would
     take longer`, with `1 lock` for one; 152 characters for `n` up to 9999;
  2. always, one of two texts: when line 1 is written, `estimate: the timed
     moves, locks and snaps; it leaves out each frame's write, a lock lost in
     a well, a channel change, the cells, the report and the export` (155
     characters); otherwise `estimate: the timed moves and snaps; it leaves
     out each frame's write, a channel change, the cells, the report and the
     export` (125 characters).
  Each is at most `ASSUMED_LINE_CHARS` (160) so that the page shows it whole
  (FM-205).
- **D6. An older document.** A `scan-plan` record written before #549 has
  `estimate_without_autofocus_s` `None` and an `estimate_s` that charged a lock
  at every field. It loads as it is; the page reads it as before (one figure, no
  words about the autofocus), and running `scan-plan` again replaces it.
- **Not here**: the cells' focus (`cell_focus`, §21.6), a channel change, and the
  frame's write are not charged; the 0.77 of D1; a `scan-plan` parameter for
  the mode (D3).

**Tests**: `test_a_lock_is_charged_once_per_well_and_none_with_the_autofocus_off`
(session 5's timings, two wells of two fields: 1.6972 s with none, 3.7362 s
with two locks, against 5.7752 s that the old model gave); the plugin's two
figures on the demo; the two `assumed` lines and their bounds; the page's three
`Time` texts. **Failure modes**: FM-170, FM-205, FM-139, FM-125, FM-107, and a
new entry (a duration charged per unit where the scan pays it per group).

## 8. The scan (#213)

`smc/plugins/scan/plugin.py`, entry point `scan`. A port of
`scan.run_iter`, redesigned around the layer.

```python
class ScanParams(PluginParams):
    autofocus: Literal["if-engaged", "required", "off"] = "if-engaged"
    max_failed_in_row: int = Field(3, ge=1, le=100)
    max_unlocked_in_row: int = Field(5, ge=1, le=1000)
    landing_tolerance: float = Field(0.05, gt=0.0, le=0.5)  # #228, below
```

```python
class ScanCheckpoint(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    token: str
    wells_done: tuple[str, ...]
    frames: tuple[ScanFrame, ...]
    failed: tuple[FailedField, ...]
```

`requires = (XYStage, Camera)`, `reads = ("scan-plan",)`, `provides =
"scan"`. Optional capabilities through `microscope.get`: `ZStage` (read
only), `Autofocus`, `ObjectiveTurret`.

**Before anything moves**, in this order (FM-30):

1. **The objective** (#14's turret): when the plan names one and the stand
   has a turret, `turret.current()` must equal it, else `PluginRunError`:
   "the objective in place is '<current>'; the scan was planned for
   '<planned>'. Turn the turret to '<planned>' (smc never turns it during a
   scan), or run scan-plan again with objective=<current>". No turret:
   `assumed` gains `the objective was not checked: the stand has no
   turret`.
2. **The camera**: `camera.image_shape()` equals the plan's (a binning
   change), else `PluginRunError`. `camera.pixel_size_um()` is noted as
   `p0`.
3. **The autofocus**: `required` with no autofocus or one not engaged:
   `PluginRunError` ("engage PFS on the stand before the scan").
   `if-engaged`: used when it is engaged now. `off`: never used, and refused
   when it is on (§5.7 D2).
4. **The disk**: `shutil.disk_usage(run_dir).free` must exceed 1.1 × the
   fields left × `H × W × itemsize` of a frame (about 4 MB at 1412²,
   1.2 GB per 96-well well), else `PluginRunError` naming both numbers.

**Per well**, before its first field **and after its last** (FM-130): the
objective (when checked) and the pixel size are read again; a change of
objective, or a pixel size more than 1 % from `p0` (the magnifier lever,
FM-103), is a `PluginRunError`, the checkpoint keeping the wells done. A
well is marked done only when the stand was the same at both ends, so a
change in the middle of a well leaves that well out of the checkpoint.

**Per field**: `ctx.raise_if_stopped()`; `readback = xy.move_to_um(x, y)`;
a readback farther from the target than `landing_tolerance` of the plan's
smaller field side is a failed field, and nothing else is read or moved for
it (#228, below);
when the autofocus is used, not `is_locked()`, and either still engaged (a
lost lock) or switched off by the scan's own failed `engage()` (FM-129), one
`engage()` (the profile's lock timeout; it drives Z, which is what PFS is
for, as `nikon-control` engaged on every field); `focus` is `locked` or
`unlocked`, and `max_unlocked_in_row` unlocked fields in a row are a
`PluginRunError` (a lost lock over hundreds of frames must not read as a
scan); `z_um` from `ZStage.position_um()`, `pfs_offset` from
`offset_native()` when used; `frame = camera.snap()`; the frame is written
with `write_atomically` as a TIFF in its own dtype, as `smc snap` writes
it (`tifffile` into a `BytesIO`, with the `ScanFrame` as JSON metadata),
to `scan/<token>/<well>/<name>.tif`; *added by #447 (§25)*: `ctx.show_frame(
pixels, xy_um=<the readback>, label="<name>")`; `ctx.progress(done, total,
"<name>")`.

**Errors on a field**: `MicroscopeHaltedError` and `MotionStoppedError`
pass first (FM-64); any other `HardwareError`, `SafetyRefusedError`
included, records a `FailedField` (one line, `<Type>: <message>`) and goes
on; `max_failed_in_row` failures in a row are a `PluginRunError`. An
`OSError` writing a frame is not a field's fault (a full disk, a lost
share, a file held open): it ends the scan as a `PluginRunError` that names
the frame's file and says what to do, never as an unexpected `OSError`
(#228, below). A scan that ends with no frame because every field failed is
a `PluginRunError` too (#228).

**Checkpoint** after each well (`ctx.save_checkpoint`); a resume skips
`wells_done`, keeps the token and the frames. **Dry run**: no frame is
taken and nothing is written; the moves go through the layer's dry run,
and the result has no frames and `assumed` gaining `dry run: <n> fields
walked, no frame taken`.

The scan never moves Z, never turns the turret, never engages an
autofocus the operator left off, and returns to no start position.
*Amended by #341*: with `cell_focus` other than `"off"` (default `"off"`),
the scan moves Z in its focus on the cells, and switches off and engages
again the autofocus it uses, as §21.6 fixes.

**Refined while planning #213** (measured on the demo, 2026-10-28):

- **The plan's pixel size against the camera's**, before anything moves,
  after check 2 (FM-103). `p0` must be finite and positive to compare; when
  it is not, neither this check nor the per-well one runs, and `assumed`
  gains `the camera reports no pixel size: the plan's size and a change
  during the scan were not checked`. By `matrix_source`: `profile`, more
  than 1 % apart is a `PluginRunError` (the plan was made for an objective
  that was not in place, at binning 1, §7.3, or the binning or the
  magnification lever changed since); `camera-calibration`, more than 10 %
  apart (a calibration differs from the camera's report by its own
  correction, which camera-calibration warns about at 2 %; binning is 2×,
  the lever 1.5×); `parameter`, not compared, and `assumed` gains `the
  plan's pixel size was given as a parameter: not compared with the
  camera's`. Each refusal names both sizes and says to run scan-plan
  (and, for a calibration, camera-calibration) again with the stand as it
  is now.
- **The autofocus is used only when it is engaged and locked** before
  anything moves (#205: engaging drives Z to the stored offset's plane, so
  only a lock on this sample proves the offset is the operator's for it).
  `required` refuses an autofocus that is missing, off or not locked;
  `if-engaged` refuses one that is on and not locked ("lock it on the
  sample, or switch it off and run with autofocus=off"); `off` reads
  only whether it is on, and refuses it on (§5.7 D2). A failed `engage()` (one that returns False, or raises)
  leaves it off (the protocol); the next unlocked field engages it again,
  which is the scan's own state, not one the operator left. An autofocus the
  operator switches off during the scan is not engaged again (FM-129; its
  fields are `unlocked`). The scan adds no Z guard of its own around
  `engage()`: safety guards live in the layer, and that guard is #205's.
- **Paths are checked before anything moves.** Every frame's path is the
  text `scan/<token>/<well>/<name>.tif`; `well` and `name` must match
  `[A-Za-z0-9_-]+` and be no Windows device name, no two fields may share a
  path (compared without case), and each text goes
  through `resolve_in_run`; a failure is a `PluginRunError` (#228 adds the
  rules for names and the length). The
  checkpoint's `token` is constrained to `^[0-9a-f]{12}$` (`new_token()`),
  so a run document from elsewhere cannot point a write outside the run
  folder: `ctx.checkpoint` then raises `ResumeError`.
- **A resume** is a `PluginRunError` when `wells_done` names a well the
  plan does not hold, or a frame of the checkpoint has no file (a folder
  cleaned between attempts). A well partly done when the scan stopped is
  scanned again whole, its files rewritten.
- **The disk**: the itemsize is `camera.bit_depth()`'s, 1 byte up to 8
  bits, 2 up to 16, else 4 (the frame is not snapped to learn it); the
  need is `ceil(1.1 × fields left × H × W × itemsize)` and `free` must
  exceed it.
- **Per well**, `camera.image_shape()` is read with the objective and the
  pixel size. **Per field**, a frame whose shape is not the plan's ends
  the scan with a `PluginRunError` and is not written: every later frame
  would be wrong too.
- **Counts in a row** span wells and restart at 0 on a resume.
  `max_failed_in_row` counts failed fields, reset by a frame written;
  `max_unlocked_in_row` counts unlocked fields, reset by a locked one, and
  the field that reaches it raises before its snap. Reads per well that
  fail (`HardwareError`) are not a field's: they end the scan.
- **A move that timed out** on a stand that refuses `stop()` (m2 §11) is a
  failed field. The stage may still be running to its target; the layer's
  motion guard refuses the next moves while it is (`MotionInProgressError`,
  a failed field too), so such a stage fails the scan through
  `max_failed_in_row`. The scan never waits a motion out.
- **The dry run** runs the checks before anything moves, the disk's
  included, and walks the moves; it never snaps (`SampleCamera` ignores the
  dry run, measured) and never calls `engage()`. The demo's dry-run move
  returns its target and leaves the stage where it is (measured).
- A frame's TIFF carries `ScanFrame.model_dump(mode="json")` as
  `tifffile`'s JSON metadata, written into a `BytesIO` (measured with
  tifffile 2024.1.30 on Python 3.10 and 2026.9.20 on 3.13). `assumed`
  gains one line when the autofocus was engaged again (#228: it counts
  attempts and locks).

**Refined while planning #228** (measured on the demo, 2026-10-30, Python
3.13; the leftovers of #213, items numbered as in #228):

- **A scan with no frame is not `done`** (item 1). Reproduced: all 12
  fields of the demo plan failing with `max_failed_in_row=100` gave `done`,
  0 frames, 12 failed fields, and `cells` refuses such a scan. After the
  last well's checkpoint, when `failed` is not empty, no field of this
  attempt ended without an error and the checkpoint held no frame, the scan
  raises `PluginRunError`: `every field failed (<n>), the first <name>:
  <error>: check the stage and the camera, then run scan again without
  --resume (a resume skips the wells already walked)`. The checkpoint
  keeps every well, so a resume meets the same refusal: the message says
  so. A scan with one frame, from this attempt or from the checkpoint,
  stays `done` with its failures listed (the failures in a row are
  `max_failed_in_row`'s). A dry run is held to the same rule, its walked
  moves being the fields.
- **The readback is compared with the target** (item 2). The frame records
  the readback and `cells` maps from it, so a short landing does not
  misplace a cell: it leaves a gap in the coverage, or repeats a place.
  `landing_tolerance` is a fraction of the smaller side of the plan's
  `fov_um`, default 0.05, `0 < x <= 0.5`. Measured: the demo's readback is
  within 0.015 µm of the target on all 12 fields, and `fov_um` is (128, 96),
  so the default is 4.8 µm there. At the default overlap of 10 %, two
  neighbours that each land the tolerance away from each other, along their
  step, just keep touching: a landing within the tolerance leaves no gap on
  an axis-aligned grid. The distance is the `math.hypot` of the two axes
  and the test is `not distance <= tolerance`, so a readback that is not a
  number fails the field (FM-104). A field off target is a **failed field**:
  recorded with its target, error `StageOffTarget: the readback is <d> µm
  from the target, more than <t> µm (target (<x>, <y>), readback (<x>,
  <y>))`, one decimal each, counted by `max_failed_in_row`, and **nothing
  else is read or moved for it**: no autofocus call (an `engage()` drives
  Z), no snap. No retry and no wait (§8 above, m2 §11). Not checked in a dry
  run: the layer's dry-run readback is the target (measured), so nothing is
  measured. A plan whose smaller side of `fov_um` is not above 0 (an edited
  run document) is refused before anything moves: `the plan's field of view
  <fov> µm is not positive: run scan-plan again with the stand as it is now`.
- **A frame that cannot be written** (items 3 and 7).
  `write_atomically` raises `AtomicWriteError` for every `OSError`; it
  keeps the cause, and `kept` when only the rename failed. The scan turns
  it into a `PluginRunError`, raised outside the handler (FM-98). When
  `kept` is set and the cause is a `PermissionError` (Windows refuses to
  replace a file another program holds open, as a viewer on a well that a
  `--resume` rewrites): `the frame <file> cannot be replaced: another
  program holds it open (a viewer, a backup or antivirus agent): close it,
  then run scan --resume`. Any other: `the frame <file> could not be
  written (<strerror>): free some space if the disk is full, or check the
  network share, then run scan --resume`. `<file>` is the run-relative text,
  `scan/<token>/A1/A1_0001.tif`. The checkpoint keeps the wells done; the
  well in progress is scanned again whole. The retry of `write_atomically`
  stays 5 × 0.05 s: a viewer holds the file until it is closed, so a longer
  wait only delays the message, and the scan has no `time.sleep` of its own.
  The files are not tested for "held open" before the scan: opening a file
  does not show the condition that blocks its replacement, and the
  condition cannot be produced here. The absolute path of each frame is the
  one `_paths` resolved before anything moved, and the write does not
  resolve again, so no `OSError` of `resolve` becomes a `ValueError` at a
  field (measured: 24 `resolve_in_run` calls for 12 fields, 12 after). A
  `ValueError` whose cause is an `OSError`, from `resolve_in_run` in
  `_paths` (a share that drops during the check), is `_unreadable` there
  too, as in `_is_file_in_run` (FM-116).
- **MAX_PATH** (item 4). On Windows only (`os.name == "nt"`), before
  anything moves, the longest path the scan writes must be shorter than 260
  characters (MAX_PATH counts the terminating NUL). That path is the
  temporary file of `write_atomically`, `.<name>.<8 hex>.smc-tmp` beside the
  frame, 18 characters longer than the frame's own name (measured): its
  folder is then at least 24 characters under the 248 a directory may
  have, so one check covers both. `smc.run.files.temporary_path(path)` makes
  that name for `write_atomically` and for this check, so the two cannot
  differ. Refusal: `a frame's path would reach <n> characters while it is
  written, and Windows takes 259 at most unless long paths are enabled (not
  assumed): move the run document to a shorter folder, then run scan
  again`. Whether long paths are enabled is not read: the registry key does
  not say whether this Python honours it, and unknown beats guessed. A PC
  that has them enabled is refused too, and the fix costs a folder move.
- **Names** (item 8). `frame_path` refuses the Windows device names `CON`,
  `PRN`, `AUX`, `NUL`, `COM0`..`COM9`, `LPT0`..`LPT9`, in any case, for the
  well and for the field name alike (a part has no dot, so `NUL.tif` is the
  same device). The list is its own: `PurePath.is_reserved` is deprecated
  in 3.13 and removed in 3.15 (#203 holds the same rule for
  `resolve_in_run`; this one is the scan's own parts and stays). Two
  fields collide when their well and name agree after `str.casefold`:
  NTFS and the default APFS do not tell `A1_0001` from `a1_0001`. Measured
  on an APFS volume: a plan with `A1_0000` and `a1_0000` in one well was
  `done` with 12 frames in the result and 11 files on disk. The refusal
  names both frames' paths.
- **The autofocus flag** (item 6, FM-129). The scan's own failed `engage()`
  switches the autofocus off, and the flag that lets the next field engage
  it again (`off_by_the_scan`) was set after the call returned, so an
  `engage()` that raised left it unset (measured: one `engage()` call, then
  the scan ended with "lock it on the sample" for a switch-off nobody made).
  The flag is set before the call and is `not locked` after it. A second
  hole, found while planning: the flag also outlived a lock someone else
  took (measured: the scan's engage fails at field 2, the operator locks
  PFS by hand and switches it off again, and the scan engaged it a second
  time). The flag is cleared whenever a field reads the autofocus locked.
- **The `assumed` line** (item 9): `the autofocus was engaged again on <a>
  fields and locked on <l> of them`, when `a > 0`; an attempt is an
  `engage()` call started, one that raised included.
- **Closed, with a reason.** Item 5: `ScanResult.assumed` does not carry the
  plan's lines: the report gathers the `assumed` of `scan-plan`, `scan`,
  `cells`, `density` and `route`, each with its stage's name, so a copy
  would list the plan's lines twice, and `cells` needs none of them. Item
  10: the start check of a well stays after the end check of the one
  before. Skipping it saves three reads per well; the checkpoint write
  between the two is time in which a lever can move, and nothing measured
  what the reads cost on the Ti2-E.

**Tests of #228** (names in the plan on the issue; demo with `SampleCamera`,
the stage wrapper gaining a landing error by move number): every decision
above has one, and each is checked from both sides of its bound (a landing
of 4.0 µm passes and 6.0 µm fails a tolerance of 4.8 µm, on the x axis and
on the smaller side of a non-square frame, FM-73). **Failure modes**: FM-24,
FM-30, FM-38, FM-64, FM-88, FM-98, FM-104, FM-116, FM-129, FM-130.

**Tests** (demo with `SampleCamera` unless said): `test_a_scan_writes_one_tiff_per_field_and_records_the_readback`;
`test_the_wrong_objective_is_refused_before_anything_moves` (fake turret,
empty move log); `test_a_turret_turned_mid_scan_stops_at_the_next_well`;
`test_a_changed_pixel_size_stops_the_scan`; `test_one_failed_field_is_recorded_and_skipped`;
`test_three_failed_fields_in_a_row_fail_the_scan_with_the_checkpoint_kept`;
`test_a_halt_is_not_a_failed_field` (FM-64);
`test_a_stopped_scan_resumes_with_the_same_token`;
`test_an_unlocked_autofocus_is_engaged_once_per_field` (fake);
`test_too_little_disk_is_refused_before_moving` (patched `disk_usage`);
`test_a_dry_run_scan_writes_nothing`. **Failure modes**: FM-14, FM-12,
FM-64, FM-88, FM-30, FM-38, FM-24, FM-103, FM-111.

**Refined while planning #430** (measured on the demo, 2026-11-11, Python
3.13, useq-schema 0.9.2, tifffile 2026.9.20, pydantic 2.13.5; the owner asked
for a plate scanned at 10× and 40× "saving the images with the position of each
image on the well"). A frame's record placed it on the stage; the well's centre
was in another stage's record (`plate`, through `scan-plan`), so a TIFF read
alone, or a run folder copied without thinking of the plan, could not say where
in its well a frame lay. Measured: on the demo's seeded 96-well plate, with a
1 × 1 grid, the three fields lie at the three wells' centres and `readback −
well_geometry(plan.plate_plan, well).center_um` is `(0.0, 0.0)` for A1 (0, 0),
A2 (9 000, 0) and B2 (9 000, −9 000) µm; with 2 × 2 fields it is `(±57.585,
±43.2)`; and `ScanFrame` today refuses a key it does not know, so a frame that
carries the new keys is not readable by an smc without them (FM-107). A
prototype of the model (two optional floats, `cell_focus`'s wrap serializer
extended, a validator that refuses one key without the other) dumps a frame
without them exactly as today, reads its own dump back equal, and puts the keys
in the TIFF's JSON as written. The report's two ways to place a footprint,
`footprint(x, y) − centre` and `footprint(x − cx, y − cy)`, differ by at most
3.6e-12 µm on 20 000 random frames up to ±50 mm from the origin, and print the
same number at 0.1 µm for all 160 000 corners.

- **The record.** `ScanFrame` gains, last and after `cell_focus`, `well_dx_um:
  float | None = None` and `well_dy_um: float | None = None`: the frame's
  centre minus the well's centre, **in stage axes and µm**, taken from the
  readback (`x_um`, `y_um`), not the target: a frame that landed 3 µm right of
  its field reads 3 µm more. `(0, 0)` is the well's centre; a positive `dx` is
  the stage's +X side of it. They are **not turned into the plate's axes**: on
  a plate turned by θ a frame one pitch along a row of wells reads `(p cos θ,
  p sin θ)`, which is what the stage did; `WellGeometry.to_plate_frame` makes
  the other reading from them. `None` means *not recorded* (a scan written
  before #430), never zero. The two go together: a validator refuses one
  without the other, and both are finite like every float of a slot value
  (FM-32, FM-104).
- **In the TIFF and the document.** `encode_frame` already writes
  `ScanFrame.model_dump(mode="json")`, so the keys are in each TIFF's JSON with
  no code of their own. As for `cell_focus`, a missing value is **left out of
  the dump**: a frame without them is written exactly as before, so a scan of an
  older smc reads and writes back unchanged, and `SCHEMA_VERSION` stays 1. A
  frame *with* them is refused by an older smc (it refuses a key it does not
  know rather than drop it, FM-107): upgrade the smc that reads it.
- **The well's centre** is `well_geometry(plan.plate_plan, well).center_um` of
  the plan the fields came from: the call `plan_fields`' clipping made (§7.2),
  in the frame of the plan's objective (§18.3, the translation of a plate moved
  between objectives included). It is **computed once per scanned well before
  anything moves** and not re-derived: the scan does no pitch or rotation
  arithmetic of its own. A well that has fields in the plan and that its plate
  does not hold is refused with nothing moved, after the path check (an edited
  run document: measured, today's scan photographs a field of a listed well
  `Z9` that no plate holds, and the report then fails on it):
  `the plan has fields in well '<w>', which its plate does not hold: run
  scan-plan again with the stand as it is now`. A well with no field needs no
  centre and is not looked up. The offsets are made from the
  readback at the field, after the move and the landing check, in the same
  statement that builds the frame's record; a failed field has no frame, so no
  offset (`FailedField` keeps the target), and a dry run takes no frame.
- **`assumed` says what the offsets rest on**, when frames are written (never
  in a dry run), after every line the scan already writes, from the plan alone
  (the scan reads `scan-plan` and no other record):
  - `objective_shift_um is None` (an older plan, an objective in use that is not
    known, or a plate that records no objective or whose offset to this
    objective was not measured, §18.2 rules 2 to 4): `the frames' offsets from
    their well's centre (well_dx_um, well_dy_um) are against the plate as the
    plan holds it, registered with <plate_objective, or "an unknown objective">
    and not moved to the frame of <objective, or "the objective in use">: they
    carry any difference between the two (scan-plan's assumed says why)`.
  - a shift that is not `(0.0, 0.0)` (the plate was translated, §18.2 rule 5):
    `the frames' offsets from their well's centre (well_dx_um, well_dy_um) are
    against the plate moved from <plate_objective, or "an unknown objective">'s
    frame to <objective>'s by (<sx>, <sy>) µm, the profile's offsets between
    objectives`, the shift to one decimal.
  - `(0.0, 0.0)`, which is every plate registered with the objective in use, and
    every stand with no turret: no line.
  - frames kept from a checkpoint that an older smc wrote carry no offsets, and
    **the scan does not fill them in**: the TIFFs hold what was written, and a
    record that disagreed with its file would be worse than a gap. When `n > 0`
    of the `m` frames kept lack them: `<n> of the <m> frames kept from the
    checkpoint were written before a frame's offset from its well's centre was
    recorded: they carry no well_dx_um or well_dy_um`.

  The plate's own method (a seed, a lattice fit) is **not** said here: the plan
  does not carry it, the scan reads `scan-plan` only, and it is the plate
  record's to say (m5 §15 D6 draws it on the map). What the owner's request
  called a plate that was estimated or translated is what the plan knows: the
  shift above.
- **The report draws from them** (§13): a frame's footprint is drawn at
  `(well_dx_um, well_dy_um)` of the well's centre when the frame has them, and
  at the readback minus the well's centre when it has not (a scan of an older
  smc), the same page to the digits it prints. It does not compare the record
  with the plan's plate: a plan run again makes the scan stale, and the runner
  refuses a stale read, as it does for `x_um` (FM-111).
- **Not here.** `cells`, `density`, `route` and `nis-export` read stage
  coordinates, which they need, and stay as they are. The `scripts/dev` tools of
  #343 compute the offset from the plate record today and read the keys where
  they exist in their own change. The offsets are not filled into a scan that
  has none (a rewrite of its TIFFs), and the well's centre is not recorded
  beside them (it is in the plan).

**Tests of #430** (names in the plan on the issue): the offset of a frame
planned at a well's centre is `(0, 0)` and that of a frame that landed off is
the readback's, each on a well whose centre is not the origin (A2, B2: a scan
that forgot to subtract the centre reads `(9 000, …)`), on a non-square frame
and on a plate turned by 13°, where the stage's axes and the plate's differ
(FM-73); the keys are in the result and in each TIFF's JSON and agree; a record
without them loads and is written back without them; one key without the other
is refused; each `assumed` case, from both sides, and no line for the
objective in use; a resume across the older smc; the report's page the same with
and without the keys, and a frame whose offsets say otherwise drawn where they
say (it draws from the record). **Failure modes**: FM-32, FM-73, FM-104,
FM-107, FM-111, FM-124.

**Refined while planning #416** (PFS across a well's wall; merging this
decides it; measured on the Ti2-E fake, `main` 8549b4f, 2026-11-11). F11
(Ti2-E session 3, m2 §12.11.1): at the 40×, the plane the offset's floor
names lay 46.9 µm below the focus in C4 and at least 56.8 µm above it in
C3, while the two foci by eye lie 11.7 µm apart: relative to the focus, one
offset's plane moved by at least 104 µm between two wells. The scan moved
from well to well with PFS locked and engaged again only when a field read
unlocked, so PFS locked and following its reference over a wall was outside
every guard (m2 §12.2 D2, *Not chosen*: no watchdog between actions).
Measured: PFS locked, an XY move of one pitch with the plane 60 µm toward
the sample leaves PFS locked and Z +60 µm, with no word. With PFS switched
off before the move and `engage()` at the operator's offset (a seen offset)
after it, a plane at +40 µm or −45 µm locks under D2's band (`E` = 50 µm),
and one at +60 µm or −60 µm trips `AutofocusExcursionError`, switches it
off and forgets the offset, so the next `engage()` is refused. Z does not
move while PFS is switched off (0.00 µm on the fake; §12.11.1 on the
stand).

- **PFS never crosses a well's wall locked.** When the scan uses the
  autofocus (on and locked at the start, above), before the first field of
  every well, after the well's start check (FM-130) and not in a dry run,
  the scan reads `is_engaged()`; on, it calls `disengage()` and reads
  `is_engaged()` again. The move to the well is then made with PFS off and
  Z where PFS held it at the last field. The well's first field reads it
  unlocked and engages it again as the scan's own switch-off
  (`off_by_the_scan`, FM-129): one `engage()` at the operator's offset,
  under D2's band around where Z started, `z_start ± E`, which is where PFS
  held Z in the well before.
  - **The first well of an attempt too**: nothing tells in which well the
    operator locked, and a relock where they locked moved Z by −0.04 µm
    (m2 §12.11.1).
  - **At every objective and on every stand**, a rule of the scan with no
    parameter: it costs one engage per well (the Ti2-E's `settle_s` is
    1 s). Whether a plane moves between wells at the 10× is not known
    (m2 §12.11.3's probe has not run); a trip there says that the frames
    would have been far from the focus.
  - **An autofocus that is off at a wall stays as it is**: the operator's
    switch-off is not undone (FM-129), and the scan's own failed engage and
    a focus step's switch-off (§21.6) are already the scan's to engage
    again. Nothing is counted for that well.
  - **Not in a dry run**: `disengage()` acts in a dry run (m2 §3.2), and a
    dry run never calls `engage()`.
  - **A switch-off that cannot be made or read back ends the scan** before
    anything moves to the well, since PFS may still be on (unknown counts
    as on, FM-19): a `HardwareError` from any of the three calls is a
    `PluginRunError`, raised outside the handler (FM-98): `the autofocus
    could not be switched off before well <w> (<Type>: <message>): nothing
    moved to it, and PFS may still be on: switch it off at the stand, then
    run scan --resume`; `is_engaged()` still `True` after `disengage()`:
    `the autofocus still reads on after it was switched off before well
    <w>: nothing moved to it: switch it off at the stand, then run scan
    --resume`. `MicroscopeHaltedError` and `MotionStoppedError` pass first
    (FM-64). The checkpoint keeps the wells done.
- **A trip ends the scan.** An `AutofocusExcursionError` from a field's
  `engage()` (a wall's, a lost lock's, or the one after a focus step) is no
  longer a failed field: the layer switched the autofocus off and forgot
  its offset (m2 §12.2 D2), so every later engage would be refused and the
  scan could only fail `max_failed_in_row` fields with no frame and a
  message that blames the stage. It is a `PluginRunError`, raised outside
  the handler (FM-98): `the autofocus moved Z out of its bound while it
  locked at <field> (well <w>): <the layer's message, one line>; the
  checkpoint keeps <n> wells. Its offset names another plane here than
  where it held (m2 §12.11): with PFS off, focus on the sample in well <w>
  by eye and lock it from below (m2 §12.10), then run scan --resume (the
  well is scanned again whole)`. The engage after the last field (§21.6)
  keeps its rule: said, not a failure.
- **Counted apart.** An engage counts as a wall's when it is the first
  attempt after the scan switched the autofocus off at that well's wall (a
  field off target leaves it to the next field); a field that reads locked
  first ends the count's claim. §8's line keeps the engages after a lost
  lock and after the scan's own failed engage; the engages after a focus
  step stay the focus's (FM-165). `assumed` gains, after §8's line, when
  the scan switched the autofocus off at a wall at least once: `the
  autofocus was switched off before the first field of <w> wells, so that
  no lock crossed a well's wall, and engaged again after it on <a> fields,
  locked on <l> of them`.
- **The resume refusal** above names the new cause: `the scan being resumed
  used the autofocus, which is not locked now (the scan switches it off
  between wells, and a stop during the focus on the cells leaves it off):
  lock it on the sample, then run scan --resume`.
- **The 40× with this** (replaces m2 §12.11.3 step 3's "one well per run"
  for the scan): lock PFS from below in the first well (m2 §12.10 D7), then
  scan the wells in one run. A trip ends the scan at the well whose plane
  moved; that well is imaged once the operator has locked in it from below
  by hand and run `scan --resume`. Each well's relock is bounded by `E`: at
  50 µm, F11's jump would be read at about 57 µm, as it was in F11. The
  stand's copy may set `max_engage_excursion_um` lower for a 40× scan, as
  m2 §12.11.3 step 2 did, wide enough for a plate's change of height
  between wells (C3's and C4's foci by eye 11.7 µm apart), and back to 50
  before a 10× scan: the owner's call at the stand.
- **Not chosen**:
  - *Lowering Z before the move* (#416's first example). D2's band is
    centred on where Z starts: lowered by 200 µm, the way back up to the
    focus lies outside it, and every well would trip. With PFS off Z does
    not move, and the bottom's height changes by about 12 µm between two
    wells (the foci by eye), not 200.
  - *A first lock from the floor in each well*. Its premise is a focus by
    eye at that place (m2 §12.10 D5), which a scan has not; in F11's C3 the
    floor's plane lay above the focus, where a first lock trips. The
    operator's first lock by hand stays the way into a well where the
    relock tripped.
  - *A bound per objective* (`E` per objective, m2 §12.11 D8's *Not
    chosen*). One `E` bounds every engage, and the stand's copy can be set
    for a session; a key per objective waits for numbers: each frame records
    its Z and focus, so the scan's run document says how far a well's lock
    lies from the last well's at each objective.
  - *Refusing runs of several wells at an objective the profile names*.
    Each well's relock is bounded like any engage, and the trip stops the
    scan at the first well whose plane moved; a refusal would make every
    well a run of its own at the 40× for good.
  - *Keeping the lock across walls under a watchdog*: m2 §12.2 D2's *Not
    chosen* (a thread of its own, M5).
- **Not here**: `goto-well` and the page's stage moves carry a lock over a
  wall the same way (#454). *Settled by #454*: `goto-well` switches it off
  before every move (§5.6), the page's jog before one that leaves a well
  (m5 §6.6). NIS-Elements' own acquisition from
  `nis-export`'s positions engages PFS at each position's offset, outside
  smc.

**Tests of #416** (names in the plan on the issue; the demo rig with the
recording `_Autofocus` fake, three wells of four fields): the switch-off
before each well's first field and its engage there, counted apart, and the
first well's too; an operator's switch-off at a wall not undone; a focus
step's switch-off not counted; nothing in a dry run; a switch-off that
raises, a state read that raises, and one that still reads on, each ending
the scan with nothing moved to the well; a trip at a well's first field
and one after a lost lock ending the scan with the checkpoint kept and no
later engage; the resume refusal's text. **Failure modes**: FM-19, FM-64,
FM-98, FM-129, FM-130, FM-165, FM-215.

## 9. Cells (#23)

`smc/plugins/cells/overlap.py`, `detector.py`, `algorithm.py`,
`plugin.py`, entry point `cells`. The detector is a port of `detector.py`
and the in-frame suppression a port of `overlap.py`; the de-duplication
across fields is new.

**Amended by [inference.md](inference.md) (#684, ADR-0011)**: `detector.py`
moves to the package `smc.inference` (§9.1's names, unchanged, in its
modules), and `cells` takes a model by name from a card, records its
identity and where it ran, and checkpoints that identity (§9.3's step 2,
checkpoint and result). Where the two documents differ, inference.md holds.

### 9.0 What was measured (2026-10-27, planning #23)

On `local/models/cell_classes_model-cat-v2.pth` with torch 2.13 and
torchvision 0.28 (Python 3.13, Apple M5 Pro, CPU), and on
`smc.testing.synthetic` (scripts in the design session's scratchpad):

- The checkpoint's `classes` is a `list`; `roi_heads.box_predictor.cls_score.weight`
  has 4 rows; `load_state_dict(strict=True)` matches every key. Building
  and loading take 0.22 s, the SHA-256 of the 166 MB file 0.06 s, one
  1412² noise frame 0.32 s after a first call of 0.49 s; noise and a
  constant frame give no detection. The output is `boxes` `float32`
  `(n, 4)`, `labels` `int64`, `scores`. The machine has MPS, no CUDA.
- `torch.load(weights_only=True)` of a file that is not a checkpoint
  raises `_pickle.UnpicklingError`; `load_state_dict(strict=True)` of a
  partial state raises `RuntimeError`. A checkpoint of a few tensors
  (14 KB) is enough to test every refusal that precedes the build.
- `import torch` with `sys.modules["torch"] = None` raises
  `ModuleNotFoundError`, a subclass of `ImportError`.
- `tifffile.TiffFileError` derives from `ValueError`.
- **mypy**: a module that imports torch and torchvision inside a function
  passes `mypy --strict` with and without torch installed under an
  override `module = ["torch", "torch.*", "torchvision", "torchvision.*"]`,
  `ignore_missing_imports = true`, `follow_imports = "skip"`. Without it,
  mypy fails both ways: `import-not-found` without torch, `import-untyped`
  for `torchvision.models.detection` with it.
- **Pixels to stage**: on a `(200, 320)` frame at 1 µm per pixel, two
  fields 288 pixels apart along the frame's columns, blobs at whole pixels
  of the first frame and a thresholding stub whose box edges are the
  extreme pixel indices of each blob, `to_cells` puts every blob at its
  stage position within 1e-4 µm at 0°, 30°, 30° mirrored and −12°
  mirrored, and the merge leaves each blob once. Swapping height and width
  moves the worst cell 84.85 µm; the half-pixel centre `W / 2` moves it
  0.71 µm.
- **Merge**: single-linkage over the cells of a well chains distinct
  cells. Frame 0 sees two cells 6 µm apart, frame 1 one box 3 µm from
  each: the union-find of the first version of this section removed two,
  and kept one cell for two. Two cells 5.5 µm apart seen by both frames
  with a 0.8 µm calibration error: it removed three of four. The rule of
  §9.2 removes one and two.

### 9.1 The detector (decides §1.13)

```python
@dataclass(frozen=True, slots=True)
class Detection:
    row0_px: float
    col0_px: float
    row1_px: float
    col1_px: float
    label: str
    score: float


@runtime_checkable
class Detector(Protocol):
    classes: tuple[str, ...]
    device: str

    def detect(self, frame: npt.NDArray[Any]) -> list[Detection]: ...
```

A protocol, and no discovery in M3: one detector, `TorchDetector`, and
the tests' stubs. `classes` are the names a detection can carry, the
background excluded; `device` is the device it runs on, resolved (`cpu`,
`cuda`, `mps`, never `auto`), which `CellsResult.device` records.

```python
DEFAULT_MODEL = "cell_classes_model-cat-v2.pth"


def normalize_plane(
    plane: npt.NDArray[Any], percentiles: tuple[float, float] = (0.5, 99.5)
) -> npt.NDArray[np.float32]: ...


class TorchDetector:
    def __init__(
        self, weights: Path, *, device: str, score_threshold: float
    ) -> None: ...


def default_model_path() -> Path: ...
def load_detector(
    model_path: Path | None, *, device: str, score_threshold: float
) -> Detector: ...
```

- `normalize_plane` is numpy only (float32, clipped to the 0.5 and 99.5
  percentiles, scaled to [0, 1] with `hi − lo + 1e-6` below, so a
  constant frame gives zeros).
- `TorchDetector` imports torch and torchvision **inside** `__init__`
  (the plugin module imports without them, so `smc run --list` shows
  `cells` on every PC). It reads the checkpoint with
  `torch.load(weights, map_location="cpu", weights_only=True)` and refuses
  with a `ValueError` naming the file, in this order, before anything is
  built: a file `torch.load` cannot read (any exception of it, chained);
  a checkpoint that is not a `dict` with a `dict` under
  `model_state_dict`; one without a `list` or `tuple` `classes` of at
  least two strings; `classes[0]` other than `__background__`; a state
  without `roi_heads.box_predictor.cls_score.weight` or whose number of
  rows is not `len(classes)`. It then resolves the device, builds
  `fasterrcnn_resnet50_fpn(weights=None, weights_backbone=None,
  num_classes=len(classes))`, loads the state with `strict=True` (a
  `RuntimeError` becomes a `ValueError` naming the file), `eval()`, moves
  it to the device. `classes` is `tuple(classes[1:])`.
- `device`: `auto` is `cuda` when available, else `cpu` (never `mps`
  unasked: the port's caution, though MPS ran in §2.1); `cuda` or `mps`
  asked for and not available is a `ValueError` that says to use `auto` or
  `cpu`, never a silent fall-back (the port printed a warning and ran on
  the CPU).
- `detect`: refuses a frame that is not 2-D (`ValueError`);
  `normalize_plane`, the plane repeated to 3 channels, one frame per
  forward pass under `torch.no_grad()`, the model's own resize kept; boxes
  from torchvision's `[x0, y0, x1, y1]` to `Detection`;
  `score < score_threshold` dropped; `label` is the checkpoint's
  `classes[label_id]`.
- `default_model_path()`: `$SMC_MODELS / DEFAULT_MODEL` when the variable
  is set and not empty or blank (FM-78), else
  `<checkout>/local/models/DEFAULT_MODEL` with the checkout
  `Path(smc.__file__).resolve().parents[2]` (the editable install of every
  PC; in a worktree, the worktree).
- `load_detector` resolves `None` to `default_model_path()` and raises
  `PluginRunError`, in this order: a path that is not a file (naming it,
  and `SMC_MODELS`); torch or torchvision that cannot be imported, an
  `ImportError` ("install the detect extra: pip install -e .[detect]");
  an `OSError` while importing them (a DLL that does not load on
  Windows: "torch is installed but did not load (…); reinstall the detect
  extra"); and every `ValueError` of `TorchDetector` (a refused checkpoint,
  an unavailable device), with its message. The file is checked first so
  that a PC without torch still says where it looked.

**The blob detector (#260).** The trained model does not see the
synthetic cells of the demo-sample stand (M1 §8, "The demo-sample
stand": at most 2 `single` among 14 objects), so the workflow could not
be followed on images past the scan. A second detector, in the same
module, numpy and scikit-image only:

```python
BLOB_DETECTOR = "blobs"  # CellsResult.model when it ran
BLOB_DETECTOR_IDENTITY = (
    "smc BlobDetector 1: p75 + 8 sigma, 9 px to 5 % of the frame, "
    "axis ratio >= 0.3, single from 0.75"
)  # its SHA-256 is CellsResult.model_sha256


class BlobDetector:
    classes = ("single", "doublet")
    device = "cpu"

    def detect(self, frame: npt.NDArray[Any]) -> list[Detection]: ...
```

`detect` refuses a frame that is not 2-D (`ValueError`), as
`TorchDetector` does. On the frame as `float64`: the background is its
75th percentile and the noise `σ = 1.4826 × median(|Δ|) / √2`, `Δ` the
differences of neighbouring pixels along a row (a well wall is a step,
which a spread around the median would count as noise); `σ` not finite or
not positive gives no detection. The mask is `frame > background + 8 σ`,
its connected components `skimage.measure.label` (8-connected, the
default) and `regionprops`. A component is dropped when its area is under
9 pixels or over 5 % of the frame (a sliver of well seen past a wall), or
when `axis_minor_length / axis_major_length` is under 0.3 (a strip) or the
major axis is 0; it is a `single` from a ratio of 0.75 up, else a
`doublet`. Its box is its `bbox` as floats, its score 1.0. **Measured
2026-10-29** (scikit-image 0.26.0) on `PlateSample` frames of 5 single and
3 paired spots of radius 5 µm, `CELL_INTENSITY` above the well: exactly 5
`single` and 3 `doublet` at 0.1625, 0.25, 0.5, 1.0 and 2.0 µm per pixel;
no detection on 21 cell-free frames across a well wall (centre from −½
to +½ frame past it) nor at a corner, at every one of those pixel sizes.
With the median for background and its spread for `σ` (the first
prototype), a frame centred on the wall gave 5 false cells at 1.0 µm.
With 2 % for the largest area, the doublets vanished at 0.1625 µm. It
knows nothing of cells: it is for the synthetic sample, and the result
says so.

### 9.2 Algorithm

`overlap.py` is `nikon-control`'s `overlap.py`, typed, with its 17 tests
(`tests/unit/test_overlap.py`): `bbox_area`, `bbox_intersection`,
`bbox_iou`, `bbox_iomin`, `OverlapCandidate`, `select_survivors`,
`count_overlaps`, `PREFER_AREA`, `PREFER_SCORE`, `DEFAULT_MAX_OVERLAP`.
Boxes are `(row0, col0, row1, col1)`, as `Detection` and `Cell.box_px`.

```python
def suppress_in_frame(
    detections: Sequence[Detection], *, max_overlap: float = 0.7
) -> list[Detection]: ...
def to_cells(
    detections: Sequence[Detection],
    frame: ScanFrame,
    frame_index: int,
    *,
    matrix: Matrix2,
    image_shape_px: tuple[int, int],
) -> list[Cell]: ...
def edge_distance_px(
    box_px: tuple[float, float, float, float], image_shape_px: tuple[int, int]
) -> float: ...
def merge_across_fields(
    cells: Sequence[Cell],
    *,
    image_shape_px: tuple[int, int],
    radius_um: float,
) -> tuple[tuple[Cell, ...], int]: ...
```

- `suppress_in_frame` is `select_survivors` with `bbox_iomin` (intersection
  over the smaller box) and `prefer="score"`: the model's per-class NMS
  returns one object as both `single` and `doublet`, and the more
  confident label wins. The survivors come back **in input order**
  (`select_survivors` returns them in rank order).
- `to_cells`: the box centre `((col0 + col1) / 2, (row0 + row1) / 2)`
  through `stage_of_pixel` (§3.1), with the frame's `x_um`, `y_um`. The box
  is taken in the pixel-index convention of §3.1 as the detector gives it:
  whether the training annotations put a pixel's centre at its index or
  half a pixel further is not recorded, and it is at most 0.14 µm at 40×.
  `Cell.box_px` is the box as given, `Cell.frame` is `frame_index`.
- `edge_distance_px`: how far the box centre is from the nearest edge of
  its frame, the edges being the outer edges of the edge pixels (−0.5 and
  `W − 0.5`, §3.1): `min(cc + 0.5, W − 0.5 − cc, rc + 0.5, H − 0.5 − rc)`.
- **`merge_across_fields`** (new): cells of **one well** seen by
  **different** frames whose centres are at most `radius_um` apart
  (`<=`) are views of one object. The cells are taken best first: the
  largest `edge_distance_px` (the least cut view), then the higher score,
  then the lower frame index, then the input order. Each cell not yet
  removed is kept, and it removes, **from each other frame, at most one**
  cell not yet decided: the nearest within `radius_um` (ties by input
  order). A cell kept is never removed, any label merges with any label,
  and two cells of the same frame never remove each other (the in-frame
  step did that). Neighbours are found through a grid hash of cell
  `radius_um` keyed by well, so a well of thousands of cells is not
  quadratic. It returns the kept cells in input order and the number
  removed. `radius_um == 0` merges nothing (and divides by nothing).
  - Single-linkage (union-find over the pairs) was the first version and
    is rejected: it chains distinct cells through a third view (§9.0).
  - Ownership by nearest frame centre was rejected: with a calibration
    error near the boundary, both frames can disown the same cell.
  - A cell seen by the four fields of a corner is kept once: the best
    view removes one cell from each of the three others.

### 9.3 Plugin

```python
class CellsParams(PluginParams):
    # blobs: §9.1, for the demo-sample stand only (#260)
    detector: Literal["model", "blobs"] = "model"
    model_path: Path | None = None
    device: Literal["auto", "cpu", "cuda", "mps"] = "auto"
    score_threshold: float = Field(0.5, ge=0.05, le=1.0)
    max_overlap: float = Field(0.7, gt=0.0, le=1.0)
    merge_radius_um: float = Field(5.0, ge=0.0, le=100.0)


class CellsCheckpoint(BaseModel):
    token: str
    wells_done: tuple[str, ...]
    model_sha256: str
    merged: int = Field(ge=0)
```

`requires = ()`, `reads = ("scan",)`, `provides = "cells"`. In order:

1. The scan: `ctx.upstream("scan", ScanResult)`; a scan with no frame (a
   dry run, or every field failed) is a `PluginRunError`.
2. The model: `path = params.model_path or default_model_path()`, the
   detector through the module-level `load_detector(path, …)` (tests
   replace it with `monkeypatch.setattr` on `smc.plugins.cells.plugin`),
   then the SHA-256 of `path`, read in 1 MiB chunks (an `OSError` is a
   `PluginRunError` naming the file).
3. Resume: `ctx.checkpoint(CellsCheckpoint)`. A checkpoint whose
   `model_sha256` differs from the weights' is a `PluginRunError` ("the
   weights changed since the run being resumed; run cells without
   --resume"): cells of two models are not one result. Its `token` is kept;
   the cells of `cells/<token>.partial.json` (a `CellsFile`) whose well is
   in `wells_done` are kept and the others dropped (a crash between the
   partial file and the checkpoint). A partial file that is missing or
   does not validate is a WARNING, and every well is done again under the
   same token, `merged` from 0. Without a checkpoint, a new token.
4. Per well of `scan.frame_index()`, in its order, skipping `wells_done`;
   per frame: `ctx.raise_if_stopped()`; `load_frame` (a
   `FileNotFoundError`, a `ValueError` — a path out of the folder, or
   `tifffile`'s error — or an `OSError` is a `PluginRunError` naming
   `frame.file` and saying to run `scan` again); a frame that is not 2-D,
   not of `scan.image_shape_px`, or not finite is a `PluginRunError`
   naming it (the matrix of §3.1 is only right on that shape, FM-73);
   `detect`, timed with `time.perf_counter`; a label not in
   `detector.classes` is a `PluginRunError` (a detector bug, and the counts
   would not add up); `suppress_in_frame`, `to_cells` with the scan's
   matrix and shape; `ctx.progress(done, len(scan.frames), "<well> <name>")`
   where `done` counts the frames of the wells resumed too. Then
   `merge_across_fields` on the well; the partial file is rewritten with
   every cell so far (`write_atomically`), and only then
   `ctx.save_checkpoint` with the well added and its `merged` summed.
5. The end: `cells/<token>.json` written (`write_atomically`, JSON
   `ensure_ascii=True`, `allow_nan=False`, compact), then the partial file
   removed through `retry_on_permission_error` (missing is fine; a failure
   is a WARNING naming it, not a failed stage: the result is whole).

`CellsResult`: `file` the final file relative to the run folder; `model`
`path.name` (never the path, FM-50); `model_sha256`; `classes` and
`device` the detector's; `score_threshold`, `merge_radius_um` the
parameters; `frames = len(scan.frames)`; `counts` for every well of
`scan.frame_index()` and every label of `classes`, zeros included;
`merged` the sum over every well, the resumed ones through the
checkpoint;
`seconds_per_frame` the mean `detect` time of this attempt, `None` when
it detected no frame. `assumed` names the merge radius as chosen.

`detector` (#260): `model` loads the weights as above; `blobs` builds
`BlobDetector()` and never touches `model_path` or torch. `CellsParams`
refuses, with a `ValueError` naming the fix, `detector=blobs` with a
`model_path` ("model_path is for detector=model") or with a `device`
other than `auto` or `cpu` ("the blob detector runs on the cpu"). With
`blobs`, step 2 hashes `BLOB_DETECTOR_IDENTITY` (UTF-8) instead of a file,
so a resume across a change of its rules is refused like a change of
weights; `CellsResult.model` is `BLOB_DETECTOR`, `device` `cpu`, and
`assumed` adds "cells were found by the blob detector (detector=blobs),
which counts bright round spots for the synthetic plate of the
demo-sample profile; on a real sample its counts are not cells".

`merge_radius_um = 5.0` is **chosen, not measured**: half the size of a
yeast cell, well above the calibration's error, well below two cells
side by side. #198 looks at merged pairs on real frames.

**Tests** (stub detector unless said):
`test_a_cell_seen_by_two_overlapping_fields_is_counted_once`;
`test_the_least_cut_view_is_kept`; `test_two_cells_of_one_frame_are_never_merged`;
`test_a_box_between_two_cells_of_another_frame_removes_only_one` (§9.0's
chain); `test_merge_keeps_cells_of_different_wells_apart`;
`test_a_rotated_mirrored_matrix_puts_cells_at_their_sample_position` (a
`PlateSample` with blobs, a thresholding stub, FM-73);
`test_the_plugin_imports_without_torch` (a subprocess with
`sys.modules["torch"] = None`); `test_a_missing_model_says_where_it_looked`;
`test_a_resume_skips_the_wells_done`;
`test_the_trained_model_loads_and_finds_nothing_on_noise` skipped
without torch or the weights (never in CI). **Failure modes**: FM-73,
FM-78, FM-50 (no full path), FM-113, FM-24, FM-38.

### 9.4 The model on a stand's frames (#342)

The model's detections are checked on real frames before a scan's counts
are used: a reference set annotated by the owner, a script that prints
precision and recall per class for the model and for `blobs`, and three
pre-processing parameters of `cells` set from that measurement. This
section fixes the parameters, the measurement's code and the script's
files; the numbers come from session 3's frames, after the code.

**What was measured (2026-11-09, planning #342)**, with torch 2.13.0 and
torchvision 0.28.0 (`../nikon-control/.venv`, Apple M5 Pro, CPU):

- The checkpoint holds `classes` `['__background__', 'single', 'doublet',
  'debris']`, `epoch` 6, `val_mAP@0.5` 0.867, `init_from`, and
  `trainable_layers` 1, and **no pixel size, frame size or camera**.
  `nikon-control` trains and infers with the same pre-processing
  (`detector.normalize_plane`, percentiles 0.5 and 99.5, the plane repeated
  to three channels, full frames, no crop, no `min_size` or `max_size`, so
  torchvision's 800 and 1333; dihedral flips as the only augmentation). Its
  only ND2 (`doublet003_xy05.nd2`, untracked) is a **Prime 95B** frame of
  1412², 16 bits, 0.27555 µm per pixel, under a 40× λD NA 0.95. Whether the
  training frames came from that camera is recorded nowhere: §16.1's
  "1024²" came from an illustrative shape in `nikon-control`'s docs.
- `fasterrcnn_resnet50_fpn(..., min_size=n, max_size=m)` loads the
  checkpoint with `strict=True` (the resize has no weights), resizes a
  1412² frame to `n`, and `transform.postprocess` returns the boxes in the
  frame's own pixels: a box at `(w/2, h/4, w, h/2)` of the resized image came
  back as `(706, 353, 1412, 706)` at 600, 800, 1100 and 1412.
- Warm time per 1412² frame, after one cold call: 0.23 s at 600 px,
  0.43 s at 800 (the default), 0.58 s at 1100, 0.96 s at 1412. At 1100 and
  1412 a synthetic frame hit the limit of 100 boxes above a score of 0.05.
- `normalize_plane` of a 12-bit frame and of the same frame times 16 differ
  by at most 6e-8, and an offset of 100 counts changes nothing: **the bit
  depth is not a parameter**. The same frame cut to 8 bits differs by 0.0027
  (quantisation); no smc frame is 8 bits.
- `nikon-control`'s review page (`nikon-control-dashboard`, page `/review`)
  is its only annotation tool that opens TIFFs; the others read ND2 only.
  It opens a folder of `images/<file_name>` and `annotations/val.json` (or
  `train.json`), COCO: `categories` `{id, name}`, `images` `{id,
  file_name, height, width}` and a per-image `reviewed` flag it sets,
  `annotations` `{id, image_id, category_id, bbox [x, y, w, h], area}` with
  `auto` (a proposal not yet confirmed) and `score`. Boxes are continuous
  edges in `[0, W]` (`train_detector.py`), the convention the model's output
  is in. Its `agreement.match_boxes` matches one-to-one, greedily by IoU
  ≥ 0.5; it has no per-class precision or recall.

**Pre-processing** — `smc/plugins/cells/detector.py`:

```python
@dataclass(frozen=True, slots=True)
class Preprocessing:
    percentiles: tuple[float, float] = (0.5, 99.5)
    input_size_px: tuple[int, int] | None = None
```

```python
MIN_INPUT_PX = 256
MAX_INPUT_PX = 4096


def model_input_size_px(
    image_shape_px: tuple[int, int],
    frame_um_per_px: float,
    model_um_per_px: float,
) -> tuple[int, int]: ...
```

- `percentiles` go to `normalize_plane`; `input_size_px` is torchvision's
  `(min_size, max_size)`, passed to `fasterrcnn_resnet50_fpn` when it is
  not `None` (the model's own 800 and 1333 otherwise).
  `TorchDetector(weights, *, device, score_threshold, preprocessing=Preprocessing())`
  and `load_detector(model_path, *, device, score_threshold,
  preprocessing=Preprocessing())` take it; the default is today's behaviour.
- `model_input_size_px`: `scale = frame_um_per_px / model_um_per_px`;
  `(round(min(h, w) × scale), ceil(max(h, w) × scale))`, so that the shorter
  side sets the scale and the longer one does not bind. A first value under
  `MIN_INPUT_PX` or a second over `MAX_INPUT_PX` is a `ValueError` naming
  both pixel sizes and the size it would give; a pixel size that is not
  finite and positive is a `ValueError`. A 1412² frame at 0.2756 µm shown to
  the model at 0.49 µm is `(794, 795)`.
- No crop and no tiling: the resize sets the pixel size the model sees, and a
  crop does not change it. Tiling (a frame larger than the model's input,
  cut and its boxes merged) is a follow-up if the measurement asks for it.

**Parameters** — `CellsParams` gains, after `merge_radius_um`:

```python
class CellsParams(PluginParams):
    model_um_per_px: float | None = Field(None, gt=0.0, le=10.0)
    low_percentile: float = Field(0.5, ge=0.0, lt=50.0)
    high_percentile: float = Field(99.5, gt=50.0, le=100.0)
    checked_um_per_px: float | None = Field(None, gt=0.0, le=10.0)
```

- `model_um_per_px`: the pixel size the model sees, in µm; `None` keeps the
  model's own resize. The plugin computes
  `model_input_size_px(scan.image_shape_px, scan.pixel_size_um,
  params.model_um_per_px)` **before** `load_detector` (a refused size does
  not wait for 166 MB), and its `ValueError` is a `PluginRunError` that
  names `model_um_per_px`.
- `low_percentile`, `high_percentile`: the intensity scaling, as trained.
- `checked_um_per_px`: the frames' pixel size at which this model and
  these parameters were measured (#342's script). It changes nothing in the
  detection; it is what `assumed` compares the scan with.
- With `detector=blobs`, the validator also refuses `model_um_per_px` or
  `checked_um_per_px` that is not `None`, and percentiles other than 0.5 and
  99.5 (`<name> is for detector=model: the blob detector ...`), as it
  refuses `model_path`.
- `assumed`, with `detector=model`, starts with one line when the scan was
  not measured: `checked_um_per_px` `None` gives `the model's detections
  were not measured on frames of this stand: checked_um_per_px is not set
  (docs/plugins/cells.md)`; a scan whose `pixel_size_um` is more than 5 %
  from it (`abs(p / c − 1) > 0.05`) gives `the frames are at {p:.4g} µm per
  pixel and the model was checked at {c:.4g} µm per pixel: its counts at this
  pixel size are not measured`. Within 5 %, no line. The merge radius line
  follows, as before.
- `CellsResult` does not change: the parameters are in the stage's
  `params`, and `model`, `model_sha256` already name the detector.
- Resume: the runner refuses a resume with other parameters, so a change of
  pre-processing is never mixed into one result.

**The measurement** — `smc/plugins/cells/evaluate.py`, numpy only:

```python
NO_BOX = "none"
DEFAULT_MATCH_IOU = 0.5


@dataclass(frozen=True, slots=True)
class LabelledBox:
    box_px: tuple[float, float, float, float]
    label: str
```

```python
@dataclass(frozen=True, slots=True)
class ClassScore:
    reference: int
    detected: int
    matched: int
    precision: float | None
    recall: float | None


def match_boxes(
    reference: Sequence[tuple[float, float, float, float]],
    detected: Sequence[tuple[float, float, float, float]],
    *,
    min_iou: float = DEFAULT_MATCH_IOU,
) -> list[tuple[int, int]]: ...
def confusion(
    reference: Sequence[LabelledBox],
    detected: Sequence[LabelledBox],
    *,
    min_iou: float = DEFAULT_MATCH_IOU,
) -> Counter[tuple[str, str]]: ...
def class_scores(
    counts: Counter[tuple[str, str]], classes: Sequence[str]
) -> tuple[dict[str, ClassScore], ClassScore]: ...
```

- Boxes are `(row0, col0, row1, col1)`, as `Detection`; IoU is
  `overlap.bbox_iou`.
- `match_boxes` is `nikon-control`'s rule: every pair with IoU ≥ `min_iou`,
  taken by decreasing IoU, then reference index, then detection index; a
  pair is kept when neither box is taken. One-to-one, labels ignored: a
  single found as a doublet is a match with the wrong label, not a miss and
  a false box. `min_iou` outside `(0, 1]` is a `ValueError`.
- `confusion` counts `(reference label, detected label)` over the matches,
  `(label, NO_BOX)` for a reference box not matched and `(NO_BOX, label)`
  for a detection not matched. Counters of frames add up.
- `class_scores`: per class `c` of `classes`, `reference` the pairs
  `(c, ·)`, `detected` the pairs `(·, c)`, `matched` `(c, c)`; `precision =
  matched / detected` and `recall = matched / reference`, **`None`** when the
  denominator is 0 (a class the detector never gives, as `debris` for
  `blobs`, has no precision: not 0, not nan). The second value is the same
  for any box, labels ignored: `matched` counts every pair with neither side
  `NO_BOX`.

**The script** — `scripts/dev/cells_check.py`, argparse, two commands. It
is run with an interpreter that has smc and torch (the stand's PC with the
`detect` extra; on a Mac, `../nikon-control/.venv/bin/python` with
`PYTHONPATH=src`), prints ASCII only, reads and writes text as UTF-8.

```text
cells_check.py export RUN_JSON OUT_DIR [--wells A1,B2] [--count 20]
    [--prefill model|blobs|none] [--prefill-score 0.3]
    [--model-path P] [--device auto|cpu|cuda|mps] [--model-um-per-px X]
cells_check.py measure DATASET_DIR [--detector model|blobs ...]
    [--model-um-per-px native,0.49,...] [--percentiles 0.5:99.5,...]
    [--score-threshold 0.5] [--max-overlap 0.7] [--match-iou 0.5]
    [--model-path P] [--device ...] [--json OUT]
```

- `export` reads the run document's `scan` result (`RunDocument.load`,
  `provider("scan")`, `ScanResult`), the run folder being the document's
  folder, takes the frames of `--wells` (all by default) in the scan's
  order, and keeps `--count` of them evenly spaced
  (`round(linspace(0, n − 1, count))`, all when fewer). It refuses an
  `OUT_DIR` that exists and is not empty: the owner's annotations are never
  overwritten. It writes:
  - `images/<basename of frame.file>`: the frame's file, copied unchanged
    (a duplicate basename is refused);
  - `annotations/val.json`: COCO as above, categories `single` 1, `doublet`
    2, `debris` 3, each image `reviewed: false`, and the prefill's
    detections (after `suppress_in_frame` at 0.7, at or above
    `--prefill-score`) as annotations with `auto: true` and their `score`.
    `x = col0`, `y = row0`, `w = col1 − col0`, `h = row1 − row0`;
  - `manifest.json`: the run document's file name (never its path, FM-50),
    the scan's `objective`, `pixel_size_um`, `image_shape_px`,
    `exposure_ms`, the prefill (detector, model file name and SHA-256, score,
    `model_um_per_px`), per image its `frame.file`, `well`, `x_um`, `y_um`,
    and the time of the export.
  `--prefill model` is the default: the owner deletes and corrects, which
  is faster than drawing every cell, and the reference leans towards the
  model's boxes, which `docs/plugins/cells.md` says.
- `measure` reads `annotations/val.json` and `train.json` (those that
  exist), keeps the images whose `reviewed` is true (none is an error: "mark
  the frames you checked as reviewed in /review and save"), and takes
  every annotation of those images as the reference, `auto` or not (a
  reviewed frame is the owner's verdict). The frames' pixel size is
  `manifest.json`'s. One configuration per `blobs` and per element of the
  product `model_um_per_px × percentiles` (`native` is `None`). Each runs
  the detector as `cells` does (`detect`, then `suppress_in_frame` at
  `--max-overlap`), sums the confusions, and prints per configuration the
  frames, the first frame's time and the mean of the others (cold and warm
  apart), a table per class (`reference`, `detected`, `matched`,
  `precision`, `recall`, `-` for `None`, three decimals), the line for any
  box, and the confusion's non-zero counts. `--json` writes the same
  numbers.

**Tests**: `tests/unit/test_cells_evaluate.py` (pure); the script in
`tests/test_dev_cells_check.py` with `blobs` on `PlateSample` frames (no
torch); the parameters in `tests/test_cells_demo.py` with the stub
detector; `input_size_px` reaching the model in
`tests/unit/test_cells_detector.py` (skipped without torch, run from the
torch venv).

## 10. Density (#193)

`smc/plugins/density/algorithm.py` and `plugin.py`, entry point
`density`. New, pure.

```python
class DensityParams(PluginParams):
    area_grid_um: float = Field(5.0, ge=0.5, le=100.0)
```

`requires = ()`, `reads = ("scan-plan", "scan", "cells")`,
`reads_optional = ()`.

```python
class GridTooFineError(ValueError): ...


def scanned_area_mm2(
    footprints: Sequence[Sequence[tuple[float, float]]],
    well: WellGeometry,
    *,
    grid_um: float,
) -> float: ...
def density(
    cells: Sequence[Cell],
    *,
    wells: Sequence[WellGeometry],
    areas_mm2: Mapping[str, float],
    fields: Mapping[str, int],
    failed_fields: Mapping[str, int],
    labels: Sequence[str],
) -> tuple[DensityWell, ...]: ...
```

- The area is the union of the footprints of the well's **taken** frames
  (failed fields excluded), intersected with the well shape, rasterised
  on a grid of `grid_um`. How it is rasterised, bounded and tested is
  refined below.
- A cell is counted when `well.contains(x, y)`; one outside its well's
  shape (a field corner on the plastic) counts in `outside_well`. Every
  label of `CellsResult.classes` appears in `counts`, zero included;
  `per_mm2` is `None` for an area of 0.
- `density` returns one `DensityWell` per entry of `wells`, in that order;
  `fields` and `failed_fields` (by well name) are what `DensityWell` of the
  same names holds, which the first version of this signature left no way
  to pass.

**Refined while planning #193** (measured 2026-10-28 on a prototype that is
not committed, numpy 2.5.3 on Python 3.13, numpy 1.26.0 and 2.2.6 on Python
3.10, `-W error::RuntimeWarning`; the same areas on the three):

- **The raster.** A footprint is a parallelogram given by its corners 0, 1
  and 3 (`geometry.footprint`'s order; corner 2 is checked to be `c1 + c3 −
  c0` within 1e-6 µm and a footprint of no area, a corner that is not
  finite or any other shape is a `ValueError` naming it). The grid covers
  the footprints' bounding box **cut to the well's circumscribed square**
  (the half-side is `size_um[0] / 2` for a disc and `hypot(size_um[0] / 2,
  size_um[1] / 2)` for a rectangle, around `center_um`: an extent, not a
  membership test), so a frame at a wrong stage position far from the well
  cannot make the grid huge. Points are the cell centres
  `(x_lo + (i + 0.5) · g, y_lo + (j + 0.5) · g)`, `g = grid_um`; a point
  counts when it is inside at least one footprint (`0 ≤ s, t ≤ 1` for
  `p = c0 + s · (c1 − c0) + t · (c3 − c0)`, solved with the entries written
  out) **and** `well.contains_many` says it is in the well. The area is
  the count times `g²`, in mm². Each footprint is tested over its own
  window of the grid, widened by one index each way (a rounding at the
  window's edge cannot lose a point), in bands of at most 2²⁰ elements.
  60 random cases (rotated, mirrored, non-square frames, round and
  rectangular wells turned by the plate) equal a brute force of every point
  against every footprint, and the area does not change with the band size.
- **What it measures.** A 96-well disc (305 fields of 388 µm) at 5 µm:
  32.1703 mm² for 32.1699, +0.001 %, in 0.03 s; at 0.5 µm 0.5 s and a peak
  of 41 MB above the baseline. A 6-well well (34.8 mm, 8013 fields) at 2 µm:
  1.1 s. A single field has the error of its edges, up to `g / (2 w)` on each
  axis (+1.3 % for a 333 µm field at 5 µm, measured), which is why the claim
  that the error is "under 1 % of a field" is dropped: it holds for the
  area of a well, not of one field. `assumed` says an edge is known to
  within half a step.
- **Bounds** (FM-74), applied before anything is allocated and on Python
  numbers: `grid_um` finite and positive; each axis at most 2¹⁷ points and
  the grid at most 2³⁰ points, tested on the **floats** first, written `not
  x <= bound` so that `nan` is refused too (`ceil(inf)` is an
  `OverflowError`: a step of 5e-324 µm raised it in the first prototype);
  the sum over footprints of their windows at most 2³¹ tests (measured 440
  to 650 million a second on the three numpys, so 3 to 5 s at the bound). The band is then at most `max(2²⁰, nx)` ≤ 2²⁰
  elements (a band of 2²⁴ peaked at 689 MB, one of 2²⁰ at 95 MB, the same
  time). A refusal is a `GridTooFineError`, whose message gives the sizes
  formatted with `:.3g` (a step of 1e-300 would print 300 digits otherwise);
  the plugin turns it into a `PluginRunError` that names the well and says
  to raise `area_grid_um`. A corner beyond 1e12 µm (1000 km of stage) is a
  `ValueError`: a corrupt record, and below it the arithmetic cannot overflow;
  a footprint farther than that from the well but within it is ignored (the
  extent is cut to the well), and the window indices are clipped on the
  floats before they become integers (FM-75). With one extra frame at 1e9,
  1e11 or 9.9e11 µm the 96-well area above is the same 32.1703 mm², with no
  numpy warning on the three numpys.
- **No matrix product** on coordinate arrays (FM-131), and a module-level
  `filterwarnings = error::RuntimeWarning` in the tests of the numeric
  module.
- **`density`** raises `ValueError` for: no label or a repeated one; a well
  listed twice; a well that `areas_mm2`, `fields` or `failed_fields` lacks;
  an area that is not finite and at least 0, or a count below 0; a cell of
  a well not in `wells`; a cell whose label is not in `labels`. So `counts`
  and `outside_well` of a well always add up to its cells. The cells of a
  well are tested with one `contains_many` call.
- **The plugin** reports a well when the scan took a frame in it **or**
  failed a field in it (a well whose every field failed is reported with 0
  fields, its failed count, an area of 0 and `per_mm2 = None`), in the scan
  plan's order; a well that the scan did not attempt is not reported, as the
  route leaves it out. The footprints are those of the scan's frames at
  their **readback** position, with the **scan's** matrix and frame shape
  (not the plan's: FM-124). It refuses, each with the stage's own words: a
  scan with no frame; a matrix that cannot be inverted (FM-125); cells
  counted on another number of frames than the scan holds, or on other wells
  (FM-111's case: the scan was run again); a cells file that no longer
  matches its result; a well that the plan does not list or cannot place.
  `labels` of the result are the cells' `classes`. `assumed` says that the
  area is rasterised on `area_grid_um` and an edge known to half a step, and
  that the wells' shape and position are the plate registration's and the
  plate's nominal sizes (the wall was not measured).

**Tests**: `test_a_full_disc_scan_measures_the_well_area` (within 1 % of
π r²); `test_overlapping_fields_are_not_counted_twice_in_the_area`;
`test_failed_fields_reduce_the_area`; `test_a_cell_on_the_plastic_counts_outside`;
`test_a_well_with_no_frame_has_unknown_density`;
`test_a_grid_too_fine_for_the_well_is_refused_before_allocating` (FM-74);
the plan of #193 lists the rest. **Failure modes**: FM-73, FM-74, FM-98,
FM-111, FM-124, FM-125, FM-131, FM-132.

## 11. Route (#194)

`smc/plugins/route/algorithm.py` and `plugin.py`, entry point `route`.
New, pure.

```python
class RouteParams(PluginParams):
    labels: tuple[str, ...] = ("single",)
    fields_per_well: int = Field(10, ge=1, le=2000)  # le=500 until #637 (§28.6)
    min_cells: int = Field(1, ge=1)
    exclude_centre_um: float = Field(0.0, ge=0.0)
    wall_margin_um: float = Field(0.0, ge=0.0)
    objective: str | None = None
    candidate_step_fraction: float = Field(0.25, gt=0.0, le=1.0)
```

`requires = ()`, `reads = ("scan-plan", "scan", "cells")`,
`reads_optional = ("timings",)`. `exclude_centre_um` is the **radius** of
the central disc excluded; `labels` must be among the cells' `classes`.

**The imaging objective**: `None` is the scan's, with the scan's matrix.
Another one needs a turret (`microscope.get(ObjectiveTurret)`) and its
profile size: the scan's matrix scaled by `size(objective) / size(scan
objective)`, `assumed` gaining `the field of <objective> is the scan's
scaled by the profile's pixel sizes`; no turret or no size is a
`PluginRunError`.

```python
@dataclass(frozen=True, slots=True)
class ChosenField:
    x_um: float
    y_um: float
    counts: Mapping[str, int]


def allowed(
    x_um: float,
    y_um: float,
    well: WellGeometry,
    *,
    matrix: Matrix2,
    image_shape_px: tuple[int, int],
    exclude_centre_um: float,
    wall_margin_um: float,
) -> bool: ...
def choose_fields(
    cells: Sequence[Cell],
    well: WellGeometry,
    *,
    labels: Sequence[str],
    matrix: Matrix2,
    image_shape_px: tuple[int, int],
    n: int,
    min_cells: int,
    exclude_centre_um: float,
    wall_margin_um: float,
    step_um: float,
) -> tuple[ChosenField, ...]: ...
def order_route(points: Sequence[tuple[float, float]], *, start: int) -> list[int]: ...
def path_length_um(
    points: Sequence[tuple[float, float]], order: Sequence[int]
) -> float: ...
```

- **`allowed`**: every corner of the footprint is inside the well shrunk
  by `wall_margin_um` (`contains`), and, when `exclude_centre_um > 0`, the
  footprint polygon stays at least `exclude_centre_um` from the well's
  centre (the polygon's distance to the point, zero when the point is
  inside).
- **`choose_fields`** (greedy, deterministic): candidate centres on a
  square lattice of `step_um` (`candidate_step_fraction × min(fov)`) over
  the well's bounding box, kept when `allowed`, numbered row by row from
  +Y down, then +X. A cell is in a field when `pixel_of_stage` falls
  inside the frame. Each round picks the candidate holding the most
  wanted cells not yet held (ties: the lowest number), stops when that is
  below `min_cells` or `n` fields are chosen, and removes the candidates
  whose footprint would overlap the chosen one (same orientation:
  `|d_col| < W` and `|d_row| < H` in pixels), so no cell is imaged twice.
  Counting is numpy in chunks (FM-74); what is counted is refined below.
- **`order_route`**: nearest neighbour from `start`, then 2-opt on the
  open path with the first point fixed, Euclidean, until no swap shortens
  it by more than 1e-9 µm. The cost is distance: `timing.py`'s model is
  affine in distance (an overhead per move plus a rate), so the shortest
  path is also the fastest under it. Whether the Ti2's stage is closer to
  Chebyshev (both axes at once) is not measured (#198).
- **Across wells**: wells in the scan plan's order; the first well's
  route starts at its field nearest the first planned field of that well,
  every later one at its field nearest the previous well's last position.
- Each position takes `z_um` and `pfs_offset` from the nearest taken
  frame of its well that is not `unlocked` (decided for #232, below);
  `name` is `<well>_r<k:03d>`; `counts` holds every
  label inside the footprint. `travel_s` is the sum of `timings.move_ms`
  over the route when `timings` is usable, else `None`.

**Refined while planning #194** (measured 2026-10-28 on a prototype that
is not committed, with numpy 2.5.3 on Python 3.13 and numpy 1.26.0 and
2.2.6 on Python 3.10):

- **Counting is not cells × candidates.** Per cell, only the lattice
  points inside the footprint's bounding box around it can hold it: a
  window of `floor(W_um / step) + 3` by `floor(H_um / step) + 3` points
  (`W_um`, `H_um` are `fov_um`), each then tested exactly. It gave the
  counts of the brute force on 283 random cases (rotated, mirrored,
  non-square, round and square wells). For 300 000 cells in a 96-well
  well at 40× it took 0.6 s where cells × candidates took 12 s, and 0.6 s
  again in a 6-well well, whose lattice has 34 times more candidates.
  Bounds, checked before anything is allocated and on Python numbers, not
  numpy integers (FM-74): the lattice holds at most 250 000 points (a step
  of 5e-324 µm makes `int(half / step)` an `OverflowError`, and
  `candidate_step_fraction` accepts 1e-9); cells × window at most 2³¹
  tests; a chunk of at most 2¹⁸ elements (about 94 bytes each at the peak:
  25 MB). A refusal is a `ValueError`, which the plugin turns into a
  `PluginRunError` that names the field's size.
- **No matrix product.** The pixel offset is computed from the four
  entries of the inverse, written out: numpy 2.2.6 (Python 3.10, macOS
  arm64) raised `RuntimeWarning: divide by zero encountered in matmul` for
  `@` of a finite (N, 2) array by a 2 × 2 matrix from N = 2000 up (not for
  1500, and not with numpy 1.26.0 or 2.5.3), which `-W error` turns into a
  failure. The inverse comes from `pixel_of_stage` at three points, so the
  sign convention stays in `geometry.py` and a singular matrix is refused
  as it is there.
- **The lattice** is centred on the well's centre (the centre is a
  candidate and the lattice is symmetric) and reaches `floor(half /
  step)` steps each way, `half` being the half-extent of the well's shape
  in the stage axes (a square well turned by the plate: that of the
  rotated rectangle). Numbering is row by row from +Y down, then +X.
- **Membership and overlap.** A cell is in a field when its pixel offset
  from the field's centre is within `W / 2` and `H / 2`, edges included.
  Two fields overlap when `|d_col| < W − 1e-6` and `|d_row| < H − 1e-6`:
  fields that touch are allowed. Each candidate is counted once, and a
  count only goes down, so the greedy is lazy: the best candidate is
  counted again over the cells that no chosen field holds, and when its
  count fell (a cell exactly on the edge that two touching fields share
  was held by the first) the new count replaces the old one and the round
  starts again. That is the exact greedy (equal to recounting every
  candidate every round on 150 inputs with cells on the lattice's edges),
  it never chooses a field with fewer than `min_cells` new cells, and it
  counts a cell once; `counts` and `uncovered` follow from it.
- **Another objective.** The scan's own objective is not "another one": it
  needs no turret and gains no line. The scan's `z_um` and `pfs_offset`
  belong to its objective (FM-118: an autofocus offset is one recorded for
  a sample and an objective), so for another objective every position's
  `z_um` and `pfs_offset` are `None`, and `assumed` gains `z_um and
  pfs_offset are unknown for <objective>: the scan's were measured with
  <scan objective>` and `no offset between the two objectives is applied`.
- **Reported.** `assumed` always says that the route minimises the
  Euclidean distance between fields and that the stage's move time against
  it is not measured. `uncovered` has every scanned well, in plan order,
  zeros included; `counts` of a position has every wanted label, zeros
  included. `distance_um` and `travel_s` cover the legs between wells too:
  the first position has no leg. `name`'s `k` counts from 0 along the
  well's route. `fov_um` is the extent of the (scaled) footprint.
- **No route is no result.** When no well has a chosen field the stage is
  a `PluginRunError` that says which of two things happened: the cells
  stage found none of the wanted labels, or it found some and no allowed
  field holds `min_cells` of them. A route of no position is of no use to
  the export, and `done` would say that it is.

**Decided for #232** (the owner's call, 2026-10-29; found by the adversarial
review of #230): a stop's `z_um` and `pfs_offset` do not come from a frame
whose autofocus had lost the sample.

- **The rule.** A scan frame's `focus` is `locked`, `unlocked`, `off` or
  `none` (§3.4). The *candidates* of a well are its frames whose `focus` is
  not `unlocked`. A stop takes **both** values from one frame, the nearest
  candidate by the frame's readback (ties: the lowest index in
  `scan.frames`, as before), and both are `None` when the well has no
  candidate: no frame at all, or only `unlocked` ones. The two values never
  come from different frames.
- **Why `off` and `none` count.** `off` is an autofocus the scan did not
  touch, and `none` a stand without one: their `z_um` is the focus stage's
  reading under the operator's focus, which is what the scan measured, and
  their `pfs_offset` is `None`. Only `unlocked` says the reading was taken
  while the autofocus was on and searching, so its `z_um` is wherever the
  search had got to and its `pfs_offset` is the stored one that nobody read
  locked on this sample (FM-118): the export (§14) would hand it on as the
  operator's. Unknown beats guessed.
- **Reported.** When the rule changed the answer of at least one stop, that
  is when the nearest frame of **all** the well's frames was `unlocked`,
  `assumed` gains one line, after the lines above and with `n` the stops
  concerned, `total` all stops and `m` those of the `n` that have no
  candidate: `{n} of {total} stops had an unlocked frame as their nearest
  frame (the autofocus had not locked on it): {n - m} took z_um and
  pfs_offset from the nearest frame that was not unlocked, {m} have none
  because every frame of their well was unlocked`. A stop whose nearest
  frame is not `unlocked` is not counted, whether or not a farther
  `unlocked` frame exists; a scan without `unlocked` frames adds no line;
  for another objective every stop has `None` already and the line is not
  added.
- **`fov_of`** is one function, `smc.plugins.geometry.fov_of` (§3.1);
  `route.algorithm` and `scan_plan.algorithm` import it and no longer define
  it.
- **Not changed.** A stop is looked at between two wells and not inside
  one: the check inside `choose_fields` would need a callable in its
  signature for a well that takes 0.3 to 0.45 s at the default step, and
  17 s only at the bound (760 000 cells and a step of 0.02 of the field,
  both the operator's choice); Ctrl-C ends it at once. Reopen it if the
  plate page's Stop shows the wait at a stand.

*Amended by §26 (#392)*: a stop whose frame has a focus step on the cells (§21)
takes the offset of the cells' plane, derived from the frame's lock offset and
its `dz_um` with the profile's factor, or none, with `assumed` saying which.

*Amended by algorithms.md §5 (#567)*: `route` chooses the fields through a
selector and orders them through an orderer, chosen by name (`most-cells` and
`nearest` are this section's rules, the defaults); `RouteParams` gains
`selector`, `selector_params`, `orderer` and `orderer_params`; `choose_fields`
and `order_route` stay as they are, under those two.

**Tests** (hypothesis where marked): `test_no_field_leaves_its_well_or_enters_an_exclusion`
(hypothesis over margins, exclusions, rotations); `test_chosen_fields_never_overlap`;
`test_the_greedy_takes_the_densest_field_first`;
`test_the_route_visits_every_field_once` (hypothesis);
`test_two_opt_never_lengthens_the_route` (hypothesis, against the
nearest-neighbour path); `test_wells_follow_the_scan_order`;
`test_another_objective_scales_the_field`; `test_travel_time_is_none_without_timings`;
the plan of #194 lists the rest. **Failure modes**: FM-73, FM-74, FM-98,
FM-104, FM-118, FM-121, FM-124.

## 12. Timing (#24)

`smc/plugins/timing/algorithm.py` and `plugin.py`, entry point
`timing = "smc.plugins.timing.plugin:TimingPlugin"`, slot `timings`. A port
of `timing.py` with its 19 tests; `Budget` and `plan()` stay in
`algorithm.py`. `TimingsResult` (§3.5, `slots/timings.py`) is merged and does
not change: `scan-plan` and `route` already read it.

```python
class TimingParams(PluginParams):
    repeats: int = Field(3, ge=1, le=20)
    distances_um: tuple[float, float] = (200.0, 9000.0)
    with_autofocus: bool = True
    channels: tuple[str, ...] = Field((), max_length=32)
```

`requires = (XYStage, Camera)`, `reads = ()`, `reads_optional = ()`,
`provides = "timings"`. `distances_um` is `(short, long)`: each in `(0,
50 000]` and strictly increasing, since two equal distances fit no line
(`fit_line` would return their mean as an overhead and a rate of 0, with no
warning). `channels` holds no empty name and no repeat (a repeat would
overwrite its own entry in `channel_ms`).

**Refined while planning #24** (measured 2026-10-29 on the demo and on
`FakeCore.demo_like()`, Python 3.13.0, pymmcore-plus as in the venv):

- **What the demo costs.** A 200 µm move reads 25 ms, 9000 µm 904 ms (the
  demo stage moves at 10 mm/s: the fit is an overhead of about 5 ms and
  100 ms/mm). A snap reads 11 ms at a 10 ms exposure. `engage()` returns
  `True` in 0.1 ms, from off and while on. The demo has `Autofocus` and
  `Channels` (`Cy5`, `DAPI`, `FITC`, `Rhodamine`; current `DAPI`); a switch
  reads 0.1 to 0.3 ms. `limits_um()` is `None`. The defaults take 5.5 s of
  stage time on the demo.
- **Stage.** `xy.wait()`, then `start = xy.position_um()` (FM-85); a start that
  is not finite refuses the run before anything moves (FM-125). The probe runs
  **after** the autofocus section and the switch-off of *PFS across a well's
  wall* below (#513). For each
  distance, `repeats` times: `ctx.raise_if_stopped()`, the timed
  `move_to_um(start.x_um + s·d, start.y_um)`, `ctx.raise_if_stopped()`, the
  timed `move_to_um(start.x_um, start.y_um)`. `s` is `+1`, or `-1` when the
  soft limits (`limits_um()`) put `start.x_um + d_long` outside the X travel and
  `start.x_um - d_long` inside it; when neither fits, the run is refused before
  anything moves, with the limits, the start and the distance in the text. With
  limits `None` the moves go `+X` and `assumed` says `the stage reports no soft
  limits: the probe moves were not checked against its travel`. The timed call
  is the facade's `move_to_um`, which returns once the stage has arrived: the
  cost the scan pays. The model's distance of a point is the **median of the
  distances the stage read back** (FM-142), not the commanded one, and its time
  is the median of its `2·repeats` samples. A move whose readback distance
  differs from the one it was asked by more than `max(5 µm, 2 %)`, or is not
  finite, is not a measurement of that distance: the loop completes (the stage
  is back at the start), then the run fails with a `PluginRunError` that says
  how far the stage went. The line fit is `fit_line`, clamped at 0, as in the
  port.
- **Autofocus.** Read **before any move**: `Autofocus` present, `with_autofocus`,
  `is_engaged()` and `is_locked()`. The `is_locked()` read is what makes the
  stand's offset a *seen* offset on a stand that declares
  `engage_drives_z_to_offset` (m2 §12 D1; a `disengage()` does not forget it),
  so the engage below is allowed there. Measured iff all four hold. Then,
  **before the stage probe** and with the stage where it was found (#513),
  `repeats` times: `ctx.raise_if_stopped()`; `is_engaged()`: if it is no longer
  on, something else switched it off (the operator, or a lost lock that the
  protocol answered), so the loop **does not switch it on** (FM-129) and stops;
  `disengage()`, then the timed `engage()`. The first sample that does not lock
  (`engage()` returns `False`) or whose `engage()` is refused
  (`SafetyRefusedError`: nothing was sent) **ends the section**: another sample
  would wait the whole lock timeout again, and a search drives Z. `refocus_ms`
  is then `ASSUMED_REFOCUS_MS` (400) and `assumed` says why, how many samples
  locked and their median (the median may exceed 400). Every other error
  propagates, a halt and an excursion among them (FM-64): the port's `except
  Exception` took them for "did not lock". Autofocus present but not measured
  (`with_autofocus` false, off, or on but not locked): `refocus_ms = 400`,
  assumed, saying which. Autofocus absent: `refocus_ms = None`. After the
  section, if the plugin switched the autofocus off and it did not lock again,
  it stays off and `assumed` says `the autofocus was switched off for the
  measurement and did not lock again; engage it again before the scan`; the
  plugin never engages it again after a non-lock (FM-88).
- **PFS across a well's wall (#513; m5 §17.12 D18).** **Merging this decides
  it.** Measured on `main` dd1b473 (2026-11-16, `fake_microscope` with the
  autofocus engaged and locked, `repeats=2`): every `setXYPosition` of the
  probe came before the first `enableContinuousFocus`, so the default 9000 µm
  probe carried a locked PFS past a 24-well well's radius (7.8 mm) and over the
  walls of a 96-well plate, with no guard: FM-223's hazard, which §5.6 and §5.7
  removed from every other tool that moves the stage across a wall. The rule
  for `timing`:
  - **The order of `run`**: the refusals that come before anything moves (the
    dry run, the channels, the start, the soft limits) and the autofocus read
    above, unchanged; then the autofocus section (when measured); then
    `ctx.raise_if_stopped()`; then §5.7 D1's `switch_off_autofocus(_NAME,
    autofocus, ctx)` from `plate_walls/loop.py`, with its three calls, texts
    and failures unchanged; then the probe, the snaps and the channels. All of
    it inside the `try` whose handler says what was left: the section before
    the switch-off may have left the autofocus off. Measured on a prototype of
    this order (same stand): the five `enableContinuousFocus` lines came before
    the first `setXYPosition`, and the run ended with PFS off.
  - **Every engaged autofocus is switched off, timed or not**: `with_autofocus`
    false, on and searching (`is_engaged()` decides, as in §5.6), a lock
    section that left it on. One that is off is left alone and nothing is
    said; no autofocus, no call.
  - **Never engaged again** (§5.7 D1, FM-88): the run ends with PFS off. Said
    twice: `switch_off_autofocus`'s own WARNING, and `AUTOFOCUS_OFF_LINE` as the
    **first** `assumed` line, before the soft-limits line, so that `scan-plan`
    carries it (`timings: <line>`) and the page's strip shows it. The autofocus
    is no longer left "as it was found": the tests that asserted it locked or
    untouched at the end now assert it off.
  - **A switch-off that cannot be made or read back fails the run before the
    stage moves** (FM-19), with §5.7 D1's texts. Their "nothing moved" is the
    stage: when the lock was timed first, its samples drove Z only to where
    PFS held it, at the start.
  - **Two meanings, two flags.** The lock section's own `left.autofocus_off`
    (it did not lock again) is read into a local before the switch-off, and
    that local alone decides the normal end's `_LEFT_OFF` WARNING and line. A
    switch-off made here then sets `left.autofocus_off`, so a stop, a halt or a
    fault during the probe, the snaps or the channels says `the autofocus was
    switched off by this run and is left off, not engaged again: engaging
    drives Z`, and a normal end does not say `did not lock again`.
  - **Progress**: when measured, `autofocus lock` is the first step, before
    `stage <d> µm`; the count does not change.
  - **Not chosen**:
    - *Switch off first, probe, then time the lock at the start, so that the
      run ends locked as it was found*: every sample's engage would follow a
      9 mm round trip whose return is only warned about beyond 5 µm, the
      plugin would engage a PFS it switched off for a move (a restore of a
      following device after a move, which §5.6 and §5.7 leave to the
      operator), and the first sample would have to tell the plugin's own
      switch-off from the operator's (FM-129). A follow-up if the owner wants
      the stand to end locked.
    - *Keeping the probe inside a well* (a shorter long distance): the long
      probe is the well-to-well move whose cost the scan plan needs.
    - *Refusing to start with PFS on*: §5.6's reason, and with PFS off the
      lock cannot be timed.
- **Snap and channels.** `snap_ms` is the median of `repeats` bare snaps, at the
  channel and exposure the stand has. With `channels`: the stand needs
  `Channels` and every name must be one of `names()`, else the run is refused
  before anything moves or switches. The channel found is `current()`; the
  names are visited in the order given, except the one equal to the channel
  found, which goes **last**, so that every timed switch changes channel (a
  switch to the channel already selected can cost nothing and would pull the
  median down). Per name: `ctx.raise_if_stopped()`, the timed `select(name)` (one
  switch sample), then `repeats` timed snaps whose median is `channel_ms[name]`.
  When the only name is the channel found, nothing is selected,
  `channel_switch_ms` is `None`, and `assumed` says no switch was timed.
  `channel_switch_ms` is the median of the switch samples, or `None` with no
  `channels`. A `current()` of `None` (the stand matches no channel) cannot be
  restored: a WARNING says the stand is left on the last channel, and the run
  goes on. After a **normal** end, a stand not on the channel found is selected
  back to it (a restore that raises propagates). `samples` counts the timed
  operations whose median is in the result: `4·repeats` (stage), `repeats`
  (autofocus, when measured), `repeats` (bare snaps), and per channel `repeats`
  snaps plus the switch samples.
- **Not normal.** After a stop, a halt or a fault nothing is restored and
  nothing is caught (FM-88, FM-64): a WARNING per thing left, each read in its
  own `try` (the stage between its two moves: where it is and where it started;
  the autofocus the plugin switched off; the channel it left the stand on). A
  stop is the `StopRequested` of `ctx.raise_if_stopped()`, so the record is
  `stopped` and no slot is filled.
- **Dry run** is refused with a `PluginRunError`: the calls that would be timed
  are skipped, and their durations are not the stand's. No checkpoint is kept:
  a stopped timing is measured again, and nothing half-done is stored (FM-106).
- **Clock.** `time.perf_counter` through a module attribute `_clock` that the
  helper `_time_ms(fn)` reads at call time, so a test replaces it
  (`time.monotonic` ticks every 15.6 ms on Windows).

```python
ASSUMED_CHANNEL_SWITCH_MS = 100.0
ASSUMED_REFOCUS_MS = 400.0


def fit_line(points: Sequence[tuple[float, float]]) -> tuple[float, float]: ...
def channel_cost_ms(timings: TimingsResult, channel: str) -> float: ...
def position_ms(
    timings: TimingsResult,
    channels: Sequence[str],
    move_um: float = 0.0,
    *,
    refocus: bool = True,
) -> float: ...
def describe_timings(timings: TimingsResult) -> list[str]: ...
def plan(
    timings: TimingsResult,
    channels: Sequence[str],
    interval_s: float,
    *,
    requested: int = 0,
    move_um: float = 2000.0,
    refocus: bool = True,
    headroom: float = 0.8,
    duration_h: float = 0.0,
) -> Budget: ...
```

```python
@dataclass(frozen=True, slots=True)
class Budget:
    per_position_ms: float
    interval_s: float
    positions: int
    requested: int = 0
    duration_h: float = 0.0
    assumed: tuple[str, ...] = ()
```

`Budget` has the port's properties `timepoint_s`, `fits`, `timepoints`, `duty`
and `describe()`. `fit_line` is the port's `_fit_line`, public. The three
functions replace the methods of the port's `Timings`, which is now
`TimingsResult`. `channel_cost_ms` is the channel's measured cost, else the
mean of the measured channels, else `snap_ms` (the port returned 0, which
counted an exposure as free). `position_ms` is `move_ms(move_um)`, plus
`refocus_ms` when `refocus` and it is not `None`, plus, for each channel,
`channel_switch_ms` (`ASSUMED_CHANNEL_SWITCH_MS` when it is `None`) and its
cost; with no channel, one `snap_ms` and no switch. `plan` raises `ValueError`
for an `interval_s` that is not finite and positive, a `headroom` outside
`(0, 1]`, or a `requested`, `duration_h` or `move_um` that is not finite and at
least 0 (FM-32; the port clamped a headroom). `Budget.assumed` is the timings'
own `assumed`, plus a line for the switch cost that `plan` assumed and one for
each channel whose cost is a mean or a bare snap. A per-position cost of 0
gives `positions = 0`, as in the port. `describe_timings` is the port's
`Timings.describe`: the move model, the refocus (`not applicable: no
autofocus` for `None`), the switch (`not measured` for `None`), each channel,
the snap, and the assumptions; the plugin logs it at INFO (`smc run -v`).
There is no CLI command or page for `plan` in M3 (the scan takes one channel
per field and has no interval): a program calls it, and a surface for it is a
later issue.

`scan-plan`'s plugin carries the timings' `assumed` into the plan's own
`assumed` as `timings: <line>`, one per line, whenever it computes an
estimate: an estimate whose refocus was assumed must not read as measured.

**Tests** (the plan of #24 lists them): the port's twelve pure tests and its
seven loop tests (the demo ones on the facade, the `FakeCore` ones on
`fake_microscope`); a fake clock and a stage that advances it by a known cost
make the fit exact (FM-124); a stage that stops short (FM-142); a PFS that
never locks (FM-88, FM-118); a PFS switched off from outside (FM-129); a halt
during the engage (FM-64). **Failure modes**: FM-12, FM-19, FM-43, FM-44,
FM-64, FM-85, FM-88, FM-118, FM-124, FM-125, FM-129, FM-142.

## 13. The static report (#195)

`smc/plugins/report/svg.py`, `render.py` and `plugin.py`, entry point
`report`. `svg.py` holds the drawing primitives (numbers, escaping, colours,
paths, the subsample), `render.py` the page; both are pure and import
nothing of `smc.hardware`.

```python
class ReportParams(PluginParams):
    max_cells_drawn_per_well: int = Field(2000, ge=0, le=20_000)
```

`requires = ()`, `reads = ("scan-plan", "scan", "cells", "density")`,
`reads_optional = ("route",)`, `provides = "report"`.

```python
def render(
    *,
    plan: ScanPlanResult,
    scan: ScanResult,
    cells: Sequence[Cell],
    density: DensityResult,
    route: RouteResult | None,
    title: str,
    facts: Sequence[tuple[str, str]],
    assumed: Sequence[str],
    max_cells_drawn_per_well: int,
) -> str: ...
```

**One HTML file**, `report/<token>.html`, written UTF-8 through
`write_atomically`, with `<meta charset="utf-8">`, inline SVG and CSS,
**no script and no external URL** (it opens offline on the microscope PC
and attached to an issue). It shows:

1. A header: `title`, then a table of facts (the plate, the objective, the
   wells scanned, the fields taken and failed, the cells found, then the
   `facts` the plugin passes, §13 *Refined*), and every `assumed` line of the
   upstream results, labelled by stage by the plugin (`scan-plan: …`).
2. The plate map, one per label: each well drawn in stage µm (Y up), its
   fill the density per mm² on one sequential scale per label, the value
   written in it, a legend; unscanned wells outlined only.
3. The density table (well × label: count, per mm², area, failed
   fields).
4. Per scanned well: the frames' footprints, the cells as dots coloured by
   label (at most `max_cells_drawn_per_well`, a deterministic
   subsample, the caption saying how many are drawn), and, with a route,
   the chosen fields as rectangles with their order and the route's line.
5. With a route: the route across the plate, its length and `travel_s`.

Every text from a result goes through `html.escape`.

**Refined while planning #195** (measured 2026-10-28 on a prototype that is
not committed, Python 3.13, pymmcore-plus 0.18.1, useq-schema 0.9.2;
rendered by Google Chrome headless on macOS, not by Edge, Firefox or Safari):

- **The signature gained `facts`.** The header asks for the run document's
  file name, the profile and a date, which no argument of the first
  signature carried. `facts` is a sequence of `(name, text)` rows that the
  plugin builds and `render` prints after its own rows, escaped: `("Run
  document", ctx.run_doc.name)`, `("Profile", …)`, `("Generated", "2026-10-28
  14:05 UTC")`, `("Detector", "<weights file name> (sha256 <12 hex>), score ≥
  0.5, merge radius 5 µm, cpu")`. **"Generated", not an experiment date**: no
  record carries the date of the imaging, and the report does not invent one.
  The time lives in the plugin, so `render` is a pure function of its
  arguments (the same records give the same bytes). The file name needs the
  one **addition to §1.4**: `RunContext.run_doc: Path`, the path the runner
  was given (the context already held it, privately, for `save_checkpoint`); a
  plugin reads its `.name` and never writes it. Only the name goes into the
  report, never a path (FM-50: a report is attached to issues).
- **Size, measured.** 96 wells, 305 fields each (29 280 footprints), 2 000
  cells each: **4.7 MB** with one `<path>` per label and well (a dot is the
  subpath `M<x> <y>h0.1` stroked with a round cap, 16 bytes a cell), **12.2
  MB** with one `<circle>` per cell; at 5 000 cells 9.2 MB against 27.9 MB
  (and about 480 000 elements for a browser to lay out). The footprints of a
  well (305 parallelograms in one `<path>`) are 17 kB; building the whole
  string takes 0.1 to 0.3 s. So: one path per label and well, never an
  element per cell. A cap per well is no bound on the page (FM-74: `20 000`
  cells × 96 wells is 1.9 million dots), so `render` also holds a **total
  of 300 000 dots** (`MAX_CELLS_DRAWN_TOTAL`, 4.7 MB of dots): each scanned
  well draws at most `min(max_cells_drawn_per_well, MAX_CELLS_DRAWN_TOTAL //
  scanned_wells)`, and the caption of a well that was cut says `drawn of
  total`. The default is 2 000, not 5 000: at 320 px a well holds 2 000 dots
  at 18 % coverage and 5 000 at 44 %, where the dots stop telling a density
  from another. The footprints and the route's fields are not capped: each is
  a frame the scan took (a TIFF on disk) or a position of the route's own
  record.
- **The subsample is exact and deterministic**: with `n` cells to draw in a
  well and a cap `c < n`, the cells at indices `(i * n) // c` for `i` in
  `range(c)` (distinct, increasing, exactly `c`), in the order of the cells
  file, so frames are thinned evenly and the same records give the same
  page. `c = 0` draws none and says so.
- **Only the cells density counted are drawn**: those `WellGeometry.contains`
  puts inside the well (the cells that `outside_well` counts are not drawn,
  and the caption gives their number), so an uncapped panel holds exactly
  `DensityWell.counts[label]` dots per label.
- **Coordinates.** A well's panel has the well's centre at the origin and Y
  down: a point `(x, y)` of the stage is drawn at `(x − cx, cy − y)`, a
  number rounded to 0.1 µm (`-0` is written `0`, a value that is not finite
  is a `ValueError`, §13 *Refused*). The plate map and the route map have one
  origin for the whole plate, Y flipped the same way, so A1 is at the top
  left when the stage's Y of row A is larger than that of row B (measured on
  a plate turned by 0.8°). **No `transform` flips a group**, because text in
  it would be mirrored. A footprint is `footprint(x, y, matrix=…,
  image_shape_px=…)` of the **scan** (a frame is what the scan saw, FM-124),
  at the stage's readback (as the frame's own `well_dx_um`, `well_dy_um` say
  it, §8 *Refined while planning #430*, or `x − cx`, `y − cy` for a frame that
  has none), drawn as one closed polygon; a **failed** field,
  which has only its target, is drawn the same way, dashed; a chosen field of
  the route with the **route's** matrix and frame shape (another objective is
  another field). A square well is a polygon of its four corners turned by the
  plate's rotation, a round one a `<circle>`. A dot's diameter is
  `max(0.012 × the well's width, 12 µm)`.
- **Colours.** The label colours are the Okabe-Ito set by the label's index
  in `density.labels` (`#D55E00`, `#0072B2`, `#009E73`, `#CC79A7`, `#E69F00`,
  `#56B4E9`, `#7A7A7A`, cycling), so a legend and a dot agree. The scale of a
  label is white to its colour, linear from 0 to the largest density of that
  label among the scanned wells: `mix = 0.10 + 0.90 × t`, so that a well of
  density 0 is paler than any other but not white, and different from an
  unscanned well, which has no fill. The value is written in black or white,
  whichever has the larger WCAG contrast with the fill (black when the fill's
  relative luminance is above 0.179), so at least 4.58 : 1 on every step. The
  legend is five swatches (`t` = 0, 0.25, 0.5, 0.75, 1) with their values.
  No `linearGradient`, no `pattern`, no `url(#…)`: a fragment is the only kind
  of reference in the file. A value is written with no exponent (`1234`,
  `45.6`, `0.12`: whole numbers from 100, one decimal from 10, two below), and
  not at all on a plate of more than 384 wells (the table and the `<title>`
  of the well hold it).
- **Two unknowns are not one zero.** `per_mm2 is None` with `fields == 0` is
  written *no frame: unknown*; with `fields > 0` (a field smaller than the
  area grid's resolution: the sampled zero of FM-138) it is written *area
  below the grid's resolution (<g> µm)*; a measured 0 is `0`. The header
  states the area grid and that an edge is known to within half a step (from
  `density.assumed`).
- **What a reader can verify** (and the tests do, through
  `html.parser`, with no browser): the page is HTML that balances; every
  `<svg>` has `role="img"` and an `aria-label`; the data hooks are
  `data-` attributes and classes, fixed: `table.density` with one
  `tr[data-well]` per reported well; `svg.plate-map[data-label]` with one
  `g.well[data-well][data-state]` (`density`, `unknown` or `unscanned`) and
  `data-value` for a density; `section.well-detail[data-well]` with, in its
  `svg`: `path.frames[data-n]`, `path.failed[data-n]`,
  `path.cells[data-label][data-drawn][data-total]` and, with a route,
  `path.field[data-order][data-name]` and `polyline.route-well`; `svg.route-map`
  with `polyline.route[data-stops]`. A well's panel is linked from its map
  entry by `<a href="#w<k>">`, `k` the well's index in `density.wells`, never
  built from text.
- **Text is escaped by one function** (`html.escape`, `quote=True`), and
  nothing from a record is used as an `id`, a class, a style or a number
  without passing `num`. Free text from a record is: the plate and objective
  names, the labels, a route stop's `name`, every `assumed` line, `title` and
  `facts`. A well's name is not free (it must name a well of the plate, or
  `well_geometry` refuses it). The CSS is one static `<style>`, with
  `font-family: system-ui, "Segoe UI", sans-serif`.
- **Refused** (a `ValueError` of `render` that ends `; run <stage> again`,
  which the plugin turns into a `PluginRunError`): a well that is not on the
  plate (`scan-plan`); a coordinate or a size that is not finite, in the
  plate's registration, a frame, a cell or a stop (the stage that holds it;
  the plate's `useq` model accepts `nan`, FM-114).
  The **plugin** refuses, before it draws, a set of records that do not fit
  each other (FM-111): density's labels are not the cells' classes; a
  density well whose `fields` or `failed_fields` differ from the scan's, or
  whose `sum(counts) + outside_well` differs from the number of cells the
  file holds for it (run `density` again); a cell in a well density does not
  report; a route with a label the cells do not have or a stop in a well
  density does not report (run `route` again). A cells file that no longer
  matches its result is `load_cells`' `ValueError`: run `cells` again.
- **Written** as `<token>.html` under `report/`, a new token for each run; a
  write that fails says what is kept (`AtomicWriteError.kept`) and that
  `report` is to be run again, since nothing is resumed. A stop ends the stage
  before the write. A dry run writes the report (nothing in it needs the
  stand).

**Tests** (the first five were this section's first list; the fourth is
renamed because a well's name cannot carry markup):
`test_the_report_is_one_file_with_no_script_and_no_url`;
`test_every_scanned_well_appears_with_its_density`;
`test_text_with_markup_is_escaped_wherever_it_is_shown`;
`test_the_report_without_a_route_says_so`;
`test_the_cells_drawn_are_capped_and_the_caption_says_so`; and, from FM-124,
`test_footprints_use_the_scans_matrix_and_frame_not_the_plans`,
`test_the_cells_drawn_are_the_cells_density_counted`,
`test_route_fields_are_drawn_in_the_routes_frame`,
`test_the_total_of_cells_drawn_is_bounded_whatever_the_cap`,
`test_a_non_finite_coordinate_is_refused_naming_the_stage`; the plan of #195
lists the rest. **Failure modes**: FM-21, FM-24, FM-38, FM-50, FM-73, FM-74,
FM-98, FM-111, FM-114, FM-124, FM-125, FM-131, FM-138, and two new entries
(markup built from a result's text; an output bounded per unit but not in
all).

## 14. The NIS-Elements export (#196)

`smc/plugins/nis_export/format.py` and `plugin.py`, entry point
`nis-export`. The format is the one of a real XY position list (multipoint)
that NIS-Elements 6.20 exported on the Ti2-E on 2026-10-29 (#196); what
was measured and decided from it is under *Refined while planning #196*
below.

```python
SUFFIX: str


@dataclass(frozen=True, slots=True)
class NisPosition:
    name: str
    x_um: float
    y_um: float
    z_um: float | None
    pfs_offset: float | None


def encode(positions: Sequence[NisPosition]) -> bytes: ...
def decode(data: bytes) -> tuple[NisPosition, ...]: ...
```

```python
class NisExportParams(PluginParams):
    out: Path | None = None
    overwrite: bool = False
```

`requires = ()`, `reads = ("route",)`, `provides = "nis-export"`. The
positions are the route's, in order. `out=None` writes
`nis-export/<token><SUFFIX>`; an `out` elsewhere (a folder NIS reads) is
written there, refused when it exists and `overwrite` is false, and stored
as its absolute POSIX path. `z_mode` says which of `z_um` and
`pfs_offset` the format carries. **Acceptance** is #196's: the
sample's structure round-trips (`decode(encode(x)) == x` and the sample
decodes), and the owner loads one export into NIS on the stand.

**Refined while planning #196** (measured 2026-10-29 on the sample,
`local/nikon-positions/multipoints.xml`, 8846 bytes, 10 points, with a
prototype that is not committed, on Python 3.13 and 3.10):

- **The file.** UTF-16 little-endian with a byte-order mark (`FF FE`), no
  line break anywhere, none at the end. The text is the declaration
  `<?xml version="1.0" encoding="UTF-16"?>`, then `<variant
  version="1.0"><no_name runtype="CLxListVariant">`, two flags
  `bIncludeZ` and `bPFSEnabled` (`runtype="bool"`, `value="true"` or
  `"false"`), one `Point00000`, `Point00001`, … per position (five digits,
  from 0, `runtype="NDSetupMultipointListItem"`), and
  `</no_name></variant>`. Every leaf is `<tag runtype="…" value="…"/>`,
  `runtype` first, no space before `/>`. A point holds, in this order:
  `bChecked` (bool), `strName` (`CLxStringW`), `dXPosition`,
  `dYPosition`, `dZPosition`, `dPFSOffset` (`double`), `baUserData`
  (`CLxByteArray`, `value=""`). A double is written with 15 decimals
  (`f"{v:.15f}"`: `-11613.300000000001091`).
- **What the sample says about units.** The positions are those of a 96-well
  plate in µm (X −13 000 to −4 000, Y 3 500 to 9 800, Z 4089.0 to 4089.12),
  on the same 0.1 µm steps as Micro-Manager's readings of this stage
  (`-28779.100000000002` in session 1). `dPFSOffset` is 9370 in every point
  although `bPFSEnabled` is false: NIS writes its current offset whatever
  the flag. 9370 is also the offset Micro-Manager's `PFSOffset` read in
  session 1 ("left from earlier use", FM-118), so the two share a unit.
  That NIS shares Micro-Manager's origin and direction of X, Y and Z is
  consistent with these numbers and **not measured**.
- **The encoder reproduces NIS's bytes.** With the sample's own values
  (offset 9370 included), the prototype's output equals the sample byte for
  byte except the `bPFSEnabled` flag it set; with the offset absent it
  differs only in the ten `dPFSOffset` values (below).
- **A flag carries the field.** `encode` sets `bIncludeZ` when every
  position has `z_um`, `bPFSEnabled` when every one has `pfs_offset`, and
  refuses a list where only some have one (`ValueError`): a list NIS reads
  with one flag cannot say that a value is unknown for one point.
  `decode` reads `dZPosition` as `z_um` only under `bIncludeZ`, and
  `dPFSOffset` as `pfs_offset` only under `bPFSEnabled`, else `None`. A
  field without its flag is written as `0.000000000000000`, a number that
  is plainly no reading; the sample's unused 9370 is not reproduced.
- **The plugin's three modes.** `pfs-offset` when every route position has
  both values (both flags true), else `z` when every one has `z_um` (Z
  only), else `none` (neither): the route's per-stop `None` (§11, #232)
  becomes one mode for the whole list, and `assumed` names how many
  positions lacked the value that decided it.
- **Round trip.** `float(f"{v:.15f}") == v` for every `|v| >= 10` (0 of
  100 000 random values failed) and not below (26 % failed in `[1, 10)`,
  off by less than 1e-15 µm). `decode(encode(x)) == x` is exact for the
  stage's values (Z and the offset are thousands, X and Y are within 10 µm
  of 0 only at the stage's centre) and within 1e-15 below 10.
- **The sample is committed as a test fixture**, under `tests/data/nis/`,
  marked `binary` in `.gitattributes` and excluded from pre-commit's
  `end-of-file-fixer` and `trailing-whitespace`: `identify` tags a `.xml`
  as text, and `end-of-file-fixer` appended one byte to the sample
  (8847 bytes, an odd length that no UTF-16 decoder reads), measured with
  the hook's v6.0.0.

Not verified: that NIS-Elements 6.20 loads a file this encoder wrote, in
each mode (a `pfs-offset` list sets both flags, which the sample does not
show), and that a stop exported this way is the field the scan imaged.

*Amended by §26 (#392)*: in `pfs-offset` mode, `assumed` gains a line when a
stop's offset was derived by `route` (§26.5).

*Amended by #919*: a point's `strName` is `xy<NNN>_<route name>`, made by the
plugin (`_point_names`) and not by `route` or `encode`. `NNN` is the point's
1-based place in the list, which is NIS-Elements' XY index, zero-padded to
`max(3, len(str(n)))` digits so that the names sort in list order up to the
100 000 positions the format numbers (measured: n = 1, 6, 99, 100, 999, 1000,
99 999 and 100 000 give `n` distinct names that sort as written and decode
back unchanged). NIS-Elements splits an acquisition into one file per position
and names each file after the position's name, and `route`'s `k` starts again at
0 in every well (§11), so two wells gave two files of one name (HSClass002,
2026-12-02). `RoutePosition.name`, the run record, the report and the plate
page keep `<well>_r<k:03d>`; the route's name is inside the exported one, so
the stop is still found. The index is the position in the list, which
`_require_numbered` makes equal to `order`. Not verified: that NIS-Elements 6.20
shows these names and splits its files with them as given (joins #198).

*Amended by #973*: the owner's reference export of two positions in two
wells. On 2026-12-11 the owner exported from NIS-Elements 6.20 at the Ti2-E
two positions taken in two different wells (`multipoints_2wells_2positions.xml`,
attached to #973: 2100 bytes, sha256
`8b1cc425da81f67d89935d57b0d5c823889fbd3d435f307e743685fe64fd8f29`); the build
keeps it as `tests/data/nis/nis-elements-6.20-multipoints-2wells-2positions.xml`.
It holds nothing private (read 2026-12-14: the names are empty, there is no
path, user name or serial, only the coordinates). Read against `decode` and
`encode` (measured 2026-12-14, Python 3.13):

- **A list of several wells is the same flat list.** Nothing marks a well or a
  group. The file is, to the byte, §14's own skeleton: UTF-16 with a byte-order
  mark and no line break, `<variant version="1.0">`, the `CLxListVariant`, the two
  flags, then `Point00000` and `Point00001` of seven leaves in §14's order, each with
  its `runtype`, every double with fifteen decimals. `decode` reads it unchanged,
  and the elements, their order and their attributes are the ones `encode`
  writes. The well of a position is in no element: it is only in the name smc
  gives it (#919). The reference comes from NIS-Elements' XY list; whether its
  well-plate loader writes another structure is not shown by this file.
- **The two flags are two choices of the NIS user.** The first sample (§14, #196)
  has `bIncludeZ` true and `bPFSEnabled` false; this one, exported with PFS on, has
  `bIncludeZ` **false** and `bPFSEnabled` **true**, and its `dPFSOffset` is the offset
  of each position (17637 and 17626), not one value left on the stand (the
  first sample's 9370). Its `dZPosition` holds the Z of each position (4092.6,
  4091.2) under the false flag, as the first sample's `dPFSOffset` held 9370
  under its false flag. `bIncludeZ` and `bPFSEnabled` both true, which `pfs-offset`
  mode wrote, has been seen in no file.
- **The names are empty**, as in the first sample: nobody named the positions, so
  the file says nothing for or against `xy<NNN>_<route name>`.
- `encode` of the reference's two positions (names empty, `z_um` `None`, the
  offsets set) is the file but for its two `dZPosition`, which `encode` writes as
  0 under a false flag (the rule of *A flag carries the field*).

**Decided by #973.** The `pfs-offset` mode writes the pair NIS-Elements wrote
with PFS on: `bIncludeZ` false, `bPFSEnabled` true, each position's offset, and
`dZPosition` 0 as under any false flag. Everything else is unchanged: the rule
that picks the mode (every stop has `z_um` and `pfs_offset`), the `z` and `none`
modes, the names, `NisPosition`, `encode`, `decode`, `NisExportParams` and
`NisExportResult` (`z_mode` is still `pfs-offset`, no value or parameter is
added, so a record written before reads as before). Why: it is the only list
NIS-Elements itself wrote with PFS on, and the pair smc wrote before was a
conjecture no file showed; a list that names a Z beside an offset asks NIS to
drive Z and PFS together, which smc's own layer never does (the Z↔autofocus
interlock); and no `pfs-offset` list was ever loaded (the 10× list of session 5
was exported, not loaded: `docs/hardware/nikon-ti2.md`, *Cells and the
deliverable*), so no one relies on the old pair. A record written before says in
its `assumed` that both flags were set; one written after says the line below, so
the two are told apart by that line. The line replaces `_BOTH_FLAGS`:
`the list carries each position's autofocus offset and no Z
(bPFSEnabled true, bIncludeZ false, dZPosition written as 0), as in the list
NIS-Elements exported with PFS on (2026-12-11); that NIS-Elements drives each
position to its offset is not verified`. Writing each stop's own Z under the false
flag, as NIS does, would leave only the names different from the reference; it
is not done, because it changes `encode`'s rule for a field without its flag, and
the owner may ask for it.

Allowed to differ from the reference, for the same two positions: `strName` (smc's
names, the reference has none: names are #919's addition) and `dZPosition` (0
under a false flag, the reference's Z of the position), and nothing else. Not
verified (the owner, at the Ti2-E): that NIS-Elements loads smc's list of two
wells, its points on the objects; that it shows and splits by the names; and that,
with `bPFSEnabled` true and `bIncludeZ` false, it drives each position to its
offset.

## 15. The plate page (#197)

ADR-0006, Panel, a view only. `src/smc/ui/controller.py` (no Panel
import), `src/smc/ui/plate_page.py` (Panel), and the command `smc ui
plate`.

```
smc ui plate [-p PROFILE] --run-doc PATH [--port 5006] [--dry-run]
```

It checks `--run-doc` as `smc run` does (§1.10, step 2), opens the stand
once for the page's life (one connection at a time), serves the page with
`panel.serve` on `localhost`, and closes the stand when the server stops.
Without the `ui` extra it exits 1 with `install the ui extra: pip install
-e ".[ui]"` (§15.3 fixes the order of its checks and its Ctrl-C).

### 15.1 The controller

```python
class PlatePage:
    def __init__(self, microscope: Microscope, run_doc: Path) -> None: ...

    selection: tuple[str, ...]
    refs: tuple[WellRef, ...]
    walls: tuple[WallTouch, ...]

    def view(self) -> PlateView: ...
    def select_text(self, text: str) -> None: ...
    def toggle(self, well: str) -> None: ...
    def capture_centre(self, well: str) -> WellRef: ...
    def capture_wall(self, well: str, side: str) -> WallTouch: ...
    def run(self, plugin: str, params: Sequence[str]) -> None: ...
    def stop(self) -> None: ...
    def status(self) -> PageStatus: ...
    def close(self) -> None: ...
```

- **Every action is a plugin run with the CLI's strings**: `run(plugin,
  ["key=value", ...])` goes through `load`, `parse_params` and
  `run_plugin(..., stop=<event>, on_progress=<queue>.put)` in one worker
  thread, so each button has its `smc run` equivalent (principle 5). A
  second `run` while one is running raises `RuntimeError` ("<plugin> is
  running"). Errors are kept as their one-line text in `status()`, never
  as the exception (FM-98).
- `select_text` uses `parse_wells`; `toggle` adds or removes; the
  selection becomes `scan-plan`'s `wells` (`A1,B3,...`). It starts from
  the latest `scan-plan` record's `params`.
- `capture_centre` and `capture_wall` read `XYStage.position_um()` and
  append to `refs`/`walls`, which start from the latest
  `plate-registration` record's `params`; **Calibrate** is `run(
  "plate-registration", [plate=..., refs=<JSON>, walls=<JSON>])`, **Go
  to** is `goto-well`. Since #295 a capture is refused while an activity other
  than the page's live goes, or while a drive action waits or runs during live,
  so the position it records is where the stage rests (m5 §6.3).
- `stop()` sets the stop event, then `microscope.stop()` (the emergency
  stop of M1 §13), in that order.
- `view()` is a pure snapshot built from a fresh `RunDocument.load_or_new`:
  every well (`well_geometry` of the `plate` slot, or of the nominal plate
  before one exists), the selection, the density per label when `density`
  is usable, the route's points when `route` is, and the checklist of the
  slots of §2.2 with `unusable`'s reason for each. The stand's state (the
  stage position, the objective, the autofocus state) is `status()`'s, not
  `view()`'s: they refresh at different rhythms (§15.3).

### 15.2 The page

One page, ADR-0006's layout: the status strip (XY, objective, PFS, light,
**STOP** always visible); the plate map, a Bokeh figure in stage µm with
Y up (wells as circles or squares, selection filled, density as colour by
a chosen label, the route as a line, the stage as a cross, names); click
modes *select* (default) and *drive* (`goto-well`, an explicit toggle,
`nikon-control`'s "armed mode"); the tools in workflow order, each with
its key parameters and an *advanced* fold from `describe_params`, a Run
button and the progress; the run document as a checklist. A periodic
callback every second (§15.3) reads `status()`
on the server's thread (Bokeh models are not touched from the worker). A
browser session that ends (a closed or reloaded tab) does nothing: the
controller belongs to the server, not to a tab (§15.3). When the server
stops, `close()` runs `stop()` if a run is going, then nothing else; the
stand closes with the command. No turret control, no Z control: the page
offers none in M3.

**Tests**: the controller on `fake_microscope` and the demo, with stub
plugins through `EntryPoint`s (§1.12): `test_a_click_and_a_typed_range_build_the_same_selection`;
`test_run_goes_through_the_same_parameters_as_the_cli`;
`test_a_second_run_while_one_runs_is_refused`; `test_stop_sets_the_event_then_stops_the_stand`;
`test_captured_references_reach_plate_registration`;
`test_the_view_shows_why_a_stage_is_unusable`;
`test_a_drive_click_on_another_plates_map_moves_nothing`. The page itself:
`test_the_page_builds_on_the_demo` with `pytest.importorskip("panel")`;
CI's `test` job installs `.[dev,ui]` (#197 edits the workflow; `lint` keeps
`.[dev]`, so that `mypy` is proved without the extra, §15.3). **Failure modes**:
FM-98, FM-70 (the stop path takes no lock the worker holds), FM-44.

### 15.3 Refined while planning #197

Measured 2026-10-28 on throwaway prototypes that are not committed: Panel
1.10.0 with Bokeh 3.10.1 on Python 3.13.0 and Panel 1.9.4 with Bokeh 3.9.2 on
Python 3.10.10 (what `panel>=1.4` resolves to on each today), macOS,
`useq-schema` 0.9.2.

- **Without a browser** these work: `figure.on_event(Tap, f)` is called by
  `figure._trigger_event(Tap(figure, x=12.5, y=-3.0, sx=1, sy=2))` with the
  data coordinates; `source.data = {...}` replaces a source's data with no
  document; `pn.Column(...).get_root()` builds the Bokeh model; `button.clicks
  += 1` calls an `on_click` handler; `pn.state.add_periodic_callback(f,
  period=250, start=False)` returns a `PeriodicCallback`.
- **Serving**: `pn.serve({"": factory}, port=p, address="127.0.0.1",
  show=False, threaded=True)` returns a `StoppableThread`; `GET /` answers
  200 (11 to 16 kB) and a page of a button and a text holds no external URL;
  `stop()` returns at once, and on 3.10 `is_alive()` is still true right after
  it, so `join(timeout=10)` follows. **A taken port is silent**: the thread
  dies with an `OSError` traceback on stderr and `serve` has already returned.
- **A blocking `pn.serve` swallows Ctrl-C.** Bokeh installs its own SIGINT
  handler: `serve` returns normally (exit 0), no `KeyboardInterrupt` reaches
  the caller, and nothing in the caller says that the operator interrupted.
  With `threaded=True` and the main thread in a loop of `thread.join(0.1)`,
  SIGINT is a `KeyboardInterrupt` in the main thread (exit 130, the server
  stops in 0 s). Both Pythons, POSIX; Windows not measured (the 0.1 s slice is
  M1's FM-83 remedy).
- **Cost of a plate.** `well_geometry` for every well takes 0.2 ms (6 wells),
  1.7 ms (96), 22 ms (384) and **339 ms (1536)**; `all_well_positions` 5 ms for
  1536. 96-well wells are round; 384- and 1536-well wells are squares
  (`circular=False`). A view rebuilt every 250 ms would spend the 1536-well
  time four times a second.
- **mypy.** `mypy --strict` passes with Panel installed and not when `panel.*`,
  `bokeh.*` and `param.*` are `ignore_missing_imports` with `follow_imports =
  "skip"` (as torch, §9.0); without it, `pn.widgets.Button(...)` is a
  `no-untyped-call` with Panel installed and `import-not-found` without.
  `sys.modules["panel"] = None` makes `import panel` raise `ModuleNotFoundError`.
- **Names that warn.** Panel 1.9.4 and 1.10.0 raise a `PendingDeprecationWarning`
  for a widget's `name=` and for `Button(button_type=...)`. With `label=` and
  `color="danger"`, and with the figure, `circle`, `rect`, `scatter`, `line`,
  `LabelSet`, `ColorBar`, `LinearColorMapper(nan_color=...)`, `Accordion`, `Card`,
  `Toggle`, `Select`, `TextInput`, `pane.Markdown` and `pane.Bokeh`, a prototype
  builds under `warnings.simplefilter("error")` on both. The page uses those
  spellings, and its tests run with `PendingDeprecationWarning` as an error.
- **Not measured**: a real browser (the click that raises `Tap`, the periodic
  callback of a session, the look), Windows, RDP, a PC with no internet, and
  the cost of `Microscope.state()` on a real stand. The one-second tick runs
  it on Bokeh's server loop, the loop that also handles a click on STOP: a
  device read that hangs in a vendor SDK would delay the STOP click, whatever
  the lock (`state()` takes none, FM-16). The first hardware session times the
  tick on the Ti2-E. **Measured since** (Ti2-E session 2, #334): 0.4 ms idle,
  133 ms median and 464 ms at most while another thread snaps; §15.4 takes the
  read off the loop while an activity goes.

**The types** (`smc/ui/controller.py`, no Panel import):

```python
@dataclass(frozen=True, slots=True)
class WellView:
    well: str
    center_um: tuple[float, float]
    size_um: tuple[float, float]
    circular: bool
    rotation_deg: float
    selected: bool
    counts: dict[str, int] | None
    per_mm2: dict[str, float] | None
```

`counts` and `per_mm2` are the well's `DensityWell` values per label, `None`
when `density` is not usable or does not list the well; `per_mm2` is also
`None` where the density is unknown (area 0).

```python
@dataclass(frozen=True, slots=True)
class RouteStop:
    order: int
    well: str
    x_um: float
    y_um: float
```

```python
@dataclass(frozen=True, slots=True)
class CheckItem:
    slot: str
    optional: bool
    state: Literal["ok", "not run", "unusable"]
    reason: str | None
```

`state` is `not run` when the slot has no provider and `unusable` when
`RunDocument.unusable` gives a reason (its text, as it is); `reason` is `None`
for `ok`. The slots, in this order: `camera-calibration` (optional), `plate`,
`timings` (optional), `scan-plan`, `scan`, `cells`, `density`, `route`,
`report`, `nis-export`.

```python
@dataclass(frozen=True, slots=True)
class PlateView:
    plate: str
    nominal: bool
    wells: tuple[WellView, ...]
    labels: tuple[str, ...]
    route: tuple[RouteStop, ...]
    checklist: tuple[CheckItem, ...]
    blocked: dict[str, str]
    problems: tuple[str, ...]
```

`nominal` is true when the wells are those of the plate type with A1 at (0, 0)
and rotation 0, not a registered plate. `labels` are `DensityResult.labels`
(`()` without a usable density). `blocked` maps a registered tool's name to why
it cannot run now: the first `unusable` reason of a slot in its `reads`, else
`this stand has no <Capability>` for the first of its `requires` that
`microscope.has` refuses, else the **checkpoint** reason below; a tool that can
run is absent. `problems` are one-line
texts of what `view()` could not read and did not hide: `run document: <the
RunDocumentError>` (the view then shows `RunDocument.new()`: every slot `not
run`, the nominal plate), and `<slot>: result does not validate: <first
error>` for a usable slot whose result its model refuses (FM-125); `view()`
raises nothing for a document or a result.

```python
@dataclass(frozen=True, slots=True)
class ToolView:
    name: str
    summary: str
    stage: str
    key: tuple[tuple[str, str, str, str], ...]
    advanced: tuple[tuple[str, str, str, str], ...]
```

The rows are `describe_params` rows (name, type, default, notes) without the
keys the page fills itself; `key` holds the keys of `KEY_PARAMS[name]` in that
order, `advanced` the rest in declaration order. A tool is shown only when the
registry holds it and `STAGES` names it (a plugin the table does not name is
not on the page in M3):

```python
STAGES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Set up", ("camera-calibration", "plate-registration", "plate-finding", "timing")),
    ("Choose", ("scan-plan",)),
    ("Acquire", ("scan",)),
    ("Find", ("cells", "density", "route")),
    ("Report", ("report", "nis-export")),
)
KEY_PARAMS: dict[str, tuple[str, ...]] = {
    "camera-calibration": ("step_um",),
    "scan-plan": ("objective", "overlap", "coverage"),
    "scan": ("autofocus",),
    "cells": ("detector", "score_threshold"),  # detector: #260
    "route": ("labels", "fields_per_well"),
}
PAGE_PARAMS: dict[str, tuple[str, ...]] = {
    "plate-registration": ("plate", "refs", "walls"),
    "scan-plan": ("wells",),
}
```

```python
@dataclass(frozen=True, slots=True)
class PageStatus:
    dry_run: bool
    running: str | None
    progress: Progress | None
    outcome: str | None
    stop_note: str | None
    xy_um: tuple[float, float] | None
    z_um: float | None
    objective: str | None
    autofocus: str
    light_on: bool | None
    moving: tuple[str, ...]
    halted: bool
    stop_refused: tuple[str, ...]
    problems: tuple[str, ...]
```

`xy_um` to `moving` and `halted` are `Microscope.state()`'s (a read that takes
no lock and tolerates a failed device: its `errors` become `problems`);
`light_on` is `LightSource.is_on()` (`None` unknown or no light source);
`autofocus` is one of `no autofocus`, `autofocus ?`, `autofocus off`,
`autofocus on, not locked`, `autofocus locked` (the words of
`Microscope.describe`); `stop_refused` are the roles of the profile's
`[safety] stop_refused_by`, so the page can say that STOP does not stop a move
in flight on this stand (FM-117).

**What §15.1 gains** (additive; every name below is new):

```python
class PlatePage:
    def __init__(
        self,
        microscope: Microscope,
        run_doc: Path,
        *,
        entry_points: Iterable[EntryPoint] | None = None,
    ) -> None: ...

    current: str | None

    @property
    def plate(self) -> str: ...
    def choose_plate(self, name: str) -> None: ...
    def tools(self) -> tuple[ToolView, ...]: ...
    def click(
        self, x_um: float, y_um: float, *, drive: bool, side: str = "centre"
    ) -> str | None: ...
    def goto(self, well: str, side: str = "centre") -> None: ...
    def forget(self, well: str | None = None) -> None: ...
    def page_params(self, plugin: str) -> list[str]: ...
    def resume(self) -> None: ...
    def join(self, timeout_s: float | None = None) -> bool: ...
```

- **`entry_points`** is handed to `discover` and `load`; `None` reads the
  installed group. It is how a test puts stub plugins on the page (§1.12).
- **`plate`** starts as the latest `plate-registration` record's
  `params["plate"]`, else the usable `plate` slot's `plate`, else `96-well`;
  `choose_plate` takes a name of `useq.registered_well_plate_keys()` (else
  `ValueError` with the names) and, when it differs, clears `selection`,
  `refs`, `walls` and `current`. The map draws the `plate` slot's wells only
  when it is usable **and** its `plate` equals `self.plate`; otherwise it draws
  the nominal wells (`nominal=True`). The wells of a registered plate are built
  once per `(plate, a1_center_xy_um, rotation_deg)` and kept (339 ms for 1536
  wells): `view()` and `click` reuse them.
- **`click(x_um, y_um, drive=, side=)`** finds the well whose `WellGeometry`
  contains the point (none: returns `None` and does nothing, as for a point
  that is not finite), sets `current`, and then `toggle`s it, or, with
  `drive`, `goto`es it. It returns the well. The mode is the page's: `drive`
  is **one click**, and the page returns to *select* after it.
- **`goto(well, side)`** is `run("goto-well", [f"well={well}", f"side={side}"])`
  and sets `current`. **It refuses a plate the map does not show.** `goto-well`
  takes a well's name only and reads the registered plate (`reads = ("plate",)`,
  `well_geometry(plate.to_plan(), params.well)`), while the map of a plate the
  operator chose with `choose_plate` is the nominal one when the usable `plate`
  slot names another: a click on C5 of the nominal 96-well map would drive the
  stage to C5 of the registered 384-well plate, with nothing on the page to
  say so. So `goto`, and `click` with `drive`, raise the `ValueError` of
  `page_params("scan-plan")` for that mismatch (the same check, one private
  helper), before `current` changes and before a thread starts. With no usable
  `plate` slot, `goto` drives to the holder's estimate or refuses (§5.5 D6). **`capture_centre(well)`** and `capture_wall(well, side)`
  normalise the well (`normalise_well`), refuse one that is not on `plate`
  (`ValueError`: `<well> is not a well of the <plate> plate`), and **replace**
  the earlier capture of the same well (and side; `side` is an image side
  and the touch's a stage side, m5 §13): the operator centres it
  again, and `plate-registration` refuses a well given twice. `forget(well)`
  drops the captures of one well, `forget()` all of them.
- **`select_text`** and `toggle` take the wells of `plate`; a text or a well
  that is not on it raises `ValueError` (`parse_wells`' message; for `toggle`,
  `<well> is not a well of the <plate> plate`) and leaves `selection` as it
  was. The page shows the message and keeps no exception (FM-98).
- **`page_params(plugin)`** gives the pairs the page fills itself, named by
  `PAGE_PARAMS`: for `scan-plan` `[f"wells={','.join(selection)}"]`, and
  `ValueError("select at least one well first")` when there is none, and
  `ValueError("the registered plate is a <p>; calibrate the <plate> plate
  again, or choose <p>")` when a usable `plate` slot names another plate than
  `plate`; for `plate-registration`, `[f"plate={plate}", f"refs={json}",
  f"walls={json}"]` with the captures dumped by `model_dump(mode="json")` as
  `json.dumps` (a single line); any other plugin `[]`. The page runs
  `run(plugin, page_params(plugin) + typed)`, `typed` being the form's
  non-empty fields as `key=value`.
- **`run(plugin, params)` validates before it starts a thread**, with what
  `smc run` does before it opens the stand: `load`, `parse_params`,
  `RunDocument.load_or_new`, `check_ready(..., resume=False)`. Any
  `PluginError` or `RunDocumentError` there is an `outcome`
  (`<plugin>: <Type>: <message on one line>`), nothing is written and no thread
  starts. The only exceptions `run` raises are `RuntimeError("<plugin> is
  running")` (a run is going) and `RuntimeError("the page is closed")`. The
  worker is a daemon thread (a stuck plugin never keeps the process alive after
  `close`) running `run_plugin(..., stop=<a new Event for this run>,
  on_progress=<SimpleQueue>.put, plugin_version=entry.version)` and keeping, as
  text, `outcome`: `<plugin> done in <s:.1f> s`, `<plugin> stopped`,
  `<plugin>: <Type>: <message on one line>` for any `Exception`, and
  `<plugin> ran, but its record could not be written: <message>` for a
  `RunDocumentError` that carries a record (FM-34). There is no `resume` in the
  page: `smc run --resume` is the way to continue a stopped stage in M3, and
  so the page never starts a stage afresh over a checkpoint that `--resume`
  could still reach (#252):
  - **The checkpoint refusal.** `smc.plugins.runner` gains
    `reachable_checkpoint(name: str, doc: RunDocument, *, profile: str,
    dry_run: bool) -> StageStatus | None` (in `__all__`; it touches neither
    hardware nor files, like `check_ready`). It returns the record's status
    (`stopped` or `failed`) when the stage's record has one of those statuses,
    a `checkpoint` that is not `None`, and `--resume` would not refuse it for
    what it knows without the new parameters: the record's `profile` is
    `profile`, it is not a dry run's while this run is not (`record.dry_run and
    not dry_run`), and `doc.is_stale(name)` is false (the three tests of
    `check_ready` that need no `params`); otherwise `None`. A checkpoint that
    `--resume` refuses anyway (another profile, a dry run's, stale) is not
    protected: nothing is lost by replacing what no command can reach. The
    parameters are **not** compared: the page's parameters are the form's and
    change between clicks, and a stage that was stopped on purpose is lost by a
    changed `step` as surely as by an unchanged one. A `running` record is not
    covered (it is the run itself, or a process that died; `unusable` already
    says `still running or was interrupted`).
  - Its text, built by the controller (`_checkpoint_reason(name, status)`), is
    ``<status> with a checkpoint: continue it with `smc run <name> --resume`
    (close this page first); `smc run <name>` without --resume starts afresh and
    drops it``, `<status>` being `stopped` or `failed`. It says no path: the
    operator's run document is the one this page was started with, and
    `--run-doc` is required by the command whatever the text says.
  - **In `view()`** it is the last reason of `blocked[name]` (after `reads` and
    `requires`: a tool that cannot run at all says why first), so the Run
    button is disabled with that text beside it and nothing else in the page
    changes. **In `run()`**, after `check_ready` and before a thread starts, a
    tool with such a record is an `outcome` `<plugin>: <the text>`: nothing is
    written, and the stale tab whose button was still enabled, or a caller of
    the controller, gets the same refusal. `smc run` without `--resume` is
    **unchanged**: it starts afresh and logs that it does (§1.8); it is the
    deliberate way to give a checkpoint up, and the page does not offer it.
  - **Tests**: `test_run_refuses_a_stage_stopped_with_a_checkpoint_and_says_how_to_resume`,
    `test_a_failed_stage_with_a_checkpoint_is_refused_too`,
    `test_a_checkpoint_resume_would_refuse_does_not_block_a_run` (another
    profile, a dry run's, a stale record: one case each),
    `test_a_stopped_stage_without_a_checkpoint_runs_afresh`,
    `test_view_blocks_a_stage_with_a_reachable_checkpoint_after_its_other_reasons`,
    `test_the_run_button_of_a_stopped_stage_is_disabled_with_the_resume_command`
    (the page), and `reachable_checkpoint`'s own cases in `test_plugin_runner.py`.
- **`status()`** drains the progress queue (the latest `Progress` is kept, so
  two sessions see the same) and reads the stand now, or, while an activity
  goes, serves the latest stand read and reads the stand off the loop (§15.4);
  the page's periodic callback calls it once a second (`period=1000`) and no
  faster: a scan must not be slowed by a status poll. **`view()`** runs on an event (a click, a typed range, a capture, the
  end of a run) and on a *Refresh* button, never on the tick.
- **`stop()`** sets the run's stop event (a plain attribute read, then
  `Event.set()`; no lock of the controller, FM-70), then `microscope.stop()`,
  and keeps what it did as `stop_note`, said by its outcome and never "stopped"
  by default (FM-117): `stopped: the stand is halted (Resume clears the halt)`;
  `the stand is halted (Resume clears the halt) and the autofocus (<label>) is
  switched off. <devices> refuse a stop on this stand: a move already sent finishes
  first<segments>. Use the stand's own controls to stop a move that must not finish.`
  for a `StopRefusedError` (#544: the page's words, built from the error's `refused`
  names, the autofocus role's label and the profile's segments, never the facade's
  text, which ends on an API call; the clause on the autofocus only when the stand
  has one, `<segments>` the Scan lead's own clause); `the stop failed: <the
  HardwareError, on one line>`; each starts with `<plugin> told to stop;`
  and a space when a run was going. The text of an error that the page shows has the
  layer's closing phrases in the page's words (`page_words`: "call resume() to
  continue" and "then call resume()" say "press Resume", and "(Microscope.stop())"
  goes); the CLI keeps the facade's text. It never raises for a stop that fails. STOP is always
  offered, a run or not. **`resume()`** refuses while a run is going
  (`RuntimeError("<plugin> is running")`), then `microscope.resume()` and clears
  `stop_note`; the page offers **Resume** only while `status().halted`, because
  after STOP every action raises `MicroscopeHaltedError` until the halt is
  cleared. **`join(timeout_s)`** waits for the worker and says whether none is
  left (tests, `close`). **`close()`** is idempotent: when a run is going,
  `stop()`, then `join(10.0)`; if the worker is still alive it says so in
  `outcome`. It does not close the stand: the command owns it.
- **The lock** the controller holds (`_lock`, a plain `Lock`) guards only the
  attributes a worker and a callback both write (`running`, `progress`,
  `outcome`), never across a device call, and `stop()` does not take it.

**The command** `smc ui plate`, in `smc/cli.py` (`smc.ui.*` is imported inside
the command, so `smc` starts without the extra), in this order:

1. `--run-doc` as `smc run` checks it (exit 2); `--port` an integer in 1 to
   65535, default 5006 (exit 2).
2. `import smc.ui.plate_page`: an `ImportError` (the extra is missing, or
   broken) prints `install the ui extra: pip install -e ".[ui]"` and the error's
   text, exit 1.
3. A socket binds `localhost:<port>` and is closed again: when that fails,
   `port <port> is in use; choose another with --port` (exit 2). `serve` below
   checks again, since between the two another process may take the port.
4. `Profile.load`, then `RunDocument.load_or_new` (an unreadable document: its
   text, exit 1, the file untouched), then `Microscope.open(profile,
   dry_run=dry_run)`, then `_say_stop_refused` unless `--dry-run`.
5. `PlatePage(microscope, path)`, then `plate_page.serve(page, port=port)`,
   which builds the layout per session, serves with `pn.serve(...,
   address="localhost", show=False, threaded=True)` and waits in a loop of
   `thread.join(0.1)`. It prints `serving the plate page on
   http://localhost:<port>/ — Ctrl-C stops it` once the thread is up. On
   `KeyboardInterrupt` it stops the server and `join(timeout=10)`s it, and
   returns; if the thread ended **without** Ctrl-C it raises
   `PageServerError` (a `RuntimeError` in `smc/ui/controller.py`: `the plate
   page's server stopped on its own (is port <port> taken?)`), which `_report`
   prints with exit 1.
6. `page.close()` in a `finally`, then the stand is released by the `with`;
   exit 0 after a Ctrl-C (a server's normal end), the last line saying
   `<plugin> was stopped` when `close()` stopped a run. `serve` takes the
   first Ctrl-C; a second one, during `close()`'s join, is the `_Reported`
   wrapper's own `KeyboardInterrupt` path (its interrupted line, exit 130,
   FM-71). It loses neither the stop, which `close()` sent **before** it
   joined, nor the release of the stand, which the `with` does on any exit.

The page listens on `localhost` only and takes no `--host`: it has no login, so
whoever reaches the port can move the stage. A desk is reached by RDP in M3. An
SSH tunnel is not tried: Bokeh checks a websocket's origin against
`localhost:<port>`, so it can work only with the same port number on both ends,
and that is not verified; `docs/ui/plate-page.md` says so or leaves it out.

**The page** (`smc/ui/plate_page.py`, the only module besides the command that
imports Panel). Decided so that the executor guesses nothing:

- `build(page: PlatePage) -> pn.viewable.Viewable` builds one session: the same
  controller, new widgets. A `PlatePageView` class holds the widgets and the
  figure, with `tick()` (the periodic callback's body, called by tests
  directly), `refresh()` (`view()` then redraw) and one method per handler.
  `build` registers `pn.state.add_periodic_callback(view.tick, period=1000)`.
- The map: `bokeh.plotting.figure(match_aspect=True)`, stage µm, Y up. One
  `ColumnDataSource` for the wells with the columns `name, x, y, w, h, angle,
  value, outline, outline_width, tip` (`angle` in radians, counter-clockwise,
  `rotation_deg` converted; `w` and `h` are `size_um`; a circle takes
  `radius = w / 2`), drawn as `circle` when `circular` and `rect` otherwise;
  `value` is the chosen label's `per_mm2` and `nan` where unknown, mapped by a
  `LinearColorMapper(palette=Viridis256, low=0, high=max, nan_color="#eeeeee")`
  with a `ColorBar`; a selected well has `outline_width=3` in blue and the
  others `1` in grey, so a selected well keeps its density colour. The names
  are drawn when there are at most 96 wells. The route is a `line` and a
  `scatter` of its stops, the stage a `cross` at `status.xy_um`.
- The click: `figure.on_event(Tap, handler)` calls `controller.click(event.x,
  event.y, drive=<toggle>, side=<select>)`, shows an exception's message and
  puts the toggle back to *select*; while *drive* is on the status strip says
  so in the warning colour. The tools: one `Accordion` card per `STAGES`
  entry, one section per tool with its `key` fields, an *Advanced* card with
  the rest, a Run button (disabled, with `blocked[name]` beside it, when the
  tool is blocked or a run is going) and the progress as `done/total message`;
  an empty field is not sent, so the plugin's default holds. `plate-registration`
  also has the plate choice, **Capture centre**, **Capture wall** (a side
  choice) and **Forget** on `current`, and the captures as a list.
- The status strip: XY, Z, objective, autofocus, light, `DRY RUN` when it is
  one, `HALTED` with **Resume** when it is, `outcome`, `stop_note`, the run's
  progress and **STOP**, in the order of ADR-0006's picture. The checklist is
  `view.checklist` as `✓ <slot>`, `· <slot>` and `✗ <slot>: <reason>`. A
  `problems` text is shown above the map, in the warning colour.
- **Tests of the page** call `PlatePageView` methods and read the models:
  `wells_source.data`, `figure.renderers`, the widgets' `value` and `disabled`,
  `source.selected` is not used.

**Dependencies**: `ui = ["panel>=1.9,<2"]` (the oldest measured is 1.9.4 on
Python 3.10; a floor below what CI resolves would be a claim nothing proves);
CI's `test` job installs `.[dev,ui]` and sets `SMC_REQUIRE_UI`; `lint` keeps
`.[dev]`, so that `mypy` is proved without the extra, as a contributor who does
not install it runs it; `pyproject.toml` gains the mypy override above. The
page's HTML is not checked offline.

**Failure modes**: FM-98, FM-70, FM-44, FM-117, FM-125, FM-30, FM-36, FM-37,
FM-20, FM-24, FM-71, FM-73, FM-45, FM-50, and the entries the develop session
adds for what this section measured: a server that swallows the operator's
Ctrl-C, a port taken that no one is told of, a refresh that rebuilds an O(wells)
structure on every tick, and a view lifetime that is not the work's lifetime
(a closed tab must not stop a scan).

### 15.4 The tick reads no device while an activity goes (#333)

**Measured** at the Ti2-E, session 2 (#334, `state-cost.json`, Prime 95B at
10 ms): `Microscope.state()` takes 0.4 ms idle (0.3 to 0.9, n = 30) and
**133 ms median, 464 ms at most** (130 minimum, n = 25) while another thread
snaps, a snap taking 166 ms. Each read of the stand alone (XY, Z, the offset,
the lock, `PFS Status`, busy) takes 0.00 to 0.05 ms. So the cost is a wait, and
the tick, on the loop that also takes the click on STOP, held that click up to
half a second during Live or a scan. On a stand whose stages refuse `stop()`
(#204), STOP keeps the next move from being sent, and that came half a second
later.

**The cause, not measured**: `state()` reads the camera's exposure, image shape
and pixel size, and MMCore takes the camera's module lock for each of them, which
`snapImage` holds for the whole snap (MMCore's source; not measured at the stand).
The fix below does not rest on it: it keeps every device read off the loop while
the camera may be busy, whichever read waits.

**Decided** (controller only; `PageStatus`, `plate_page.py` and the facade do not
change):

- **D1 Read now, or serve the latest read.** `PlatePage.status()` reads the stand
  on the caller's thread only when no activity goes (`_current_run is None`), as
  before: the camera is then idle, the read costs 0.4 ms, and the tests that read
  a change at once keep reading it. While an activity goes (a run, a chain, Live,
  a snap, a drive action, connect, disconnect), `status()` calls **no device**: the
  stand's fields are those of the latest stand read, and it starts one read on a
  daemon thread named `smc-stand-read` when none is in flight. One read is in
  flight at most, whatever the number of tabs; the run's fields (`running`,
  `progress`, `outcome`, `stop_note`, `goto`, `clock`, `chain`, `goto_answer`) are
  read now on every call, as before.
- **D2 One read, two callers.** The part of `status()` that reads the facade (from
  `with self._reading() as microscope:` to the stand's fields: `state()`, the
  light's `is_on()` and `_note_light_read`, the autofocus's words, and the closed
  stand's fields when `_reading()` gives `None` or a disconnect dropped the facade
  during the read) becomes `_read_stand(self) -> _StandRead`, which both paths
  call. The background read is registered through `_reading()` like every read,
  so a Disconnect waits for it (m5 §7.2, *Reads in flight*). `_StandRead` is a
  private frozen, slotted dataclass:

  ```python
  @dataclass(frozen=True, slots=True)
  class _StandRead:
      began_s: float
      connected: bool
      xy_um: tuple[float, float] | None
      z_um: float | None
      objective: str | None
      autofocus: str
      light_on: bool | None
      moving: tuple[str, ...]
      halted: bool
      problems: tuple[str, ...]
  ```

  `began_s` is `time.monotonic()` taken before the read's first device call.
- **D3 The newer read is kept.** A read is stored (under `_lock`, which is never
  held across a device call) only when its `began_s` is later than the stored
  one's; both paths store. A background read that began before a direct one and
  ends after it never replaces it.
- **D4 No read yet.** While an activity goes and no read was ever stored (an
  activity started before the first `status()`: the page's first tick comes before
  any click), the stand's fields are unknown: `xy_um=None`, `z_um=None`,
  `objective=None`, `autofocus="?"`, `light_on=None`, `moving=()`, `halted=False`,
  `problems=()`, and `connected` is whether the page holds a facade
  (`self._microscope is not None`). Never a direct read in that case.
- **D5 A read that does not answer is said.** While an activity goes and the read
  in flight began `_STAND_READ_LATE_S` (10.0 s) ago or more, `problems` gains
  `the stand has not answered a read for <n:.0f> s; the strip shows its last
  answer`. 10 s is far above a snap (166 to 198 ms measured) and the exposures M3
  uses; before #333 a read that hung froze the whole page, and a strip that stays
  still without a word would be a regression of what the operator sees.
- **D6 A background read that raises.** The thread catches `Exception` (a facade
  released under it, m5 §7.2; anything else): nothing is stored, the text
  `stand read: <Type>: <one line>` is kept as a string (FM-98: never the
  exception) and added to `problems` of every status served from the store until a
  read is stored, which clears it. It is logged at WARNING once, the first time it
  differs from the text kept, and after the text is kept (FM-62). The in-flight
  flag is cleared in a `finally`, so the next `status()` starts a read again. The
  direct read raises as before.
- **D7 STOP and the handlers.** `stop()` touches stages and the autofocus only
  (`Microscope.stop`), never the camera, and does not change. `on_stop` and every
  handler keep calling `tick()`, which calls `status()`: while an activity goes
  that call no longer waits on a device, so a click on STOP waits at most for the
  drawing of a tick already under way. Between activities a device that hangs
  still holds the loop, as before (FM-15); that is not this section's case.
- **D8 What the strip shows during an activity** is at most one tick and one read
  old (about 1.1 to 1.5 s at the Ti2-E's measured cost). During Live the cross
  follows the frames anyway (m5 §15 D1).

**Not chosen**: Live's own per-frame `state()` as the source during Live (one path
serves every activity, and that read has no `light_on`); an async periodic
callback awaiting a thread (Panel's async callbacks and Bokeh's document lock are
not measured without a browser, and every handler's `tick()` would still read on
the loop); a bounded wait for the read (a timing the tests would race, FM-96);
`Microscope.state()` without its camera reads (the cause is not measured, and any
other read that waits would still hold the loop).

**Measured on a prototype** of D1 to D4, not committed (`main` 17e6b75, macOS,
Python 3.13, Panel 1.10.0): the whole default suite passed (8315 passed) and the
UI modules passed three times in a row under `pytest -n auto`, so no existing
test reads a stand's change during an activity; a test whose fake's `state()`
blocks for as long as a held snap runs saw `tick()` then `on_stop()` return at
once during Live with the prototype, and hang until the snap was released without
it.

**Tests** (`tests/unit/test_plate_page_stand_read.py`, new):
`test_stop_during_live_is_not_held_by_a_status_read_that_waits_on_the_snap`,
`test_status_during_an_activity_calls_no_device_on_the_callers_thread`,
`test_one_stand_read_in_flight_whatever_the_number_of_status_calls`,
`test_a_read_that_began_before_a_newer_one_is_not_kept`,
`test_status_during_an_activity_before_any_read_says_the_stand_is_unknown`,
`test_a_stand_read_late_by_the_bound_is_said_in_problems`,
`test_a_background_read_that_raises_is_said_and_the_next_one_clears_it`,
`test_a_disconnect_waits_for_a_background_stand_read`.

**Failure modes**: FM-16, FM-15, FM-70, FM-98, FM-62, FM-96, FM-44, FM-145,
FM-148, FM-238, and the entry the develop session adds: *a device read on the loop
that handles STOP while an activity holds the device it reads*.

## 16. Sequencing

1. **#199, the foundation (§3)**, first and alone: every other issue
   imports it.
2. Then, in parallel, each in its own package (no two issues touch the
   same module): **#22** (§4), **#19** (§5), **#21** (§7), **#213**
   (§8), **#23**
   (§9), **#24** (§12), **#193** (§10), **#194** (§11), **#20** (§6).
   Shared files: each adds its entry point line to `pyproject.toml`
   (sorted by name; the rebase conflict is expected and trivial), #22 adds
   `scikit-image`, #23 the `detect` extra, #197 the `ui` extra.
3. **#195** (§13) and **#197** (§15) once the plugins they show exist; both
   build on stubs and can start earlier.
4. **#196** (§14) once the NIS sample is in `local/`.
5. **#198**, session 2 at the stand.

For session 2 the critical path is #199 → #22, #19, #21, #213, #23 →
#194 →
#195 or #197 → #196.

### 16.1 Not verified (for #198 and the owner)

- The Ti2-E's pixel size at 40× (0.275 µm assumed) and the camera's
  rotation; the stage's repeatability (§4's return check measures it).
- Whether the PFS holds its lock across a 96-well well at 40× in
  brightfield, and how often `engage()` is needed per field.
- The model's behaviour on Prime 95B frames: the frames it was trained on
  are not recorded (size, pixel size and camera, §9.4; the "1024²" first
  written here came from an illustrative shape), and it resizes everything
  to 800 px, so a 1412² frame is seen at about 0.49 µm per pixel. Measured
  on the first real scan with §9.4's script (#342).
- Inference time on the microscope PC's CPU (0.34 s per frame on an M5
  Pro); a well of 305 frames would take about 2 minutes at that speed.
- `merge_radius_um = 5.0` and the overlap of 10 % against real cells.
- Whether the stage's move time follows the Euclidean distance (§11).
- That NIS-Elements 6.20 loads the export in each of its modes, and that
  its stage coordinates are Micro-Manager's (§14).
- Panel's version and behaviour on the microscope PC over RDP; a real
  browser's click (the `Tap` event of §15.3), the periodic callback of a
  session, Ctrl-C on Windows, and the page on a PC with no internet.

## 17. Plate registration from images of the walls (#328)

`smc/plugins/plate_walls/algorithm.py` and `plugin.py`, entry point
`plate-walls = "smc.plugins.plate_walls.plugin:PlateWallsPlugin"`. It fills
`plate` with `method="wall-images"`, so nothing downstream changes.

**What the operator does** (the owner's form, 2026-11-05): with the joystick,
put the stage roughly at the centre of a well, and record that position for
that well; do it for 2 or 3 wells far apart. The tool does the rest: around
each recorded position it images the well's four walls, fits a circle to the
edges (the well's centre and diameter), and fits the plate to the centres.
Recording a position is a stage read (`smc stage get`, or the page's capture,
§17.5); the tool moves XY only, around the recorded positions.

**Not here**: a stage put in the first well only, the tool driving to the
others from the nominal pitch (the owner's second step, once this one works:
it drives blind on a plate whose rotation is unknown); square wells (`384-well`,
`1536-well`); a mode of `plate-registration` (that plugin moves nothing and
runs in a dry run; this one moves and cannot); measuring the camera on the
spot. `plate-finding` stays for the hands-off survey.

### 17.1 What was measured (2026-11-05, planning #328)

On throwaway prototypes that are not committed; numpy 2.5.3, tifffile
2026.9.20, useq-schema 0.9.2, Python 3.13.

- **The B3 frames of Ti2-E session 2** (`local/surveys/nikon-ti2/session2/`,
  private: Prime 95B, 1412 × 1412 px, 10×, brightfield, a 24-well plate,
  #334). The file names are the side on the *image*; the stage positions are
  `walls.txt`'s.

  | file | stage XY (µm) | wall on the stage's side | edge from the centre (px) |
  |---|---|---|---|
  | `B3-right.tif` | (2468.0, −9737.3) | −X | −29 (column) |
  | `B3-left.tif` | (18067.4, −9737.3) | +X | +183 (column) |
  | `B3-bottom.tif` | (10226.7, −2337.6) | +Y | −122 (row) |
  | `B3-top.tif` | (10226.7, −17738.5) | −Y | +28 (row) |

  - **The camera at 10× is turned 180° and not mirrored.** The wall the
    operator saw on the image's right is the −X one, and the image's bottom
    is +Y: a +column offset is −X and a +row offset is +Y, `M = 1.1 ·
    ((−1, 0), (0, 1))` µm per pixel (`det M < 0`: not mirrored, §3.1;
    rotation 180°). This is read from the frames and the stage positions;
    `camera-calibration` was not run at 10× (step 7 of the session was not
    reached), and 1.1 µm per pixel is the nominal size.
  - **The edges.** Each frame's dark class (below the midpoint of its 2nd
    and 98th percentiles) covers 53–64 % of it, at 0.057–0.093 of the bright
    class's mean. The 2nd percentile is 157–198 counts and the 98th
    9276–10 372. Inside the well the level falls towards the wall (9000 →
    6400 → 1750 → 200 counts over 700 px of `B3-right.tif`): the meniscus.
    The centre frame `B3-center.tif` reads 31 000–35 500.
  - **The fit.** §17.3's `find_wall` gives 173–176 edge points per frame (of
    176 lines) in 15 ms each. `fit_circle` on the four frames' 698 points
    keeps 696: centre (10 182.0, −10 087.9) µm, diameter 15 298 µm (nominal
    15 600, −1.9 %), rms 41.9 µm. The rms is the well's shape, not noise: the
    X walls lie 40 µm outside the circle and the Y walls 38 µm inside it
    (wall to wall, 15 366 µm in X and 15 236 µm in Y).
  - **Against the walls' midpoint** of the session's own table (#334: the
    half-intensity edges −30, +181, −123 and +26 px, with the matrix above),
    (10 184.7, −10 091.4) µm: the fitted centre is 4.4 µm away.
  - **The camera's turn matters.** With the matrix of an upright camera
    (rotation 0, `pixel_matrix(1.1)`), `find_wall` finds no wall in any of
    the four frames: the outward direction points into the plastic, every
    line starts dark, and no line gives a point. A wrong calibration is a
    refusal, not a centre one well-width off (#327's failure).
- **The frames of Ti2-E session 3** (2026-11-10, planning #409; F7 of #405;
  `local/scans/2026-11-10/plate-walls/`, private: Prime 95B, 1412 × 1412 px,
  brightfield, a Greiner 24-well plate with debris and no cells). The run
  `d5d32a2051ad` is the 4× run that failed on B5; its saved frames are the
  ones centred on what the walk took for each wall. `cdde0e648acc` is the 10×
  run that found the walls of B3, B5 and C3. The matrices are the session's
  calibrations: ((−2.7376, 0.1217), (0.1225, 2.7351)) µm per pixel at the 4×
  and ((−1.12426, 0.04985), (0.05022, 1.12245)) at the 10×. The plastic edge
  of a line is where it last falls below 0.1 of the way from the frame's 2nd
  percentile to its 98th, read per line.
  - **The 4× took B5's meniscus for its walls.** Going outwards, every B5
    frame falls from the inside to a grey band before it falls to the
    plastic. On ±X it is a shadow joined to the wall, 0.16–0.30 of the way
    from the plastic to the inside; it lies below the midpoint over runs of
    up to 685 µm (+X) and 972 µm (−X). On ±Y it is a dark ridge (down to
    0.01–0.07 on −Y) on the inner border of a grey band (0.3–0.55) about
    1.5 mm wide, with the wall beyond it. The midpoint threshold is crossed
    at the shadow's or the ridge's start, 276 to 611 px (0.76 to 1.67 mm,
    medians per side) inside the plastic edge. The plastic edge itself is in
    every frame, 140 to 476 px from its far side. The four inner edges fit a
    circle of 13 055 µm, rms 663 µm, which the size check refused. In the
    frame centred on B5's "+Y wall" the plastic edge lies 575 px (1 575 µm)
    further out: the owner found the wall at Y −2 350, and the walk took
    −3 924.
  - **B3 at the 4× has a paler meniscus.** No run below the midpoint ends
    inside its frames. The midpoint's edge lies 20 to 27 px inside the
    plastic edge on every side: the bias cancels in the centre but not in the
    diameter (15 333 µm).
  - **At the 10×** the midpoint's edge lies 55 to 77 px (62 to 87 µm)
    inside the plastic edge on every side: that is the meniscus's ramp. The
    runs below the midpoint that end inside a frame are at most 83 µm long
    (C3 −X, debris).
  - **§17.3's rule** (the plastic run, then the wall's own half level), on
    the same frames, against the midpoint rule it replaces:

    | frames | midpoint rule: centre (µm), diameter, rms | §17.3's rule |
    |---|---|---|
    | 4× B3 | (9 989, −10 115), 15 333, 16.3 | (9 995, −10 123), 15 436, 19.9 |
    | 4× B5 | (−28 967, −9 928), 13 055, 663 | (−28 991, −10 034), 15 436, 23.5 |
    | 10× B3 | (9 981, −10 140), 15 377, 12.3 | (9 986, −10 152), 15 516, 9.1 |
    | 10× B5 | (−29 009, −10 057), 15 423, 8.5 | (−29 004, −10 053), 15 560, 8.7 |
    | 10× C3 | (10 068, 9 394), 15 370, 2.7 (527 of 702 points kept) | (10 043, 9 387), 15 536, 13.0 (692 kept) |
    | session 2's B3, 10× | (10 182, −10 088), 15 298, 41.9 | (10 157, −10 098), 15 561, 22.5 |

    B5's centre at the 4× lies 23 µm from its centre at the 10×, and B3's
    30 µm. The 10× centres move by 6 to 27 µm. The diameters grow by 140 to
    260 µm towards the plate's 15 600, because the midpoint read the
    meniscus's ramp.
  - **Frames of a walk** were not saved, so they were simulated: windows of
    706 and 1 000 px of the saved frames, every 25 px along the outward axis,
    46 per frame. At the 4×, §17.3's rule gives the plastic edge or no wall in
    all but 2 of the 368 windows. The 2 are B5 −X windows that cut a shadow at
    their far end: the run reaches the line's end and is taken, and the frame
    centred on it then holds the wall. The midpoint rule took an inner edge in
    148 of B5's 184 windows.
  - **The run's minimum length.** At `MIN_PLASTIC_UM` 0, 250 or 500 µm the
    shadow runs of B5 are taken for the plastic: the circle's rms is 52, 86
    and 24 µm, with lines lost. At 1 000 and 1 400 µm all of B5's lines are
    used and the rms is 23.5 µm. The narrowest gap between round wells is
    1 900 µm (48-well, below).
  - **Variants measured and dropped.** (a) A fixed deep level (0.1) for the
    edge itself, instead of the wall's own half level. It moved the rendered
    centres by up to 1.4 µm and the diameters by up to 6 µm. Under frame noise
    of 150 counts (well 3 000, plastic 800) it failed or put a centre 96 to
    930 µm off, because its dark runs broke on the noise. (b) Runs taken
    below the deep level instead of the midpoint, which the same noise broke.
    §17.3's rule is as exact as the midpoint on the rendered cases below
    (worst centre 0.05 µm, diameter 0.03 µm). Under noise of 600 counts its
    worst centre error is 0.05 µm, against 0.16 µm for the midpoint.
    11.4 ms per 1412 × 1412 frame (the midpoint 9.7), warm.
- **Synthetic wells** (`PlateSample.render`, no stage), the whole walk of
  §17.4 with §17.3's functions, rough centres off by up to half a radius:

  | plate | px (µm) | frame | camera | off by (µm) | frames | worst centre error |
  |---|---|---|---|---|---|---|
  | 96-well, 1.2° | 0.65 | 384 × 512 | 30°, mirrored | (300, −200) | 135 for 3 wells | 0.01 µm |
  | 96-well, −3° | 1.625 | 512 × 384 | −75° | (−900, 700) | 48 for 2 | 0.07 µm |
  | 24-well, 2° | 1.1 | 1412 × 1412 | 180° | (1500, −1200) | 72 for 3 | 0.00 µm |
  | 24-well | 2.75 | 1412 × 1412 | 90°, mirrored | (−2500, 2000) | 26 for 2 | 0.01 µm |
  | 6-well, 0.5° | 1.625 | 512 × 512 | 10° | (3000, 0) | 76 for 2 | 0.09 µm |
  | 48-well, 0.5° | 1.625 | 512 × 512 | 10° | (1000, −1000) | 60 for 2 | 0.04 µm |

  The diameter came back within 0.07 µm and the rms within 0.3 µm. Those
  frames walked from the inside outwards. §17.4's alternating order took 14
  frames per well for the first case (45 before), and a calibration 2 % too
  large and 0.5° off, or 2 % too small and −0.5° off, moved the centres by
  0.06 µm at most: the centred frame puts the wall where the matrix matters
  least. `find_wall` also finds the wall under noise of 600 counts (well
  3000, plastic 800), and finds none in: a frame wholly inside a well (the
  texture's dark ratio 0.72), a linear ramp from 6000 to 9000 counts (0.82,
  the meniscus without the wall), a frame on the plastic between wells (1
  line of 48), and a frame whose only edge is the neighbouring well's near
  wall (0 of 48: its lines start dark). On a 48-well plate at 5 µm per
  pixel, a frame holding both our wall and the neighbour's took ours (971 µm
  from the frame's centre, the wall at 950).
- **A plate of another pitch.** A synthetic 96-well plate of pitch 9.03 mm,
  fitted as the 96-well plate (9.0): residuals of 196 µm (A1, H12), 197 µm
  (A1, H12, D7) and 231 µm (A1, A12, H1), scale error +0.0033, below
  `SCALE_TOLERANCE`. The residual bound of §17.4 refuses it.
- **useq's round plates** (0.9.2): the 6-, 12-, 24-, 48- and 96-well plates,
  with gaps between wells (pitch minus diameter) of 4.32, 4.0, 3.4, 1.9 and
  2.6 mm. The 384- and 1536-well wells are square.

### 17.2 The slot models — `slots/plate.py`

```python
WallSide = Literal["+X", "+Y", "-X", "-Y"]


class WallFrame(SlotValue):
    side: WallSide
    x_um: float
    y_um: float
    n_points: int = Field(ge=0)
    frames: int = Field(ge=1)
    file: str | None = None
    z_um: float | None = None  # since #837, §17.9 D3
```

```python
class WellFit(SlotValue):
    well: str
    recorded_xy_um: tuple[float, float]
    center_xy_um: tuple[float, float]
    diameter_um: float = Field(gt=0.0)
    size_error: float
    rms_um: float = Field(ge=0.0)
    n_points: int = Field(ge=0)
    walls: tuple[WallFrame, ...]
```

```python
class WallImages(SlotValue):
    objective: str | None
    pixel_size_um: float = Field(gt=0.0)
    image_shape_px: tuple[int, int]
    search_um: float = Field(gt=0.0)
    wells: tuple[WellFit, ...]
    frames: int = Field(ge=0)
    folder: str | None
    elapsed_s: float = Field(ge=0.0)
```

- **Sides are stage directions**, never image sides: `+X` is the wall the
  stage reaches by going +X from the well's centre. No operator names a side
  on this path, so #327's confusion cannot arise here.
- `WallFrame` is the frame whose edge points were used for that side (the
  one centred on the wall, §17.4): `x_um`, `y_um` are the stage's readback
  where it was taken, `n_points` its edge points, `frames` how many frames
  that side took in all (the walk and the centred one), `file` its name in
  `WallImages.folder` (`B3_+X.tif`), `None` when frames are not saved or this
  one could not be.
- `WellFit`: `recorded_xy_um` is where the operator put the stage;
  `center_xy_um`, `diameter_um`, `rms_um` and `n_points` (the points kept)
  are `fit_circle`'s; `size_error` is the diameter over the nominal, minus 1.
  `walls` in the order `+X`, `+Y`, `-X`, `-Y`.
- `WallImages`: the objective in place (`None` without a turret), the pixel
  size and frame of the calibration used, the search distance used, the wells
  in the order given, `frames` in all, `folder` (run-relative, `plate-walls/
  <token>`; `None` when frames are not saved) and the run's duration
  (`time.monotonic`, from the first move to the result).
- **`PlateResult`** gains `walls: WallImages | None = None` and the method
  `wall-images` (§3.2). For this method, `refs` are the fitted centres
  (`WellRef(well, *center_xy_um)`, the wells in the order given) and `n_refs`
  their count; `fit` is `None`.

### 17.3 Algorithm — `plate_walls/algorithm.py`

Pure: numpy only, no device, no file. No matrix product anywhere (`@`,
`.dot`, `.matmul`: FM-131, `tests/unit/test_no_matrix_product.py`); the 2 × 2
products and the inverse are written out.

```python
BAND_PX = 8
MIN_CLASS_FRACTION = 0.02
MAX_DARK_RATIO = 0.5
MIN_LINE_FRACTION = 0.5
STEP_FRACTION = 0.75
DEFAULT_SEARCH_FRACTION = 0.5
MAX_RMS_FRACTION = 0.02
MIN_FRAME_SIDE_PX = 128
MAX_FRAMES = 600
WALL_LEVEL = 0.1
INSIDE_LEVEL = 0.2  # since #837, §17.9 D1
MIN_PLASTIC_UM = 1400.0
SHOULDER_PX = 2 * BAND_PX
SIDES: tuple[WallSide, ...] = ("+X", "+Y", "-X", "-Y")
OUTWARD: dict[WallSide, tuple[float, float]] = {
    "+X": (1.0, 0.0),
    "+Y": (0.0, 1.0),
    "-X": (-1.0, 0.0),
    "-Y": (0.0, -1.0),
}


@dataclass(frozen=True, slots=True)
class WallEdge:
    points_px: npt.NDArray[np.float64]
    n_lines: int
    threshold: float
    dark_ratio: float


@dataclass(frozen=True, slots=True)
class CircleFit:
    center_xy_um: tuple[float, float]
    diameter_um: float
    rms_um: float
    n_points: int
    n_used: int


def find_wall(
    frame: npt.NDArray[Any], *, outward_xy: tuple[float, float], matrix: Matrix2
) -> WallEdge | None: ...
def why_no_wall(
    frame: npt.NDArray[Any], *, outward_xy: tuple[float, float], matrix: Matrix2
) -> str | None: ...
def wall_points_um(
    points_px: npt.NDArray[np.float64],
    x_um: float,
    y_um: float,
    *,
    matrix: Matrix2,
    image_shape_px: tuple[int, int],
) -> npt.NDArray[np.float64]: ...
def along_um(
    points_um: npt.NDArray[np.float64],
    centre_xy_um: tuple[float, float],
    outward_xy: tuple[float, float],
) -> float: ...
def walk_offsets_um(
    radius_um: float, search_um: float, step_um: float
) -> tuple[float, ...]: ...
def fit_circle(points_um: npt.NDArray[np.float64], *, floor_um: float) -> CircleFit: ...
def encode_wall_frame(frame: npt.NDArray[Any], meta: dict[str, Any]) -> bytes: ...
```

- **`find_wall`** finds a well's wall in one frame, the inside bright and
  the outside dark (brightfield, §17.1), looking outwards along `outward_xy`
  (a stage direction). In order:
  1. A frame that is not 2-D is a `ValueError`. It is cast to `float64`.
     `threshold` is the mean of its 2nd and 98th percentiles; the dark class
     is the pixels below it.
  2. **Two classes or none.** `None` when the dark class covers less than
     `MIN_CLASS_FRACTION` of the frame or more than `1 −
     MIN_CLASS_FRACTION`, or when the bright class's mean is not positive, or
     when `dark_ratio`, the dark class's mean over the bright class's, exceeds
     `MAX_DARK_RATIO` (a frame inside a well, shading included, §17.1).
     Since #837 the classes of `dark_ratio` (and of the bright mean's test)
     are split at `low + INSIDE_LEVEL × (high − low)`, not at `threshold`; the
     count against `MIN_CLASS_FRACTION` stays at `threshold` (§17.9 D1).
  3. **The lines.** `v = M⁻¹ · outward_xy` is the outward direction in pixels
     (`(d_col, d_row)`, §3.1's convention). When `|v_col| >= |v_row|` the lines
     are bands of `BAND_PX` rows (from row 0, the rows left over dropped),
     each averaged across its rows and walked along the columns in the
     direction of `v_col`'s sign; otherwise bands of `BAND_PX` columns walked
     along the rows. `n_lines` counts the bands.
  4. **A line's point** (#409). A line counts only when the mean of its
     first `BAND_PX` samples, at the inward end, is at least `threshold`: it
     starts inside a well. Since #837 that level is `plastic + INSIDE_LEVEL ×
     (inside − plastic)`, on the band means' levels of step 4.2 (§17.9 D1);
     the runs of step 4.1 stay below `threshold`. The plastic is the darkest thing in a brightfield
     frame, and it reaches the frame's edge, or the neighbour's wall at least
     a gap between wells further out. The meniscus also falls below the
     midpoint, but it is paler than the plastic, or ends inside the frame
     (§17.1, session 3). So the wall is the fall to the plastic, found in
     three steps:
     1. **The plastic's run.** The runs of samples below `threshold` from
        the second sample on; two runs that fewer than `BAND_PX` samples at or
        above `threshold` separate are one (noise). The line's run is the
        first that reaches the line's far end, or that is at least `ceil(
        MIN_PLASTIC_UM / step_um)` samples long. `step_um` is the stage
        length of one sample along the line: `hypot(m00, m10)` along the
        columns, `hypot(m01, m11)` along the rows. With no such run, the line
        gives no point. A shadow or a ridge of the meniscus that ends inside
        the frame is shorter (972 µm at most, measured). The plastic between
        our wall and the neighbour's is a gap between wells (1 900 µm at
        least).
     2. **The plastic reached.** `plastic` and `inside` are the 2nd and 98th
        percentiles of all the lines' samples (the band means, whose noise is
        lower than the pixels'). `at` is the first sample of the run below
        `plastic + WALL_LEVEL × (inside − plastic)`. With none, the line
        gives no point.
     3. **The wall's own edge.** `shoulder` is the largest sample among the
        `SHOULDER_PX` before `at` (from the line's start when there are fewer),
        and `local = (plastic + shoulder) / 2`. Going inwards from `at`, the
        edge is between the first sample at or above `local` and the next one,
        interpolated linearly at `local` (a span that is not positive puts it
        on the sample below `local`). The shoulder lies at most `SHOULDER_PX`
        samples inwards, so this step moves the edge by no more than that.
        `SHOULDER_PX` is twice `BAND_PX`: a wall that crosses a band at up to
        45° spreads its fall over `BAND_PX` samples.

     On a clean step the edge is the half-intensity edge, as before: between
     the last bright sample and the first dark one, for a wall of 10 000 and
     1 000 counts. On a wall with a shadow before it, the edge is the half
     level of the wall's own fall to the plastic, not of the shadow's. The
     point is `(col, row)` with the band's middle (`start + (BAND_PX − 1) /
     2`) on the other axis. A neighbouring well's walls stay out: going
     outwards, our wall is the first fall into a run that reaches the
     plastic; the neighbour's near wall is a rise; and a line that starts in
     the plastic is not read. `WallEdge.threshold` is still the midpoint
     `threshold`, the one that splits the two classes and the runs.
  5. `None` when fewer than `MIN_LINE_FRACTION × n_lines` lines give a point;
     otherwise the `WallEdge`, `points_px` of shape `(n, 2)`.
- **`why_no_wall`** (#732) is what a frame showed `find_wall` when it gave
  `None`, and `None` when it gives a wall: §17.8 D1 fixes its texts and the
  one code path the two share.
- **`wall_points_um`** maps the points to the stage, the frame taken at
  `(x_um, y_um)`: §3.1's `stage_of_pixel` over arrays (the centre `((W −
  1) / 2, (H − 1) / 2)`, the products written out), agreeing with it.
- **`along_um`** is the median, over the points, of their offset from
  `centre_xy_um` projected on `outward_xy` (a unit vector): how far out the
  wall is from the recorded centre, on that side.
- **`walk_offsets_um`** is the walk of one side, the distances from the
  recorded centre at which frames are taken until a wall is found: `r`, then
  `r + s`, `r − s`, `r + 2s`, `r − 2s`, ... while `k · s <= search_um`
  (`r` the radius, `s` the step). It raises `ValueError` for an input that is
  not finite and positive. Its length is `1 + 2 · floor(search_um / step_um)`.
- **`fit_circle`** is the algebraic (Kåsa) fit, `x² + y² = 2ax + 2by + c` by
  `np.linalg.lstsq`, then twice: the residuals `|p − centre| − radius` of
  all points, the points kept those within `max(5 × 1.4826 × MAD, floor_um)`
  (`MAD` the median absolute deviation of the kept points' residuals), and
  the fit again on them. `rms_um` is over the kept points, `n_points` the
  points given, `n_used` the points kept. It raises `ValueError` for fewer
  than 3 points, a points array not of shape `(n, 2)` or not finite, a
  rank-deficient system (collinear points), fewer than 3 points kept, or a
  radius that is not finite and positive.
- **`encode_wall_frame`** is `scan.algorithm.encode_frame`'s three lines with
  a dict as the metadata: a TIFF in memory, written whole by
  `write_atomically` (FM-38).

### 17.4 Plugin — `plate_walls/plugin.py`

```python
class PlateWallsParams(PluginParams):
    plate: str = Field("96-well", description=...)
    refs: tuple[WellRef, ...] = Field((), description=...)
    search_um: float | None = Field(None, gt=0.0, le=20_000.0)
    max_residual_um: float = Field(100.0, gt=0.0, le=1000.0)
    max_rotation_deg: float = Field(10.0, gt=0.0, le=45.0)
    settle_ms: float = Field(0.0, ge=0.0, le=10_000.0)
    save_frames: bool = True
```

`requires = (XYStage, Camera)`, `reads = ("camera-calibration",)`,
`reads_optional = ()`, `provides = "plate"`. The objective is
`microscope.get(ObjectiveTurret)`'s `current()`, `None` without a turret. No
checkpoint: a run takes about a minute, and a stopped one is run again.

- `plate` is checked by `useq.WellPlate.from_str` in a field validator (an
  unknown name is a parameter error, before the stand opens). `refs` are the
  same `WellRef`s as `plate-registration`'s (the page's captures feed both),
  given as JSON: `--param 'refs=[{"well": "B3", "x_um": 10200, "y_um":
  -9700}, ...]'`. `search_um` is how far, on each axis, the wall may lie
  from where the recorded centre puts it: the default is half the well's
  radius (3900 µm on a 24-well plate, 1600 µm on a 96-well one).
  `max_residual_um` is set here, 100 µm, and revisited at the stand (§17.7).

**Before anything moves**, in this order, each failure a `PluginRunError`
and nothing moved:

1. A dry run: `a dry run cannot image the walls; run it without --dry-run`.
2. The plate's wells are square: `plate-walls fits round wells, and the
   <plate> plate's are square: register it with plate-registration`.
3. The references: fewer than 2 (`give at least two wells in refs, each with
   the stage position where it was centred by eye`), more than 6, a well not
   on the plate (`<well> is not a well of the <plate> plate`), a well given
   twice after `normalise_well`, or a coordinate beyond ±1 000 000 µm (FM-32); since #352,
   also two references that lie further apart or closer together than the plate's wells
   can be (§17.11 D2).
4. The calibration (`ctx.upstream("camera-calibration", CameraCalibration)`):
   its `objective` must equal the objective in place and its
   `image_shape_px` `camera.image_shape()`, with scan-plan's words for each
   (§7.3, `it is of <a>, the camera is at <b>`), and `|det M| >= 1e-12`
   (FM-125), each refused with `run camera-calibration with <objective> in
   place, on a field with texture: a well's wall will do`.
5. The frame: its smaller side under `MIN_FRAME_SIDE_PX` (`a frame of <h> ×
   <w> px is too small to find a wall in`), or the larger extent of `fov_of`
   at least the well's diameter (`the field of <f> µm holds a whole well of
   <d> µm: use a higher magnification`).
6. The walk. `r` is the nominal radius (`well_size[0] × 500`), `search_um`
   the parameter or `DEFAULT_SEARCH_FRACTION × r`; a given `search_um`
   above `r` is refused (`search_um <s> is more than the well's radius <r>
   µm`). The step is `STEP_FRACTION × min(H, W) × pixel_size_um`: the
   inscribed circle of the frame, so that it holds whatever the camera's
   turn and consecutive frames overlap by a quarter. The worst case,
   `len(refs) × 4 × (len(walk_offsets_um(r, search_um, step)) + 1)`, above
   `MAX_FRAMES` is refused (`up to <n> frames: use a lower magnification or a
   smaller search_um`; FM-74).
7. **The soft limits.** (Since #352 the test is on the two ends of the search,
   `r ± search_um`, which holds the walk's frames and the frame centred on the wall: §17.11
   D1.) When `xy.limits_um()` is not `None`, every frame of
   every walk (the recorded centre plus `OUTWARD[side] × offset`) must lie
   within them (`low <= v <= high`, the layer's own test), else `<well>'s
   <side> wall would be looked for at (<x>, <y>) µm, outside the stage's soft
   limits`. With `None`, `assumed` gains `the stage reports no soft limits, so
   the frames' moves were not checked against any travel` (as §6.2's).
8. **The frames' paths** (since #352, §17.11 D4): with `save_frames`, on Windows, the
   longest path a write makes must be under `MAX_PATH`.

Then `xy.wait()` (FM-85), the start position is read (for the warning
below), and the clock starts. A frame that is not finite is refused at the frame
(§17.11 D3).

**Each well, in the order given; each side, in `SIDES` order**:

1. **The walk.** For each `d` of `walk_offsets_um(r, search_um, step)`:
   `ctx.raise_if_stopped()`; `at = xy.move_to_um(recorded + OUTWARD[side] ×
   d)`; a readback that is not finite is refused (`the stage's readback is
   not a finite position`); `ctx.wait_s(settle_ms / 1000)`; `frame =
   camera.snap()`, whose shape must equal the calibration's (`the frame has
   shape <s>, the calibration <c>: check the camera's binning and region`);
   `find_wall(frame, outward_xy=OUTWARD[side], matrix=M)`. With an edge,
   `e = along_um(wall_points_um(..., *at, ...), recorded, OUTWARD[side])`;
   the walk ends when `|e − r| <= search_um`, and goes on otherwise. The
   frame is placed where the stage says it was, never at the target (FM-142).
2. **No wall** after the last offset: `no wall found on <well>'s <side> side
   in <k> frames, from <r − search> to <r + search> µm out of the recorded
   centre (<x>, <y>) µm: check that the light is on (the inside of a well is
   brighter than the plastic in brightfield) and that the stage was in
   <well> when it was recorded, then record it again`. Since #732 the
   refusal also says what the frame at the nominal wall showed and where the
   walk's frames are kept, and the hint names liquid at the wall: §17.8 D3
   fixes the whole text.
3. **The centred frame.** One more move, to `recorded + OUTWARD[side] × e`,
   puts the wall at the frame's centre; settle, snap, shape check,
   `find_wall`. No edge there, or one whose `|e − r| > search_um`: `the wall
   of <well>'s <side> side was lost in the frame centred on it at (<x>, <y>)
   µm`, followed since #732 by what the walk and the centred frame showed and
   where the two are kept (§17.8 D3). Only this frame's points are kept: every
   side is then framed the same way, so that the threshold's bias (the
   meniscus, §17.1) is the same on opposite walls and cancels in the centre.
4. With `save_frames`, the centred frame is written to
   `<run_dir>/plate-walls/<token>/<well>_<side>.tif` (`new_token()` once per
   run) by `encode_wall_frame` and `write_atomically`, its metadata the
   well, the side and the readback. An `OSError` there is not the
   registration's failure: that frame's `file` is `None`, and `assumed`
   gains, once, `<n> frames could not be saved: <the first error, on one
   line>`. Any other exception passes. A side that is not found writes its
   own frames to the same folder before its refusal (§17.8 D2).
5. `ctx.progress(i, 4 × len(refs), "<well> <side>")`, `i` counting the sides
   done.

After a well's four sides: `fit_circle(points, floor_um=2 × pixel_size_um)`;
its `ValueError` is refused (`<well>'s walls do not fit a circle: <text>`);
then, each refused and naming the well and its frames' positions:

- `|size_error| > DIAMETER_TOLERANCE` (`plate_registration.algorithm`, 0.10):
  `<well> measures <D> µm across and the <plate> plate's wells <D0> µm: is it
  the right plate type?`;
- `rms_um > MAX_RMS_FRACTION × r`: `<well>'s wall points lie <rms> µm from a
  circle on average, more than <bound> µm: a frame may show something else
  than the wall (a bubble, a scratch, a label); look at its frames`.

**The plate**, once every well is measured: `calibrate(plate, refs=<the
fitted centres>, max_rotation_deg=params.max_rotation_deg)`; its
`ValueError` is refused with its text. Then each well's distance from the
fitted plate's centre for it (`well_center_um`); the worst above
`max_residual_um` is refused: `<well> is <n> µm from where the other wells
put it (bound <b> µm): record it again, or check the plate type`.

**The end.** `ctx.raise_if_stopped()`, then one move to the last well's
fitted centre: the operator sees on Live that the stage sits in the middle
of a well. Then the result: `calibrate`'s A1, rotation, residual and scale
error, `method="wall-images"`, `refs` and `walls` as §17.2. `assumed`, in this
order: the soft limits line (step 7); with two wells, `two wells: the
residual checks their distance only; a third well checks the fit`; the
saving line (step 4). The result is built once, never `model_copy`'d.

**On any exception during the moves** (a stop, a halt, a fault, a refusal of
the layer) the stage is left where it is: a WARNING names where
(`position_um()` read in its own `try`, `unknown` when that read fails too),
the well, the side and the start, and the exception propagates (FM-88,
FM-64). A `SafetyRefusedError` from a move (the soft limits, or a move
already under way) is refused as `<well>'s <side> wall: the move to (<x>,
<y>) µm was refused: <its text>`; `MicroscopeHaltedError` and
`MotionStoppedError` are not `SafetyRefusedError`s and pass unchanged. After
a refusal of the fit the stage stays at the last frame.

**Autofocus, turret, Z, light**: none is touched. The PFS stays as it is;
the tool reads no Z and moves none. The camera's exposure is the one set
(by Live, or by `smc snap`).

**Objective.** The tool works with the objective in place. On the Ti2-E,
10× is the one measured (§17.1), with a field of 1.55 mm; at 4× (a field of
about 3.9 mm) a recorded centre may be further off and a side takes fewer
frames, but no wall was imaged there yet (#198's next visit). On the 24-well
plate at 10×, `search_um` 3900 and a step of 1165 µm give 7 walk offsets: 2
frames per side when the recorded centre is within about 600 µm, 8 at most.

### 17.5 On the page (interface for #346)

What this fixes for the page, so that the page's issue can be planned
against it; the page's own design goes in `m5-web-ui.md` with that issue.

- `STAGES`' *Set up* gains `plate-walls` after `plate-registration`;
  `PAGE_PARAMS["plate-walls"] = ("plate", "refs")`, and `page_params(
  "plate-walls")` is `[f"plate={plate}", f"refs={json}"]` with the same
  `refs` captures as `plate-registration` (§15.3): one capture of a centre
  per well, a stage read, no move.
- Its next step, and the button that runs it, need at least two captured
  centres on the chosen plate; the card shows, per well, the centre, the
  diameter and the frames, then the residual and the rotation, from
  `walls`.

### 17.6 Tests

- `tests/unit/test_plate_walls.py` (`find_wall` and the rest on frames
  rendered by `PlateSample.render`, no stage):
  `test_a_wall_is_found_on_each_side_with_a_turned_mirrored_camera` (384 ×
  512, 30°, mirrored: FM-73); `test_the_centre_of_a_well_is_recovered_within_a_micrometre`
  (the cases of §17.1's table, with rough centres up to half a radius off);
  `test_a_frame_inside_a_well_has_no_wall`; `test_shading_without_a_wall_is_not_a_wall`
  (a ramp from 6000 to 9000); `test_a_frame_on_the_plastic_has_no_wall`;
  `test_the_neighbours_near_wall_is_not_taken`; `test_of_two_walls_in_a_frame_ours_is_taken`
  (48-well at 5 µm per pixel); `test_a_wrong_camera_turn_finds_no_wall`;
  `test_wall_points_agree_with_stage_of_pixel`; `test_walk_offsets_alternate_and_stay_within_the_search`;
  `test_fit_circle_recovers_a_circle_from_four_arcs`; `test_fit_circle_drops_an_outlying_arc`;
  `test_fit_circle_refuses_collinear_points`.
- **On the B3 frames**, in the same module, skipped (with the reason) when
  the frames are not there: they are private and not in a worktree. The
  folder is `SMC_SESSION2_DIR` when set, else
  `<checkout>/local/surveys/nikon-ti2/session2`.
  `test_b3s_centre_agrees_with_the_midpoint_of_its_walls`: §17.1's matrix
  and positions. Since #409 the centre is within 50 µm of (10 184.7,
  −10 091.4) µm, the eye's half-intensity midpoint (28.4 measured). The eye
  read the edge on the meniscus's ramp, which is wider on some sides than on
  others. The diameter is within 1 % of the plate's 15 600 µm (15 561
  measured). Until #409 the test asked for 25 µm and 1 % of 15 300.
  `test_b3_with_an_upright_camera_finds_no_wall`. The develop session runs
  them once with the variable set and says so in its report.
- **On the frames of session 3** (#409), in the same module, skipped in the
  same way. The folder is `SMC_SESSION3_DIR` when set, else
  `<checkout>/local/scans/2026-11-10/plate-walls`. Each frame's stage
  position is its own TIFF metadata (`x_um`, `y_um`), and the matrices are
  §17.1's. `test_b5_at_the_4x_is_measured_at_its_plastic_walls`
  (`d5d32a2051ad/B5_*.tif`): the diameter within 2 % of 15 600 µm (15 436
  measured; the midpoint rule gave 13 055), the rms under `MAX_RMS_FRACTION
  × 7 800` µm (23.5; 663), the centre within 50 µm of (−29 004, −10 053) µm,
  B5's centre at the 10× (23). `test_session_3s_10x_centres_stay_near_the_midpoint_rules`
  (`cdde0e648acc`, B3, B5 and C3): each diameter within 1 % of 15 600 µm,
  each rms under the same bound, and each centre within 40 µm of the
  midpoint rule's (§17.1's table: 13, 6 and 26 µm measured).
- **The meniscus**, in the same module, on frames built by hand (not
  square, FM-73) or rendered:
  `test_a_shadow_joined_to_the_wall_is_not_taken_for_it` (B5 ±X);
  `test_a_ridge_inside_the_well_is_not_taken_for_the_wall` (B5 −Y);
  `test_a_dark_band_narrower_than_the_plastic_is_not_a_wall`;
  `test_a_well_with_a_meniscus_and_an_inner_ring_is_measured_at_its_wall`
  (the whole walk on a rendered 24-well, with a shadow and a ring 1.6 mm
  inside the wall painted on by the test). The plan of #409 fixes their
  frames and numbers.
- `tests/test_plate_walls_demo.py`, on `demo_microscope_with_sample` (the
  stage's `Velocity` at 100 000, as §6's test), `camera-calibration` run first
  on the same document (the seam, FM-124):
  `test_two_wells_register_the_plate_of_the_sample` (A1 within 2 µm, the
  rotation within 0.01°, of a 96-well sample turned 1.2° under a camera turned
  30° and mirrored, recorded centres 300 µm off);
  `test_three_wells_fill_the_plate_slot_with_their_walls` (`method`, `refs`,
  `walls`, 12 frames saved and named);
  `test_a_plate_of_another_pitch_is_refused_by_the_residual` (a sample of
  pitch 9.03 mm fitted as `96-well`); `test_a_recorded_centre_outside_its_well_is_refused_and_named`;
  `test_a_calibration_of_another_frame_is_refused_before_anything_moves`;
  `test_a_dry_run_is_refused`; `test_square_wells_are_refused`;
  `test_a_stop_leaves_the_stage_where_it_is`, `test_a_halt_leaves_the_stage_where_it_is`,
  `test_a_walk_outside_the_soft_limits_is_refused_before_anything_moves`
  (`limits_um` patched: the demo has none), `test_a_refused_move_names_the_well_and_the_side`
  (`move_to_um` raising `SafetyRefusedError` on its third call);
  `test_a_frame_that_cannot_be_saved_does_not_fail_the_registration`;
  `test_the_stage_ends_at_the_last_wells_centre`.
- `tests/unit/test_slots.py` gains the round trip of `WallFrame`, `WellFit`
  and `WallImages`, and a `PlateResult` written before #328 (no `walls`)
  still validating.

**Failure modes**: FM-32, FM-38, FM-50 (the B3 frames stay out of the
repository), FM-64, FM-73, FM-74, FM-75 (casts: frames are only read as
`float64`), FM-85, FM-88, FM-98, FM-121 (the default search obeys its
bound), FM-124, FM-125, FM-131, FM-142.

### 17.7 Not verified (for the owner)

- A registration at the Ti2-E: three wells, the residual, the time it
  takes, and `goto-well` to a fourth well. The check: record the fourth
  well where `goto-well` left the stage and run `plate-walls` on it with one
  of the first three; its `center_xy_um − recorded_xy_um` is how far
  `goto-well` landed from its centre, to be under 100 µm.
- **Which way the plate's columns run on the stage.** If the Ti2-E's stage
  puts column 2 at −X from column 1 (#327's question), two wells fit a
  rotation near 180° and `calibrate` refuses it as beyond `max_rotation_deg`.
  That is the safe answer, but not a registration: what the layer then does
  is #327's.
- `max_residual_um = 100`: no plate was registered from images yet.
- 4×, the light and exposure the walls need, other plates than the 24-well,
  and whether the walls are found with PFS switched off before the run
  (§5.7 D1), at the 40× above all.
- §17.3's rule (#409) in a walk at the stand. It was measured on the frames
  that the 4× and 10× runs of session 3 saved, and on windows of them, not
  on the frames a walk takes. A meniscus that is longer than
  `MIN_PLASTIC_UM` and ends inside the frame would be taken for the plastic.
  So would a meniscus that is as dark as the plastic and reaches the frame's
  far end, where the frame centred on it does not show the wall (a 10× frame
  is 1.6 mm wide). Neither was seen. Behind either stand the circle fit's
  trims (one side's arc dropped), its rms and size checks (a refusal), and
  "the wall was lost in the frame centred on it". A ridge that lies at the
  inward end of the frame centred on the wall makes its lines start dark.
  Those lines are not read, so the side is refused. This was measured on a
  rendered 24-well at 2.739 µm per pixel with 1 200 rows, which puts the
  frame's inward end 1 643 µm inside the wall, and a ring 1.6 mm inside it.
  That is a refusal, not a wrong centre.

### 17.8 A side that is not found keeps its frames and says what they showed (#732)

At Ti2-E session 7 (#737) `plate-walls` found no wall on the +X side of C3
(an old experiment's water, seen moving at the wall) and of B2 (dry), at the
10× in Ph1 (F9, F21). At the demo of 2026-12-02 it found none on the +X side
of B5 and of C5, the pair that had passed twice the day before.
`objective-offsets` lost B5's −Y wall at the 40× in the frame centred on it,
in three runs at the same position (F14). +X is `SIDES[0]`, the first side
walked: in each +X case no wall of the well was seen at all. No frame of a
lost side was kept, because `_save` writes only the centred frame of a wall
that was found, so none of these runs can be diagnosed from what it saved.
The loop is the one `plate-walls`, `objective-offsets` and the plate check
share (§20.2, §27), so the change below holds for all three.

#### 17.8.1 What was measured (2026-12-02, planning #732)

Measured with numpy 2.5.3 and tifffile 2026.9.20 on the 33 frames that
session 7 kept (`local/scans/2026-12-01/`, private: 16 of `plate-walls` at
the 10×, 9 of `objective-offsets` at the 40×, 8 of the plate check, all
found walls), with the session's calibrations.

- **The found walls pass `find_wall` with room to spare.** The dark part is
  0.125 to 0.145 of the bright part in `plate-walls`' frames, 0.05 to 0.09 in
  the plate check's, and 0.065 to 0.089 at the 40×, against
  `MAX_DARK_RATIO` 0.5. Between 164 and 176 of the 176 lines give a point,
  and 88 are needed.
- **`plate-walls`' 10× frames were dim.** They read 100 to 1 084–1 383 counts
  from their 2nd to their 98th percentile. The Prime 95B's black level is
  about 100 counts (§4.1), so the inside of the well lay 1 000 to 1 300
  counts above it. The plate check's frames read up to 9 800–13 700 counts.
- **A dim frame loses its wall without losing contrast.** The dark part's
  ratio is taken on raw counts, and the black level is counted in it. Three
  frames were scaled towards the black level, `100 + k × (frame − 100)`:
  B5 +X, C5 +X and B5 −Y. Each keeps its wall down to k = 0.15 (the inside
  at about 250 counts, the dark part 0.43 to 0.46 of the bright). Each loses
  it at k = 0.1 (the inside at about 205 counts, the dark part 0.52 to 0.55).
  Nothing says whether B2's, C3's or the demo's frames were that dim, because
  none was kept.
- **Bubbles along B5's −Y wall** (`plate-walls/51860d35a8a0/B5_-Y.tif`, 10×):
  a row of them about 200 µm across lies between the inside and the plastic.
  A 40× frame is 392 µm across, and there `MIN_PLASTIC_UM` is longer than
  the frame, so only a run that reaches the line's end is the plastic. A
  bubble that reaches the far end of a walk's frame would pass for the
  plastic, and the frame centred on it would show the bubble, with the wall
  beyond its reach. This is a hypothesis drawn from one 10× frame. It agrees
  with three runs lost at the same position, and the frames that D2 keeps
  will confirm or refute it.
- **`why_no_wall` (D1) was prototyped** as `find_wall`'s body with a reason
  at each `None`. It gave the same edges as `find_wall` on 286 frames: the
  33 real ones at four levels of light, the same read along every side, and
  22 windows of B5 −Y's frame. It also gave the same results on the 2 371
  calls of `find_wall` in the tests of `plate-walls`, `objective-offsets`
  and the plate check, including the private frames of sessions 2 and 3. On B5 +X dimmed to k = 0.1 it reads
  `reads 100 to 207 counts (2nd to 98th percentile) and its dark part is
  0.54 of its bright part, where the plastic is at most 0.5`. On a synthetic
  frame of the Prime 95B's dark noise (mean 100.5, sd 2.3, §4.1) it reads 96
  to 105 counts, with a dark part 0.96 of the bright one.

#### 17.8.2 D1 — `why_no_wall`, in `plate_walls/algorithm.py`

```python
def why_no_wall(
    frame: npt.NDArray[Any], *, outward_xy: tuple[float, float], matrix: Matrix2
) -> str | None: ...
```

`None` when `find_wall` finds a wall in the frame; otherwise what the frame
showed, as a predicate whose subject is the frame, so that the loop writes
`the frame at the nominal wall <predicate>`. One code path: `find_wall`'s
body moves into a private `_look(frame, *, outward_xy, matrix) -> WallEdge |
str`, each of its `return None` becomes the predicate of that gate, and
`find_wall` returns `None` for a `str`. The `ValueError`s are unchanged and
raised by both. `<levels>` is `reads <low> to <high> counts (2nd to 98th
percentile)`, the frame's own percentiles that `find_wall` already computes,
`:.0f` with `+ 0.0` (no `-0`). The predicates, in `find_wall`'s order:

| gate of `find_wall` | predicate |
|---|---|
| the threshold is not finite | `holds a value that is not a number` |
| the dark class is under `MIN_CLASS_FRACTION`, or over `1 − MIN_CLASS_FRACTION` | `<levels> and is of one level: under 2% of it lies on one side of its midpoint` |
| the bright class's mean is not positive | `<levels> and its bright part is not above zero` |
| `dark_ratio > MAX_DARK_RATIO` | `<levels> and its dark part is <dark_ratio:.2f> of its bright part, where the plastic is at most 0.5` |
| no line (`n_lines` 0, or a length of at most `BAND_PX`) | `<levels> and is too small for a line of 8 px` |
| the lines' `inside <= plastic`, or either not finite | `<levels> and its lines are of one level` |
| fewer than `MIN_LINE_FRACTION × n_lines` points | `<levels> and <k> of its <n> lines fall from a well's inside to the plastic, under the <need> needed: <d> start dark and <m> reach no plastic` |

The numbers 2%, 0.5 and 8 are written from the constants
(`MIN_CLASS_FRACTION:.0%`, `MAX_DARK_RATIO:g`, `BAND_PX`). `need` is
`ceil(MIN_LINE_FRACTION × n_lines)`, `d` the lines that do not start
inside a well (`n_lines` minus those that do), and `m` the lines that start
inside and give no point. There is no judgment of the light (`carries_signal`):
it needs the camera's bit depth, which neither the frame nor `WallWalk`
carries. The levels give a dark frame as a number to report (FM-222), and
the tool's hint already asks for the light.

#### 17.8.3 D2 — the frames of a side that is not found, in `plate_walls/loop.py`

- `KEPT_WALK_FRAMES = 7` (in `__all__`). `_measure_side` holds the first
  `KEPT_WALK_FRAMES` frames of a side's walk, each with its readback and its
  offset `d`. The walk alternates out from the nominal wall, so the first
  frames taken are the nearest to it. Seven is the whole walk of a 24-well
  plate at the 10× on the Ti2-E (7 frames, from 4 254 to 11 406 µm out,
  session 7), and a longer walk keeps its first seven. The bound is 7
  frames, 28 MB for the Prime 95B (FM-74). The list is held with or without
  a folder, and dropped when the side is found.
- **No wall**: each held frame is written as `<well>_<side>_walk<k>.tif`,
  with k = 1 for the nominal wall, in the order the frames were taken.
- **Lost**: the walk's frame that saw the wall is written as
  `<well>_<side>_seen.tif`, and the centred frame that lost it as
  `<well>_<side>_lost.tif`.
- The frames go to `walk.folder`, beside the found walls' frames, through
  `_save`, which takes the file's name and its metadata from its caller
  (`_save(walk, frame, name, meta, save_errors) -> str | None`, private; the
  found wall's call keeps its name and its metadata). The metadata are a
  found wall's (`well`, `side`, `x_um`, `y_um`, the readback) plus
  `walk_offset_um`, the distance from the recorded centre that the frame was
  sent to: the walk's `d`, or for the centred frame the distance the walk
  found. That one is a target, not a readback.
- The frames are written before the refusal is raised, outside any handler
  (FM-98: `_save` keeps strings only), and the held list is cleared before
  the raise. A write that fails goes to a list of the refusal's own and is
  said in the refusal: the run has no result to carry the caller's
  `save_errors`. Without a folder (`save_frames=false`) nothing is written,
  and the refusal still says what the nominal or the centred frame showed.
- Nothing else changes: no move, snap or device read is added, and the
  found path, its files, the progress, the WARNING that says where the stage
  was left, `WallWalk` and `measure_well`'s signature stay as they are. Only
  D3's two refusals keep frames: a stop, a halt, a move the layer refuses
  and a frame of another shape write nothing.

#### 17.8.4 D3 — the refusals

**No wall** (the part up to `(<x>, <y>) µm` is today's, so the tests that
read its start and the scan's suffix (`_CHECK_FAILED`) hold):

```text
no wall found on <well>'s <side> side in <k> frames, from <lo> to <hi> µm out of the recorded centre (<x>, <y>) µm[; <side> is the first side walked, so no wall of <well> was seen]; the frame at the nominal wall <predicate><kept>: <hint>
```

- The bracketed clause is written when `side == SIDES[0]`.
- `<predicate>` is `why_no_wall` of the walk's first frame. When that frame
  shows a wall whose distance is outside the search, it is instead `shows a
  wall <out:.0f> µm out of the recorded centre, outside the search`.
- `<kept>` is one of the following:
  - `; <n> of its <k> frames are kept in <folder_text>/ as
    <well>_<side>_walk*.tif` when every held frame was written;
  - the same followed by `, <f> could not be saved: <the first error>` when
    some were not;
  - `; its frames could not be saved: <the first error>` when none was;
  - nothing without a folder.
- `plate-walls`' hint (`_NO_WALL_HINT`) gains its end: `check that the light
  is on (the inside of a well is brighter than the plastic in brightfield)
  and that the stage was in {well} when it was recorded, then record it
  again, or record another well if liquid lies at its wall` (C3, F9). The
  hints of `objective-offsets` and of the plate check stay as they are.

For example, session 7's B5 +X frame dimmed to k = 0.1 would read:
`no wall found on B5's +X side in 7 frames, from 3915 to 11745 µm out of the
recorded centre (-28849.8, -10075.2) µm; +X is the first side walked, so no
wall of B5 was seen; the frame at the nominal wall reads 100 to 207 counts
(2nd to 98th percentile) and its dark part is 0.54 of its bright part, where
the plastic is at most 0.5; 7 of its 7 frames are kept in
plate-walls/<token>/ as B5_+X_walk*.tif: check that the light is on (...)`.

**Lost** (the part up to `(<x>, <y>) µm` is today's):

```text
the wall of <well>'s <side> side was lost in the frame centred on it at (<x>, <y>) µm: the walk saw it <found:.0f> µm out of the recorded centre, and the centred frame <predicate><kept>; a bubble or a speck at the wall may end a frame as the plastic does: another well may have none
```

- `<predicate>` is `why_no_wall` of the centred frame. When that frame shows
  a wall outside the search, it is instead `shows it <out:.0f> µm out,
  outside the search of <lo> to <hi> µm`.
- `<kept>` is one of the following:
  - `; both are kept in <folder_text>/ as <well>_<side>_seen.tif and
    <well>_<side>_lost.tif`;
  - `; <name> is kept in <folder_text>/, the other could not be saved: <the
    error>`;
  - `; neither could be saved: <the first error>`;
  - nothing without a folder.

`<lo>`, `<hi>`, `<x>` and `<y>` are written as today (`:.0f`, and `:.1f` with
`+ 0.0`). The error is `_save`'s line (`<Type>: <strerror>`, with no path:
FM-50).

#### 17.8.5 Tests

- `tests/unit/test_plate_walls.py` (edit). `test_why_no_wall_is_none_where_find_wall_finds_a_wall`
  covers the step frames and a rendered walk. On the module's hand-built
  frames (`_step_frame`, 64 × 192, `_matrix(2.0, 0.0, False)`), each
  predicate is asserted whole:
  - `test_why_no_wall_names_a_dark_part_too_bright_for_the_plastic` (`dark=6000`:
    `reads 6000 to 10000 counts (2nd to 98th percentile) and its dark part
    is 0.60 of its bright part, where the plastic is at most 0.5`);
  - `test_why_no_wall_names_a_frame_of_one_level` (7 counts, and a dark
    frame with a 3-column bright sliver that reads `1000 to 1000`);
  - `test_why_no_wall_counts_the_lines_that_start_dark_and_those_that_reach_no_plastic`
    (`_step_frame()` with rows 25 on bright: `3 of its 8 lines …, under the
    4 needed: 0 start dark and 5 reach no plastic`; the plain `_step_frame()`
    walked the other way, `(-1, 0)`: `0 of its 8 …: 8 start dark and 0 reach
    no plastic`);
  - `test_find_wall_and_why_no_wall_agree_on_every_frame` (every frame of
    the module's walk cases, under each of the four outward directions).
- `tests/test_plate_walls_demo.py` (edit), on the module's fakes:
  - `test_a_side_with_no_wall_keeps_the_nearest_frames_of_its_walk` (H12
    recorded 4.5 mm out: 17 frames walked, `H12_+X_walk1.tif` to
    `walk7.tif` written and no `H12_+X.tif`, each one's `walk_offset_um`
    the walk's k-th offset and its `x_um`, `y_um` the camera's k-th
    position; the refusal names the folder and the pattern, and its
    predicate is `why_no_wall` of `walk1`'s pixels read back);
  - `test_a_dim_light_is_named_by_the_dark_part_of_the_frame_at_the_nominal_wall`
    (every frame scaled towards a black level of 100 counts, with the premise
    that the unscaled frame has a wall asserted; the predicate names the dark
    part);
  - `test_the_first_side_without_a_wall_says_no_wall_of_the_well_was_seen`
    and `test_a_later_side_without_a_wall_does_not_say_it_is_the_first`
    (the −Y walk's frames blanked);
  - `test_a_lost_wall_keeps_the_frame_that_saw_it_and_the_frame_that_lost_it`
    (the blank-at-snap-2 case: `A1_+X_seen.tif` holds snap 1's pixels,
    `A1_+X_lost.tif` the blank frame, and the predicate is `reads 2000 to
    2000 counts (2nd to 98th percentile) and is of one level: under 2% of
    it lies on one side of its midpoint`);
  - `test_kept_frames_that_cannot_be_written_are_said_in_the_refusal`
    (a file where the folder should be, as
    `test_a_frame_that_cannot_be_saved_does_not_fail_the_registration`
    has it: none is written, whatever the OS; and `loop.write_atomically`
    raising `OSError(ENOSPC)` for `walk2` only: the partial text. The
    refusal has no `__context__` and no path, FM-50);
  - `test_without_save_frames_a_refusal_keeps_nothing_and_still_says_what_the_frame_showed`.

  The texts asserted whole today take their new form:
  `test_a_recorded_centre_outside_its_well_is_refused_and_named`,
  `test_a_wall_lost_in_the_frame_centred_on_it_is_refused`,
  `test_a_search_narrower_than_the_error_finds_no_wall_and_says_so` and
  `test_a_wall_seen_beyond_the_search_in_the_centred_frame_is_lost` (`shows
  it … µm out, outside the search of 3140 to 3260 µm`).
- `tests/test_objective_offsets_demo.py` (edit):
  `test_a_side_with_no_wall_keeps_its_frames_in_the_targets_folder`, in
  `objective-offsets/<token>/1/`, with the reason ending in the tool's hint
  as today.
- `tests/test_plate_check_demo.py` (edit):
  `test_a_check_that_finds_no_wall_keeps_its_frames_in_the_check_folder`.

**Failure modes**: FM-38, FM-50, FM-64 (a stop or a halt in the walk writes
nothing and passes unchanged), FM-74, FM-98, FM-142 (the files carry the
readback), FM-222. A new checklist entry, for a refusal that is decided on an
image and keeps no image of it.

#### 17.8.6 Not verified (for the owner)

- At the Ti2-E, the next refusal of a side on a column 2–3 well: its
  predicate (the dark part's ratio, the lines, the levels in counts) and its
  kept frames say whether the cause is the light, the exposure, the liquid,
  the plate or the calibration. #732's second question waits on those
  frames. So does whether `MAX_DARK_RATIO` should be taken above the
  camera's black level, which would be a change of §17.3, not of this
  section.
- `objective-offsets` at the 40× on B5's −Y wall: whether `_seen.tif` shows
  a bubble at its far end.

### 17.9 A dim inside beside a bright rim, and the Z of each wall frame (#837)

At Ti2-E session 8 (#836, F15, F17, F20) every wall lost was a +X wall: B2
and C2 at Z ≈ 4130 (`b1`), B2, B5, C2 and C5 at the cells' plane, Z ≈ 4215
(`b1-2`, so the registration failed), and B5 in the scan's plate check at
Z ≈ 4211 (so the scan failed). The plate had not moved, and each lost frame
shows the wall, sharp and in place. Near these walls the inside of the well
is a dim plateau (472–525 counts on a black level of 100), and the wall's
bright rim (900–1130) sets the frame's 98th percentile. The midpoint of
§17.3 step 1 then falls on the plateau. Step 4 keeps a line only when it
starts at or above that midpoint, so every line starts "dark". Z enters
through the rim alone: from 4130 to 4215 the rim brightens by about 20 %,
the midpoint rises from 500 to 562, and the plateau stays where it was.

#### 17.9.1 What was measured (2026-12-07, planning #837)

Measured on the 201 wall frames under `local/scans/` (private, FM-50): the
frames of sessions 3 to 8, `plate-walls`' and the plate check's, with each
day's camera calibration from its `run.json` (session 3's from §17.1). A
replica of `_look` with the two levels as switches gave `find_wall`'s points
exactly on all 201 under the midpoint rule.

- **The nine lost frames** (session 8's `walk1` frames at the nominal +X
  wall, and the plate check's B5 one) are found under D1, with 176 of 176
  lines each. Their walls' points lie 7 744 to 7 814 µm, by the median, from
  the well centres that `b1-2`'s registration (`65bd50a5da2b`) puts there.
  That run's own B5 +X centred frame lies 7 785 µm away, and the fitted
  radii are 7 767 to 7 830 µm. Their dark part is 0.17 to 0.19 of the bright
  part under D1, against 0.25 to 0.30 when the classes are split at the
  midpoint.
- **The frames with no wall stay refused**: the 48 walk frames of the lost
  sides at `r ± k·s`. The 40 inside a well have a dark part of 0.74 to 0.96
  under D1 (0.77 to 0.96 at the midpoint). The 8 frames on the plastic and
  the neighbour's wall (`walk6`) start dark.
- **The walls that were found do not move.** For the 36 wells with four
  centred frames, D1's circle is within 0.7 µm of the midpoint rule's for 31
  of them. Session 8's B5 moves by 2.2 and 2.3 µm. 2026-12-01's C5 moves by
  0.9 µm, and its B5 by 4.2 and 7.6 µm, with the rms going from 42.8 to 39.2
  and from 38.8 to 32.8 µm. Lines that started under the midpoint and are
  now read add 1 to 8 points to 84 of the frames. Session 8's B5 +X frames
  gain 19, 48 and 51 lines of its dim inside (125 → 176 in `65bd50a5da2b`).
  Those lines lie on the same wall as the others.
- **Why the dark-ratio split moves too.** Session 8's `walk1` and `walk3`
  frames (1 191 µm apart) were stitched, and windows slid along them, to
  put the wall at −800 to +900 µm from the frame's centre, outward
  positive. Without the split moved (variant A of #837), the wall of
  `b1-2`'s C2 is lost from +400 µm outwards. Its frame is then mostly
  plateau, which the midpoint puts in the dark class, so the dark part is
  0.53 to 0.59 of the bright one and is refused as shading. With D1, each of
  the eight sides is found within 10 px of its wall over at least −650 to
  +700 µm. That span is wider than the walk's step of 1 191 µm, so a wall
  anywhere within the search lies in a frame that finds it. Variant A's span
  of −700 to +350 µm is narrower than the step, which leaves a band that no
  frame of the walk finds. Levels of 0.15 and 0.3 gave the same spans as 0.2.
- **Why the runs stay at the midpoint.** Moving the runs' level to 0.2 as well
  moves walls that were found: B3 of `2aff9d46c429` by 19.5 µm (rms 3.4 →
  10.8 µm), and B5 of 2026-12-01 by 12.7 µm. The runs carry #409's meniscus
  rule, which was measured with the midpoint.
- **On the code** (`INSIDE_LEVEL = 0.2` patched into `_look`): the whole
  suite, run once with the class count and the ratio both split at 0.2,
  failed in two places only: the asserted `dark_ratio` of
  `test_a_shadow_joined_to_the_wall_is_not_taken_for_it[0.25]` and `[0.30]`.
  With the class count back on the midpoint, as D1 fixes,
  `test_plate_walls.py`, the demo tests of `plate-walls`, `plate-check`,
  `objective-offsets`, the scan's plate check and the chosen wells gave the
  same two failures (416 passed), the private frame tests of sessions 2 and
  3 included. The new values are 0.0074802 and 0.0072417 (the plastic over
  the shadow and the inside); the 0.16 case keeps 0.13236.
- **Synthetic frames** (96 × 640, 1.125 µm per pixel, plastic 100, a rim of
  48 columns at 1 000 counts against the wall, the inside a plateau at
  `100 + ratio × 900`). For ratios 1.0, 0.7, 0.45, 0.3 and 0.25, with the
  wall at 25, 50 and 85 % of the frame and the rim at 1 000 or 1 200, D1
  finds 12 of 12 lines at `wall − 0.5`. The midpoint rule finds none below
  0.7. At 0.15 every line starts dark. A plateau ramped from 0.40 to 0.55
  with the wall at 85 % and 92 % is found by D1 (dark part 0.178). The
  midpoint split refuses it as shading (0.617 and 0.681). Refused under D1:
  plastic noise (dark part 0.94), a ramp of 6 000 to 9 000 (0.81), a
  plastic stripe of 120 columns at the line's start, a dim frame walked the
  wrong way, a dark disc that reaches no plastic, and a bright band on a
  plateau at 0.7 (0.73).
- **Z on the demo**: `Microscope.open(Profile.demo())` has a `ZStage`
  (`MMZStage`) that reads 0.0 µm. `test_plate_walls_demo.py`'s `_Z` wrapper
  counts reads before the first frame, and the sample camera reads Z
  through the stand at every frame.

#### 17.9.2 D1 — `INSIDE_LEVEL`, in `plate_walls/algorithm.py`

`INSIDE_LEVEL = 0.2` (in `__all__`). It sets one fraction, read on each
level pair as that pair is read today:

- **A line starts inside a well** when the mean of its first `BAND_PX`
  samples is at least `plastic + INSIDE_LEVEL × (inside − plastic)`. Those
  are the band means' 2nd and 98th percentiles, already computed for `deep`
  (§17.3 step 4.2), so the levels are computed before the line test.
- **The classes of `dark_ratio`** are the pixels below `low + INSIDE_LEVEL ×
  (high − low)` and the rest, with `low` and `high` the pixels' 2nd and
  98th percentiles. The bright mean's test (`not above zero`) uses the same
  split.
- **Unchanged**: `threshold`, the midpoint, is still the level of the count
  against `MIN_CLASS_FRACTION` (a frame of one level), of the runs below it
  (§17.3 step 4.1), and `WallEdge.threshold`. `deep`, `WALL_LEVEL`,
  `MIN_PLASTIC_UM`, the shoulder and `MAX_DARK_RATIO` stay as they are. So do
  `why_no_wall`'s predicates (§17.8.2): word for word, `dark part` is now the
  part below the split. The gate order stays the same. The class count still
  comes first, so the split's dark class always holds at least 2 % of the
  pixels and the bright class is never empty.
- **Why 0.2**, for the constant's comment: the plastic sits at 0.00–0.01 of
  the way from the plastic to the inside. The meniscus's darkest shadow
  sits at 0.16 (§17.1), and a line that starts on a shadow joined to the
  wall is inside the well. The dimmest inside seen at a wall starts at 0.38
  (session 8, normalised to the rim). The 44 frames of four earlier days start
  at 0.76 or more (#837's own replay). In the dark-ratio split, the plateau then goes with the
  inside, so a frame that is mostly dim inside is not taken for shading.
  The runs stay at the midpoint: #409's meniscus rule was measured there,
  and moving them moves found walls by up to 19.5 µm (§17.9.1).
- The comment of `MAX_DARK_RATIO` gives its numbers under the split: the
  plastic's frames 0.17–0.19 (session 8), shading inside a well 0.74–0.96
  (session 8's walk frames) and 0.81 on the ramp.

#### 17.9.3 D2 — no Z of the walls' own

None is added. Under D1 the walls read at Z 4130 as well as at 4215. A Z of
their own would contradict the registration's `focus_z_um` (§29 D2) and make
F18's relock across 85 µm part of every run.

#### 17.9.4 D3 — the Z of each wall frame

- **`WallFrame.z_um: float | None = None`** (`slots/plate.py`): the focus
  drive's readback right after the frame was snapped. `None` means not read:
  the stand has no `ZStage`, or the read failed or was not a finite number,
  or the record was written before #837. Like `PlateResult.focus_z_um`, it is
  left out of the written result when `None` (a wrap `model_serializer`,
  FM-107), so a record without it is written key for key as before. One that
  carries it is refused by an older smc, as `chosen` is (§33.5). It is a
  readback whatever held Z: unlike `focus_z_um`, it is recorded under a lock
  that was switched off too, because it says where the frame was taken, not
  where the operator focused.
- **Every frame the loop writes** carries `z_um` in its TIFF metadata, as a
  number or `null`: `<well>_<side>.tif`, `_walk<k>.tif`, `_seen.tif` and
  `_lost.tif`. Each frame carries its own readback, and the held tuples of
  §17.8.3 carry it with the frame.
- **Where Z comes from.** `WallWalk` gains `z: ZStage | None`, a field with
  no default, placed before `pass_over`, so that a constructor that forgets
  it fails mypy. The three tools pass `microscope.get(ZStage)`:
  `plate-walls`, `objective-offsets`, and `prepare_check`, which gains the
  keyword-only argument `z: ZStage | None`, also with no default, from
  `plate-check` and from the scan. `_snap` returns `(frame, z_um)` and reads
  Z after the shape check, through `_read_z(walk, ctx, where) -> float |
  None`. That helper is private and reads nothing when `walk.z` is `None`.
  `MicroscopeHaltedError` and `MotionStoppedError` pass (FM-64). Any other
  `HardwareError`, or a read that is not finite, gives `None` with a
  WARNING: `<stage> could not read Z for the frame at <where.text>
  (<cause>): its z_um is not recorded`, `<cause>` being `_one_line(exc)` or
  `Z read <value> µm`. A frame whose Z cannot be read is never a refusal.
  The WARNING repeats at most once per frame, within `MAX_FRAMES` (FM-74).
- Nothing moves Z, and no Z is read before the first frame, so
  `test_the_wall_registration_records_the_z_it_ran_at`'s count of reads
  before a frame stays at 1. `measure_well`'s signature does not change.

#### 17.9.5 Tests

- `tests/unit/test_plate_walls_dim_inside.py` (new): the synthetic frames of
  §17.9.1, built by a helper in the module, each asserted on `find_wall` and
  where a refusal is asserted on `why_no_wall`'s predicate. Then the private
  frames of session 8 (`SMC_SESSION8_DIR`, else `<checkout>/local/scans/
  2026-12-07`), skipped with the reason when absent, as §17.6's are.
- `tests/unit/test_plate_walls.py` (edit): the two `dark_ratio` values of the
  shadow test (§17.9.1).
- `tests/unit/test_slots.py` (edit): `WallFrame` with `z_um` round-trips, is
  left out of the dump when `None`, and refuses a value that is not finite.
- `tests/test_plate_walls_demo.py`, `tests/test_plate_check_demo.py`,
  `tests/test_objective_offsets_demo.py`, `tests/test_scan_plate_check_demo.py`
  (edit): each tool's wall records and saved frames carry the Z read at
  each frame. On `plate-walls`, a Z that cannot be read leaves `z_um` out
  and the registration succeeds, and a halt in that read passes.

**Failure modes**: FM-50 (the frames stay out of the repository), FM-64,
FM-73, FM-74, FM-107, FM-142 (Z is a readback, as XY is), FM-222.

#### 17.9.6 Not verified (for the owner)

- At the Ti2-E: a registration and a plate check at the cells' plane on a
  plate whose +X insides read dim, and the same wells at Z ≈ 4130. Session
  9 images the same walls at five Z and records each well's state (#198).
- Why the insides near these walls read dim (the wells' liquid and meniscus
  is an untested inference).
- At the 4× (#846) a frame is 3.9 mm wide. A dim plateau longer than
  `MIN_PLASTIC_UM` that ends at the rim would be taken for the plastic's
  run and give no point (no sample below `deep`): a refusal, not a wrong
  centre. Nothing at the 4× was measured with a dim inside.

### 17.10 The walls at any magnification (#846)

Fixed by #846's plan (design session, 2026-12-07). The recipe registers the plate at the stand's
lowest-magnification objective that is calibrated (m5 §28.12): the 4× on the Ti2-E once its camera
calibration is kept, the 10× elsewhere. This section says why `plate-walls` needs no change of its own
for that, and fixes the test that keeps it so.

#### 17.10.1 What was measured (2026-12-07, planning #846)

On `main` `a136aea`, with a throwaway test beside `tests/test_plate_walls_demo.py` (the 96-well
`PlateSample`, the camera turned 30° and mirrored, A1, H12 and H1 at their rough references,
`camera-calibration` first on the same run document):

| pixel size | frame | frames taken | worst centre error | residual |
|---|---|---|---|---|
| 0.65 µm | 384 × 512 | 42 | 0.020 µm | 0.013 µm |
| 1.625 µm | 384 × 512 | 24 | 0.047 µm | 0.032 µm |
| 1.583 µm (0.65 × 2.739 / 1.124, the Ti2-E's 4× to 10×) | 384 × 512 | 26 | 0.042 µm | 0.033 µm |
| 0.65 µm | 1200 × 1200 | 24 | 0.011 µm | 0.007 µm |
| 1.625 µm | 1200 × 1200 | 24 | 0.022 µm | 0.012 µm |

And on `demo-sample` with a profile that gives the demo turret's `Objective-2` a pixel size of 2.5 µm
(the demo's 10× reads 1.0 µm, from the demo configuration's own pixel size, not the profile's 0.65):
`camera-calibration` there measured 2.500 µm and kept it; `from_kept=true` reused it; `plate-walls` with
no `refs` chose its wells from the holder's estimate and registered the plate in 24 frames, 0.89 s,
residual 0.003 µm, `PlateResult.objective == "Objective-2"`, `walls.pixel_size_um` 2.500.

#### 17.10.2 Decisions

- **D1. Every bound that is a length on the plate is in µm or a fraction already; the two in pixels
  describe the line's sampling and stay.** In µm or a fraction: the search (`DEFAULT_SEARCH_FRACTION` of
  the radius, `search_um` in µm), the walk's step (`STEP_FRACTION` of the frame's smaller side, times the
  calibration's pixel size), `MIN_PLASTIC_UM`, the circle's `MAX_RMS_FRACTION`, the fit's floor
  (`2.0 × pixel_size_um`), `max_residual_um`, the plate fit's `DIAMETER_TOLERANCE` and
  `SCALE_TOLERANCE`, `check_frame`'s field against the well's diameter. In pixels: `BAND_PX` (a line is
  the mean of 8 rows: the noise of a line, a property of the camera's samples) and `SHOULDER_PX`
  (`2 × BAND_PX`: a wall crossing a band at 45° spreads its fall over the band's width, in the same
  samples). Neither is a length of the plate, and the meniscus rule they serve was measured at the 4×
  (B5, #409, §17.1). `MIN_FRAME_SIDE_PX` is the camera's frame, not the plate.
  - Not chosen: *`BAND_PX` in µm*: at the 4× a band of 9 µm would be 3 rows, and a line's noise would
    rise by the root of 8/3 for no gain in where the wall is.
- **D2. At the 4× `MIN_PLASTIC_UM` takes effect.** At the 10× on the Ti2-E (1200 px at 1.124 µm) a line
  is 1 349 µm long, under 1 400, so only a run that reaches the line's end is the plastic; at the 4×
  (3 287 µm) a run of 1 400 µm inside the frame is too. Its value is the 4×'s own (a meniscus shadow of
  972 µm at most, B5) and stays; §17.9.6's item is the case left to measure.
- **D3. The result names the objective and the pixel size it used**, as it does today:
  `PlateResult.objective` (the turret's label) and `walls.pixel_size_um` (the calibration's, measured: the
  plugin refuses without a `camera-calibration` of the objective in place, `check_calibration`). A
  calibration reused from the stand's store says so in its own record (`from_kept`, §30). No new field.

#### 17.10.3 Tests

- `tests/test_plate_walls_magnification_demo.py` (new): the same plate and the same rough references
  registered at 0.65 µm and at 1.625 µm per pixel on a 384 × 512 frame, the camera turned 30° and
  mirrored as in `test_plate_walls_demo.py` (a `SampleCamera` built at each size on
  `demo_microscope_with_sample`, as 17.10.1's measurement did; that module's `_Camera` fixes 0.65 µm):
  each centre within 1.0 µm of the plate's truth at both sizes, `walls.pixel_size_um` within 3 % of the
  size rendered, and fewer frames at the larger size than at the smaller. The expected centres come from
  the plate's geometry (`_truth`), never from a result (FM-124).

**Not verified (for the owner)**: real walls at the Ti2-E's 4×, with the condenser where the 10× leaves
it (m5 §28.12 D35), and §17.9.6's dim inside at the 4×.

### 17.11 The gaps in what is checked before the first move (#352)

#328's adversarial review and #351's design review deferred four gaps in §17.4's checks before
anything moves (steps 3 to 7) and in what the loop writes. None lets the stage past the layer's own
guards. Each costs the operator a run, or gives a wrong diagnosis. #366 listed the first two as well;
this section decides them, and #352 carries the build of all four. The loop is shared (§20.2, §27), so
D1 and D3 hold for `objective-offsets` and the plate check too, and D4 is built for `plate-walls` only.

#### 17.11.1 What was measured (2026-12-09, planning #352)

On `main` `61344a8`, numpy 2.5.3, useq-schema 0.9.2, the demo devices and the fake core.

- **The centred frame leaves the travel mid-run.** The layer's own limits on the demo stage
  (`open_limited` of `tests/test_plate_walls_demo.py`: `x ≤ H12's recorded x + 3200 + 8 × 187.2 + 10`, the
  walk's furthest frame plus 10 µm). H12 recorded 1 550 µm short of its centre, so that its +X wall lies
  1 550 µm out, inside the search of 1 600 µm. The pre-check of §17.4 step 7 passes, the walk finds the wall,
  and the move to the frame centred on it is refused by the layer: `H12's +X wall: the move to (103496.8,
  -60912.9) µm was refused`, the stage left at (103 445.3, −60 912.9) µm and the run's work lost.
- **A unit slip passes `_checked_refs`.** The 96-well plate, A1 and D7 recorded ten times too far
  ((3 000, −2 000) and (543 036, −257 132) µm): both are inside the bound of ±1 000 000 µm, and with no soft
  limits the stage made 17 moves and took 17 frames at A1 before "no wall found". Had A1's wall been
  found, the next move was to D7. `WellRef` refuses a `nan` or an `inf` already (measured), so the pair
  check below needs no finiteness test of its own.
- **A frame with a pixel that is not a number.** `find_wall` returns `None` on one `nan` pixel of a
  `float32` frame (the percentile is a `nan`, §17.8.2's first predicate `holds a value that is not a
  number`). So the refusal of a frame at the nominal wall already says it, since #732. A later frame of the
  walk that holds one is not told apart from a frame with no wall: the walk goes on, and the refusal at the
  end names the first frame. A `+inf` or `-inf` pixel does not move the percentiles, and `find_wall` gives an
  edge; a block of 5 % `+inf` raises a `RuntimeWarning` (an error in the tests, FM-131). With the wells
  chosen by smc (§33) the loop passes such a well over for another, whatever the camera does. `np.isfinite(
  frame).all()` costs 0.03 ms on a 1 200 × 1 200 `uint16` frame and 0.08 ms on a `float32` one.
- **The pair of recorded centres, for a bound.** A distance between two wells does not depend on the
  plate's rotation or mirror, so the bound needs neither `max_rotation_deg` nor the orientation. A well
  centred by eye is inside the well, within its radius `r` of the centre; `search_um` is held to at most `r`
  (FM-121). Two recorded centres then differ from the nominal distance by at most `2r`, and the plate's
  own pitch by `SCALE_TOLERANCE` (2 %, §17.4's fit refuses beyond it) of the nominal distance. Over every
  round plate of useq's registry (6-, 12-, 24-, 48- and 96-well, and the two Greiner 24-wells), the nearest
  pair of wells is more than `2r + 2 %` apart, so a well recorded one pitch off is outside the bound on
  every one (the pitch is 1.12 to 1.41 diameters); a distance of ten times the nominal one is outside it
  and so is one a tenth of it, on every plate but the 6-well (its adjacent wells: the error is 35 208 µm and
  the bound 2 × 17 400 + 0.02 × 39 120 = 35 582 µm, so a slip of a tenth in its nearest pair is not seen, and
  one of a hundredth is).
- **The soft-limit check on the Ti2-E.** The soft limits ±49 000 × ±29 000 µm and the holder
  (400, −325) µm, for the 24-well and the 96-well plate, both orientations, the 1200 × 1200 frame at 1.124 µm
  and the 384 × 512 one at 0.65 µm, the default search: the wells that pass the walk's offsets are the wells
  that pass `r ± search` (8 of 24, 60 of 96): D1 refuses no well of the stand's own plates that the walk's
  check kept.
- **The runs of §17.3 step 4.1.** Two mutants on `main`: the runs of `below` at `plastic + INSIDE_LEVEL ×
  (inside − plastic)` instead of `threshold` **survives** `test_plate_walls.py` and
  `test_plate_walls_dim_inside.py` (the private-frame tests that would catch it are skipped in CI); the class
  count (`dark = pixels < threshold`) at the split is killed by one test, the float frame whose two levels are
  a rounding apart. The class count can differ from the midpoint's only on such a frame (the 2nd percentile
  is under the split, so its dark class holds at least 2 % of the pixels whatever the frame). A prototype
  frame tells the runs apart: 96 × 640 at 1.125 µm, the inside at 1 000 counts to column 299, then 30
  columns at 145 (0.05 of the way), 30 at 370 (0.3), the plastic at 100 to the end. The midpoint's run
  starts at the dip and `find_wall` puts the wall at column 299.5 (12 points); with the runs at the split
  the dip is a run of 30 samples that reaches no end and is skipped, and the wall is at 359.5.
- **The longest file a run writes.** The temporary file of `write_atomically` (`temporary_path`, 18 characters
  more than the file's name) of `<well>_<side>_walk<k>.tif` for `k = KEPT_WALK_FRAMES` (`H12_+X_walk7.tif`),
  which is longer than the found wall's `<well>_<side>.tif` and than `_seen`/`_lost`. A write that fails
  today is a line in `assumed` that names the OS's error (`FileNotFoundError: ...`), whatever its cause.

#### 17.11.2 D1 — the soft-limit check covers the search's two ends

`check_soft_limits` (in `plate_walls/loop.py`, called by `plate-walls`, `objective-offsets` and the plate
check) takes the search and not the walk's offsets:

```python
def check_soft_limits(
    stage: str,
    xy: XYStage,
    refs: tuple[WellRef, ...],
    *,
    radius_um: float,
    search_um: float,
) -> list[str]: ...
```

For each ref, each side in `SIDES`, two points: the **far end** `recorded + OUTWARD[side] × wall_reach_um(
radius_um, search_um)` (§33's function, so that the choice of the wells and this check read one number),
and the **near end** `recorded + OUTWARD[side] × (radius_um − search_um)`. Each is tested by `within_limits`
(the layer's own `low <= v <= high`). The first that fails, the far end first, is the refusal:

```text
<well>'s <side> wall would be looked for at (<x>, <y>) µm (the <far|near> end of its search of <s:g> µm, <d:.0f> µm out of the recorded centre), outside the stage's soft limits
```

The start and the end of the text are today's, so that the readers of the scan's suffix and of
`endswith("outside the stage's soft limits")` hold. `+ 0.0` and `:.1f` for `x`, `y` as today. With no limits
the result is `[NO_LIMITS_LINE]` as today.

- **Why two ends cover everything.** The walk's offsets are `r` and `r ± k·s` for `k ≤ floor(search/step)`,
  so they lie in `[r − search, r + search]`. The frame centred on the wall is at the wall's measured distance
  `found`, with `|found − r| ≤ search`: the same interval. The soft limits are a box (a limit per axis), and a
  segment is inside a box when both its ends are. The move to the last well's
  fitted centre (§17.4, the end) is inside the diamond that the four far ends span when `search ≤ r`, which
  `checked_search` holds.
- **The cost is a refusal that the walk's check would have kept.** A well whose nominal wall is inside the
  travel and whose search is not is now refused before anything moves, where it used to run until a wall was
  found near the end of the search. The text names the search, and `search_um` is the remedy (as the plugin
  page says). §33 D3 already chose the wells so: a candidate is a well whose whole reach is inside.
- **Not chosen: clipping the search to the travel and saying so in `assumed`.** The operator would then
  get "no wall found" for a wall that lies in the part of the search that was cut, which is a wrong diagnosis
  again. Not chosen: checking the centred frame in the loop, before its move: the stage is then mid-run with
  PFS off and the frames of the walk taken, which is the problem.
- The three callers pass `radius_um` and `search_um` (the `distances` of `objective-offsets` and `offsets` of
  the plate check are still built, for the walk). `plate_walls/choice.py`'s docstrings that say the choice is
  "the soft-limit check of the walk itself" say `r + search` instead.

#### 17.11.3 D2 — the recorded centres are checked against each other and the plate

When `refs` are given (not when smc chooses the wells: nobody typed those), after step 3's per-well checks,
before anything moves and before the calibration is read:

```python
@dataclass(frozen=True, slots=True)
class PairMismatch:
    well_a: str
    well_b: str
    recorded_um: float
    nominal_um: float
    bound_um: float


def worst_pair_mismatch(
    nominal_offsets_um: Mapping[str, tuple[float, float]],
    refs: Sequence[WellRef],
    *,
    radius_um: float,
    scale_tolerance: float,
) -> PairMismatch | None: ...
```

in `plate_walls/algorithm.py` (pure). For every pair of refs `(i, j)`, `i < j` in the order given:
`recorded = hypot` of the recorded positions' difference, `nominal` the same of `nominal_offsets_um` (the
plugin gives `plate_registration.algorithm.nominal_offsets(plate)`; the well names are `normalise_well`'d),
`bound = 2 × radius_um + scale_tolerance × nominal`, and the pair's excess `|recorded − nominal| − bound`. The
result is the pair with the **largest positive** excess (the first of equal ones), `None` when no pair has a
positive excess. The plugin passes `radius_um = well_size[0] × 500` and `scale_tolerance = SCALE_TOLERANCE`
(`plate_registration.algorithm`, the bound that `calibrate` applies to the fitted centres). The refusal, a
`PluginRunError`:

```text
<A> and <B> were recorded <recorded:.0f> µm apart and the <plate> plate's wells are <nominal:.0f> µm apart; a well centred by eye lies within <r:.0f> µm of its centre, so they may differ by <bound:.0f> µm at most: are the positions in µm, and is each recorded in the well it is named for?
```

- **Why a distance and not the vectors.** The plate's rotation (up to `max_rotation_deg`), its orientation
  and a mirrored stage axis all leave a distance as it is, and the plate's A1 is unknown at this point. The
  issue's "plus a few degrees of rotation" is for a comparison of vectors, which needs a fitted plate.
- **Why `2r`.** It is the operator's own contract, "centred by eye in the well" (§17), and it needs no
  search: one value for the page's captures and the CLI's `refs`. The walk brings back a ref off by up to
  `search_um` (at most `r`, the default `r / 2`) along an axis (§17.4), so a ref that the walk can serve is
  within `2r` of another in distance. Only two refs each off by about `√2 r`, in opposite directions along their
  line, could pass the walk and fail the bound, and a well centred by eye while the operator watches Live is
  not that far off.
- **What it catches** (§17.11.1): a coordinate typed ten times too large or too small for one well or for all
  of them, a position in mm, a well recorded in its neighbour (one pitch), the wrong plate type. **What it does
  not**: every ref shifted by the same offset (the stage's origin, a plate put on the stage by hand), which
  `max_residual_um` and the walk's "no wall found" still meet; a slip of a tenth in a 6-well plate's nearest
  pair (§17.11.1). §17.4's bound of ±1 000 000 µm stays (FM-32); this check is the one that needs the plate.
- No new parameter: nothing here is the operator's to tune, and a recorded position that fails is a wrong
  recording.

#### 17.11.4 D3 — a frame that is not finite ends the run and says the camera

`_snap` (in `plate_walls/loop.py`, so for the three tools), after the shape check and before the Z read: a
frame whose `dtype.kind` is `"f"` and that holds a pixel that is not finite is refused with a plain
`PluginRunError` (never a `WellRefused`: it is the camera's, not the well's, so a tool that chooses its wells
does not pass the well over):

```text
the camera's frame for <where> has <n> of <size> pixels that are not finite numbers (a <dtype> frame): give the camera a mode that returns numbers
```

`<where>` is `_snap`'s `where` (`H12's +X wall`), `<dtype>` is `frame.dtype` (`float32`). An integer frame is
not tested. Nothing is written for it (as for a frame of another shape, §17.8.3), the stage is where the last
move left it, and the callers' WARNING says where. `camera-calibration` asks for the same mode in nearly the
same words (`the camera's frame has a value that is not finite; nothing was moved. Give the camera a mode that
returns numbers`); this one cannot say "nothing was moved". `_look`'s `holds a value that is not a number`
stays, for a caller of `find_wall` that does not go through the loop.

#### 17.11.5 D4 — a run folder too long for Windows is refused before anything moves

`plate-walls` with `save_frames` true, on Windows, checks the longest path it can write before the first
move, as the scan does (FM-24, §8): in `plate_walls/loop.py`,

```python
def check_frame_paths(
    stage: str, run_dir: Path, folder: str, wells: Iterable[str], remedy: str
) -> None: ...
```

with module attributes `MAX_PATH: int = 260` and `ON_WINDOWS: bool = os.name == "nt"`, read at the call so
that a test sets them (the pattern of `scan` and `cell-focus`: unifying the copies is not this issue).
`folder` is the run-relative folder (`plate-walls/<token>`), `wells` the wells the run can write (`refs`' names,
or the chosen candidates' names), `remedy` the sentence that ends the text. It resolves the longest path with
`resolve_in_run(run_dir, f"{folder}/{name}")`, takes `len(str(temporary_path(path)))` and refuses when it is
`>= MAX_PATH`:

```text
a frame's path would reach <n> characters while it is written, and Windows takes <MAX_PATH - 1> at most unless long paths are enabled (not assumed): move the run document to a shorter folder, or give save_frames=false, then run plate-walls again
```

- **The names come from one place.** The loop's file names become functions of `loop.py` (`found_name(well,
  side)`, `walk_name(well, side, k)`, `seen_name(well, side)`, `lost_name(well, side)`), used by the writes
  and by `frame_names(well)`, which lists all of them for `k` in `1..KEPT_WALK_FRAMES`; the check takes the
  longest. The check and the write cannot differ (FM-24's rule for `temporary_path`).
- The token is made before the check (`new_token()`, 12 characters, as it is now). A run folder that cannot
  be resolved (`resolve_in_run`'s `ValueError`, or its `OSError` cause) is `the run folder cannot be read (<the
  OS's words>): check the disk or the network share, then run plate-walls again`, raised outside the handler
  (FM-98), as `cell-focus`'s `_resolve` does.
- **Not chosen: running without the frames and saying so.** A refusal that has no frame cannot be diagnosed
  afterwards (§17.8, FM-222), and the scan that follows would be refused on the same run document.
- **Out of scope:** `objective-offsets` and the plate check save under their own folders and have the same
  gap. They call the same function with their folder (an issue of its own, opened with this plan).

#### 17.11.6 D5 — what a pull request that touches the walls' detector must keep

§17.9.2 fixes the runs and the class count at the midpoint and the ratio's split at `INSIDE_LEVEL`. The
class count is pinned (§17.11.1). The runs are not, so the build adds the test below and a failure-modes entry
(*a statistic over a subset that a derived threshold defines can be empty*: `_look` took the mean of the pixels
under `low + 0.2 × (high − low)`, which holds none on a float frame whose two levels are a rounding apart, and
`nan > MAX_DARK_RATIO` is False; #837's report).

#### 17.11.7 Tests

All expected values are written from the plate's geometry and from the arithmetic here, never from a result
(FM-124). A test value is never the bound it is compared with: it lies on each side of it.

- `tests/test_plate_walls_demo.py` (edit):
  - D1: `test_a_wall_found_at_the_end_of_the_search_is_refused_before_anything_moves_when_its_frame_would_leave_the_travel`
    (§17.11.1's run on `open_limited`: 0 snaps, the stage at its start, the reason of D1 with `the far end of
    its search of 1600 µm, 4800 µm out`; on `main` the run is refused mid-run by the layer). Edited: the four
    tests that read the soft-limit text (`test_a_walk_outside_the_soft_limits_is_refused_before_anything_moves`,
    the parametrized `test_a_walk_that_leaves_the_travel_on_any_axis_is_refused_before_anything_moves`,
    `test_a_frame_exactly_on_a_limit_is_inside_it_and_a_run_with_limits_says_nothing_of_none` with `d = r +
    search`, `test_the_soft_limits_of_the_layer_refuse_a_move_and_name_it`). New:
    `test_a_recorded_centre_outside_the_travel_is_refused_at_the_near_end_of_the_search` (the lower limit of x
    at A1's recorded x plus 3 200 µm, between its +X wall's near end at 1 600 and far end at 4 800: A1 is the
    first ref and +X the first side, and the near end names it).
  - D2: `test_references_recorded_ten_times_too_far_are_refused_before_anything_moves` (A1 and D7 as in
    §17.11.1: no move, no snap, both wells and both distances in the text),
    `test_a_well_recorded_in_the_wrong_well_is_refused_before_anything_moves` (D7's position given as H12's).
    No test of a ref that must pass: the registrations of the module and of the others that give `refs` (638
    passed, one changed, with D2 built as a prototype) pass it, 4.5 mm off in
    `test_a_side_with_no_wall_keeps_the_nearest_frames_of_its_walk` included.
  - D3: `test_a_frame_with_a_pixel_that_is_not_finite_ends_the_run_and_names_the_camera`, parametrized over
    `nan`, `inf`, `-inf` and over the nominal frame, a later walk frame and the centred frame (through
    `_Camera(spoil=...)`, a `float32` frame); the text whole, the stage where it was left (the WARNING of
    §17.4), nothing written; on `main` the walk goes on.
  - D4: `test_a_run_folder_too_long_for_windows_is_refused_before_any_move`,
    `test_a_frame_path_one_character_under_the_limit_is_written`,
    `test_a_long_path_is_not_refused_off_windows`, `test_a_long_path_is_not_refused_without_save_frames`,
    `test_the_longest_name_of_the_run_is_the_one_checked` (a limit one over the found frame's name refuses: it
    is the seventh walk frame's), `test_every_file_a_run_writes_is_a_name_the_check_knows` (a registration
    and a side with no wall, every file in `plate-walls/<token>/` is in `frame_names(well)`).
- `tests/test_plate_walls_auto_demo.py` (edit): `test_a_frame_that_is_not_finite_is_not_a_reason_to_pass_a_well_over`
  (§33 mode: the run ends with D3's text, no `WellRefused`, the next candidate is not tried).
- `tests/test_objective_offsets_demo.py` (edit): D1's far end in the walk's refusal, and D3's refusal (the
  shared loop). `tests/test_plate_check_demo.py` (edit):
  `test_the_far_end_of_the_checks_search_is_what_the_soft_limits_are_checked_against` (limits between the
  walk's furthest frame and `r + 1000`): D1 has a test per caller, each with its own search. Measured with D1
  and then D2 built as a prototype: the existing tests
  of `objective-offsets`, the plate check, the scan's plate check (its `H12's` still begins the text), the
  chosen wells and the recipe pass unchanged. The ones that change are `test_plate_walls_demo.py`'s: the four
  soft-limit tests above (six cases) and, for D2, `test_the_soft_limits_of_the_layer_refuse_a_move_and_name_it`:
  it records A2 100 µm from A1, where the plate's pitch is 9 000 µm, and D2 refuses that first. Its A2 goes to
  (9 000, 0) µm, and its expected text is D1's.
- `tests/unit/test_plate_walls.py` (edit): `worst_pair_mismatch` on `nominal_offsets` of each round plate:
  `test_wells_centred_inside_their_wells_agree_with_the_plate` (errors of one radius in opposite directions),
  `test_a_distance_ten_times_the_nominal_one_is_a_mismatch_that_names_the_pair`,
  `test_a_well_recorded_one_pitch_off_is_a_mismatch_on_every_round_plate` (parametrized over the plates),
  `test_the_distances_do_not_depend_on_the_plates_rotation_or_mirror` (10° and 170°, mirrored: `None`),
  `test_the_bound_is_two_radii_plus_the_scale_tolerance` (a pair 50 µm inside and 50 µm outside),
  `test_the_pair_with_the_largest_excess_is_named_and_a_tie_goes_to_the_first`,
  `test_the_frame_names_of_a_well_are_found_walk_seen_and_lost`.
- `tests/unit/test_plate_walls_dim_inside.py` (edit): `test_the_runs_stay_at_the_midpoint_and_not_at_the_inside_level`
  (§17.11.1's frame: the edge's median column within 1 px of 299.5, 12 points). The develop session runs
  `scripts/dev/mutant.py` with the runs at the split (`below = lines < (plastic + INSIDE_LEVEL × (inside −
  plastic))`): killed by this test and by no other non-skipped test of the module before it.

**Failure modes**: FM-24 (the longest path, checked on the file `write_atomically` makes first), FM-30, FM-32
(the bound of ±1 000 000 µm gains the check of the recorded positions against each other), FM-64 (a halt and
a stop pass `_snap` unchanged), FM-73, FM-74 (at most 15 pairs, one `isfinite` per frame), FM-88, FM-98,
FM-121, FM-124, FM-131, FM-142, FM-222 (the refusal that is decided on a frame says what it counted).

#### 17.11.8 Not verified (for the owner)

- At the Ti2-E: a registration with `refs` of two wells whose typed positions are ten times too large (the
  refusal and nothing moved), and the same wells typed right. A real camera in a float mode does not exist
  on the Ti2-E (the Prime 95B is 16-bit): D3 is a guard.
- On a Windows PC with a long run folder (more than 240 characters): D4's refusal, and the scan's that
  follows it on the same folder. The tests set `ON_WINDOWS` and `MAX_PATH`; the real limit depends on the
  PC's long-path setting, which is not assumed.
- D1 on a stand other than the Ti2-E: the Zeiss profile's soft limits have not been run through §17.11.1's
  comparison.

## 18. The plate in another objective's frame (#340)

A plate registered with the 4× or the 10× is scanned with the 40×. The
offsets between objectives are the profile's, handed out by
`ObjectiveTurret.offset()` (m2 §13); this section records which objective a
plate was registered with and moves the plate into the frame of the
objective that uses it. Only XY moves: the layer applies no Z offset (m2
§13.2).

### 18.1 The plate slot records its objective — `slots/plate.py`

`PlateResult` (§3.2) gains, after `fit` (and after `walls`, §17.2, once
#328 has added it):

```python
objective: str | None = None
```

The turret label of the objective the plate's positions were taken with;
`None` when the stand has no turret, and in every document written before
#340 (unknown, not the one in place). It is a field with a default so that
older run documents still load.

It is the plate's own objective, for every method. `walls.objective`
(§17.2) stays as #328 defines it: the objective the wall frames were
taken with, which for `wall-images` is the same label.

### 18.2 Moving a plate between objectives — `smc/plugins/objectives.py` (new)

```python
def objective_for(
    stage: str, requested: str | None, turret: ObjectiveTurret | None
) -> tuple[str | None, bool]: ...


def objective_shift_um(
    origin: ObjectiveOffset, target: ObjectiveOffset
) -> tuple[float, float] | None: ...


@dataclass(frozen=True, slots=True)
class PlateInFrame:
    plate: PlateResult
    objective: str | None
    shift_um: tuple[float, float] | None
    assumed: tuple[str, ...]


def plate_for_objective(
    plate: PlateResult, objective: str | None, turret: ObjectiveTurret | None
) -> PlateInFrame: ...
```

- **`objective_for`** is `scan-plan`'s `_objective_for` (§7.3) moved here
  unchanged, messages included, with the stage's name as its first
  argument: the requested objective, checked against the turret, or the one
  in place; an empty position or a requested objective on a stand with no
  turret is a `PluginRunError` of `stage`. `scan-plan` imports it.
- **`objective_shift_um(origin, target)`** is `target.xy_um −
  origin.xy_um`, per axis; `None` when either is `None` or the two
  references differ.
- **`plate_for_objective`**, in this order:
  1. `objective == plate.objective` (both `None` included): `plate`
     itself, `shift_um=(0.0, 0.0)`, no line.
  2. `plate.objective is None`: `plate` itself, `shift_um=None`, the line
     `the plate does not record the objective it was registered with: no
     offset between objectives is applied for <objective>`.
  3. `objective is None`: `plate` itself, `shift_um=None`, the line `the
     objective in use is unknown: the plate's positions are
     <plate.objective>'s, and no offset between objectives is applied`.
  4. `turret is None`, or `objective_shift_um(turret.offset(plate.objective),
     turret.offset(objective))` is `None`: `plate` itself, `shift_um=None`,
     the line `the offset between <plate.objective> and <objective> is not
     measured (the profile's [objectives]): the positions are
     <plate.objective>'s, not corrected`.
  5. Otherwise the plate **translated**: a new `PlateResult`, built once by
     `PlateResult.model_validate` from the dump (never `model_copy`, which
     skips validation), with `a1_center_xy_um` and every `refs` entry's
     `x_um`, `y_um` plus `shift_um`, `objective=objective`, everything else
     as it was (the rotation is unchanged: the shift is a translation, m2
     §13.2). No line: the offset is measured. The plugin logs at INFO the
     shift and both offsets' `measured`.

  The line of 2, 3 or 4 is also logged at WARNING by the plugin that
  receives it. `plate.assumed` is left as it is: the caller copies it as it
  does today.

Translating `a1_center_xy_um` moves every well centre and wall point by
exactly the shift (measured: 0.0 µm of difference on A1, D7 and H12 of a
96-well plate at 3°, centres and left walls, useq-schema 0.9.2).

### 18.3 Who fills it, who uses it

- **`plate-registration`** (§5.3): `PlateRegistrationParams` gains
  `objective: str | None = Field(None, description="The objective the
  references were centred with, by its turret label; default the one in
  place when the registration runs.")`. `run` calls
  `objective_for(_NAME, params.objective, microscope.get(ObjectiveTurret))`
  first, before the fit, and the result carries it. A turret read that
  raises is not caught (the runner records the stage `failed`).
- **`plate-finding`** (§6): `objective_for(_NAME, None, turret)` at the
  start of every attempt, before anything moves. `SurveyCheckpoint` gains
  `objective: str | None = None`, written by the attempt that creates the
  checkpoint. A resumed attempt whose objective differs from a checkpoint's
  that is not `None` is refused before anything moves: `the survey began
  with <a> and the objective in place is <b>: turn the turret back to <a>
  and resume, or run the survey again without --resume`. After the last
  point and before the fit, the objective is read again; a different one
  ends the attempt with `the objective changed during the survey, from <a>
  to <b>: run the survey again without --resume`. The result carries it.
- **`plate-walls`** (§17.4, #328): its result sets `objective` to
  `WallImages.objective`, the objective in place. Of #328 and #340, the
  issue developed second adds that line and its test
  (`test_the_wall_registration_records_its_objective`); if #340 lands
  first, #328 reads the objective with `objective_for(_NAME, None, turret)`,
  so that an empty position is refused as everywhere else.
- **`goto-well`** (§5.3): `objective_for(_NAME, None, turret)`, then
  `plate_for_objective(plate, objective, turret)` before the target is
  computed; the target is the frame's plate's centre or wall point.
  `GotoWellResult` gains `objective: str | None`, `plate_objective: str |
  None` and `shift_um: tuple[float, float] | None`; the frame's line joins
  `assumed` after the plate's.
- **`scan-plan`** (§7.3): after `objective_for`, `plate_for_objective(plate,
  objective, turret)`; every later use of the plate in `run` (the grid's
  well size, `plan_fields`) takes the frame's plate, so `plate_plan` and
  every field are in the plan's objective's frame. That objective is the
  requested one when it is not in place: the plan is for it, and `scan`
  refuses to run it with another (§8). `ScanPlanResult` (§3.4) gains
  `plate_objective: str | None = None` and `objective_shift_um: tuple[float,
  float] | None = None` (defaults for older documents: unknown). The
  frame's line joins `assumed` before the basis's.
- **`scan`** (§8): unchanged. It visits the plan's fields, which are in the
  plan's objective's frame, and already refuses another objective in place
  at the start and at both ends of every well.
- **Downstream** (`cells`, `density`, `route`, `report`, `nis-export`, the
  page's maps of the scan) reads wells from `plan.plate_plan`, now in the
  scan's frame, and is unchanged. `route` to another objective keeps its
  `assumed` line `no offset between the two objectives is applied`: whether
  NIS-Elements applies its own is not known (m2 §13.8), and applying ours
  is a later issue.
- **The plate page** is unchanged: it registers through `plate-registration`
  with the objective in place, and goes to a well through `goto-well`. Its
  map of the plate draws the registration's frame; a shift of tens of µm
  does not show at the scale of a plate.

### 18.4 Tests

- `tests/unit/test_objective_offsets.py` (pure, a stub turret):
  `objective_shift_um`'s sign (target minus origin, with neither offset
  zero), unknown on either side, differing references; each rule of
  `plate_for_objective` with its exact line; the translated plate's A1,
  every ref, `objective`, rotation and fields unchanged, and a refusal of
  the translated values by validation not bypassed.
- `tests/test_goto_well_demo.py`: on a demo profile whose `[objectives]`
  names `Nikon 20X Plan Fluor ELWD` as the reference, with the 10× at
  `(5.0, -2.5)` and the 40× at `(-32.5, 9.75)` (a shift 10× → 40× of
  `(-37.5, 12.25)`, anisotropic, FM-73), a plate registered with the 10×
  and the 40× turned in: the target is the registration's plus the shift,
  written from the numbers above and not from the code (FM-124); the same
  objective: no shift, no line; an offset unknown: the target unshifted and
  the line.
- `tests/test_scan_plan_demo.py`: a plate registered with the 10× planned
  for the 40× (requested, not turned in): every field and every well of
  `plate_plan` is the 10× plan's plus the shift; `plate_objective` and
  `objective_shift_um` are recorded; a plate with no objective gives the
  line of rule 2.
- `tests/test_plate_registration_demo.py`, `tests/test_plate_finding_demo.py`:
  the result records the objective in place and the one requested; an
  objective not on the turret is refused; the survey's resume with another
  objective and a turn during the survey are refused.
- `tests/unit/test_slots.py`: a `PlateResult` dump without `objective`
  loads with `None`; the same for `ScanPlanResult`'s two fields.

### 18.5 Not verified

- m2 §13.8. A plate registered at 4× and scanned at 40× at the stand is the
  first real test of the whole.

## 19. The sides of a wall, in the frame they are named in (#327)

A wall is named by a direction, and a direction means something in one frame
only. Three frames meet at a plate: the **image** the operator looks at (`left`,
`right`, `top`, `bottom`), the **stage** (`+X`, `-X`, `+Y`, `-Y`: the X and Y of
`smc stage get`, M1 §2) and the **plate**, the stage's turned by the plate's small
rotation. Until #327 one set of words, `left right top bottom`, was typed in the
image frame by the operator (on the page, and in the docs' steps) and read in the
stage frame by the layer (`centre_from_walls`, `wall_position`, `goto-well`).
FM-189 is that failure. This section fixes which words each part uses; the page's
side of it is m5 §13.

### 19.1 What was measured (2026-11-09, planning #327)

On throwaway prototypes that are not committed; main at `13687da`, Python 3.13,
useq-schema 0.9.2.

- **The incident, reproduced.** `centre_from_walls("24-well", "B3", …)` with the
  two touches of Ti2-E session 2 as the operator named them on the image, `left` at
  (17967.9, −10237.1) and `bottom` at (10368.3, −2334.1), gives (25767.9, 5465.9),
  both axes assumed: the issue's seed, 15.5 mm from B3's centre of §17.1,
  (10182.0, −10087.9).
- **A pair named on the image is refused, not misread.** The four touches of
  §17.1's table, named as the files are (`left` at X 18067.4, `right` at X 2468.0),
  are refused with `B3's left and right walls are -15599 µm apart, a 24-well well is
  15600 µm (-200.0%): a touch of another well, or off the wall`. The signed size
  catches a swapped pair, and names a wrong cause for it.
- **The camera's turn decides which side is which.** From the matrix of §3.1 for
  each camera, the stage side of each image side, and what a stage step does to the
  image (the content moves by `−M⁻¹ · d`, in pixels, `+col` right and `+row` down):

  | camera | `left` | `right` | `top` | `bottom` | +X step: the image moves | +Y step: the image moves |
  |---|---|---|---|---|---|---|
  | 0° | −X | +X | +Y | −Y | left | down |
  | 0°, mirrored | +X | −X | +Y | −Y | right | down |
  | 90° | −Y | +Y | −X | +X | up | left |
  | 90°, mirrored | +Y | −Y | −X | +X | up | right |
  | 180° (the Ti2-E at 10×) | +X | −X | −Y | +Y | right | up |
  | 180°, mirrored | −X | +X | −Y | +Y | left | up |
  | −90° | +Y | −Y | +X | −X | down | right |
  | −90°, mirrored | −Y | +Y | +X | −X | down | left |

  The words `left right top bottom` that the layer read until now are the first row
  only: right on an upright camera, reversed on both axes at 180°. The 180° row is
  Ti2-E session 2 as the frames and Drive showed it (§17.1: the image's right is −X
  and its bottom +Y; `→` moved the image right and `↑` up); `camera-calibration` was
  not run there. A real `camera-calibration` on the synthetic stand (384 × 512, the
  camera at 0°, 90°, 180°, 180° mirrored, 3° and 30° mirrored) measured the rotation
  within 0.02° and the mirror right, and gave the sides of the rows above; at 30° no
  side is on a stage axis (30.0° off).

### 19.2 One frame for each word

- **The layer takes stage directions only.** `WallTouch.side` is `WallSide`
  (`"+X"`, `"+Y"`, `"-X"`, `"-Y"`, §17.2's), and `GotoWellParams.side` is
  `Literal["centre", "+X", "-X", "+Y", "-Y"]`. A side is the wall reached from the
  well's centre by going that way **along the plate's own axes** (the stage's,
  turned by the plate's rotation): `-X` is what `left` was, `+X` `right`, `-Y`
  `bottom` and `+Y` `top`. `wall_position(result, well, side)` takes the same
  four; `centre_from_walls` reads them per axis as §5.2 says, with the names
  changed, and `plate-walls` already used them.
- **The old words are refused, never read in the other frame.** One helper in
  `slots/plate.py`, `refuse_image_side(value)`, used as a `field_validator(...,
  mode="before")` on `WallTouch.side` and on `GotoWellParams.side`: a value in
  `IMAGE_SIDES` raises `ValueError` with the text below; any other value goes on
  to the `Literal`'s own check.

  ```text
  side 'left' is a side on the image: a wall is named by a stage direction, -X, +X, -Y or +Y (the plate page names walls on the image and maps them with the camera calibration)
  ```

  A run document written before holds the old words in `params.walls`; they are
  not translated (a translation is a guess of the frame, the defect itself): `smc
  run` of such parameters is refused with the text above, and the page reads no
  capture its model refuses (`_captured`, logged, unchanged). The only such
  documents are Ti2-E session 2's (smc 0.0.1).
- **Why not keep the words and add image ones.** The same word in two frames is
  the defect; a renamed word is refused where it is used in the old sense, and
  cannot be read in the other frame by anyone.
- **`ImageSide`, `IMAGE_SIDES`** live in `slots/plate.py` beside `WallSide`
  (`Literal["left", "right", "top", "bottom"]` and the tuple of its four values),
  exported by `smc.plugins.slots`.
- **A swapped pair says so.** `_check_size`'s signed size is kept. When the size
  is negative and its magnitude is within `DIAMETER_TOLERANCE` of the nominal, the
  refusal is, with `lo`, `hi` the pair's sides (`-X`, `+X` or `-Y`, `+Y`) and
  `gap` the magnitude in µm:

  ```text
  B3's -X and +X walls are swapped: the +X wall is 15599 µm on the -X side of the -X wall, a 24-well well's width; touch them again, each named by its direction from the well's centre
  ```

  (`height` for the Y pair.) Any other size off by more than the tolerance keeps
  today's text with the sides named in the new words (`B3's -X and +X walls are
  9200 µm apart, a 24-well well is 15600 µm (-41.0%): a touch of another well, or
  off the wall; touch them again`). Messages of the other refusals: `no X wall for
  B3: give -X and/or +X`, `no Y wall for B3: give -Y and/or +Y`, `B3: the -X wall
  is given twice`.

### 19.3 Image sides — `smc/plugins/frames.py` (new)

Pure arithmetic on the camera matrix of §3.1: it imports `Matrix2` from
`geometry` and the side types from `slots/plate.py`, and nothing from
`smc.hardware`. It is the only place that turns an image word into a stage word.

```python
ImageDirection = Literal["left", "right", "up", "down"]
QUARTER_TURN_TOLERANCE_DEG = 5.0


def stage_side_of_image_side(side: ImageSide, matrix: Matrix2) -> WallSide: ...
def image_direction_of_stage_step(
    step: WallSide, matrix: Matrix2
) -> ImageDirection: ...
```

- **An image side** is a direction from the well's centre on the image: `right` is
  the matrix's first column `(m00, m10)` (a pixel to the right of the frame's
  centre is `M @ (1, 0)` µm from it), `bottom` its second `(m01, m11)`, and `left`
  and `top` their opposites. The stage side is the axis on which that vector has
  the larger component, with the component's sign.
- **A stage step** moves the image content by `−M⁻¹ @ d` pixels for a stage step
  `d` (`+X` is `(1, 0)`, `-Y` is `(0, -1)`); the words are `right` for `+col`,
  `left`, `down` for `+row` and `up`, again on the axis of the larger component.
- **The quarter turn.** Both functions refuse a vector more than
  `QUARTER_TURN_TOLERANCE_DEG` off a stage axis, `off = degrees(atan2(minor,
  major))` with `major`, `minor` the larger and smaller component's magnitudes,
  written `not off <= tolerance` so that a `nan` is refused (FM-104). 5° is chosen,
  not measured: a wall touched `t` µm off the well's mid-line errs by `t · sin(5°)`
  on the axis read, 87 µm for 1 mm, about what a hand-touched wall is worth at 10×
  (§5.2 gives the plate's analogue), and a mounted camera is within a degree or two
  of a quarter turn. A camera further turned is for centring wells (`refs`) or for
  `plate-walls`, which takes the matrix itself.
- **The refusals** are `ValueError`s with these texts: a matrix that cannot be
  inverted or is not finite, `the camera matrix cannot be inverted (determinant
  <d>); run camera-calibration`; a vector off a quarter turn, `the camera is turned
  <off:.1f>° away from the stage's axes, a quarter turn at most 5° off: an arrow
  moves the image diagonally and an image side is not a stage side`.
- **Which matrix.** Rotation and mirror belong to the optical path (the camera's
  port, the mirrors), not to the objective, so the page uses the latest *usable*
  `camera-calibration` whatever its objective (m5 §13.1). A calibration is of the
  path it was measured in: after a change of camera port or light path,
  `camera-calibration` is run again (said in the plugin's docs).

### 19.4 Who maps

The plugins never see an image side. `plate-registration`, `goto-well` and
`plate-walls` take stage directions, so each stays a pure function of its
parameters and the `plate` slot: a plugin that read a camera calibration would
make a registration depend on a slot that its parameters do not show (M3 §1).
The plate page, whose operator reads the image, names walls on the image and maps
them with `frames.py` before it builds a parameter (m5 §13). On the command line
the operator names stage directions, and the docs say which frame each word is in
and how to read the stage's from the camera calibration (the table of §19.1).

### 19.5 Tests (FM-189's check)

- `tests/unit/test_frames.py` (new): the eight rows of §19.1, **written out in
  the test** and not computed with the code (FM-124), for each of the four image
  sides and both steps; `((-1.1, 0.0), (0.0, 1.1))` is the Ti2-E's matrix of §17.1;
  a camera 4.0° off a quarter turn is accepted and one 6.0° off refused (the
  bound is 5.0°, so neither value sits on it) with the text above; a `nan` and a
  singular matrix are refused.
- `tests/unit/test_plate_registration.py` and `tests/test_plate_registration_demo.py`:
  the incident's two touches, named in stage directions as the image-frame table
  gives them (`left` → `+X` at (17967.9, −10237.1), `bottom` → `+Y` at (10368.3,
  −2334.1)), give B3's centre at (10167.9, −10134.1), 14 and 46 µm from the
  measured centre, not (25767.9, 5465.9); the four touches of §17.1 give
  (10267.7, −10038.05) with a width of 15599.4 µm and a height of 15400.9 µm; the
  old words are refused with §19.2's text, on `WallTouch` and on `GotoWellParams`;
  a swapped pair gets the swapped text and an off-size pair the other.
- `tests/test_goto_well_demo.py`: `side=+X` and `side=-Y` go to the points that
  `left` and `bottom` went to; the demo's wall points are unchanged by the rename.
- The page's tests (m5 §13.3) hold the end-to-end check: a stand whose matrix is
  the Ti2-E's, walls captured under image names, the centre found where the walls
  are.

### 19.6 Not here

- **The fitted centre as a cross on Live** before the registration is kept (the
  issue's third question): it needs an overlay on the live frame (m5 §5), a design
  of its own. This issue's guards are the mapping, the swapped-pair refusal and the
  page's note of the mapping; the owner decides whether the cross follows.
- **A profile key for the camera's orientation.** It would be a second source for
  what `camera-calibration` measures; the page asks for the calibration instead.
- **A mode of the page that needs no calibration** (an opposite pair oriented from
  the two positions alone): a second mechanism for a case that one
  `camera-calibration` removes.

### 19.7 Not verified (for the owner)

- **Which way the plate's grid runs on the Ti2-E's stage** (#327's question, #334).
  The check, at 10× with B3 registered from its walls (a seed, rotation 0 assumed):
  `smc run goto-well --param well=C4`. `useq` puts C4 at (+19 000, −19 000) µm from
  B3 (24-well pitch, measured 2026-11-09), so from B3's centre of §17.1 at about
  (29 182, −29 088). A well under the objective within a couple of mm means the
  columns run towards +X and the rows towards −Y, as `useq`'s: nothing to do. Else
  centre C4 and read `smc stage get`, and write both positions in the report. Two
  wells whose columns run towards −X fit a rotation of 180° and `calibrate`
  refuses it as beyond `max_rotation_deg` (measured: `the fit turns the plate by
  180.0°, beyond ±10°: a reference well is misidentified …`), the safe answer; what
  the layer does for a plate that lies turned on the stage is a design after the
  measurement, not a guess now.
- **`camera-calibration` at 10× on the Ti2-E**: `rotation_deg` near ±180° and
  `mirrored` false are the 180° row of §19.1. Any other result is the finding.
- **Which way NIS-Elements' own XY control moves the image** (press `→` and `↑`,
  then the joystick the same ways, and note each): the page's note under the pad
  says what the arrows do here, and the owner compares.

## 20. The offsets between objectives, measured from the plate (#380)

The owner (2026-11-09): the plate is registered with the 4×, and the offsets
4× → 10× and 4× → 40× should come from the plate itself, not from a stage
micrometer centred by hand (m2 §13.6). `smc/plugins/objective_offsets/`,
entry point `objective-offsets =
"smc.plugins.objective_offsets.plugin:ObjectiveOffsetsPlugin"`, slot
`objective-offsets`. The tool reads `plate` (a registration by `plate-walls`,
§17), turns the turret to each target objective, re-measures under it the
centres of the wells the registration measured, with `plate-walls`' own loop
and the target's own camera calibration, and gives each target's offset from
the registration's objective. `smc objective offset --from-run-doc` shows what
that puts into the profile's `[objectives]` (m2 §13.3), and `--write` writes it.

**What the operator does** (the Ti2-E, a 24-well plate):

1. Once per objective, in a run document of its own, which later sessions
   reuse: `smc objective set "2-Plan Fluor 10x" --confirm`, the stage on a
   well's wall, `smc run camera-calibration -p nikon-ti2 --run-doc
   cal-10x.json`; the same with the 40× into `cal-40x.json`.
2. The 4× in place: `camera-calibration` and `plate-walls` into `run.json`
   (§17).
3. `smc run objective-offsets -p nikon-ti2 --run-doc run.json --param
   'targets=["2-Plan Fluor 10x", "3-Plan Apo LmbdD0.25 40x"]' --param
   'calibrations=["cal-10x.json", "cal-40x.json"]' --param confirm_turns=true`.
4. `smc objective offset -p nikon-ti2 --from-run-doc run.json --session
   "session 3 (#NNN)"` prints what it would write; the same with `--write`
   writes it; `smc objective offset -p nikon-ti2` reads it back against the
   turret.

**The same feature is the well's measured centre.** m2 §13.2 compares the
stage positions that centre one feature under two objectives. Here the
feature is a well's centre as `plate-walls` measures it from its four walls
(a point, which one wall is not): under the registration's objective it is
`plate.walls.wells[i].center_xy_um`, under the target the same loop gives it
again. The plate's fit is not used: its prediction for a well carries the
fit's residual (up to `max_residual_um`, §17.4), which the two measured
centres of one well do not.

**A calibration per target, from another run document.** The camera's turn
and mirror decide which way every wall lies (§17.1), and the scale changes
with the objective: a wall is looked for with the target's own matrix or not
at all. A `camera-calibration` run in `run.json` would replace the one the
plate was registered with and make `plate` stale (§1.7), so each target's
calibration comes from a document of its own, loaded by the rule
`camera-calibration` reuses one with (§4.2, `from_run_doc`).

**Not here**: the plate page (its block after a registration, the objective
in place at each step and the turns' confirmation: m5 §18, #382, which reads
the write of §20.7 as a library, §20.11); a Z offset (m2 §13.2: the layer applies none; a focused Z
needs the operator, which a plugin cannot ask, §5.1, or a declared PFS lock
of #349); a plate registered by `plate-registration` or `plate-finding` (their
positions are centred by eye or fitted, not measured centres); turning back to
the registration's objective at the end (FM-88); the magnifier lever (FM-103:
the offsets are keyed by objective alone, and the result says so).

### 20.1 What was measured (2026-11-09, planning #380)

On throwaway prototypes that are not committed; main at `17d72c7`,
pymmcore-plus 0.18.1, useq-schema 0.9.2, numpy 2.5.3, pydantic 2.13.5,
scikit-image 0.26.0, Python 3.13.0.

- **The demo-sample stand** (`profiles/demo-sample.toml`): the turret's labels
  `Nikon 40X Plan Fluor ELWD`, `Nikon 10X S Fluor` (in place at open),
  `Objective-2`, `Nikon 20X Plan Fluor ELWD`, `Objective-4`, `Objective-5`;
  frames of 512 × 512; the camera reports 1.0, 0.5 and 0.25 µm per pixel at
  10X, 20X and 40X (MMCore's `Res10x`, `Res20x`, `Res40x`, which win over the
  profile's sizes, m1 §6); the XY stage reports no soft limits; Z reads 0.0
  before and after a turn; a turn returns in 0.11 s. `select` without
  `confirm` is a `SafetyRefusedError`: `turning the objective turret can drive
  an objective into a loaded plate (objective_turret 'Objective') — pass
  confirm=True once the stage is clear`.
- **A shift per objective, recovered.** The sample camera patched to render
  at the stage position minus a shift per objective in place (10X `(5.0,
  −2.5)`, 20X `(0, 0)`, 40X `(−32.5, 9.75)`), the camera turned 30° and
  mirrored, the plate turned 1.2°:
  - `camera-calibration` at each objective, each into its own document:
    0.99967, 0.4995 and 0.2498 µm per pixel, 29.99°, 29.97° and 29.93°,
    mirrored each time.
  - `plate-walls` at 10X on A1, H12 and A12, recorded 300 µm off: 30 frames
    in 1.0 s, each centre within 0.013 µm of the sample's (shifted by the
    10X's).
  - Under 20X and under 40X, §17.4's loop (`_measure_well`) with the
    target's calibration and the 10X centres as the recorded ones: 24 frames
    for the three wells (two per side) in 0.8 s each. The mean of the three
    wells' differences was `(−4.9961, 2.4944)` µm for the declared `(−5.0,
    2.5)` and `(−37.4941, 12.2530)` for `(−37.5, 12.25)`: within 0.009 µm.
    The largest distance between two wells' differences was 0.012 and 0.004
    µm. With a search of 1000 µm the 40X walk has 21 offsets (33 at half the
    radius, plate-walls' default).
- **Parameters.** `parse_params` takes `tuple[str, ...]` and `tuple[Path,
  ...]` as JSON lists (a Windows path's backslashes doubled inside the JSON);
  `targets=a,b` is refused with `'targets' takes JSON, for example ["A1",
  "B2"]`, and two missing required fields are named in one error.
- **Test doubles.** `Microscope.override(ZStage, w)` refuses a delegate that
  forwards through `__getattr__` (`TypeError`: the protocol check sees no
  method); with each method written out it passes, and the turret's own wait
  for Z (m2 §8.11 D2) reads it (11 reads during a demo turn). A turret
  double whose `select` calls the real one and then sets the Z double
  drifting (1 µm per read) gives the layer a still Z and the plugin a moving
  one, with no timing in the test. A `plate` record rewritten with
  `write_stage(path, StageRecord.model_validate({**record.model_dump(
  mode="json"), "result": changed}))` stays usable (`unusable` is `None`) and
  validates as a `PlateResult`. `PlateSample.render` replaced at class level
  by a wrapper that records `(x_um, y_um)` and calls the original sees every
  snap of the demo-sample camera. Two snaps at one place are **not** equal
  (the noise is drawn per snap), and the demo stage reads `(123.495,
  −45.255)` after a move to `(123.5, −45.25)`: a test compares with the
  readback, never with the target (FM-142).
- **tomli-w 1.0.0** (the floor of `pyproject.toml`) writes `{"objectives":
  ...}` as an `[objectives]` table and one `[objectives.offsets."<label>"]`
  table per entry, each array one number per line, a label with `"` and `\`
  escaped, floats as their `repr`; `tomllib` reads it back equal.

### 20.2 `plate-walls`' loop, for two tools — `plate_walls/loop.py` (new)

`plate-walls`' hardware loop and its checks before anything moves move out of
`plate_walls/plugin.py` into `plate_walls/loop.py`, public within the package
and unchanged in behaviour: `plate-walls`' refusals, warnings, progress and
files stay character for character what they are, and its tests, untouched,
prove the move. Every message that named `plate-walls` takes the stage's name
instead (`WallWalk.stage`, or the `stage` argument).

```python
@dataclass(frozen=True, slots=True)
class WallWalk:
    stage: str
    plate: str
    radius_um: float
    search_um: float
    step_um: float
    matrix: Matrix2
    shape: tuple[int, int]
    pixel_size_um: float
    settle_s: float
    folder: Path | None
    folder_text: str | None
    no_wall_hint: str
```

```python
class Where:
    __slots__ = ("text",)


def check_calibration(
    stage: str,
    calibration: CameraCalibration,
    objective: str | None,
    has_turret: bool,
    shape: tuple[int, int],
) -> None: ...
def check_frame(
    stage: str, matrix: Matrix2, shape: tuple[int, int], diameter_um: float
) -> None: ...
def checked_search(
    stage: str, search_um: float | None, radius_um: float, *, default_um: float
) -> float: ...
def check_walk_size(
    stage: str, n_wells: int, search_um: float, step_um: float
) -> None: ...
def check_soft_limits(
    stage: str, xy: XYStage, refs: tuple[WellRef, ...], offsets: tuple[float, ...]
) -> list[str]: ...
def move(
    stage: str, xy: XYStage, x_um: float, y_um: float, what: str
) -> tuple[float, float]: ...
def measure_well(
    xy: XYStage,
    camera: Camera,
    ctx: RunContext,
    walk: WallWalk,
    ref: WellRef,
    offsets: tuple[float, ...],
    where: Where,
    save_errors: list[str],
    on_side: Callable[[str], None],
) -> tuple[WellFit, int]: ...
def warn_left(
    stage: str, ctx: RunContext, xy: XYStage, start: XY, where: Where
) -> None: ...
```

- `WallWalk` is today's `_Walk` with two fields: `stage`, the plugin whose
  refusals these are, and `no_wall_hint`, the end of the "no wall found"
  refusal after its first clause, with `{well}` where the well's name goes
  (`str.format(well=...)`). `plate-walls`' is today's text, `check that the
  light is on (the inside of a well is brighter than the plastic in
  brightfield) and that the stage was in {well} when it was recorded, then
  record it again`.
- `checked_search` takes the default from its caller (`plate-walls`:
  `DEFAULT_SEARCH_FRACTION × r`, as today) and keeps the bound: a value above
  the radius is refused, the default included.
- `measure_well` no longer counts progress: after each side it calls
  `on_side("<well> <side>")`. `plate-walls` passes a function that counts the
  sides done and calls `ctx.progress(i, 4 × len(refs), text)`, which is
  today's call. `_snap`, `_measure_side` and `_save` move as private helpers
  of `loop.py`; `_save` writes `<folder>/<well>_<side>.tif` as today. Since
  #732 it takes the name and the metadata from its caller, and a side that is
  not found writes its own frames through it (§17.8 D2).
- `warn_left`'s two texts start with the stage's name where they say
  `plate-walls` today.
- Left in `plugin.py`: `PlateWallsParams`, `PlateWallsPlugin.run`,
  `_checked_refs`, `_fit_plate` and the constants of the refusals that only
  `plate-walls` makes.

### 20.3 A calibration from another run document — `camera_calibration/plugin.py`

```python
def calibration_from(
    stage: str, path: Path, *, profile: str, dry_run: bool
) -> tuple[CameraCalibration, str]: ...
```

The first half of today's `_reuse`, public: the document loaded, the rule
`RunDocument.unusable("camera-calibration", profile=..., dry_run=...)`, the
record's result validated, each refusal a `PluginRunError` of `stage` with
`_reuse`'s texts. It returns the calibration and when it was measured (the
record's `finished_utc`, ISO to the second, or `at an unknown time`). `_reuse`
calls it with `camera-calibration`, then checks the objective and the frame
and builds the reused result as today; its texts do not change.

### 20.4 The slot — `slots/objective_offsets.py` (slot `objective-offsets`)

```python
class OffsetWell(SlotValue):
    well: str
    origin_xy_um: tuple[float, float]
    delta_xy_um: tuple[float, float]
    fit: WellFit
```

```python
class TargetMeasure(SlotValue):
    objective: str
    calibration: str
    calibration_measured: str
    pixel_size_um: float = Field(gt=0.0)
    z_after_turn_um: float | None
    wells: tuple[OffsetWell, ...]
    shift_xy_um: tuple[float, float]
    spread_um: float = Field(ge=0.0)
    max_spread_um: float = Field(gt=0.0)
    frames: int = Field(ge=0)
    folder: str | None
```

```python
class MeasuredOffset(SlotValue):
    objective: str
    xy_offset_um: tuple[float, float]
```

```python
class ObjectiveOffsetsResult(PluginResult):
    plate_objective: str
    reference: str
    reference_in_profile: bool
    measures: tuple[TargetMeasure, ...]
    offsets: tuple[MeasuredOffset, ...]
    objective_in_place: str
    elapsed_s: float = Field(ge=0.0)
```

- **Every position is a stage position** (`XYStage.position_um()`, M1 §2),
  never an image side (FM-189).
- `OffsetWell`: `origin_xy_um` is the centre `plate-walls` measured with the
  registration's objective (`plate.walls`); `fit` is the well under the
  target, as `plate-walls` records one (its `recorded_xy_um` is
  `origin_xy_um`); `delta_xy_um` is `fit.center_xy_um − origin_xy_um`.
- `TargetMeasure`: `calibration` is the run document given for this target,
  as typed (`as_posix()`, never resolved: FM-24, FM-50) and
  `calibration_measured` when it was measured (§20.3); `pixel_size_um` is that
  calibration's; `z_after_turn_um` is Z where the stand left it after the turn
  (§20.6), `None` on a stand with no focus drive; `wells` in the order run;
  `shift_xy_um` the mean of the wells' `delta_xy_um`, the target's offset from
  the registration's objective; `spread_um` the largest distance between two
  wells' `delta_xy_um`; `max_spread_um` the bound it was held to; `frames` the
  frames taken under this target; `folder` run-relative
  (`objective-offsets/<token>/<n>`, `n` the target's place in `targets` from
  1; no label in a path) or `None` when frames are not saved.
- `ObjectiveOffsetsResult`: `plate_objective` is `plate.objective`;
  `reference` the objective the offsets are from, the profile's (`True` in
  `reference_in_profile`) or, when it names none, `plate_objective`
  (`False`); `measures` in the order of `targets`; `offsets` what `--write`
  writes (§20.5's `offsets_from_reference`): every objective the run measured
  or registered with, except `reference`, the registration's objective first
  and then the targets in their order; `objective_in_place` the last target,
  where the turret is left.
- `slots/__init__.py` exports the four models.

### 20.5 Algorithm — `objective_offsets/algorithm.py`

Pure: no device, no file, no numpy needed.

```python
#: The wells may disagree by this many pixels of the coarser of the two
#: objectives (m2 §13.6: 5.5 µm at the Ti2-E's 4x). Chosen, not measured.
SPREAD_PIXELS = 2.0
#: At most this many targets in one run, so that the walks' bound holds in all
#: (FM-140). Chosen: a turret holds six positions.
MAX_TARGETS = 5


def mean_shift_um(deltas: Sequence[tuple[float, float]]) -> tuple[float, float]: ...
def spread_um(deltas: Sequence[tuple[float, float]]) -> float: ...
def default_max_spread_um(origin_pixel_um: float, target_pixel_um: float) -> float: ...
def offsets_from_reference(
    origin: str,
    shifts: Sequence[tuple[str, tuple[float, float]]],
    reference: str | None,
) -> tuple[str, tuple[tuple[str, tuple[float, float]], ...]]: ...
```

- `mean_shift_um` is the mean per axis; `ValueError` for no delta.
- `spread_um` is the largest `math.dist` between two deltas, `0.0` for one
  delta; `ValueError` for none.
- `default_max_spread_um` is `SPREAD_PIXELS × max(origin, target)`;
  `ValueError` for a size that is not finite and positive.
- `offsets_from_reference(origin, shifts, reference)`: `d(origin) = (0, 0)`
  and `d(t) = shift` for each target; `R` is `reference`, or `origin` when it
  is `None`; `ValueError` when `R` is not `origin` and not among the targets
  (the plugin refuses that before anything turns, §20.6). The result is `R`
  and, for `origin` then each target in order, leaving out `R`, the label and
  `d(label) − d(R)` per axis, each `+ 0.0` (no `-0.0`). With `R = origin`
  each target's offset is its shift; with `R` a target, the origin's offset
  is `−d(R)` and every other target's `d(t) − d(R)` (m2 §13.2: `p_O = p_R +
  offset(O)`).

### 20.6 Plugin — `objective_offsets/plugin.py`

```python
class ObjectiveOffsetsParams(PluginParams):
    targets: tuple[str, ...] = Field(min_length=1, max_length=MAX_TARGETS)
    calibrations: tuple[Path, ...] = Field(min_length=1, max_length=MAX_TARGETS)
    confirm_turns: bool = False
    wells: tuple[str, ...] = Field((), max_length=6)
    search_um: float | None = Field(None, gt=0.0, le=MAX_XY_OFFSET_UM)
    max_spread_um: float | None = Field(None, gt=0.0, le=100.0)
    settle_ms: float = Field(0.0, ge=0.0, le=10_000.0)
    save_frames: bool = True
```

`requires = (XYStage, Camera, ObjectiveTurret)`, `reads = ("plate",)`,
`reads_optional = ()`, `provides = "objective-offsets"`. Z is
`microscope.get(ZStage)`, `None` without one. No checkpoint: a run takes about
a minute, and a stopped one is run again. Each field has a `description`:

- `targets`: the objectives to measure, by turret label, in the order the
  turret turns to them (JSON: `targets=["2-Plan Fluor 10x"]`); the last one is
  left in place.
- `calibrations`: one run document per target holding a `camera-calibration`
  done with that target in place (JSON list of paths, as typed; relative to
  the working directory, as `from_run_doc`).
- `confirm_turns`: the stage is clear for the turret to turn to each target
  with the plate on it (FM-14).
- `wells`: wells the registration measured, at least two; default all of
  them.
- `search_um`: how far each wall may lie from where the registration's centre
  puts it, in µm; default `min(MAX_XY_OFFSET_UM, r)`; never above the radius.
  An offset larger than the profile's bound could not be written anyway.
- `max_spread_um`: how far apart the wells' differences may lie; default
  `SPREAD_PIXELS` pixels of the coarser objective.
- `settle_ms`, `save_frames`: as `plate-walls`' (frames under
  `objective-offsets/<token>/<n>/<well>_<side>.tif`).

**Before anything turns or moves**, in this order, each failure a
`PluginRunError` of `objective-offsets`:

1. A dry run: `a dry run cannot turn the turret or image the walls; run it
   without --dry-run`.
2. `confirm_turns` false: `objective-offsets turns the turret to <t1>, <t2>
   with the plate on the stage: check that each objective clears the plate
   (its working distance, the plate's height), then give confirm_turns=true`.
   The tool asks for it on every stand: the profile's
   `turret_requires_confirm` decides what the layer refuses, not what this
   tool asks before it turns several times over a plate.
3. **The plate** (`ctx.upstream("plate", PlateResult)`): its `method` is not
   `wall-images` or `walls` is `None`: `the plate was registered with
   <method>: objective-offsets compares the centres plate-walls measured,
   so register it with plate-walls`; `objective` is `None`: `the plate does
   not record the objective it was registered with: register it with
   plate-walls on a stand with a turret`; `walls.objective` is not
   `objective`: `the plate's record names <a> and its wall images <b>:
   register it again with plate-walls`.
4. **The targets**, against `turret.labels()` without the empty ones: one
   not on the turret, `objective <t> is not on the turret: <labels>`; the
   plate's own, `<t> is the objective the plate was registered with: its
   offset from itself is zero; leave it out of targets`; one given twice,
   `<t> is given twice in targets`.
5. **The wells**: given, each `normalise_well`'d and among the walls' wells
   (`<w> is not a well the registration measured: choose among <A1, H12,
   A12>`), none twice (`<w> is given twice in wells`), at least two (`give
   at least two wells: the offset is a translation only if they agree`);
   not given, every well of `plate.walls.wells` in its order. Their
   `origin_xy_um` are those wells' `center_xy_um`.
6. **The calibrations**: each path through `calibration_from` (§20.3, its
   refusals as they are). Then: one whose `objective` is `None` or not a
   target, `the calibration in <path> is of <objective, or an unknown
   objective>, which is not in targets: give one calibration per target`;
   two of one target, `<path a> and <path b> are both calibrations of <t>:
   give one per target`; a target with none, `no camera calibration of <t>
   in calibrations: turn to it (smc objective set "<t>" --confirm), run smc
   run camera-calibration --run-doc <a document of its own> on a well's wall,
   and add that document to calibrations`. Then, per target,
   `check_calibration(_NAME, calibration, t, True, camera.image_shape())`
   (the frame and the matrix; the objective matches by construction) and
   `check_frame(_NAME, ...)` with the plate's well diameter.
7. **The reference**: `reference = turret.offset(plate.objective).reference`.
   When it is not `None` and not the plate's objective nor a target: `the
   profile's offsets are measured from <R> ([objectives] reference), which
   this run does not measure: add <R> to targets, or clear the reference`.
8. **The walks**, per target: `r` the nominal radius, `search =
   checked_search(_NAME, params.search_um, r, default_um=min(MAX_XY_OFFSET_UM,
   r))`, `step = STEP_FRACTION × min(shape) × calibration.pixel_size_um`,
   `check_walk_size(_NAME, len(wells), search, step)` (per target; with at
   most `MAX_TARGETS` targets the run's frames are bounded in all, FM-140),
   `check_soft_limits(_NAME, xy, <the wells at origin_xy_um>, offsets)`; its
   line, when the stage reports no limits, goes into `assumed` once.

Then `xy.wait()` (FM-85), the start position is read, the clock starts, and
`token = new_token()`.

**Each target, in the order given** (`n` from 1):

1. `ctx.raise_if_stopped()`. **The turn**: `turret.select(t, confirm=True)`.
   A `SafetyRefusedError` is refused as `the turn to <t> was refused: <its
   text>` (raised outside the handler, FM-98); a halt passes unchanged
   (FM-64).
2. **The readback** (FM-167, FM-188): `turret.current()` not `t`: `the
   turret reads <x> after the turn to <t>: it did not turn, or its label
   lags (m2 §8.11 D3); nothing was measured with <t>`.
3. **Z still** (FM-195), when there is a focus drive: `z1 =
   position_um()`, `ctx.wait_s(Z_STILL_S)`, `z2 = position_um()`; when
   `abs(z2 - z1) > Z_STILL_UM` it is refused, `Z moved from <z1> to <z2> µm
   within <Z_STILL_S> s after the turn to <t>: the stand was still moving it;
   nothing was measured with <t>` (`:.2f`, the window `:g`). `z_after_turn_um = z2`. A Z
   read that raises is not caught. `Z_STILL_S = 0.1` and `Z_STILL_UM = 0.5`
   are m2 §8.11 D2's `TURN_Z_SETTLE_S` and `TURN_Z_STILL_UM`, copied with
   that reference: a plugin does not import a backend.
4. **The wells**: `WallWalk(stage="objective-offsets", ...)` from the
   target's calibration and walk, `folder` `<run_dir>/objective-offsets/
   <token>/<n>` with `save_frames`, `no_wall_hint` `check that the light is
   on, that <t> images the wall as the registration's objective did, and
   that search_um (<s> µm) covers the offset`. For each well,
   `measure_well(..., WellRef(well, *origin_xy_um), ...)`: `plate-walls`'
   walk, centred frames, circle fit and refusals (a well of another size, a
   wall that is not a circle) apply under the target too. `on_side` counts
   the sides over the whole run and calls `ctx.progress(i, len(targets) × 4 ×
   len(wells), "<t>: <well> <side>")`.
5. `shift = mean_shift_um(deltas)`, `spread = spread_um(deltas)`, the bound
   `params.max_spread_um` or `default_max_spread_um(plate.walls.pixel_size_um,
   calibration.pixel_size_um)`.

**After the last target**, the stage where the last frame left it:

- Any target whose `spread_um` exceeds its bound: one refusal for all of
  them, so that the numbers are reported and nothing can be written: `the
  wells do not agree on the offset, so it is not a translation or not
  measured well enough: <t>: <w1> (<+dx>, <+dy>), <w2> (...) µm, spread <s>
  µm, bound <b> µm; <the next target>...; look at the frames in <folder>, or
  give a larger max_spread_um if the stage's repeatability is larger`
  (`:+.2f`, the spread and bound `:.2f`; `the frames were not saved` for a
  `folder` that is `None`).
- `offsets_from_reference(plate.objective, shifts, reference)`; an offset
  beyond `±MAX_XY_OFFSET_UM` on either axis: `the offset of <O> would be
  (<x>, <y>) µm, beyond the profile's ±1000 µm: a wrong well or a wrong
  calibration, not two parcentric objectives`.
- `ctx.raise_if_stopped()`, then one move to the last target's last well's
  fitted centre: the operator sees on Live a well centred under the objective
  in place.

**On any exception during the turns and the moves** (a stop, a halt, a fault,
a refusal) nothing is turned back or moved back (FM-88): `warn_left` names
where the stage is, and a second WARNING the turret, `objective-offsets:
the turret is left at <current()>, not turned back` (`current()` in its own
`try`, `unknown` when it fails too); the exception propagates.

**The result**, built once: §20.4's fields, `objective_in_place` the last
target, `elapsed_s` from the first turn to the result. `assumed`, in this
order: the soft limits line (step 8); `the offsets are for the magnifier lever
as it was during this run: the profile keys them by objective alone, for the
lever at 1.0x (FM-103)`; `Z after a turn is where the stand left it once it
was still, not a focused Z: no z_offset_um is measured`; when the profile
names no reference, `the profile names no reference objective: the offsets
are from <plate objective>, which smc objective offset --write makes the
reference`; the saving line of `plate-walls` (`<n> frames could not be saved:
<the first error>`).

**Autofocus, light, Z**: none is set. A turn switches the autofocus off and
the layer never engages it again (m2 §8.3); the stand moves Z on a turn by
itself (m2 §13.1) and the tool reads it only.

### 20.7 Writing the profile — `smc/hardware/profile_write.py` (new), `smc objective offset`

**The block.** The tool writes the profile's `[objectives]` as one block
between two marker lines, and never edits a line outside it (FM-107):

```python
BLOCK_BEGIN = "# >>> [objectives], written by smc objective offset --write (m2 §13)"
BLOCK_END = "# <<< [objectives], written by smc objective offset --write"


def objectives_block(section: ObjectivesSection, *, newline: str = "\n") -> str: ...
def with_objectives(text: str, section: ObjectivesSection, *, where: str) -> str: ...
```

- `objectives_block`: `BLOCK_BEGIN`, the comment line `# The next write
  replaces everything up to the closing marker; edit values here only if no
  write follows.`, `tomli_w.dumps({"objectives": ...})` of `reference` and
  of each entry with its `None` values left out, then `BLOCK_END`; every line
  ends with `newline`.
- `with_objectives(text, section, where=<the file>)`, `ProfileError` naming
  `where` for each refusal: the lines that equal a marker once their line end
  is removed are found. None of either: the block is appended at the end,
  after one empty line (a final line end added first if the text has none).
  One `BLOCK_BEGIN` followed by one `BLOCK_END`: the lines from the first to
  the second, both included, are replaced. Anything else: `the [objectives]
  block that smc writes is damaged (<b> opening and <e> closing marker
  lines): restore it from git, or delete both markers and what lies between,
  then write again`. The text without the block is read by `tomllib`; an
  `objectives` key in it is refused: `the profile has an [objectives] table
  outside the block smc writes: delete it (its values are printed above) or
  edit it by hand instead of writing`. The new text is read back (`tomllib`,
  `Profile.model_validate`) and its `objectives` must equal `section`, else
  `the text written for [objectives] does not read back as the offsets;
  nothing was written` (FM-156). `newline` is `"\r\n"` when the text holds
  one, else `"\n"`: a profile saved by Notepad keeps its line ends.
- `profile.py` gains `profile_text(path: Path) -> str`, the public name of
  `_read_text` (bytes, `utf-8-sig`, FM-80): a profile with a byte-order mark
  is written back without it, which the loader reads the same.

**The command** (m2 §13.5 extended):

```text
smc objective offset [--profile NAME] [--from-run-doc PATH [--session TEXT] [--write]]
```

Without `--from-run-doc` it is m2 §13.5's read-out, unchanged. `--session` or
`--write` without `--from-run-doc` is a usage error (exit 2), as is a
`--session` with a character below `U+0020` (one line in the profile and in
the read-out). With `--from-run-doc` no stand is opened, and in this order,
each failure a `✗` line and exit 1:

1. `Profile.load(profile)`; a profile with no `source` (built in code):
   `<name> is not loaded from a file: give the path of its .toml to -p`.
2. `RunDocument.load(path)`; `unusable("objective-offsets",
   profile=<the profile's name>, dry_run=False)` refused with its text; the
   result validated by `ObjectiveOffsetsResult` (`the objective-offsets
   result in <path> is not one this smc reads; run objective-offsets
   again`).
3. **The reference now**: the profile's `reference` (blank is `None`) must be
   the result's when `reference_in_profile`, and blank when it is not; else
   `the profile's offsets are now from <a>, and the run measured them from
   <b>: run objective-offsets again`.
4. **The section**: the profile's `offsets`, each label of the result's
   `offsets` **replaced** by a new entry (FM-99: not merged; a `z_offset_um`
   it held is dropped and said so) with `xy_offset_um` each value
   `round(v, 2) + 0.0` and `measured = "<finished date, UTC>, <session, >
   objective-offsets in <the run document's name>"` (only the name: FM-50);
   `reference` the result's. `ObjectivesSection.model_validate` of it; a
   `ValidationError` is printed with its text.
5. **The lines**, through `_say` (plain: FM-36), in this order: per target,
   `'<t>'  shift from '<plate objective>' (<+x>, <+y>) µm, spread <s> µm over
   <A1, H12, A12> (bound <b> µm)`; per written label, `'<label>'  xy (<+x>,
   <+y>) µm  was unknown` or `was xy (<+x>, <+y>) µm, measured <m>`; per
   dropped Z, `'<label>': its z_offset_um <+z> µm (measured <m>) is dropped:
   objective-offsets measures XY only`; `reference '<R>'`, with `  (new: the
   profile named none)` when it was blank; `measured = "<text>"`.
6. Without `--write`: `nothing was written: add --write to write these into
   <source>`, exit 0. With `--write`: `profile_text(source)`,
   `with_objectives(...)`, `write_atomically(source, text.encode("utf-8"),
   make_parents=False)` (FM-38), then `✓ wrote [objectives] into <source>;
   smc objective offset -p <profile> reads them back against the turret`,
   exit 0.

The preview is the confirmation the issue asks for: the CLI has no prompt
anywhere (a `--force` or `--overwrite` decides), and a page or a script
cannot answer one. The old values are printed before they are replaced
(FM-172), and the file is in git.

### 20.8 The demo-sample stand's objectives — `[sample] objective_shift_um`

So that a declared offset can be recovered on the demo (the issue's first
criterion) and the page can later be tried on one:

```python
class SampleSection(_Section):  # gains
    objective_shift_um: dict[str, tuple[float, float]] = Field(default_factory=dict)
```

```python
class StandSampleCamera:  # __init__ gains the keyword
    objective_shift_um: Mapping[str, tuple[float, float]] | None = None
```

- **Its meaning**: under the objective of that turret label the camera images
  the sample as if the stage stood at `position − shift`, so a feature is
  centred at its position plus the shift: the shifts are the offsets of m2
  §13.2 from an objective whose shift is zero. A label with no entry has none.
- **Validation** (`ProfileError` naming the key): labels not blank; two
  numbers, finite, not booleans (`_no_boolean`), each within
  `±MAX_XY_OFFSET_UM`. A label that is not on the turret is not checked (the
  profile cannot know it) and has no effect.
- `StandSampleCamera.snap` reads the objective in place (`_objective_name`)
  only when the mapping is not empty, and renders at the shifted position; the
  default path reads no turret and renders as today. `install_sample` passes
  the section's mapping (a copy).
- `sample_lines` gains a fourth line when the mapping is not empty: `  the
  objectives are offset: '<label>' (<+x>, <+y>) µm, ...` (ASCII apart from
  `µ`, FM-20). `sample_refs` stays the sample's own frame (a shift of zero).
- `profiles/demo-sample.toml` gains the key, commented: `# objective_shift_um
  = {}  # turret label -> [x, y] µm: under it a feature is centred at its
  position plus this (m3 §20.8)`. `Profile.demo()` and `demo.toml` are
  unchanged.

### 20.9 Tests

- `tests/unit/test_objective_offsets_algorithm.py` (pure):
  `test_the_shift_is_the_mean_of_the_wells_differences`,
  `test_the_spread_is_the_largest_distance_between_two_wells`,
  `test_one_well_has_no_spread`, `test_no_well_is_refused`,
  `test_the_default_bound_is_two_pixels_of_the_coarser_objective`,
  `test_offsets_are_the_shifts_when_the_profile_names_no_reference`,
  `test_offsets_are_moved_to_a_reference_among_the_targets` (a reference
  whose own shift is not zero, the values written out by hand: FM-203,
  FM-124), `test_a_reference_the_run_did_not_measure_is_refused`.
- `tests/unit/test_profile_write.py`: on the text of
  `profiles/nikon-ti2.toml` read as bytes:
  `test_the_block_is_appended_and_every_other_line_comes_back`,
  `test_a_second_write_replaces_the_block_in_place`,
  `test_crlf_line_ends_are_kept`, `test_a_profile_with_a_byte_order_mark_is_written_without_it`,
  `test_an_objectives_table_outside_the_block_is_refused`,
  `test_a_damaged_block_is_refused` (one marker; two openings),
  `test_a_label_with_quotes_reads_back` (FM-190),
  `test_the_written_text_reads_back_as_the_section`.
- `tests/unit/test_profile.py` gains
  `test_sample_objective_shift_refuses_a_boolean_nan_three_numbers_and_the_bound`
  and the blank label; `tests/unit/test_sample_stand.py` gains the fourth
  line of `sample_lines`.
- `tests/test_demo_sample_demo.py` gains
  `test_an_objective_shift_moves_where_the_sample_is_rendered`
  (`PlateSample.render` patched at class level to record its first two
  arguments, §20.1; frames are not compared, since two snaps at one place
  differ by their noise): under 40X with a shift `(−32.5, 9.75)` the sample
  is rendered at the stage's readback minus the shift, under 10X, with no
  entry, at the readback itself.
- `tests/test_objective_offsets_demo.py` (new), on the demo-sample stand
  (`profiles/demo-sample.toml` with `[sample]` turned as §20.1: camera 30°
  and mirrored, plate 1.2°, shifts 10X `(5.0, −2.5)`, 20X `(0.0, 0.0)`, 40X
  `(−32.5, 9.75)`; the stage's `Velocity` at 100 000): a module fixture runs
  `camera-calibration` under 20X and under 40X into a document each, and
  `camera-calibration` and `plate-walls` (A1, H12, A12, recorded 300 µm off)
  under 10X into `run.json`, through `run_plugin` (the seam, FM-124); each
  test copies `run.json` and opens its own stand.
  `test_the_samples_offsets_are_recovered_within_a_pixel` (targets 40X then
  20X, no reference: `(−37.5, 12.25)` and `(−5.0, 2.5)` within 1.0 µm, one
  pixel of the 10X; written from the shifts, not from the code);
  `test_offsets_are_given_from_the_profiles_reference` (reference 20X:
  10X `(5.0, −2.5)`, 40X `(−32.5, 9.75)`);
  `test_a_reference_the_run_does_not_measure_is_refused_before_the_turret_turns`;
  `test_without_confirm_turns_nothing_turns`;
  `test_a_target_without_a_calibration_is_refused_before_the_turret_turns`;
  `test_a_calibration_of_another_objective_is_refused`;
  `test_a_plate_registered_by_eye_is_refused` (`plate-registration` with
  `sample_refs`); `test_a_well_the_registration_did_not_measure_is_refused`;
  `test_wells_that_disagree_are_refused_with_their_numbers` (H12's
  `center_xy_um` in the plate record moved by `(+20.0, 0.0)` with
  `write_stage`, §20.1: a spread near 20 µm against a bound of 2 µm; the
  record `failed`, no result);
  `test_a_turret_that_reads_another_label_after_the_turn_is_refused` and
  `test_z_still_moving_after_the_turn_is_refused` (the doubles of §20.1;
  nothing imaged under the target); `test_a_stop_leaves_the_turret_and_the_stage_where_they_are`
  (the two WARNINGs); `test_the_stage_ends_at_the_last_wells_centre_under_the_last_target`;
  `test_a_dry_run_is_refused`; `test_frames_are_saved_per_target_without_a_label_in_the_path`.
- `tests/unit/test_slots.py` gains the round trip of the four models.
- `tests/test_cli_objective_offsets.py` (new; a profile file in `tmp_path`
  that is `demo-sample.toml` with the keys above and A1 at the stage origin,
  `a1_center_xy_um = [0.0, 0.0]`; the documents built as in the demo module,
  with A1 and B2 registered: each `smc run` opens a stand at the origin with
  the demo's 10 mm/s, so the wells must be near it; the develop session times
  the module): `smc run objective-offsets` prints the result with
  `offsets`, `spread_um` and the wells; `smc objective offset --from-run-doc`
  prints the lines of §20.7 and leaves the file's bytes as they were;
  `--write` writes them and `smc objective offset` prints each target with
  its `measured` line (the numbers compared within 1.0 µm, not as text:
  `−37.494` is written `-37.49`); a second `--write` replaces the block;
  `--write` without `--from-run-doc` exits 2; a run document of another
  profile, and a reference changed since the run, exit 1 with nothing
  written; `[objectives]` survives in the output (FM-36).
- `tests/test_plate_walls_demo.py` and `tests/unit/test_plate_walls.py`:
  unchanged, and green (§20.2); `tests/test_camera_calibration_demo.py`'s
  reuse tests unchanged (§20.3).

**Failure modes**: FM-14, FM-24, FM-32, FM-36, FM-38, FM-43, FM-50, FM-64,
FM-73, FM-74, FM-80, FM-85, FM-88, FM-98, FM-99, FM-103, FM-107, FM-121,
FM-124, FM-125, FM-140, FM-142, FM-156, FM-167, FM-172, FM-188, FM-189,
FM-190, FM-195, FM-203.

### 20.10 Not verified (for the owner)

- **At the Ti2-E**: the offsets 4× → 10× and 4× → 40× measured on a plate,
  and compared once with m2 §13.6's procedure by hand; whether the 40×
  images a well's wall in brightfield as the 4× and 10× do (its depth of
  field, the meniscus), so that `find_wall` finds it; whether 2 pixels of the
  4× (5.5 µm) hold the wells' spread, which also carries the stage's
  repeatability; how long a run takes with the turns and the moves between
  wells.
- That the shift is a translation over the plate (m2 §13.8): two wells far
  apart that agree within the bound are the evidence the tool gives.
- Whether a turn at the plate's working height (Z about 4195 µm at 10×)
  settles within the turret's wait (m2 §8.11.3); the tool refuses a Z that
  still moves and says so.

### 20.11 The preview and the write, as a library (#382)

`smc objective offset --from-run-doc` (§20.7) keeps its logic in `cli.py`
(`_offsets_from_run_doc`, `_say_offsets_to_write`), and the plate page (m5 §18)
needs the same preview and the same write. The logic moves into
`smc/plugins/objective_offsets/profile_offsets.py`, **unchanged in behaviour**: the
command's output, its exit codes and every text of §20.7 stay character for
character what they are, and `tests/test_cli_objective_offsets.py`, untouched,
proves the move. The command becomes a shell: it loads the profile and the run
document, calls the two functions, prints `lines` through `_say`, and prints
`✗` for an `OffsetsWriteError`.

```python
class OffsetsWriteError(Exception):
    """str(exc) is the text of a ✗ line, with no prefix."""


@dataclass(frozen=True, slots=True)
class OffsetsPlan:
    profile: str
    source: Path
    section: ObjectivesSection
    lines: tuple[str, ...]
    new_reference: bool


def plan_offsets(
    profile: Profile, document: RunDocument, run_doc: Path, *, session: str | None
) -> OffsetsPlan: ...
def write_offsets(plan: OffsetsPlan) -> None: ...
```

- `plan_offsets` is §20.7's steps 1 to 5 for a profile and a document already
  loaded; it opens no file and no stand. `run_doc` is only the name its texts
  use (`run_doc.as_posix()` in `in <where>: …`, `run_doc.name` in `measured`:
  FM-50). A profile with no `source`: `<name> is not loaded from a file: give
  the path of its .toml to -p` (the command's words; the page checks first and
  says its own). A `session` with a character below `U+0020`: `OffsetsWriteError`
  `the session is one line of text: no tab, no line break` (the command's usage
  error, exit 2, stays in the command and comes first). `lines` is step 5's, in
  its order, plain (FM-36); `new_reference` is `reference now is blank`.
- `write_offsets` is step 6's write: the missing `tomli-w` text, `profile_text`,
  `with_objectives`, `write_atomically(..., make_parents=False)` and the
  `AtomicWriteError` text with the kept copy, each an `OffsetsWriteError`
  carrying §20.7's words. It writes nothing when `with_objectives` refuses
  (`ProfileError` becomes an `OffsetsWriteError` of its text).
- **Tests**: `tests/unit/test_profile_offsets.py` (new, pure, a record put into a
  document by `write_stage`, a copy of `profiles/nikon-ti2.toml` in `tmp_path`):
  `test_the_plan_says_each_target_each_label_the_reference_and_the_text`,
  `test_the_plan_replaces_a_label_says_what_it_held_and_drops_a_z`,
  `test_the_plan_refuses_a_reference_changed_since_the_run`,
  `test_the_plan_refuses_a_result_of_another_profile`,
  `test_the_plan_refuses_a_session_with_a_line_break`,
  `test_the_write_replaces_the_block_and_keeps_every_other_byte`,
  `test_a_write_that_cannot_replace_the_file_says_where_the_new_text_is`.
  **Failure modes**: FM-36, FM-38, FM-50, FM-98, FM-99, FM-107, FM-156, FM-172.

## 21. The focus on the cells (#341)

PFS locks on the plate's bottom and holds the plane its offset names. The
cells sit some micrometres above that plane, and the sharpest plane differs
from well to well and from plate to plate. This section adds a software
autofocus: a sweep of a few planes in Z around a centre, a focus score on
each frame, and the plane of the best score. It is a tool of its own,
`focus-on-cells`, and an optional step of `scan` (§8). **Merging this
section decides it.** It extends §8 additively (new parameters, one new
optional field of `ScanFrame`) and changes no layer interface: the sweep
uses `ZStage`, `Camera` and `Autofocus` as they are (m2 §3, §12).

### 21.1 What was measured (2026-11-09, planning #341)

On `main` `188c6d1`, Python 3.13, pymmcore-plus 0.18.1, numpy 2.5.3, in
throwaway scripts on `profiles/demo-sample.toml` (not committed):
- **The demo-sample's defocus.** `PlateSample.render` blurs by a Gaussian
  of `|z| / 10` pixels (capped at 32), sharp at Z = 0, symmetric. The noise
  is drawn per snap. The texture covers the plastic too, so no field of
  the demo is flat.
- **Four scores over Z = −30…30 µm, step 2, in A1** (definitions in §21.3):
  each peaks at Z = 0. Brenner rises 2.9× from the ends to the peak,
  normalised variance 3.3×, gradient energy 2.0×, and the variance of the
  Laplacian only 1.49×: at the demo's noise (σ = 20 counts) the Laplacian
  measures mostly noise.
- **The parabolic refinement** (§21.3) on three repeats of each sweep, in a
  well and on the plastic: ±5 µm step 1 centred on 0 or on 1.3, ±25 µm
  step 5 centred on 20, ±30 µm step 2 centred on 0. Every estimate lay
  within 0.30 µm of 0, for each of Brenner, normalised variance and
  gradient energy. The sweep of the issue's criterion, from Z = 20 µm with
  `range_um = 25`, `step_um = 5`, gave −0.01 to 0.03 µm.
- **The relative rise** `(max − min) / max` of a sweep: 0.17–0.31 for ±5 µm
  step 1, 0.49–0.75 for the wide sweeps. No flat sweep exists on the demo
  (see above); §21.3's flat bound is chosen.
- **Time on the demo**: a Z move returns in under 1 ms, a snap of 512 ×
  512 takes about 20 ms, so 31 planes took 0.8 s. A score of one frame is a
  few milliseconds. Nothing was timed at the Ti2-E.
- **The demo's autofocus** (`DAutoFocus`): off when the stand opens;
  `engage()` returns `True` and moves no Z; `ZStage.move_to_um(z,
  keep_autofocus=False)` switches it off and leaves it off; `engage()`
  again returns `True` with Z where it was.
- **The scan's own autofocus double** (`tests/test_scan_demo.py`'s
  `_Autofocus`) is installed with `Microscope.override`, so the Z interlock
  does not reach it (m2 §3.4: an overridden autofocus is not interlocked):
  the sweep must switch it off itself (§21.4).
- **Nothing in `src/` or the sibling repositories scores focus**: there is
  no code to port. Session 3's 40× stacks, which the issue names, are not
  taken yet (`local/surveys/nikon-ti2/` holds sessions 0 to 2).

### 21.2 Decisions

**D1. The sweep moves Z with the autofocus off, and the frame is taken at
the best plane with the autofocus off.** The 40×'s `offset_per_um` factor
is not measured (m2 §12.10.9), so `focus_by_um` refuses under lock (m2
§3.5), and a step through the offset under lock costs a relock and its
settle window (1 s on the Ti2-E) per plane. With PFS off, a Z move is a
plain move under the soft limits, and an engage at the offset the sweep
started from is an engage at a seen offset, inside D2's band (m2 §12.2):
the sweep's Z stays within `range_um` of the plane PFS held. So, when the
autofocus is used: read the lock, switch it off, sweep, move to the best
plane, snap; the next field's existing re-engage (§8) locks it again, and
PFS takes Z back to its plane, which carries the plate's tilt to the next
field. The frame's `z_um` is then the cells' plane, and its `pfs_offset`
the offset of the lock the sweep was centred on.
- Not chosen: *the offset under lock* (`focus_by_um`). It needs the factor,
  and costs a settle window per plane. Once the 40×'s factor is in the
  profile, carrying a well's `dz_um` into the offset once (so that PFS holds
  the cells' plane for the rest of the well, with no cost per field) is a
  later change, measured against this one's cost per field.
- Not chosen: *a sweep with PFS on* through Z moves: the Z interlock
  switches PFS off for each move and relocks, which takes Z back to PFS's
  plane before the snap.

**D2. A sweep is symmetric around its centre, in planes `step_um` apart,
in increasing Z.** The centre is the Z PFS holds at the field when the
autofocus is used, else the Z read before anything moved (the operator's
focus). It never follows the previous field's best plane, so nothing
drifts from field to field. The direction of "toward the sample" plays no
part: at 40× the working distance is 170–250 µm (m2 §12.10.1), and
`range_um` is at most 50 µm and at most the stand's Z jog limit.

**D3. Bounds before the first move.** A sweep runs only when every plane
lies inside `ZStage.limits_um()`; a stand with no Z soft limits refuses
the focus on the cells (unknown is not unlimited). `range_um` must not
exceed the stand's Z jog limit (`profile.safety.max_z_jog_um`, else the
layer's `DEFAULT_MAX_Z_JOG_UM`): the sweep's absolute moves are not
jog-guarded by the layer (M1 §7), so the plugin bounds their reach with
the same number. Every Z readback is compared with its command (FM-167).

**D4. A peak, or the centre is kept.** The score's best plane is taken
only when the sweep has one clear interior maximum. A flat sweep (an empty
field), a best at an end of the sweep, or two maxima (brightfield of
unstained cells can lose contrast exactly at focus and show a maximum on
either side) keep the centre, and say so. Unknown beats guessed: which of
these the real 40× stacks show is session 3's (§21.10).

**D5. Per field or per well.** `per-field` sweeps every field.
`per-well` sweeps the well's fields in order until one finds a peak, then
moves every later field of the well to its own centre plus that field's
`dz_um`, with no sweep. An empty first field (flat) therefore does not
decide a well.

**D6. Offline first, with the tool's own stacks.** `focus-on-cells` keeps
every frame of its sweep as a TIFF with its Z, so a run at a stand is a
Z-stack. `scripts/dev/focus_scores.py` scores such stacks with every
score of §21.3 and prints each curve and peak, so the default score and
the sweep's defaults are chosen on real 40× stacks before the scan uses
the step. Until then the defaults are chosen, not measured, and labelled.
The tool's own run at the Ti2-E is the stack: the sweep stays within
`range_um` of a plane PFS held, with the relock of D1.

### 21.3 Algorithm — `smc/plugins/cell_focus/algorithm.py`

Pure: numpy only, no capability.

```python
ScoreName = Literal[
    "brenner", "normalized-variance", "gradient-energy", "laplacian-variance"
]
PeakOutcome = Literal["peak", "flat", "at-edge", "two-peaks"]

#: Chosen from the literature, not measured on cells: session 3's stacks
#: decide (m3 §21.10). On the demo-sample all four peak at Z = 0.
DEFAULT_SCORE: ScoreName = "brenner"
#: The widest half-range of a sweep. Chosen: the 40×'s working distance is
#: 170-250 µm (catalogue), and a sweep never needs more than a few µm.
MAX_RANGE_UM = 50.0
#: Chosen: below the Ti2-E's Z steps that were read (0.01 µm) times ten.
MIN_STEP_UM = 0.1
MAX_STEP_UM = 10.0
#: Bounds the frames of one sweep (FM-74). Chosen.
MAX_PLANES = 101
#: A sweep measures its own noise between neighbouring planes, so it needs
#: this many (§21.11 D9). Measured on synthetic peaks (planning #622): with
#: fewer, a clean peak's own curvature reads as noise. The rule's floor, not
#: a sweep for cells: the defaults are 21 planes (§21.11.6 D11).
MIN_PLANES = 9
#: A sweep whose smoothed rise is not above this many noises of a smoothed
#: score is flat (§21.11 D7). Measured on session 6's 49 sweeps at the
#: Ti2-E's 40x (#622): the least prominence of a field with cells is 10.7
#: (B4_0014), the most of an empty field 8.9 (B4_0020); white noise passes
#: it 0.2-0.6 % of the time. It replaces MIN_RISE = 0.05, chosen on the demo,
#: which called every real sweep flat.
NOISE_FACTOR = 10.0
#: A second interior maximum of the smoothed scores whose rise above their
#: minimum reaches this fraction of the best's, and which stands
#: NOISE_FACTOR noises above the dip between the two, makes the sweep
#: "two-peaks". The fraction is chosen; the dip is §21.11 D8.
SECOND_PEAK_FRACTION = 0.5
#: A Z readback farther from its command than this fraction of the step
#: fails the sweep (FM-167). Chosen.
LANDING_FRACTION = 0.25


@dataclass(frozen=True)
class Peak:
    outcome: PeakOutcome
    best_index: int
    z_um: float | None  # the refined plane; None unless outcome == "peak"
    prominence: float  # the smoothed rise over a smoothed score's noise (#622)


def score_frame(frame: npt.NDArray[Any], name: ScoreName) -> float: ...
def plan_planes(
    centre_um: float, range_um: float, step_um: float
) -> tuple[float, ...]: ...
def first_outside(
    planes_um: Sequence[float], low_um: float, high_um: float
) -> float | None: ...
def find_peak(z_um: Sequence[float], scores: Sequence[float]) -> Peak: ...
```

**Scores.** The frame is read as `float64`; `m` is its mean. A frame that
is not 2-D or smaller than 3 × 3 is a `ValueError`. A mean that is not
finite and above 0 (a dark frame) scores `0.0`. Each score is
dimensionless or in counts, and only compared within one sweep:
- `brenner`: `mean((f[:, 2:] - f[:, :-2]) ** 2) / m**2`;
- `gradient-energy`: with `gx = f[:, 1:] - f[:, :-1]` and
  `gy = f[1:, :] - f[:-1, :]`,
  `mean(gx[:-1, :] ** 2 + gy[:, :-1] ** 2) / m**2`;
- `laplacian-variance`: the variance of `4 f[1:-1, 1:-1]` minus its four
  neighbours, `/ m**2`;
- `normalized-variance`: `var(f) / m`.

**`plan_planes`**: `k = floor(range_um / step_um + 1e-9)`; the planes are
`centre_um + i * step_um` for `i` in `-k…k`, in increasing order. A
`range_um` or `step_um` that is not finite, `k < 1`, or `2k + 1 >
MAX_PLANES` is a `ValueError` naming the numbers (the parameters' own
validators refuse them first, §21.5).

**`sweep_size_problem`** (the parameters' validators, §21.6, §21.7) refuses,
after its step-above-range check and before its `MAX_PLANES` check, a range
and a step that make fewer than `MIN_PLANES` planes: `<range_name>=<r> with
<step_name>=<s> makes <p> planes, fewer than 9: the sweep measures its
noise between neighbouring planes; take a smaller step or a larger range`
(#622). `plan_planes` keeps its own bound (one step on each side).

**`first_outside`** returns the first plane outside `[low_um, high_um]`,
or `None`.

**`find_peak`** (rewritten by #622, §21.11). `z_um` strictly increasing, the
same length as `scores`, at least `MIN_PLANES`, every value finite, else
`ValueError` (the count's text: `a sweep needs at least 9 planes to measure
its noise, got <n>`). With `s` the scores and `n` their number:
- the **smoothed scores** `m[k] = (s[k] + s[k + 1] + s[k + 2]) / 3` for `k`
  in `0…n − 3`: `m[k]` belongs to plane `k + 1`, and the end planes have none;
- the **noise** of a smoothed score,
  `noise = 1.4826 * median(|s[k] - 2 s[k + 1] + s[k + 2]|) / sqrt(18)`
  over the same `k`: the second difference of
  white noise of σ has a standard deviation of σ√6, 1.4826 times a median
  absolute value is a robust σ, and a mean of three planes has σ/√3. A
  median, so that the curvature of a peak on a few planes does not count.
  When that median is 0 (more than half the second differences exactly 0),
  `noise = sqrt(pi / 2) * mean(|…|) / sqrt(18)` instead, the mean's own
  robust σ (§21.11.6 D13);
- `k*` the middle of the run of consecutive indices where `m` equals
  `max(m)` (the lower middle when the run is even; one index in a sweep with
  noise, §21.11.6 D12), `best_index = k* + 1`, `rise = max(m) - min(m)`, and
  `prominence = rise / noise` (`inf` when the noise is 0 and the rise is not,
  `0.0` when both are).

In this order:
1. `max(s) <= 0`, or `not rise > NOISE_FACTOR * noise`: `flat`;
2. `k*` is 0 or `n − 3` (the best on the sweep's second or second-to-last
   plane: a smoothed curve cannot tell a peak there from a rise that goes on
   past the end): `at-edge`;
3. another `j` in `1…n − 4`, with `m[j]` strictly above `m[j − 1]` and
   `m[j + 1]`, `m[j] - min(m) >= SECOND_PEAK_FRACTION * rise`, **and**
   `m[j] - min(m[min(j, k*) … max(j, k*)]) >= NOISE_FACTOR * noise` (it stands
   above the dip between the two as a peak must stand above the sweep):
   `two-peaks`;
4. otherwise `peak`, and `z_um` is the vertex of the parabola through
   `(z[i − 1], m[k* − 1])`, `(z[i], m[k*])`, `(z[i + 1], m[k* + 1])` with
   `i = k* + 1` (unequal spacing allowed: the readbacks), clamped to
   `[z[i − 1], z[i + 1]]`; when the three are collinear or convex, `z[i]`.

`best_index` is `k* + 1` and `prominence` is set in every outcome. Plain
Python (`statistics.median`), as the rest of `find_peak`.

### 21.4 The sweep — `smc/plugins/cell_focus/loop.py`

Shared by the tool and the scan.

```python
class FocusDriveOffTarget(Exception):
    """A Z readback farther from its command than the sweep allows."""
```

```python
class AutofocusStillOn(Exception):
    """The autofocus still reads on after the sweep switched it off."""
```

```python
def switch_off_for_sweep(af: Autofocus) -> None: ...
def sweep(
    z: ZStage,
    camera: Camera,
    planes_um: Sequence[float],
    step_um: float,
    score: ScoreName,
    *,
    raise_if_stopped: Callable[[], None],
    wait_s: Callable[[float], None],  # #622: the caller's ctx.wait_s
    on_plane: Callable[[int, float, npt.NDArray[Any]], None] | None = None,
    on_off_target: Callable[[int, float, str], None] | None = None,  # #1044
) -> tuple[tuple[float, ...], tuple[float, ...]]: ...
def move_checked(
    z: ZStage,
    target_um: float,
    tolerance_um: float,
    *,
    wait_s: Callable[[float], None],  # #622
) -> float: ...
```

```python
#: How long move_checked waits before it reads Z again after a readback off
#: its command (§21.11 D10, FM-188). Chosen: one read in 504 at the Ti2-E
#: returned the plane before (session 6, F17); the lag was not measured.
REREAD_WAIT_S = 0.3
```

Neither exception is a `HardwareError`: each names what the sweep saw,
and its callers catch both by name.

- **`switch_off_for_sweep`**: `af.disengage()`, then `af.is_engaged()`
  must read `False`, else `AutofocusStillOn`: `the autofocus still reads on
  after it was switched off for the focus sweep: nothing was moved`. The
  explicit switch-off is needed because an overridden autofocus is not
  interlocked (§21.1), and it is what D1 asks on every stand. Never called
  in a dry run: `disengage()` is a safe call that acts in dry run too (m2
  §3.2).
- **`sweep`**: for each plane, `raise_if_stopped()`, then
  `move_checked(z, plane, LANDING_FRACTION * step_um, wait_s=wait_s)`, then
  `camera.snap()`, the score, and `on_plane(k,
  readback, frame)` (the tool writes the frame there, so a failure later
  keeps the frames taken). It returns the readbacks and the scores.
  Every move is `move_to_um(plane, keep_autofocus=False)`. With
  `on_off_target` (#1044, m5 §30.13.7 D82), a plane whose `move_checked`
  raises `FocusDriveOffTarget` is neither snapped nor scored:
  `on_off_target(k, plane, <the error's text>)` runs and the sweep goes on,
  and the readbacks and scores returned are those of the planes that
  landed. `well-planes` and the tool (§21.13) pass it. Without it (`None`, the
  scan), that error passes as before.
- **`move_checked`**: `move_to_um(target, keep_autofocus=False)`; a readback
  with `abs(readback - target) <= tolerance` is returned, with no wait and
  no second read. Otherwise (#622, FM-188) it calls `wait_s(REREAD_WAIT_S)`,
  read at the call, then reads `z.position_um()` **once**: within the
  tolerance, that second read is returned (never the first) and an INFO line
  says the first read was stale; otherwise `FocusDriveOffTarget`: `Z read
  <r1> µm after a move to <t> µm and <r2> µm <w> s later, more than <tol> µm
  away` (two decimals; `<w>` as `%g`). Each comparison accepts a read only
  when `abs(read - target) <= tolerance` is true, so a NaN read is off
  target, the first and the second (FM-104). A plugin never
  calls `time.sleep` (FM-83): the callers pass their `ctx.wait_s`, so a stop
  during the wait raises `StopRequested`, which passes (FM-64). A dry run's
  readback is its command: it is never read again.
- **Errors pass through**: the sweep catches nothing. A
  `MicroscopeHaltedError`, a `MotionStoppedError` and `StopRequested` reach
  the caller as they are (FM-64); so does any `HardwareError`. Nothing is
  restored after a failure (FM-88): Z stays where it was read last, and
  the autofocus stays off.

### 21.5 The slot — `smc/plugins/slots/cell_focus.py`

```python
class FocusSweep(SlotValue):
    score: ScoreName
    centre_um: float
    z_um: tuple[float, ...]  # the readbacks, increasing
    scores: tuple[float, ...]
    outcome: PeakOutcome
    best_z_um: float | None  # set when outcome == "peak", else None
    # #1044 (m5 §30.13.7 D82): the targets of planes left out; not dumped when empty
    left_out_um: tuple[float, ...] = ()
```

```python
class FieldFocus(SlotValue):
    source: Literal["swept", "well", "map"]  # "map": §21.12.4
    sweep: FocusSweep | None  # set when source == "swept", else None
    dz_um: float  # the frame's Z command minus the centre; 0.0 without a peak
    frame_score: float  # the score of the frame written, by sweep's score
    duration_s: float = Field(ge=0.0)
```

```python
class CellFocusResult(PluginResult):
    folder: str  # "cell-focus/<token>", relative, POSIX
    objective: str | None
    x_um: float | None  # the XY readback, None without an XY stage
    y_um: float | None
    autofocus: Literal["locked", "off", "none"]  # at the start
    pfs_offset: float | None  # the lock's offset, when it was used
    sweep: FocusSweep
    files: tuple[str, ...]  # one per plane that landed, in the sweep's order
    # the one of `files` at the best plane, None without a peak (§21.13 D26);
    # a record from before #1062 names a `best.tif` that is not in `files`
    best_file: str | None
    z_um: float  # Z read at the end
    relocked: bool | None  # None when the autofocus was not used
```

Validators (each a `ValueError` naming the fields): `z_um` and `scores`
the same length, at least 3; `best_z_um` set exactly when `outcome ==
"peak"`; `sweep` set exactly when `source == "swept"`; `files` empty (a
dry run) or as long as `sweep.z_um`. All four are exported from `slots/__init__.py`.

`ScanFrame` gains `cell_focus: FieldFocus | None = None`, last. **A frame
without it is written exactly as before**: a wrap serializer drops the key
when it is `None`, as `StageRecord.preset` does (§1.7), so a scan without
the step still reads in an older smc and `SCHEMA_VERSION` stays 1. A scan
with the step does not read in an older smc, which refuses the key
(FM-107), as intended.

### 21.6 In the scan — `scan/plugin.py`

```python
class ScanParams(PluginParams):  # gains, last
    cell_focus: Literal["off", "per-field", "per-well", "map"] = "off"  # map: §21.12
    focus_range_um: float = Field(10.0, gt=0.0, le=MAX_RANGE_UM)  # §21.11.6 D11
    focus_step_um: float = Field(1.0, ge=MIN_STEP_UM, le=MAX_STEP_UM)
    focus_score: ScoreName = DEFAULT_SCORE
```

A model validator refuses `focus_step_um > focus_range_um`, fewer than
`MIN_PLANES` planes (#622) and more than `MAX_PLANES`, naming both
(`sweep_size_problem`, §21.3). The defaults are chosen (11 planes,
±5 µm): session 3 measures them (§21.10). A `--resume` of a scan stopped
by an smc without these keys is refused as "the parameters differ"
(the runner's rule, §1.8): run it again without `--resume`.

**Before anything moves** (after §8's checks, dry run included), when
`cell_focus != "off"`:
1. a `ZStage`, else `PluginRunError`: `cell_focus needs a focus drive, and
   this stand has none`;
2. `z.limits_um()` not `None`, else `PluginRunError`: `cell_focus moves Z:
   the profile must set [safety] z_soft_limits_um`;
3. `focus_range_um` not above the Z jog limit (D3), else `PluginRunError`
   naming both;
4. `z_start = z.position_um()`, and `plan_planes(z_start, …)` inside the
   limits, else `PluginRunError`: `the focus sweep around <z_start> µm would
   reach <plane> µm, outside the soft limits [<lo>, <hi>] µm`.

**A resume** of a scan whose checkpoint holds a frame with `focus ==
"locked"`, when the autofocus is not used now and `autofocus != "off"`,
is a `PluginRunError`: `the scan being resumed used the autofocus, which is
not locked now (a stop during the focus on the cells leaves it off): lock
it on the sample, then run scan --resume`. Without this, `if-engaged`
would resume silently without PFS.

**Per field**, after §8's lock handling and before the Z and offset reads,
when `cell_focus != "off"` and not in a dry run:
1. **No step** when the autofocus is used and the field reads `unlocked`
   (its Z is where a search left it, FM-154): `cell_focus` stays `None`,
   counted for `assumed`.
2. `centre = z.position_um()` when the autofocus is used, else `z_start`;
   `pfs_offset` is read here, before the switch-off (the lock the sweep
   was centred on).
3. `per-well` with the well's `dz_um` known: no sweep; the target is
   `centre + dz_um`. Otherwise the planes are `plan_planes(centre, …)`,
   and a plane outside the limits fails the field with nothing moved for
   it: `SweepOutsideLimits: the focus sweep around <c> µm would reach <p>
   µm, outside the soft limits [<lo>, <hi>] µm`.
4. When the autofocus is used: `off_by_focus = True`, then
   `switch_off_for_sweep(af)`.
5. The sweep (§21.4), then `find_peak`. With a peak, the target is its
   `z_um`, and `per-well` keeps `dz_um = target - centre` for the well's
   later fields; without one, the target is the centre.
6. `move_checked(z, target, LANDING_FRACTION * focus_step_um,
   wait_s=ctx.wait_s)` (the sweep gets `wait_s=ctx.wait_s` too). Then §8's
   `z_um` read, the snap, `frame_score = score_frame(frame, focus_score)`,
   and `FieldFocus(..., duration_s=…)` from `time.perf_counter()` taken
   before step 4 and after the snap.
- `FocusDriveOffTarget`, `AutofocusStillOn` and every `HardwareError` of
  the step are a failed field (`<Type>: <message>`, §8), and a WARNING
  names the field and says the autofocus is left off when step 4 ran.
  `MicroscopeHaltedError`, `MotionStoppedError` and `StopRequested` pass.
- **The next field's lock** is §8's re-engage, whose condition becomes
  `off_by_the_scan or off_by_focus or af.is_engaged()`. `off_by_focus` is
  cleared as `off_by_the_scan` is (a field that reads locked, FM-129). The
  engages that follow a focus step are timed (`time.perf_counter()`) and
  counted apart: §8's `assumed` line keeps counting only the others.
- **After the last field**, when the scan ends without an error and
  `off_by_focus` is set: one `engage()`. `False`, or a `HardwareError`, is a
  WARNING and an `assumed` line (`the autofocus did not lock again after the
  last field (<why>): it is off`), not a failure: every frame is written.
  A failure or a stop leaves it off (FM-88), and §8's `PluginRunError`
  texts gain `; the focus on the cells left the autofocus off` when
  `off_by_focus` is set.

**`assumed`** gains, when the step ran:
- `the focus on the cells added <a> s per field (<n> fields: <b> s to
  sweep and move, <c> s for the lock after)`, means to two decimals; `<c>`
  is left out without the autofocus;
- `the focus on the cells found a peak on <p> of <s> sweeps (flat <f>, at
  an edge <e>, two peaks <t>): the others kept the centre`;
- `the focus on the cells was skipped on <u> fields whose autofocus did not
  lock`, when `u > 0`;
- with the autofocus used: `each frame's pfs_offset names the plane PFS
  held, not the cells' plane <min>…<max> µm from it: an export that
  engages PFS at that offset images the plane PFS held` (route and
  NIS-Elements: §26, #392);
- in a dry run, instead: `dry run: the focus on the cells was planned
  (<n> planes per sweep), not run`.

### 21.7 The tool — `smc/plugins/cell_focus/plugin.py`

Entry point `focus-on-cells = "smc.plugins.cell_focus.plugin:FocusOnCellsPlugin"`.
`requires = (ZStage, Camera)`, `provides = "cell-focus"`, `reads = ()`,
optional `XYStage`, `Autofocus`, `ObjectiveTurret` through `get`.

```python
class FocusOnCellsParams(PluginParams):
    range_um: float = Field(10.0, gt=0.0, le=MAX_RANGE_UM)  # §21.11.6 D11
    step_um: float = Field(1.0, ge=MIN_STEP_UM, le=MAX_STEP_UM)
    score: ScoreName = DEFAULT_SCORE
    relock: bool = True
```

The same model validator as the scan's. It sweeps where the stage is; it
never moves XY.

**Before anything moves**, in this order, dry run included: the autofocus,
when the stand has one and it reads engaged, must read locked, else
`PluginRunError`: `the autofocus is on and not locked: lock it on the
sample, or switch it off to sweep around the Z where it is`; used means
engaged and locked, and then its offset is read. Then §21.6's checks 2–4
around `z.position_um()`. The token is `new_token()`, the folder
`cell-focus/<token>/`, every path through `resolve_in_run`, and the
Windows `MAX_PATH` check of §8 on the longest one.

**The run**: `switch_off_for_sweep` when used; the sweep, each frame
written by `on_plane` with `write_atomically` as a TIFF in its own dtype,
`<k:03d>.tif` (k from 0), with `{"z_um", "z_command_um", "score",
"score_name"}` as tifffile's JSON metadata (§8's encoding), a plane off its
target left out (§21.13 D28); then `find_peak`. `best_file` is the sweep's own
frame of the best plane, with no snap of its own (§21.13 D26). Then one
`move_checked`: to the best plane when there is a peak and no lock follows,
else back to the centre; a miss on it is a WARNING (§21.13 D27). Then, when
used and `relock`: `engage()`; `relocked` is its return value, and `False`
adds `the autofocus did not lock again: it is off` to `assumed` with a
WARNING. Used and not `relock`: `assumed` gains `the autofocus was left off,
at the best plane` (or `at the centre`; neither after a miss). `z_um` is read
last.

**Errors**: a failure during the sweep or the moves (`HardwareError`,
`FocusDriveOffTarget`, `AutofocusStillOn`) is a `PluginRunError`, raised
outside the handler (FM-98): `the focus sweep ended at plane <k> of <n>
(<Type>: <message>); the <m> frames taken are kept in
cell-focus/<token>/[; the autofocus was left off]; Z was left where it
stopped`, with `k` counted from 1 and `m` the frames written. A failure
after the sweep (the move to the best plane or back to the centre) names that
step instead of a plane, and the peak the sweep had found (§21.13 D29). A
`FocusDriveOffTarget` ends the run only through §21.13 D28's two rules.
An `OSError` writing a frame is §8's `AtomicWriteError` text. Halt, stop
and `StopRequested` pass. No checkpoint: a run is one sweep, and
`--resume` starts again.

**Dry run**: the checks, then each plane walked with `move_checked`
through the layer's dry run (whose readback is the command), with no
snap, no `sweep()` call and no switch-off. The result's `FocusSweep` has
the planes as `z_um`, every score `0.0`, `outcome` `"flat"`; `files` is
empty, `best_file` and `relocked` are `None`, and `assumed` gains `dry run:
<n> planes walked, no frame taken`.

### 21.8 The offline script — `scripts/dev/focus_scores.py`

`python scripts/dev/focus_scores.py <folder>... [--csv out.csv] [--plot
dir]`. Each folder is one stack: the TIFFs in it whose JSON metadata has
`z_um` (the tool's frames; the `best.tif` that a stack from before #1062
holds is left out). For each stack it
prints one row per plane (Z, the four scores) and, per score, the outcome
and the refined Z of `find_peak`, then its prominence against
`NOISE_FACTOR` (#622). `--csv` writes every row with its
folder; `--plot` writes one PNG per stack (score normalised to its
maximum, against Z) when `matplotlib` imports, and says so and goes on
when it does not. A folder with fewer than `MIN_PLANES` (9) such frames is
reported and skipped (#622; 3 before). Exit 0 when one stack was scored, else 1. It imports
`smc.plugins.cell_focus.algorithm`, so the script and the tool score
alike. UTF-8 everywhere, `pathlib`, no shell.

### 21.9 Tests

- **Algorithm** (`tests/unit/test_cell_focus_algorithm.py`, synthetic
  stacks from `PlateSample().render` at known Z, `noise_std` default and
  0):
  - `test_each_score_peaks_at_the_sharp_plane` (all four, Z = −20…20 step
    2, the argmax at Z = 0);
  - `test_the_peak_is_refined_between_planes` (a sweep centred on 1.3 µm,
    step 1: the refined Z within 0.3 µm of 0, and not equal to a plane);
  - `test_a_flat_sweep_keeps_no_peak`, `test_a_best_at_the_end_is_at_edge`,
    `test_two_maxima_are_two_peaks`, each from both sides of its bound
    (FM-73): since #622, `NOISE_FACTOR` between two sweeps recorded at the
    Ti2-E (B4_0020 at 8.85 is flat, B4_0014 at 10.74 is a peak) and
    `SECOND_PEAK_FRACTION` at 0.4 and 0.6 on a synthetic pair of bumps
    (§21.11.4);
  - `test_unequal_spacing_is_refined_through_the_readbacks`;
  - `test_plan_planes_is_symmetric_and_bounded`, `test_too_many_planes_is_refused`,
    `test_first_outside_names_the_first_plane_past_a_limit`;
  - `test_a_dark_frame_scores_zero`, `test_find_peak_refuses_nan_and_unsorted_z`.
- **The tool** (`tests/test_cell_focus_demo.py`, `profiles/demo-sample.toml`):
  - `test_a_sweep_from_10_um_finds_the_sharp_plane_within_one_step`
    (`range_um=25`, `step_um=5`: `best_z_um` within 5 µm of 0 and Z ends
    there; measured −0.04 under #622's rule. From 20 µm, as before #622,
    the sharp plane is the sweep's second and the sweep is `at-edge`,
    §21.11 D8);
  - `test_a_sweep_past_the_soft_limit_is_refused_before_any_move` (Z at
    990, `range_um=25`: `PluginRunError`, Z still 990, no file);
  - `test_a_guard_trip_ends_the_sweep_and_keeps_the_frames` (a `ZStage`
    override whose third move raises `SafetyRefusedError`: the error names
    plane 3 of 11, two files kept, no `engage()` after);
  - `test_a_locked_autofocus_is_switched_off_for_the_sweep_and_relocked`
    (the demo's `engage()` first: off during every move, locked after,
    `relocked is True`);
  - `test_relock_false_leaves_it_off_at_the_best_plane`;
  - `test_an_autofocus_on_and_not_locked_is_refused`;
  - `test_a_halt_during_the_sweep_is_not_a_plugin_error` (FM-64);
  - `test_a_readback_off_its_command_fails_the_sweep` (FM-167);
  - `test_a_dry_run_moves_nothing_and_writes_nothing`.
- **The scan** (`tests/test_scan_demo.py`, its rig; the `_Autofocus`
  double gains a plane it drives Z to on `engage()`, e.g. 3.0 µm, while the
  `SampleCamera` is sharp at 0):
  - `test_per_field_focus_takes_each_frame_at_the_sharp_plane` (every
    frame's `z_um` within one step of 0, `dz_um` near −3, the autofocus
    off at every snap and locked after the scan);
  - `test_per_well_focus_sweeps_until_a_peak_then_reuses_its_dz` (the
    first field made flat by its camera: the second is swept, the later
    ones `source == "well"`);
  - `test_an_unlocked_field_gets_no_focus_step`;
  - `test_a_failed_sweep_is_a_failed_field_and_leaves_the_autofocus_off`;
  - `test_the_next_field_relocks_after_the_focus` (the engage count, and
    §8's `assumed` line not counting them);
  - `test_the_focus_time_per_field_is_reported` (the line, not a value);
  - `test_cell_focus_without_soft_limits_is_refused_before_anything_moves`;
  - `test_a_resume_after_the_autofocus_was_left_off_is_refused`;
  - `test_a_frame_without_cell_focus_is_written_as_before` (no key in the
    dump; `tests/unit/test_slots.py`'s `SAMPLES` gain a frame with it).
- **Script** (`tests/test_dev_focus_scores.py`): a stack written by the
  tool on the demo-sample, scored: exit 0, a row per plane, the peak near
  0; a folder of two frames is skipped and exit 1.
- The presets' round-trip case for `focus-on-cells`
  (`tests/unit/test_preset_from_document.py`) and the registry's listing.

**Failure modes**: FM-12, FM-19, FM-24, FM-32, FM-38, FM-43, FM-64,
FM-73, FM-74, FM-88, FM-98, FM-104, FM-111, FM-118, FM-124, FM-129, FM-142,
FM-154, FM-155, FM-165, FM-167, FM-182, FM-195.

### 21.10 Not verified (for the owner)

At the Ti2-E, 40× on a plate with cells, PFS locked on them (m2 §12.10.7):
- `smc run focus-on-cells --param range_um=5 --param step_um=0.5` on a
  few wells, each run's folder copied to `local/`; then
  `scripts/dev/focus_scores.py` on them: which score peaks at the by-eye
  focus (within 1 µm), whether the curves show two maxima (D4), and the
  defaults of range and step.
- The PFS lock held after the relock (`smc autofocus get`), and how far Z
  moved in it.
- The time per plane (a Z move of a step and its settling, FM-195, then a
  snap) and per field, against §21.6's `assumed` line.
- Whether a Z readback lands within a quarter step of its command.
- The cells' plane in the route and the export: §26.9 (#392). The 40×'s offset
  factor is in the profile since session 3 (#401).

### 21.11 Session 6's sweeps: the noise decides (#622)

Session 6 (#620, F16) ran `scan` with `cell_focus=per-field`,
`focus_range_um=10`, `focus_step_um=1` (21 planes) at the 40×, PFS off, on two
plates. `MIN_RISE = 0.05` called 48 of the 49 sweeps flat and one at-edge: the
per-field focus never moved Z at the stand. One sweep move in 504 also failed
on a stale readback (F17). This section replaces §21.3's flat rule, gives its
two-peaks rule a dip, and adds one read again to §21.4's `move_checked`. It
changes no layer interface: `sweep` and `move_checked` gain a required
`wait_s`, `Peak` gains `prominence`, `MIN_RISE` goes, `MIN_PLANES`,
`NOISE_FACTOR` and `REREAD_WAIT_S` come, and the parameters refuse fewer than
9 planes. §21.3 and §21.4 are written as they now hold.

#### 21.11.1 What was measured (2026-11-25, planning #622)

On `main` `d811ea0`, Python 3.13, numpy 2.5.3, in throwaway scripts (not
committed), on the `cell_focus.sweep` records of
`local/scans/2026-11-24/run-40x-short.json` (B4, cells, 24 sweeps; B4_0018
failed on F17) and `local/scans/2026-11-24-train/run-40x-short.json` (C3,
beads in water, 25 sweeps), on B4's 24 frames, and on the demo-sample:
- **The curves.** On cells, a broad maximum 9 to 11 planes wide at half its
  smoothed rise, its best at planes 8 to 10 of 0–20; the scores' plane-to-plane
  noise is 0.12–0.43 % of the score, their rise 0.8–3.9 %. On beads in water,
  noise only, or a rise that goes on past the sweep's top end (5 sweeps). With
  a noise of the order of the rise, the raw maximum lands anywhere on the
  plateau, and the raw curve has several local maxima above half its rise.
- **The frames, by eye**: B4_0003, B4_0017 and B4_0020 are empty; B4_0000,
  B4_0006 (a small object), B4_0014 and B4_0016 hold one object, B4_0008 and
  B4_0023 two, B4_0010 three or four, B4_0012 six, B4_0004 a large cell and a
  small object. The other 11 were not looked at.
- **The relative rise cannot tell an empty field from one with a cell**: the
  empty B4_0003 rises 1.07 %, B4_0006 (one object) 0.78 %, B4_0014 (one)
  1.06 %; the beads' noise-only sweeps 0.36–0.88 %. No `MIN_RISE` separates
  them, and the rise follows the exposure's noise (the 40× frames used 2 % of
  the camera's range at 10 ms, #620).
- **The prominence** (§21.3, `rise / noise`): the fields with cells taken as
  a peak 10.7–33.7; the empty fields 3.6, 6.8 and 8.9; the beads' noise-only
  sweeps 1.9–9.7 (C3_0001 at 9.2 and C3_0002 at 9.7 rise weakly toward the top
  end), their ramps 29–72.
- **§21.3's rule with `NOISE_FACTOR = 10`**: cells 17 peaks and 7 flat
  (21.11.3); beads 19 flat, 5 at-edge, 1 peak (C3_0012, +6.44 µm, a maximum
  near the top end at 31). Without the dip condition of two-peaks, 14 of the
  17 cell peaks would be two-peaks, B4_0004 among them.
- **White noise** (`1 + 0.003 N(0, 1)`, 20000 draws each): a peak 0.55 % of
  the time at 9 planes, 0.47 % at 11, 0.21 % at 21, 0.04 % at 41; at-edge
  0.41 %, 0.27 %, 0.04 %, 0.01 %. Of seeds 0–199 of
  `default_rng(seed).normal(1.0, 0.003, 21)`, seed 92 alone gives a peak
  (10.9). Seed 0's draw, rounded to six decimals, is flat at 5.07.
- **The noise needs planes.** Clean synthetic Gaussian peaks, no noise: at 9
  planes a peak of σ ≥ 1.5 planes is a peak and one of σ ≤ 1 plane is flat
  (its own curvature reads as noise); at 11 planes σ ≥ 1 plane is a peak; at 7
  planes none of σ 0.7 to 5 planes is. B4's peaks are about 4 planes in σ.
- **The demo-sample** (`focus-on-cells`, `range_um=25`, `step_um=5`): from
  Z = 10, 12 and 8 µm, a peak at −0.04, −0.03 and −0.05 µm (prominence 45, 16,
  17); from 20 µm, #341's criterion, the sharp plane is the second of 11 and
  the sweep is at-edge (D8). With the rule swapped in, every other test of
  `tests/test_cell_focus_demo.py`, `tests/test_scan_demo.py` and
  `tests/test_dev_focus_scores.py` passed (209); the unit tests on hand-written
  lists of 3 to 6 planes are rewritten (21.11.4).
- **Where the cells' peak lies**: the refined dz runs from −2.17 to +2.97 µm,
  median −0.78 µm, from the scan's start Z (the by-eye focus at the well's
  centre).
- **F17**: `B4_0018: FocusDriveOffTarget: Z read 4198.30 µm after a move to
  4199.30 µm, more than 0.25 µm away`; 4198.30 is the plane before, one move
  in 504. The lag was not measured. On `FakeCore.demo_like()` a sweep's move
  is one `setPosition` then one `getPosition`, and `position_um()` one more
  `getPosition` (measured): a position read stale for one read after a move
  is F17 once, for two reads it is F17 twice.

#### 21.11.2 Decisions

**D7. A sweep is flat against its own noise.** The noise is read between
neighbouring planes (the median absolute second difference), so the bound
follows the exposure and the stand; the smoothed rise must be above
`NOISE_FACTOR` noises of a smoothed score. 10 lies between the empty fields
(8.9 the most) and the fields with cells (10.7 the least). A field with one
small object can be flat (B4_0006, B4_0016): it keeps the centre, as before.
- Not chosen: *`MIN_RISE`, measured*: no value of the relative rise separates
  an empty field from one with a cell here, and it moves with the exposure.
- Not chosen: *a model fitted to the curve* (a Gaussian and a constant): it
  would decide the edge and the second peak too, but needs a search and its
  own bounds; the smoothed curve answers the 49 sweeps.

**D8. The smoothed curve decides the best, the edge and a second peak.** The
mean of three neighbouring planes; the end planes have no smoothed score, so a
best on the sweep's second or second-to-last plane is at-edge: a peak there
cannot be told from a rise that goes on past the end, and the centre is kept.
A second maximum counts only when it stands `NOISE_FACTOR` noises above the
dip between it and the best, as well as at half the best's rise: the two
maxima of brightfield on either side of focus (D4) have a dip between them,
the plateau's noise has none. The refined plane is the vertex through the
smoothed best and its two smoothed neighbours.

**D9. A sweep has at least 9 planes.** With fewer, its noise cannot be told
from its peak's curvature: the parameters refuse them (`sweep_size_problem`),
`find_peak` raises, and `focus_scores.py` skips such a stack. The defaults
(21 planes since #644, §21.11.6 D11) and every sweep at a stand so far (21)
are above it.

**D10. A Z readback off its command is read again once.** After
`REREAD_WAIT_S` (0.3 s, through the plugin's `ctx.wait_s`), one
`position_um()`: within the tolerance, the sweep goes on with that read; off
again, `FocusDriveOffTarget` names both reads. Once, as #622 asks: a drive
that did not arrive is still a failed field, 0.3 s later.
- Not chosen: *the layer's `_reread` (FM-188) on every Z move*: freshness
  there means "the value set", and a Z readback differs from its command by
  the drive's own step (4186.28 for 4186.3), so the layer would need the
  caller's tolerance. Other readers of a Z move's readback are not changed
  here.

#### 21.11.3 The 24 cell sweeps under §21.3's rule

| field | outcome | best plane | prominence | refined dz (µm) | in the frame |
|---|---|---|---|---|---|
| B4_0000 | peak | 8 | 12.1 | −2.17 | one object |
| B4_0001 | peak | 8 | 14.9 | −1.73 | not looked at |
| B4_0002 | peak | 8 | 19.7 | −1.76 | not looked at |
| B4_0003 | flat | 9 | 6.8 | | empty |
| B4_0004 | peak | 9 | 33.7 | −0.78 | a large cell, a small object |
| B4_0005 | peak | 9 | 17.2 | −0.64 | not looked at |
| B4_0006 | flat | 14 | 5.8 | | one small object |
| B4_0007 | peak | 9 | 23.0 | −0.64 | not looked at |
| B4_0008 | flat | 9 | 8.7 | | two objects |
| B4_0009 | peak | 9 | 21.7 | −1.33 | not looked at |
| B4_0010 | peak | 9 | 21.7 | −0.83 | three or four objects |
| B4_0011 | peak | 9 | 16.9 | −0.95 | not looked at |
| B4_0012 | peak | 9 | 19.7 | −1.05 | six objects |
| B4_0013 | peak | 9 | 17.5 | −0.57 | not looked at |
| B4_0014 | peak | 8 | 10.7 | −1.78 | one object at the frame's edge |
| B4_0015 | peak | 9 | 24.6 | −0.51 | not looked at |
| B4_0016 | flat | 14 | 2.6 | | one object; the noisiest sweep (0.43 %) |
| B4_0017 | flat | 4 | 3.6 | | empty |
| B4_0019 | peak | 10 | 12.7 | −0.15 | not looked at |
| B4_0020 | flat | 9 | 8.9 | | empty |
| B4_0021 | peak | 10 | 23.8 | −0.32 | not looked at |
| B4_0022 | peak | 10 | 14.5 | −0.05 | not looked at |
| B4_0023 | flat | 12 | 5.6 | | two objects; noise 0.35 % |
| B4_0024 | peak | 13 | 16.2 | +2.97 | not looked at |

Flat: the three empty fields, and four with one or two small objects whose
rise does not stand ten noises above the sweep (two of them the noisiest
sweeps). They keep the centre, the by-eye focus.

#### 21.11.4 Tests

- `tests/unit/test_cell_focus_algorithm.py`: B4_0004, B4_0014 and B4_0020
  copied as numbers (no frame): B4_0004 a peak at plane 9 refined to 4192.52
  µm (prominence 33.67), B4_0014 a peak at 10.74 and B4_0020 flat at 8.85 (the
  bound from both sides), seed 0's noise flat; at-edge on 9-plane ramps; the
  two-bump pair at 0.4 and 0.6 of the best; the unequal spacing on a 9-plane
  tent; the refusal of 8 planes.
- `tests/unit/test_cell_focus_loop.py` (new): F17 on `FakeCore` (a position
  read stale once, then twice), the wait before the second read, a NaN read
  twice, a stop during the wait.
- `FakeCore.make_positions_stale(label, *, reads)` (new knob) and its tests in
  `tests/unit/test_fake_core.py`.
- `tests/test_cell_focus_demo.py`: the sweep from 10 µm; a readback off once
  read again; off twice still fails; the parameters' bounds of 9 planes.

#### 21.11.5 Not verified (for the owner)

- At the next 40× scan with `cell_focus=per-field`: whether the frames taken
  at the found plane are sharper than at the centre (by eye, and each frame's
  `frame_score` against its sweep's score at the centre plane), and how many
  sweeps of a well find a peak.
- The Ti2-E's stale Z read: how often, and whether 0.3 s covers it (each
  read again that was fresh is an INFO line in the log).
- `NOISE_FACTOR` at another plate, objective or exposure: each sweep's
  prominence can be recomputed from the run document's scores, and
  `scripts/dev/focus_scores.py` prints it for the tool's stacks.

#### 21.11.6 The sweep the rule is used with (#644)

§21.11's rule was fitted to 21-plane sweeps, and the defaults were ±5 µm at
1 µm, 11 planes: under the rule, the default sweep calls 21 of session 6's
24 cell sweeps flat (the review of #642). This section makes the defaults
the sweep that was measured, keeps `MIN_PLANES`, and settles three edges of
`find_peak` that the `/code-review` of #642 found. It changes no interface:
two defaults, the best index of a tie and the noise of a sweep whose median
second difference is 0.

**What was measured** (2026-11-25, planning #644), on `main` `e2d793e`,
Python 3.13, numpy 2.5.3, in throwaway scripts (not committed), on the 49
sweeps of 21.11.1, each cut to a sub-sweep around its own centre (the
recorded plane 10 of 0–20): the same scores, no new frame.
- **§21.3's rule on the sub-sweeps** (peak / flat / at-edge; the review's
  table, re-measured, the same):

  | sub-sweep | planes | B4 cells (24) | C3 beads (25) |
  |---|---|---|---|
  | ±10 µm, step 1 (session 6, **the defaults from here**) | 21 | **17** / 7 / 0 | 1 / 19 / 5 |
  | ±8 µm, step 1 | 17 | 14 / 10 / 0 | 1 / 19 / 5 |
  | ±7 µm, step 1 | 15 | 12 / 12 / 0 | 0 / 19 / 6 |
  | ±6 µm, step 1 | 13 | 8 / 16 / 0 | 0 / 19 / 6 |
  | ±5 µm, step 1 (the defaults until #644) | 11 | 3 / 21 / 0 | 0 / 19 / 6 |
  | ±10 µm, step 2 | 11 | 8 / 16 / 0 | 1 / 18 / 6 |
  | ±4 µm, step 1 | 9 | 4 / 19 / 1 | 0 / 20 / 5 |
  | ±8 µm, step 2 | 9 | 3 / 21 / 0 | 0 / 19 / 6 |

- **A noise that a peak's curvature does not inflate** (#644's option 2):
  the same rule and `NOISE_FACTOR`, the noise of one score read another way
  (then divided by √3 for a smoothed score); peaks on B4 / peaks on C3:

  | the noise from | ±10 µm, step 1 (21) | ±5 µm, step 1 (11) | ±10 µm, step 2 (11) |
  |---|---|---|---|
  | second differences, median (§21.3) | 17 / 1 | 3 / 0 | 8 / 1 |
  | third differences, median (`/ √20`) | 15 / 2 | 7 / 1 | 4 / 0 |
  | fourth differences, median (`/ √70`) | 16 / 2 | 8 / 1 | 7 / 0 |
  | the residual of a quartic fit (rms) | 12 / 2 | 1 / 0 | 4 / 0 |
  | the residual of a Gaussian and a constant (rms) | 11 / 2 | 0 / 0 | 3 / 0 |

  None gives the 11-plane sweep back its peaks: the best finds 8 of 24, and
  the two fits, which read the noise and not the curvature, find fewer. Over
  ±5 µm the sweep sees only part of the rise: on the 17 cell peaks, the
  smoothed rise over 11 planes is 34–93 % of the rise over 21 (median 65 %;
  B4_0002 0.97 % of the score against 2.84 %), because the cells' curve is
  9–11 planes wide at half its rise (21.11.1). The sweep needs the range,
  not another noise.
- **Noise only** (`1 + 0.003 x`, 20 000 draws each, `default_rng(644)`; peak
  / at-edge): white, 0.54 / 0.38 % at 9 planes, 0.54 / 0.29 % at 11, 0.26 /
  0.03 % at 21. AR(1) of ρ = 0.2: 1.02 / 0.94 %, 1.17 / 0.66 %, 1.04 / 0.18 %.
  ρ = 0.5: 2.91 / 2.87 %, 3.44 / 2.54 %, 8.10 / 1.70 % (and 0.60 % two-peaks
  at 21). The recorded noise is close to white: the lag-1 autocorrelation of
  the residual after a quartic fit is −0.18 (median of C3's 19 flat sweeps)
  and −0.06 (B4's 7), against −0.24 for white noise, −0.07 for ρ = 0.3 and
  +0.03 for ρ = 0.5 on 21 synthetic planes.
- **The cost**: the scans' `assumed` lines say 8.50 s a field (B4) and 7.53 s
  (C3) for 21 planes, the frames' `duration_s` a median of 8.46 and 7.53 s:
  0.36–0.40 s a plane. 11 planes would cost about 4.0–4.4 s (estimated from
  that, not measured).
- **The edges** (§21.3's rule as merged, then with D12 and D13):
  `find_peak(range(9), [0, 1, 0, 1, 40, 0, 1, 0, 1])` is a peak at plane 3
  refined to 3.5 (a tie of three smoothed values at planes 3–5), then at plane
  4 refined to 4.0, prominence 19.08 both times.
  `[5, 5, 5, 5, 5.0001, 5, 5, 5, 5]` and `[0, 0, 0, 0, 10, 0, 0, 0, 0]` are
  peaks of prominence `inf`, then flat at 1.97. On the 49 sweeps, at 21 and at
  11 planes, D12 and D13 change no outcome, refined Z or prominence (no
  median is 0, no top is tied). A straight line (every second difference 0)
  stays at-edge at `inf`.
- **The vertex on an asymmetric curve**: on the 17 cell peaks, the refined Z
  and the vertex of a least-squares parabola through the 5 raw scores around
  the best differ by 0.07 µm (median), 0.29 µm at most (B4_0014); through 7
  raw scores, 0.24 µm and 0.64 µm (B4_0009).

**D11. The defaults are the sweep that was measured: ±10 µm, 1 µm apart,
21 planes**, for the scan (`focus_range_um`, `focus_step_um`) and the tool
(`range_um`, `step_um`). On the 49 sweeps: B4 17 peaks, 7 flat, 0 at-edge;
C3 1, 19, 5 (21.11.3). 17 of 24 is enough: the seven flats are the three
empty fields and four with one or two small objects (by eye), which keep the
centre, the by-eye focus, as every field did before #622; every field seen
holding a large cell or three objects or more is a peak, and no empty field
is. The cost is 21 frames, about 8 s a field at the Ti2-E, twice the 11
planes'. The step stays 1 µm: ±10 µm at 2 µm costs the old 11 planes and
finds 8.
- Not chosen: *a noise estimate a peak's curvature does not inflate* (the
  second table): no estimate tried gives the 11-plane sweep more than 8 of
  the 17 peaks, and each would need its own `NOISE_FACTOR`.
- Not chosen: *±8 µm* (17 planes, 14 peaks): about 1.5 s a field saved for
  three peaks fewer, on one well; the rule's bound was set on 21 planes.
- Unknown: the curve's width at another objective, sample or exposure, which
  sets the range a sweep needs. Each run document keeps every sweep's scores,
  so the table can be made again from any later scan.

**D12. A tie at the top takes the middle of the tie.** Equal smoothed
maxima come from one plane far above neighbours that do not move (a peak
narrower than a step): the first of them put the refined Z half a step low.
`k*` is the middle of the run of consecutive indices at `max(m)`, the lower
middle when the run is even; three equal values make the vertex their middle
plane.

**D13. A median second difference of 0 reads the noise from their mean.**
`sqrt(pi / 2) * mean(|…|) / sqrt(18)`, the mean absolute value's own σ of
a normal law. A guard, not a fix: real frames carry noise, and no recorded
sweep has a median of 0. Without it, more than half the second differences
exactly 0 made any rise a peak of prominence `inf`.
- Not chosen: *a floor on the noise*, relative to the score: the example
  stays a peak at any rise above the floor, and the floor's value would be
  chosen.

**D14. `MIN_PLANES` stays 9.** It is the rule's floor, measured on clean
synthetic peaks (21.11.1): below it a peak's own curvature reads as noise.
What a sweep finds on cells depends on its range against the cells' curve,
which D11's defaults carry; a shorter sweep stays allowed for a sample whose
curve is narrower, and the scan's `assumed` line already says on how many
sweeps it found a peak.

**D15. The vertex stays on the smoothed scores.** The pull of an
asymmetric curve toward its tail is measured at 0.29 µm at most against a
parabola through the raw scores, under a third of a step; through more raw
planes the parabola moves too, so neither is the truth. Whether the frames
at the found plane are sharper is 21.11.5's check at the stand.

**Tests** (in addition to 21.11.4):
- `tests/unit/test_cell_focus_algorithm.py`:
  `test_the_default_sweep_finds_the_weakest_recorded_cell_peak` (B4_0014 cut
  to the planes of both parameters' defaults: 21 planes, a peak at 10.74; cut
  to ±5 µm it is flat at 6.32),
  `test_a_peak_narrower_than_a_step_refines_to_its_own_plane` (D12),
  `test_a_sweep_whose_second_differences_are_mostly_zero_is_flat` (D13); the
  noiseless tent of `test_unequal_spacing_is_refined_through_the_readbacks`
  now has a finite prominence (27.65).
- The tool's demo tests that count an 11-plane sweep pass `range_um=5.0`:
  they test the sweep, not its default.

**Not verified** (for the owner): at the next 40× scan with
`cell_focus=per-field` and no `focus_range_um`, how many sweeps of a well
find a peak, the time a field, and that ±10 µm around the start Z stays
inside the Z soft limits (D3 refuses before the first move otherwise).

### 21.12 The 40×'s focus from the 10×'s lock map (#623)

Until PFS locks at the Ti2-E's 40× (#539, blocked by #621), a 40× scan runs
with the autofocus off. `per-field` centres every field's sweep on the scan's
start Z (D2), which cannot follow a bottom that varies by 9 to 36 µm across a
well, and costs 7.5–8.5 s a field: about 3.5 h for a whole 24-well well at
the 40× (1544 fields). Without a sweep, at a fixed Z from a by-eye focus, a
whole well took 527–535 s (#620, F11). This section adds a fourth
`cell_focus`, `map`: each field's Z is the plate's bottom as a scan under
the autofocus's lock mapped it (the 10× scan the 40× fields are planned
from, #636), plus one offset per well measured at the 40× by a few sweeps near the
well's centre. **Merging this section decides #623.** It extends §8 and §21
additively (a value of `cell_focus`, two parameters, optional fields of
`FieldFocus`, `ScanResult` and `ScanCheckpoint`, three slot models) and
changes no layer interface.

#### 21.12.1 What was measured (2026-11-25, planning #623)

On `main` `5211414`, Python 3.13, numpy 2.5.3, in throwaway scripts (not
committed), on `local/scans/2026-11-24/` (the cells plate: `run-10x.json`,
the 10× scan of B4, B3, C3 and C4 with PFS locked, 436 frames, all `locked`;
`run-40x-C3.json` and `run-40x-C4.json`, whole wells at the 40× at a fixed Z,
1544 frames each; `run-40x-short.json`, B4's 24 sweeps) and on
`local/scans/2026-11-24-train/run-10x.json` (the beads plate, C2 and C3):
- **The bottom under the 10×'s lock.** The Z of a well's locked frames spans
  14.4 µm (B4), 18.0 (B3), 10.9 (C3), 8.6 (C4) on the cells plate, 36.0 (C2)
  and 17.4 (C3) on the beads plate. A plane per well leaves an rms of
  2.2–3.1 µm (cells) and 3.1–4.0 (beads), at most 4.6–10.4 µm; a quadratic
  surface 1.7–2.6 and 3.0–3.9. The largest residuals lie more than 6.5 mm
  from the well's centre, in the band near the wall, the bottom lower there.
- **Interpolation, leave one out** (each locked frame's Z from the others of
  its well; the 10× frames are 1469 µm apart, so a left-out frame's
  neighbours are about twice as far as a 40× field's nearest frame is). Cells
  plate, median / 90th percentile / largest error, µm: the nearest frame
  2.26 / 6.02 / 13.06; the 3 nearest by 1/d 1.61 / 3.75 / 9.89; **the 4
  nearest by 1/d 1.38 / 3.35 / 7.42**, within 6 mm of the centre 0.92 / 2.50;
  the 4 nearest by 1/d² the same; the 6 nearest 1.65 / 3.61 / 8.06. Beads
  plate, the 4 nearest: C2 3.13 / 6.50, C3 2.49 / 4.80.
- **The map against the 40×'s cells.** B4's 17 sweeps that found a peak
  (§21.11.3, a patch of 1.45 × 1.45 mm near the centre) lie 81.27 µm below the
  map (median; from 78.40 to 82.47), with a standard deviation of 0.87 µm
  about the map against 1.10 µm about their own mean; the map spans 1.16 µm
  over the patch.
- **The 10× → 40× difference is not a constant.** Below the map: B4's peaks
  81.3 µm (14:11), the by-eye Z of C4's and C3's fixed-Z scans 129.2 and
  129.7 µm (14:31 and 14:44, median over their fields), session 5's one field
  59.8 µm. Why is not known (#620, open question 4). Like the XY shift of
  #636, it is a difference of two measurements (FM-207): it is measured where
  it is used, never carried as a property of the objectives.
- **A fixed Z across a well.** Over the 1544 fields of C3 and C4 the map
  spans 6.4 and 5.2 µm (5th to 95th percentile). By the map, a fixed Z at the
  plane of a well's centre leaves within ±2 µm 50 % of B4's 40× fields, 35 %
  of B3's, 25 % of C3's and 76 % of C4's; a plane through five points (the
  centre and four at 4 mm) 76 % to 83 %.
- **A frame's own score cannot name an unsharp field.** On every third frame
  of C3's and C4's fixed-Z scans (515 each), Brenner's median is 0.0024
  beyond 6 mm of the centre against 0.0012–0.0015 inside, where the frames
  darken (a median count of 1240 against 1580): the score follows the light
  and the content, not the focus.
- **Cost at the Ti2-E.** A field at a fixed Z (an XY move, its landing, a
  snap): 0.35 s (534 s and 527 s for 1544 fields). A plane of a sweep (a Z
  move of 1 µm and a snap): 0.36–0.40 s; 21 planes 7.5–8.5 s (§21.11.6). A
  Z move alone was not timed.
- **The run documents.** `run-10x.json`'s `scan` record reads the plate
  attempt `b50d…`, the attempt of the `plate` provider of the 40× documents
  (copies of one run document); `RunDocument.unusable("scan",
  profile="nikon-ti2", dry_run=False)` is `None` on it.
- **The demo-sample** (`PlateSample()`, the scan rig's 96 × 128 frames at 1
  µm a pixel): a ±10 µm sweep at 1 µm centred at −6, −3, 0, 2, 4 and 7 µm
  finds the sharp plane, refined within 0.37 µm of 0 (prominence 63–160), at
  three places of the plate.

#### 21.12.2 Decisions

**D16. While PFS cannot lock, a 40× field's Z is the 10× lock map's plus its
well's anchor.** `cell_focus="map"`: the target of a field is
`map.z_at(well, x, y) + anchor_um[well]`, one Z move, no sweep. Expected
cost: 0.35 s a field plus one Z move (at most a sweep plane's 0.36–0.40 s),
**0.4–0.75 s a field**, so 10–19 min for 1544 fields, plus a well's anchor
(3 to 8 sweeps, 26–68 s); against 3.5 h with `per-field` and 9 min at a fixed
Z. Estimated from the measured parts; the next visit measures it (21.12.7).
- Not chosen: *the map plus a constant 10× → 40× difference*: it was 59.8,
  81.3 and 129.5 µm on two days (21.12.1).
- Not chosen: *a plane per well from a few swept points*: by the map it
  leaves 17–24 % of the fields more than 2 µm off, and each point is a sweep
  that an empty field leaves flat.
- Not chosen: *a fixed Z with each frame scored afterwards*: the score
  follows the light near the wall (21.12.1). A fixed Z leaves 24–75 % of a
  well's fields more than 2 µm off by the map.
- Not chosen: *a short sweep at every field*: ±4 µm is the shortest sweep the
  rule allows (9 planes, 3.4 s) and finds 4 of B4's 17 peaks (§21.11.6).
- Not chosen: *waiting for PFS at the 40×* (#539): blocked by #621, with no
  date. When PFS holds the 40×'s focus, `per-field` and `per-well` under lock
  are §21.6's, and `map` stays for a stand or a plate without a lock.

**D17. The map is the 4 nearest locked frames of the field's own well, by
1/d.** At the field's XY readback (FM-142), from the frames of the map's
scan whose `focus` is `locked` (FM-154): the others name no bottom. A frame
within `MAP_SNAP_UM` (1 µm) gives its own Z. Another well's frames are never
read: a wall lies between. A planned well with fewer than 4 locked frames is
refused before anything moves. The 10× → 40× XY shift (#548, about 180 µm on
2026-11-24) is not applied: at the plate's slopes of 0.3–0.6 µm/mm (cells) it
moves the map's Z by 0.1 µm, and it is a difference of two scans (FM-207).

**D18. Each well is anchored at the 40×, near its centre, from the
operator's focus.** The operator focuses by eye on cells, as today, then
starts the scan: the start anchor is `z_start - map.z_at(w0, x0, y0)`, at the
XY read before anything moved, in the well `w0` of the map's locked frame
nearest to it, which must lie within the map scan's larger field-of-view
side. Before a well's first field, the scan sweeps (§21.4, the scan's
`focus_range_um`, `focus_step_um`, `focus_score`) at the well's planned
fields nearest its centre, up to `ANCHOR_TRIES` (8), each centred on the
map's Z there plus the start anchor, until `ANCHOR_PEAKS` (3) find a peak.
The well's anchor is the median of `peak - map` over those peaks; with no
peak, D23. The centre, not the scan's
order: the scan starts at the wall, where the 10× sees dried droplets and
the meniscus (#636) and the map is least sure (21.12.1).
- Every anchor is centred on the operator's: never on the previous well's
  nor on a field's best plane, so nothing drifts from well to well (D2's
  point). A well's anchor lies within `focus_range_um` of the start anchor.
- **A resume keeps the operator's anchor** (accepted by the owner from
  #623's *Plan deviation*, option 1). The checkpoint is saved once before
  the first move, with `start_anchor_um` and `start_well`; a `--resume`
  keeps both and skips check 5 (21.12.5): a stop during an anchor's or a
  check's sweep leaves Z on a sweep plane, up to `focus_range_um` from the
  operator's focus, and an anchor read there would centre every later well's
  sweeps off the cells (FM-141). Refocusing by eye before a resume therefore
  changes nothing, but in the well a scan with `unanchored=ask` stopped to
  ask for (21.12.8 D25); to anchor again, run the scan again without
  `--resume`.
- Not chosen: *the operator's focus alone, in every well*: on 2026-11-24 the
  difference moved by 48 µm between B4 and C4 (21.12.1), and an anchor of
  three peaks costs under a minute a well.
- Not chosen: *one peak*: B4's peaks scatter by 0.87 µm about the map; the
  median of three is less pulled by one field's cell or debris.

**D19. Bounds before anything moves.** Every planned field's
`map + start anchor ± focus_range_um` (the reach of its anchor's sweeps and
of its target) lies inside `ZStage.limits_um()` and within the Z jog limit
of `z_start` (D3: the absolute moves are not jog-guarded by the layer). At a
field, its target is checked against the soft limits **and the Z jog limit
of `z_start`** again before the move, and an anchor try's planes against
both before its sweep (#688): a well's anchor comes from a peak, which lies
up to `focus_range_um` plus a quarter `focus_step_um` from the start anchor,
and the map is read at the readback, not at the planned XY, so a target can
pass the bound checked before anything moved by about that much.

**D20. `map_check_every` measures the map in the scan itself.** With
`n > 0`, a field whose index in its well is a multiple of `n` also sweeps
around its target after it moved there, then moves back to the target: its
frame is still the map's (the check measures, it does not correct). The
result says on how many checks the peak lay within 1 µm and 2 µm of the
target. With 0 (the default) the result says the map was not checked.

**D21. `map` is for a scan without the autofocus.** A scan that uses the
autofocus (on and locked at the start) is refused with `map`: under a lock,
`per-field` and `per-well` (§21.6) start from the plane PFS holds. A `map`
scan never engages, disengages or reads the offset of the autofocus beyond
§8's checks.

**D22. A field far from every locked frame of its well is scanned, and
counted (#688).** `z_at` weights the 4 nearest frames by 1/d with no bound
on d, so a field in a band the 10× could not lock (the wall's, where the
bottom drops, 21.12.1) gets a Z read from frames millimetres away. Before
anything moves, dry run included, each planned field left to scan is
measured: the distance from its planned XY to the nearest locked frame of
its own well, against the map scan's larger field-of-view side (the bound
check 5 puts on the operator's start). The fields beyond it are scanned
as the others; a WARNING and a line of `assumed` give their count, the
farthest field and its distance, and say the bound is assumed.
- Measured (2026-11-26, planning #688, on `local/scans/2026-11-24/`): the 10×
  map's larger field side is 1589 µm (1412 px at 1.125 µm); every one of C3's
  and C4's 1544 40× fields lies within 980 µm of a locked frame of its well
  (95th percentile 899 µm), so a complete map counts none. With the frames
  more than 6.5 mm from the well's centre taken out (a wall band the 10× did
  not lock), 238 of the 1544 lie beyond, the farthest at 2549 µm.
- Chosen, not measured: the bound. The stand's check of 21.12.7 says how far
  from a frame the map's Z still holds; the line stays labelled assumed until
  then.
- Not chosen: *refuse the scan*: the band the 10× could not lock is the one
  PFS cannot lock in, so the operator has no way to fill the map there, and
  a refusal would leave the whole well unscanned for its border. The 1/d
  weights make a weighted mean: the Z lies between its frames' Zs and never
  extrapolates, and D19 bounds it like any other field's.
- Not chosen: *mark each such frame in its `FieldFocus`*: a slot field for a
  count that `assumed` already gives; the frames' XY and the map's frames
  name them for a later reader.

**D23. A well whose anchor sweeps all find no peak is not scanned, unless
the operator focused in it (#688).** The operator's focus is a measurement
in one well only, `start_well` (the well of check 5's nearest locked frame):
there a flat anchor keeps the start anchor (`source="start"`), as before.
In any other well, the 10× → 40× difference is not known (it moved by 48 µm
between B4 and C4, 21.12.1): its anchor is `source="none"`, its fields are
failed fields with nothing moved for them (`MapNotAnchored`), and the scan
goes on with the next well. An anchor 10 µm off costs, on the rig of #682's
review, frames 13 µm out of focus in a scan that ends `done` (FM-141's case,
-37.0 µm against -47.0); in a well the operator never focused in, the error
is not bounded by anything the scan measured.
- The failed fields do not count toward `max_failed_in_row`: they are one
  decision about one well, not a stage that fails field after field.
- What the operator does: in a copy of the run document, plan that well
  alone (`scan-plan` with `wells=<well>`), focus by eye on its cells, and
  scan it there (`docs/plugins/scan.md`). With `unanchored=ask` the scan asks
  instead, before its first field, and scans the well at the operator's
  focus (21.12.8, #804). When no well of the scan was
  scanned for this reason, the scan ends `failed` (§8: a scan of nothing is
  not `done`), and its text says the same, not "check the stage" (#712).
- **A try that did not sweep is not a flat try (#712).** A try ends without
  a sweep in one of two ways. Either D19's bounds refused it before its
  sweep (`SweepOutsideLimits`, `SweepBeyondJog`): Z did not move, and the
  same plan meets the same refusal on a resume. Or the stand failed
  (`StageOffTarget`, `FocusDriveOffTarget`, a `HardwareError`). In a well
  other than `start_well`, **when no try swept and at least one failed by the
  stand, the scan ends** (`PluginRunError`, 21.12.5): the fields of a well not
  scanned are outside `max_failed_in_row`, so a dead stage read as "no peak"
  would end the scan `done` with every later well not scanned (#688's build,
  FM-277). The checkpoint keeps the wells done, and a resume anchors that
  well again. **When every try was refused**, the well is `none` as a flat
  one, and its texts name the first refusal instead of a peak. In
  `start_well` the start anchor is kept either way, as before; its texts say
  that no sweep ran, and its fields' own failures reach `max_failed_in_row`.
- Not chosen: *keep the operator's anchor in every well, with a WARNING*
  (#682's build): frames tens of µm off at a fixed cost and an end `done`.
- Not chosen: *end the scan*: a resume keeps the start anchor (D18) and would
  sweep the same well around the same planes again, and the wells after it
  would wait for nothing.
- Not chosen (#712): *end the scan when no try swept, whatever ended them*
  (#688's build): a well at the edge of the jog bound refuses every try, and
  the text would send the operator to the stage and to a resume that meets
  the same refusal. *Count a not-scanned well's fields in `failed_in_row`
  when no try swept* (#688's option 3): the scan would end only at the third
  field, with a text that says no peak. *Read a dead stage as "no peak"*
  (#688's option 1): the case above.

#### 21.12.3 Algorithm — `smc/plugins/cell_focus/focus_map.py` (new)

Pure: numpy and `statistics` only, no capability, no slot model.

```python
#: Measured (21.12.1): leave one out on session 6's 10x scan, the 4 nearest by
#: 1/d err by 1.38 um (median) against 2.26 for the nearest and 1.65 for 6.
MAP_NEIGHBOURS = 4
#: A map frame this close gives its own Z. Chosen: under a stage's landing.
MAP_SNAP_UM = 1.0
#: Chosen: 17 of B4's 24 cell sweeps found a peak (21.11.3); C3 holds a
#: tenth of C4's cells (#636), so a sparse well needs more tries.
ANCHOR_TRIES = 8
ANCHOR_PEAKS = 3


@dataclass(frozen=True)
class MapPoint:
    well: str
    x_um: float
    y_um: float
    z_um: float
```

```python
class FocusMap:
    def __init__(self, points: Sequence[MapPoint]) -> None: ...
    def count(self, well: str) -> int: ...
    def z_at(self, well: str, x_um: float, y_um: float) -> float: ...
    def nearest(self, x_um: float, y_um: float) -> tuple[MapPoint, float]: ...
    def distance_um(self, well: str, x_um: float, y_um: float) -> float: ...


def anchor_of(offsets_um: Sequence[float]) -> float | None: ...
def nearest_first(
    points_xy: Sequence[tuple[float, float]], centre_xy: tuple[float, float], n: int
) -> tuple[int, ...]: ...
```

- **`FocusMap(points)`**: a point with a coordinate or a Z that is not
  finite is a `ValueError` naming its well. An empty map is allowed; `z_at`
  and `nearest` refuse it.
- **`z_at`**: `x_um` or `y_um` not finite, or fewer than `MAP_NEIGHBOURS`
  points in `well`, is a `ValueError` (`the focus map holds <n> locked frames
  in <well>, fewer than 4`). The well's points sorted by their distance
  (stable: the input order on a tie); the nearest within `MAP_SNAP_UM` gives
  its `z_um`; otherwise `sum(z_i / d_i) / sum(1 / d_i)` over the first
  `MAP_NEIGHBOURS`.
- **`nearest`**: the point nearest `(x_um, y_um)` of any well (the first in
  input order on a tie) and its distance; `ValueError` on an empty map.
- **`distance_um`** (#688, D22): the distance from `(x_um, y_um)` to the
  nearest point of `well`; `ValueError` when a coordinate is not finite or
  `well` holds no point (`the focus map holds no locked frame in <well>`).
- **`anchor_of`**: `statistics.median` of the offsets, `None` when there is
  none; an offset that is not finite is a `ValueError`.
- **`nearest_first`**: the indices of the `n` points nearest `centre_xy`,
  nearest first, the lower index on a tie; all of them when `n` is larger;
  `n < 1` is a `ValueError`.

#### 21.12.4 The slots — `slots/cell_focus.py`, `slots/scan.py`

`FieldFocus` (§21.5) gains a source and two fields, last:

```python
class FieldFocus(SlotValue):
    source: Literal["swept", "well", "map"]
    sweep: FocusSweep | None  # "swept": its sweep; "well": None; "map": its check
    dz_um: float  # the frame's Z command minus the centre; 0.0 for "map"
    frame_score: float
    duration_s: float = Field(ge=0.0)
    map_z_um: float | None = None  # "map": the map's Z at the XY readback
    anchor_um: float | None = None  # "map": its well's; command = map_z_um + anchor_um
```

The validator becomes: `sweep` set when `source == "swept"`, `None` when
`"well"`, either when `"map"`; `map_z_um` and `anchor_um` set exactly when
`source == "map"`. A wrap serializer drops `map_z_um` and `anchor_um` when
they are `None`, so a `swept` or `well` focus is written as before.

```python
class AnchorTry(SlotValue):
    name: str  # the planned field's name
    x_um: float | None  # the XY readback; None when the move failed
    y_um: float | None
    map_z_um: float | None  # the map at the readback; None when the move failed
    sweep: FocusSweep | None  # None when the try failed before its sweep ended
    error: str | None  # "<Type>: <message>" of a failed try, else None
```

```python
class FocusAnchor(SlotValue):
    well: str
    # "swept": three peaks or fewer; "start": none, in the operator's well, the
    # start's; "none": none in another well, which is not scanned (D23, #688)
    source: Literal["swept", "start", "none"]
    anchor_um: float | None  # added to the map's Z at every field; None for "none"
    tries: tuple[AnchorTry, ...]
    duration_s: float = Field(ge=0.0)
```

```python
class FocusMapUse(SlotValue):
    run_doc: str  # as typed, forward slashes, never resolved (FM-24, FM-50)
    scan_attempt: str  # the attempt of the map's scan record
    measured: str  # its finished_utc to the second, or "at an unknown time"
    start_anchor_um: float  # z_start - the map at the start XY; a resume keeps it (D18)
    anchors: tuple[FocusAnchor, ...]  # in scan order, the resumed attempts' first
    start_well: str | None = None  # check 5's well (D23); a resume keeps it (#688)
```

Validators: `AnchorTry` holds exactly one of `sweep` and `error`, and
`x_um`, `y_um`, `map_z_um` all set or all `None`; a `FocusAnchor` of
`source == "swept"` holds at least one try whose sweep is a `peak`, one of
`"start"` or `"none"` none; its `anchor_um` is `None` exactly when `source ==
"none"` (#688). The three are exported from `slots/__init__.py`.
`start_well` is `None` when every well was done before the attempt that set
the start, and in a checkpoint written before #688: no well is then the
operator's, and a flat well there is not scanned (D23).
`ScanResult` gains `focus_map: FocusMapUse | None = None` and
`ScanCheckpoint` (§8) the same field, both last; `ScanResult`'s serializer
drops it when `None`, as it does `plate_check`, so a scan without `map` is
written as before.

#### 21.12.5 In the scan — `scan/plugin.py`, `scan/map_focus.py` (new)

```python
class ScanParams(PluginParams):  # gains, after focus_score
    cell_focus: Literal["off", "per-field", "per-well", "map"] = "off"
    focus_map: Path | None = None
    map_check_every: int = Field(0, ge=0, le=100_000)
```

The model validator adds, each a `ValueError`:
- `cell_focus == "map"` without `focus_map`: `cell_focus=map takes each
  field's Z from a map: set focus_map to a run document whose scan was taken
  with the autofocus locked`;
- `focus_map` without `map`: `focus_map is read only with cell_focus=map`;
- `map_check_every > 0` without `map`: `map_check_every is read only with
  cell_focus=map`.

`ScanPlugin.reuses_from = ("focus_map",)`: the runner's `check_run_doc`
refuses a `focus_map` that names the document the run writes, whose `scan`
this run replaces (F15, #626), before anything is written.

`scan/map_focus.py` holds the step's loop, so that `plugin.py` only calls
it: `prepare_map` (checks 1 to 6 below, and D22's count; it returns the
attempt's `MapFocus`), `anchor_well`, which returns a `FocusAnchor`, and
`focus_field`, the per-field step. They take what §21.6's
`_focus_before_snap` takes (the stand's capabilities, `params`, `ctx`), and
their exact signatures are the build's. The map is read (check 2) by a
private helper of the module, which returns the map (the locked frames of
the map's scan as `MapPoint`s), a `FocusMapUse` with no anchor and a
`start_anchor_um` of 0.0 (`prepare_map` sets it), and the larger side of the
map scan's `fov_um`; `plate_attempt` is the attempt of this run document's
`plate` provider. (The build of #682 exported it as `load_focus_map`, with
no caller; the build of #688 drops the export.)

**Before anything moves**, when `cell_focus == "map"`, dry run included,
after §21.6's checks 1–3 (`check_sweep_bounds`, as for the other modes: the
anchor's sweeps have its range), in this order, each a `PluginRunError`:
1. the scan uses the autofocus (D21): `cell_focus=map takes each field's Z
   from the map with the autofocus off, and the autofocus is locked: switch
   it off, or use per-field or per-well`;
2. the map's document, read as `calibration_from` reads one
   (§20.3: `RunDocument.load`, `unusable("scan", profile=..., dry_run=...)`,
   the record's result validated as a `ScanResult`, each refusal its text
   with the path as typed); then `the focus map in <path> was scanned on
   another registration of the plate (<a> against this run's <b>)` when the
   map's record reads no `plate`, this run's document has no `plate`
   provider, or their attempts differ;
3. every well left to scan holds `MAP_NEIGHBOURS` locked frames of the map,
   else `the focus map in <path> holds fewer than 4 locked frames in <wells>:
   scan them with the autofocus locked first`;
4. on a resume whose checkpoint holds a `focus_map` of another
   `scan_attempt`: `the focus map in <path> is not the one the scan being
   resumed used: run scan again without --resume` (FM-111);
5. `z_start` and the XY are read; the map's locked frame nearest that XY
   lies within the map scan's larger `fov_um` side, else `the stage at
   (<x>, <y>) µm is <d> µm from the map's nearest locked frame (<name> in
   <well>): focus by eye on the cells inside a mapped well, then start the
   scan`; `start_anchor_um = z_start - map.z_at(w0, x0, y0)` and `start_well
   = w0`. On a resume, check 5 is skipped: both come from the checkpoint
   (D18);
6. D19, field by field in the plan's order: `the focus from the map would
   reach <z> µm at <field>, outside the soft limits [<lo>, <hi>] µm` or `the
   focus from the map would reach <z> µm at <field>, <d> µm from the Z the
   scan starts at, beyond the Z jog limit of <j> µm`.

With check 6, field by field, D22's count: `map.distance_um(well, x, y)` at
the planned XY against the map scan's larger `fov_um` side. Not a refusal.

**Per well**, not in a dry run, after §8's well checks and the plate check,
before the first field: a well whose anchor the checkpoint holds keeps it.
Otherwise `anchor_well`: `nearest_first` over the well's planned fields'
XY, centred on the well's centre (`well_centres_um(plan)`), `ANCHOR_TRIES`;
for each, `raise_if_stopped`, §8's XY move and landing check, the map at the
readback, `plan_planes(map + start_anchor, ...)` checked against the soft
limits and the Z jog limit of `z_start` (D19, #688), the sweep (§21.4,
`wait_s=ctx.wait_s`), `find_peak`; it stops at
`ANCHOR_PEAKS` peaks. A landing off target (`StageOffTarget`), a plane
outside the limits (`SweepOutsideLimits`) or beyond the jog limit
(`SweepBeyondJog`), `FocusDriveOffTarget` or a `HardwareError` ends that try
with its `error` and a WARNING, and the next try runs;
`MicroscopeHaltedError`, `MotionStoppedError` and `StopRequested` pass
(FM-64). The anchor is `anchor_of(...)`; when it is `None` (D23), the start
anchor in `start_well` (`source="start"`), and in any other well
`source="none"`, `anchor_um=None`; a WARNING names the well either way.
Before `none` (D23, #712): when no try swept and at least one ended in a
failure of the stand (its `error` starts with neither `SweepOutsideLimits:`
nor `SweepBeyondJog:`), `PluginRunError`: `the anchor of <well> could not be
measured: none of its <t> tries ran a sweep and <f> of them failed (the
first: <error>): check the stage and the camera, then run scan --resume`,
`<error>` the first such try's.
`ctx.progress` keeps the fields' count, with the message `anchoring <well>
(<k> of 8)`. The anchor's frames are neither written nor shown.

Why a well has no anchor, `<why>` in the texts below (#712): `no sweep near
<place> found a peak (<t> tried)` when at least one try swept, and `no sweep
near <place> could run (<t> tried, the first: <error>)` when none did,
`<error>` the first try's (in a well anchored `none`, a refusal); `<place>`
is `the centre of <well>` in a field's error and `its centre` in a line that
starts with the well's name. One helper builds it for both.

A well anchored `none` (D23) is not scanned: each of its planned fields left
is a failed field, recorded in the plan's order before any move for it,
`MapNotAnchored: <why>, and the operator focused in <start_well>: the well
was not scanned` (`the operator focused in no well of this scan` when
`start_well` is `None`). They do not count toward `max_failed_in_row`. §8's
end-of-well check, `wells_done` and the checkpoint follow as for any well.
When every field of the scan failed (§8's last guard: no frame, none
resumed) and each failed field lies in a well anchored `none`, the guard's
text says the sample, not the stage: `no well was scanned: no sweep anchored
<wells> (the first field <field>: <error>): in a copy of the run document,
plan one of these wells alone (scan-plan with wells=<well>), focus by eye on
its cells, and scan it there`, `<wells>` the failed fields' wells, each
once, in their order (#712).

**Per field**, not in a dry run, after §8's XY move and landing, before
§8's Z read and snap: `m = map.z_at(well, readback)`, `target = m +
anchor_um`; a target outside the soft limits fails the field with nothing
moved for it (`MapOutsideLimits: the focus from the map at <field> is <t>
µm, outside the soft limits [<lo>, <hi>] µm`), and so does a target beyond
the Z jog limit of `z_start` (D19, #688: `MapBeyondJog: the focus from the
map at <field> is <t> µm, <d> µm from the Z the scan starts at, beyond the Z
jog limit of <j> µm`). Then `move_checked(z, target,
LANDING_FRACTION * focus_step_um, wait_s=ctx.wait_s)`; on a checked field
(D20), the sweep around `target`, `find_peak`, and `move_checked` back to
`target`; then the frame as §21.6's step 6, with `FieldFocus(source="map",
sweep=<the check's or None>, dz_um=0.0, map_z_um=m, anchor_um=anchor_um,
...)`. `FocusDriveOffTarget` and every `HardwareError` of the step are a
failed field (§8); halt, stop and `StopRequested` pass. The autofocus is not
touched: there is no `off_by_focus` and nothing to lock again after the last
field.

**The checkpoint** (§8, saved once before the first move and after each
well) carries `focus_map`, its `anchors` those of the wells done; the
result's `focus_map` holds the scan's `start_anchor_um` and `start_well`
(the first attempt's, D18) and every well's anchor.

**`assumed`**, for `map`, in place of §21.6's lines on the focus (two
decimals):
- `the focus came from the map in <path>, scanned <measured>: each field's Z
  is the map's at its XY, from the 4 nearest locked frames of its well, plus
  its well's anchor`;
- D22, when a field lies beyond the bound: `<k> of <n> fields lie more than
  <b> µm from every locked frame of their well, the farthest <field> at <d>
  µm: where they are scanned, their Z is read from frames that far (the
  bound, the map scan's larger field side, is assumed, not measured)` (one
  decimal for `<b>` and `<d>`; the count is made before anything moves, so it
  includes the fields of a well D23 then leaves unscanned, #712);
- per well anchored, those a resumed checkpoint holds first, each of them
  ending in `(an earlier attempt)` after a space (#712): `<well>: anchored <a> µm
  from the map by <p> peaks of <t> sweeps near its centre`, or `<well>:
  <why>: the operator's focus anchors it, <a0> µm from the map`, or (D23)
  `<well>: <why>, and the operator focused in <start_well>: the well was not
  scanned`;
- `the focus from the map added <x> s per field (<n> fields), and the
  anchors <y> s (<w> wells)`;
- `the map's Z was checked on <c> fields: a peak on <p>, within 1 µm of the
  map's Z on <q1> and within 2 µm on <q2>, the median distance <m> µm`, or
  `the map's Z was not checked against a sweep (map_check_every=0)`; and
  `the map's Z was not checked on <k> fields whose check sweep would have
  left the soft limits or the Z jog limit` when `k > 0`;
- in a dry run, instead: `dry run: the focus from the map was planned for
  <n> fields, Z <lo>…<hi> µm with the operator's anchor <a0> µm, not run`,
  and D22's line when it applies.

**Downstream.** `route` reads a `map` frame as recorded (§26): its `focus`
is `off` and its `dz_um` 0.0, so a stop carries the frame's own 40× Z, the
Z of a scan that ran at the objective NIS-Elements will use.

#### 21.12.6 Tests

- `tests/unit/test_focus_map.py` (new): the four corners of a 10 × 20 µm
  rectangle with Z 0, 0, 4, 4 and a fifth point far away: its centre is 2.0
  and the fifth is never read; a point on a frame gives its Z; another
  well's points are not read; a well of 3 points is refused by name; a
  non-finite point or argument is refused; `nearest` names the well and the
  distance; `anchor_of` of `[1.0, 5.0, 2.0]` is 2.0, of `[]` `None`;
  `nearest_first`'s order and its tie.
- `tests/unit/test_slots.py`: `SAMPLES` gain a `map` `FieldFocus` with and
  without its check sweep, and a `ScanResult` with `focus_map`; a `swept`
  focus and a scan without the map dump no new key; the validators of
  `FieldFocus`, `AnchorTry` and `FocusAnchor`, each from both sides.
- `tests/test_scan_demo.py` (the scan rig, its map a copy of the rig's run
  document with a `scan` record seeded whose `reads` name the rig's plate
  attempt and whose locked frames lie on a slope of 10 µm/mm across each
  planned well; the start Z 3.0 µm above the sharp plane): each frame at the
  map's Z plus its well's anchor within a quarter step; each anchor peak on
  the sharp plane within 0.5 µm, and the anchor the median of its peaks'
  offsets from the map; an anchor whose sweeps are flat
  (`flat_snaps`) keeps the start's and says so; the refusals of 21.12.5's
  checks 1 to 6 with nothing moved; the run document itself as `focus_map`
  refused before anything is written; unlocked map frames not read; every
  `n`-th field checked with its frame at the map's Z; a resume keeps the
  done wells' anchors and refuses another map; a dry run plans and moves no
  Z; a halt during an anchor's sweep is not a plugin error (FM-64).
- Added by #688: `distance_um`; D22's count and line (a map with a well's
  outer frames taken out); D23 from both sides (a flat anchor in
  `start_well` keeps the start's, in another well its fields fail with
  nothing moved, not counted in a row, and the scan goes on); a resume keeps
  `start_well`; the jog bound on a field's target and on an anchor try's
  planes; each failure row of an anchor try; the `assumed` numbers on a
  clock the test moves for every timed call (FM-43, FM-157); a relative
  `focus_map`.
- Added by #712: a well whose every try the jog bound refuses is `none`, its
  texts name the refusal, and the scan goes on; a well where one try failed
  by the stand and the others were refused ends the scan, its text naming the
  failure, not the first try's refusal; in `start_well`, tries that all
  failed keep the start anchor and say that no sweep ran; a scan in which no
  well was anchored ends with the sample's text; a resume lists the earlier
  attempt's anchors in `assumed`; a resume with no well left reads no start.
- The presets' round trip for `scan` with `cell_focus=map` and `focus_map`
  (`tests/unit/test_preset_from_document.py`).

**Failure modes**: §21.9's, and FM-30, FM-50, FM-111, FM-207.

#### 21.12.7 Not verified (for the owner): the next visit's check

At the Ti2-E, on a plate with cells (#623's acceptance):
1. the 10× scan of two wells with PFS locked, as in session 6; copy the run
   document (`run-10x.json`);
2. at the 40×, PFS off, condenser N2, focus by eye on cells near the first
   well's centre, then `smc run scan --param cell_focus=map --param
   focus_map=run-10x.json --param map_check_every=25 --param autofocus=off`
   over one whole well (1544 fields, about 62 checks);
3. read `assumed`: the time a field and the anchors' (against D16's 0.4–0.75
   s and 26–68 s), and the check: the fraction of the checked fields whose
   peak lies within 1 µm and 2 µm of the map's Z. The same records give what
   a fixed Z would have given (each check's peak against the well's anchor
   plane at its centre), computed offline;
4. look at the frames of a few checked fields whose peak lay 1, 2 and 3 µm
   from the map's Z: from which distance a cell is no longer readable at the
   40× sets what "sharp" means here;
5. focus by eye in the second well and compare with its anchor: whether the
   10× → 40× difference holds from one well to the next (21.12.1).

#### 21.12.8 A well no sweep anchored, focused by the operator (#804)

D23 leaves a well out of the scan when no sweep near its centre finds a
peak and the operator did not focus in it. The owner asked (2026-12-04) that
smc ask one question instead: the operator focuses in that well, and the well
is scanned at that focus. **Fixed by #804's plan** (design session,
2026-12-07). Additive: a value of a new parameter whose default is D23, a
value of `FocusAnchor.source`, two optional fields left out of the dump when
unset, and one branch each of `prepare_map`, `_check_reach` and the scan's
loop. A scan without `unanchored=ask` runs, and is written, byte for byte as
before.

**What is known** (on `main` `969be81`, read in the code):
- A well anchored `none` is appended to `wells_done` with its failed fields
  and saved in the checkpoint, so a `--resume` never anchors it again; a
  resume keeps the start anchor and `start_well` and skips check 5 (D18).
- `check_ready` refuses to resume a record that is `done`, and a resume
  whose parameters differ from the record's. A record that ends `failed`
  keeps its last checkpoint (`_ended`), and `reachable_checkpoint` accepts
  it: the page's *Continue the scan* and the recipe resume it (m5 §28.2 D6).
- A well's anchor is measured before its own first field (D18): at 0.4–0.75
  s a field (D16), a 1544-field well takes 10–19 min, so a well left out is
  known that long after the one before it, and the last one hours after the
  start.

**D24. With `unanchored=ask`, every well is anchored before the first field,
and a well with no anchor ends the scan with one question.** `ScanParams`
gains, after `map_check_every`, `unanchored: Literal["skip", "ask"] =
"skip"`; `skip` is D23. With `ask`, not in a dry run, at the attempt's first
well, after its well check and the plate check and before its first field,
the scan anchors every well left that holds no anchor yet (`anchor_well`, in
scan order, called from `plugin.py`), saving the checkpoint after each. When
a well left is then anchored `none`, the first such well in scan order is the
**asked well**: the checkpoint is saved with `focus_map.asked_well` set to it,
and the scan ends with a `PluginRunError` (the record `failed`, no field
scanned by this attempt):
`focus by eye on the cells in <well>, then run scan --resume: <why>, and the
10x -> 40x difference there is not known; the wells waiting for the
operator's focus: <wells>`, `<why>` §21.12.5's for `the centre of <well>`,
`<wells>` every well left anchored `none`, in scan order. Every other well
keeps its anchor. The questions therefore come minutes after the start,
while the operator is at the stand, and the long part runs unattended after
the last answer.
- Not chosen: *ask when the scan reaches the well* (the issue's form (a) as
  it was written): the operator is called back at the time of each such
  well, hours apart, and the wells after it wait for the answer.
- Not chosen: *the anchors measured by a tool of their own before the scan
  and recorded in a slot* (the issue's form (b)): a plugin, a slot and a
  reader in the scan for what the scan's checkpoint already carries, with
  check 5, D19 and §29.11 made twice.
- Not chosen: *`ask` as the default*: `smc run scan` would end `failed`
  where it ends `done` today. The recipe asks for it (m5 §28.9); an expert
  passes it.
- Not chosen: *the anchors first with `skip` too*: a change of the order of
  every map scan's moves, with no question to ask.

**D25. A resume takes the operator's focus as the asked well's anchor, read
before anything moves.** On a resume whose checkpoint names an `asked_well`
that is a well left, `prepare_map` reads, after check 4 and before check 6,
the stage's XY (Z is `z_start`, read by §21.6's checks, as check 5 reads
it). The map's locked frame nearest that XY must lie within the map scan's
larger field side (check 5's bound) **and in the asked well**. The asked
well's anchor becomes `source="operator"`, `anchor_um = z_start -
map.z_at(well, x, y)`, its tries those of its `none` anchor, with
`operator=OperatorFocus(...)`; it replaces the `none` anchor in place, so
the record stays in scan order. §29.11's comparison (D6) is made on it as on
the start, `<well>` the asked well, when `params.check_start_plane` and the
plan names an objective. Then the checkpoint is saved at once, `asked_well`
cleared, **before the first move**: after a move Z is no longer the
operator's focus, and a stop would leave nothing to read it from (FM-141).
The start anchor and `start_well` stay the first attempt's (D18). The anchor
pass of D24 then goes on: the next well anchored `none` is asked in turn, and
when none is left the fields are scanned.
- Each refusal is a `PluginRunError` with nothing moved and the checkpoint as
  it was, so the next `--resume` reads again; the one thing to do comes
  first (FM-205: the recipe's timeline cuts a text at its end):
  - the XY read is not finite, the nearest locked frame lies beyond the
    bound, or in another well: `focus by eye on the cells in <well>, then run
    scan --resume: the scan waits for the operator's focus in <well>, and the
    stage at (<x>, <y>) µm is <d> µm from the map's nearest locked frame
    (<name> in <other well>)` (`the stage reads (<x>, <y>) µm` for a read that
    is not finite);
  - §29.11's `above`: `lower Z under the glass, focus up to the first sharp
    plane of cells in <well>, then run scan --resume: <plane.text()>; nothing
    moved` (`check_start_plane` is the first attempt's parameter: a resume
    cannot change it).
- The operator's anchor is not bounded by the start anchor: where no sweep
  found a peak, the difference is exactly what is not known (D23). D19
  bounds its fields: check 6 reads, for a well anchored `operator`, that
  anchor in place of the start anchor, and each field's target is checked
  again at the field, from this attempt's `z_start`, as on any resume.
- A dry-run attempt never anchors, so it never asks; on a dry-run resume of
  a checkpoint that names an asked well, the same reads are made (check 5
  reads in a dry run) and nothing moves.
- Not chosen: *refuse a Z that did not move since the scan asked*: the
  start's focus has no such check, a Z the operator left where it was is
  their answer, and §29.11 still refuses a plane above the glass. A stand
  that refocuses nothing on a click is the recipe's question to word well
  (m5 §28.9 D18).
- Not chosen: *the well the stage stands in, whichever it is*: the question
  named one well, and a focus in another would anchor it out of turn under a
  text that names the first.

**Slots** (§21.12.4):

```python
class OperatorFocus(SlotValue):
    x_um: float  # the XY read on the resume that took it
    y_um: float
    z_um: float  # the Z read then: the operator's focus
    map_z_um: float  # the map's Z there, in the asked well; anchor_um = z_um - map_z_um
```

```python
class FocusAnchor(SlotValue):  # source gains "operator"; operator is new, last
    # "operator": none, and the operator focused in it when the scan asked (D25)
    source: Literal["swept", "start", "none", "operator"]
    operator: OperatorFocus | None = None  # set exactly when source == "operator"
```

```python
class FocusMapUse(SlotValue):  # gains, last
    # D24: the well the attempt ended asking the operator to focus in; None otherwise
    asked_well: str | None = None
```

The validators: an anchor of source `operator`, like `start`, holds no try
with a peak and an `anchor_um`; `operator` is set exactly when `source ==
"operator"`. Wrap serializers leave `operator` and `asked_well` out of the
dump when they are `None`, so an anchor and a map use without them are
written as before (FM-107). `OperatorFocus` is exported from
`slots/__init__.py`.

**In the scan** (§21.12.5):
- `ScanParams`' validator adds `unanchored=ask` without `map`: `unanchored
  is read only with cell_focus=map`.
- `MapFocus` gains `operator_well: str | None = None`, the well whose anchor
  this attempt took from the operator's focus. `not_scanned` and
  `wells_not_scanned` are unchanged: an `operator` anchor is scanned.
- `assumed`, per well anchored `operator`: `<well>: <why>: the operator
  focused in it at (<x>, <y>) µm, <a> µm from the map` (one decimal for the
  XY, two for the anchor), with ` (an earlier attempt)` when a checkpoint
  holds it and this attempt did not take it. The anchors' time line counts
  the anchors this attempt measured, as before.

**Tests**: `tests/test_scan_map_ask_demo.py` (new), on the rig of
`tests/test_scan_map_start_plane_demo.py` with a camera whose frames are flat
in one well while a flag is set; `tests/test_scan_map_start_plane_demo.py`
(§29.11 on the operator's focus); `tests/unit/test_slots.py`;
`tests/unit/test_preset_from_document.py` (the new field, #731's rule).

**Failure modes**: FM-30, FM-64, FM-98, FM-107, FM-111, FM-141, FM-142,
FM-205, FM-207, FM-215.

**Not verified (for the owner)**: at the Ti2-E, on a sparse well at the 40×:
the question, the operator's focus there, the well's frames in focus, and
its anchor against the start anchor.

### 21.13 A late Z read in the tool's sweep (#1062)

Fixed by #1062's plan (design session, 2026-12-31). `well-planes` was cured of
the same defect by #1044 (m5 §30.13.7, D80 to D84); D84 left the tool for this.

**What is known** (`main` `ddca59ca`, measured on the `FakeCore` rig of
`tests/unit/test_well_planes_seen.py`: the stage and the lock in B3, the lock's
plane at 0 µm, the cells at +15 µm, `range_um=30`, `step_um=2`, 31 planes):

- **The move after the sweep loses it.** A Z read 8 µm off twice on the 32nd Z
  set: `the focus sweep ended at the move to the best plane (FocusDriveOffTarget:
  Z read 23.00 µm after a move to 15.00 µm and 23.00 µm 0 s later, more than 0.50
  µm away); the 31 frames taken are kept in ...` (the probe's second read waits
  0 s, not 0.3), and no result, with `relock` or without it.
- **With `relock`, that move serves `best.tif` only**: the engage takes Z back
  to the lock's plane (0.00 µm read at the end). **Without a lock after it**
  (`relock=false`, the autofocus off, a stand with none), it is where the run
  leaves Z: the tool's purpose, not a picture.
- **One late read on a plane ends the sweep**: at the 23rd plane, 22 frames and
  no result. At the Ti2-E 19 of 163 end reads were off at session 8 (#838) and
  none was seen at session 9; `well-planes` met one in both of its attempts in C3
  at session 10 (#1049). The default sweep makes 21 moves.

**Decisions:**

- **D26. `best_file` is the sweep's own frame of its best plane**,
  `files[Peak.best_index]`, for a peak; `None` without one, as before. No
  `best.tif`, no snap after the sweep. The refined plane lies within half a step
  of that frame's, and its metadata has the Z it was read at.
  - Not chosen: *keep the snap and make its miss a WARNING*. The picture would
    then be missing, or be of a plane nobody knows, exactly when Z is in doubt.
- **D27. One move after the sweep, to where the run leaves Z, and a miss on it
  is a WARNING.** To the **centre** when the lock comes back (used and `relock`),
  so that the engage starts from the plane it held (D81's reason), and when there
  is no peak; to the **best plane** when there is a peak and no lock follows. A
  STOP pressed during the last plane is seen before that move, and again after a
  miss, before anything is locked. On a `FocusDriveOffTarget` the run goes on, to
  its relock when it has one, and the result is written with its sweep:
  - the WARNING: `focus-on-cells: Z did not read <the best plane|the centre>
    after the sweep (<the two reads>)`;
  - unless the relock then locked (`relocked is True`: the lock drives Z itself),
    `assumed` gains `check Z before imaging: it did not read <the best plane|the
    centre> after the sweep (<the two reads>)`, what is asked first (FM-205);
  - `the autofocus was left off` then names no place: Z was not read there.
- **D28. A plane off its target is left out, as in `well-planes`** (D82):
  `sweep(..., on_off_target=...)`, a WARNING a plane, the targets in
  `FocusSweep.left_out_um`. The run ends only by D82's two rules, `only <landed>
  of <planned> planes of the sweep landed on their target, fewer than 9` and `<n>
  planes next to the peak at <z> µm did not land (<targets> µm): the peak is not
  bracketed`, as `the focus sweep ended (<rule>); the <m> frames taken are kept
  in cell-focus/<token>/[; the autofocus was left off]; Z was left where it
  stopped`. `files` stays one per plane of `sweep.z_um`, since both hold the
  planes that landed, and `CellFocusResult`'s validator does not change; a file
  keeps its plane's number in the plan, so a plane left out is a gap in the names.
    A sweep planned with 9 planes has none to spare: one left out still ends it.
  - Not chosen: *end at the first miss, as the scan does*. The scan loses one
    field of many and goes on (D84); the tool is one sweep with no checkpoint, so
    its operator would start again, against the same drive.
- **D29. An error of the drive on that move still ends the run** (a
  `HardwareError`: a limit, a fault), and its text keeps the peak: `the focus
  sweep ended at the move <to the best plane|back to the centre> (<Type>:
  <message>); the sweep had found its peak at <z> µm; the <m> frames ...`. The
  curve is in the frames kept, each with its Z and its score.

**D82's rules are the sweep's, not a well's**, and move with their text to
`smc/plugins/cell_focus/algorithm.py`, where both tools read them;
`well-planes`' behaviour and words do not change:

```python
# smc/plugins/cell_focus/algorithm.py (pure), from smc/plugins/well_planes/algorithm.py
LEFT_OUT_NEAR_PEAK = 1


def too_few_landed(landed: int, planned: int) -> str | None: ...


def left_out_near_peak(
    landed_z_um: Sequence[float], left_out_um: Sequence[float], best_index: int
) -> tuple[float, ...]: ...


# new: D82's third step whole, None unless the outcome is a peak with more than
# LEFT_OUT_NEAR_PEAK planes left out around it
def not_bracketed(
    landed_z_um: Sequence[float], left_out_um: Sequence[float], peak: Peak
) -> str | None: ...
```

**Tests**: `tests/unit/test_cell_focus_landings.py` (new), on that rig, with
`make_landings_off("Z", 8.0, reads=2, sets=...)` set after the snap before the
move it names (m5 §30.13.7): a miss on the move after the sweep, with the relock,
without it and with a relock that does not lock; on a plane far from the peak,
next to it, on two next to it, on every plane; a STOP in the last plane; a drive
error on the move. The pure rules on numbers, in
`tests/unit/test_cell_focus_algorithm.py`.

**Failure modes**: FM-64, FM-88, FM-98, FM-104, FM-107 (`left_out_um` left out
when empty; a record that names `best.tif` still reads), FM-167, FM-188, FM-205,
FM-268, FM-355 (its open line).

**Not done here**: the scan's `cell_focus` (D84); how long a late read takes
(#838's protocol); a stack with a gap said by `focus_scores.py`, which scores the
planes it finds and prints each one's Z.

## 22. The lab's own plate definitions (#400)

Every plate tool names its plate by a `useq` key (`24-well`), and smc took
only the keys `useq` ships. The Greiner 24-well plate on the Ti2-E is not
`useq`'s `24-well`: its pitch is 19.45 mm, not 19.0 (F9, session 3, #405),
so `calibrate` refuses it at +2.4 % (`SCALE_TOLERANCE = 0.02`, §17). This
section adds the lab's own definitions, kept in one versioned data file and
registered with `useq` when `smc` is imported, so that every entry point (the
CLI, the page, the plugins, a run document read back) sees them under their
names. **Merging this section decides it.** It is additive: no slot, model or
parameter changes, and a plate tool reads a lab plate as it reads `96-well`.

### 22.1 What was measured (2026-11-10, planning #400)

On main at `caaa60e` (useq-schema 0.9.2, pydantic 2.13, Python 3.13), with a
prototype of §22.3 in the design session's scratchpad:

- `useq.register_well_plates({name: {rows, columns, well_spacing,
  well_size, circular_wells}})` updates a module-level dict; afterwards
  `useq.WellPlate.from_str(name)` and `useq.registered_well_plate_keys()`
  see the plate (`well_spacing=(19.45, 19.45)`, `well_size=(15.6, 15.6)`,
  `name` the key). A key already present is **overwritten** without a word.
- Session 3's hand centres, B3 (10 003, -10 051), B5 (-28 982, -9 919), C3
  (10 031, 9 375) µm: under `24-well`, refused at +2.4 %; under a plate at
  19.45 mm, the scale passes (+0.07 %) but the fit turns the plate by
  179.8° and `max_rotation_deg` refuses it. The plate lay **turned 180° in
  its holder** (owner, 2026-11-10: row A at the front, by the operator, and
  row D at the back), so its columns ran towards −X and its rows towards +Y.
  Put the right way, they run as `useq`'s (+X, −Y): no orientation of the
  stand is needed. That the refusal blames a misnamed well rather than a
  turned plate is **#414**. The same centres turned 180° about the origin fit
  at −0.21°, **residual 44.5 µm**.
- Synthetic centres of A1, A6 and D1 at 19.45 mm, turned 0.3°: residual 0
  under the new plate, refused at +2.4 % under `24-well`.
- The plate-related suites (plate-finding, -registration, -walls, presets,
  the guide, the demo sample) with the plate registered before collection:
  one test changes. A synthetic survey of `useq`'s `24-well` is identified
  as `greiner-24-well`, 0.809 against 0.804, and `decide` says `barely
  beats` (the decisive margin is 0.08); a survey of the Greiner plate goes
  the other way, 0.803 against 0.799. Both fits place every well within
  1.9 mm, under the test's bound of 30 % of a radius (2.3 mm).
- A wheel built from main with a file at `src/smc/plates.toml` ships it as
  `smc/plates.toml`: hatch takes every file of the package.

### 22.2 Decisions

**D1. One data file, shipped in the package: `src/smc/plates.toml`.**
Plates are the lab's, not a stand's: a profile (`profiles/*.toml`, ADR-0003)
is the wrong home, and a Greiner plate goes from the Ti2-E to another stand
unchanged. Package data travels with the wheel and with an editable install,
and needs no search path. A stand-local file (an `$SMC_PLATES`) is not added:
nothing asks for it yet.

**D2. Every number says where it comes from.** `well_spacing_mm` and
`well_size_mm` each carry a source: `measured` (where, when, how, the issue),
`maker` (the maker's reference and datasheet) or `assumed` (taken from
elsewhere, not checked on this plate). Rows and columns are counted, not
sourced.

**D3. Registered at `import smc`.** `smc/__init__.py` calls
`smc.plates.register_lab_plates()`. Every entry point imports `smc` first,
so no call site needs to remember it, and a run document that names a lab
plate validates in any process that reads it. `useq` is imported there
(~0.1 s, already paid by `smc.hardware`, `smc.cli` and the plugins).

**D4. A lab plate never redefines a `useq` key.** `useq` overwrites a key
silently (§22.1): a lab file that names `24-well` would change the geometry
of every run document that holds it. The registration refuses a name `useq`
already holds, with a `ValueError` that names the file; a second call is a
no-op that returns the same names.

**D5. A name is published once: its numbers do not change under it.** A run
document stores the plate's name, not its geometry, so editing the spacing
of `greiner-24-well` would move every well of every plate registered with it
(0.75 mm at the sixth column for 0.15 mm of pitch), with nothing to say so.
A corrected definition (the maker's datasheet replacing the measurement)
takes a **new name**, and the old one stays in the file, its description
saying what replaced it. A unit test pins each published name's numbers, so
an edit in place fails the suite until its test is changed in the same
commit, deliberately.

**D6. Names are `useq`-style and end in `-well`**: lower case, digits and
hyphens, `[a-z0-9]+(-[a-z0-9]+)*-well`. The profile's `[sample] plate`, the
page's menu and `plate-finding` select well plates by that suffix (§2, m1
§8). The first one is `greiner-24-well`.

**D7. `plate-finding` fits lab plates too.** Its default candidates are
"every registered `-well` plate" (§2), and a lab plate is one. A survey of a
24-well plate then weighs `24-well` against `greiner-24-well`, 2.4 % apart,
and it cannot tell them apart (§22.1): its decisive-margin note says so,
which is the truth, and the operator names the plate. A survey that knows
its plate passes `plates=[...]`. Hiding a lab plate from the default would
instead fit a Greiner plate as `24-well`, 2.25 mm off at the sixth column,
with no note.

### 22.3 `src/smc/plates.toml` (new)

```toml
# The lab's own plate definitions (m3 §22). Read when smc is imported and
# registered with useq under these names. A name, once used in a run
# document, keeps its numbers: a corrected plate takes a new name (D5).

[plates.greiner-24-well]
description = "Greiner Bio-One 24-well plate, standard bottom, catalogue reference not read yet"
rows = 4
columns = 6
well_spacing_mm = [19.45, 19.45]
well_size_mm = [15.6, 15.6]
circular_wells = true
well_spacing_source = { kind = "measured", note = "..." }
well_size_source = { kind = "assumed", note = "..." }
```

The notes are the plan's (#400). Keys outside the model are refused.

### 22.4 `src/smc/plates.py` (new)

```python
PLATES_FILE = "plates.toml"


class PlateSource(BaseModel):  # frozen, extra="forbid"
    kind: Literal["measured", "maker", "assumed"]
    note: str  # min_length=1


class LabPlate(BaseModel):  # frozen, extra="forbid"
    description: str  # min_length=1
    rows: int  # 1..64
    columns: int  # 1..96
    well_spacing_mm: tuple[float, float]  # (x, y), finite, > 0
    well_size_mm: tuple[float, float]  # (x, y), finite, > 0, below the spacing
    circular_wells: bool
    well_spacing_source: PlateSource
    well_size_source: PlateSource


def load_lab_plates(text: str | None = None) -> dict[str, LabPlate]: ...
def register_lab_plates() -> tuple[str, ...]: ...
```

- `load_lab_plates(None)` reads the packaged file
  (`importlib.resources.files("smc") / PLATES_FILE`, `encoding="utf-8"`);
  `text` is for tests. A bad name, an unknown key or a bad value raises
  `ValueError` naming `plates.toml` and the plate.
- `register_lab_plates()` loads, refuses a `useq` name (D4), registers each
  plate with `rows`, `columns`, `well_spacing`, `well_size` and
  `circular_wells` (not `description`: `useq`'s `name` stays the key), and
  returns the sorted names. Idempotent.
- `smc.plates` imports nothing from `smc` (it runs inside `smc/__init__`).

### 22.5 Not here

- A refusal that names a plate turned 180° in its holder: #414.
- A stand-local plate file, a CLI to list plates, a page view of a plate's
  provenance.
- Changing `SCALE_TOLERANCE`: the guard is right; the definition was wrong.

### 22.6 Not verified (for the owner)

- `plate-walls` at the Ti2-E with `plate=greiner-24-well`, the plate the
  right way in its holder (A1 at the back left, inferred from §22.1): the
  columns run towards +X, the residual, and `goto-well` to a fourth well
  within 100 µm of its centre (§17.7).
- The maker's datasheet: the Greiner reference, read from the plate; its
  pitch against 19.45 mm. A different pitch is a new name (D5).

## 23. A plan's calibration from another run document (#383)

The owner registers the plate with the 4× and scans with the 40×. `scan-plan`
takes its camera matrix from the run document's `camera-calibration` when it
is of the plan's objective (§7.3), and `plate-walls` read the 4×'s from the
same slot. A run document holds one record per plugin (§1.7), so a 40×
calibration run into it replaces the 4×'s: `plate-walls` becomes stale, and
`plate` with it (`plate-walls read its inputs from an earlier run`). Without
it, `scan-plan` sets the 4×'s aside (`camera calibration not used: it is of
<4×>, the plan is for <40×>`) and plans with the profile's size, **rotation 0
and no mirror assumed**. `route` takes the cells' stage positions from the
plan's matrix (§11); the Ti2-E's camera is turned about 177° (session 3,
#405), so a cell at `(dx, dy)` px from a field's centre is routed to about
`(−dx, −dy)`: up to about 270 µm off at the 40×.

**Decision**: `scan-plan` gains a parameter `calibration`, a run document of
its own holding a `camera-calibration` made with the plan's objective in
place, read by the rule `objective-offsets` reads its targets' with
(`calibration_from`, §20.3). The operator keeps one document per objective
(§20, step 1), and `run.json` keeps the registration's.

Set aside:

- **A slot with one record per objective.** The run document's one record
  per plugin (§1.7) is what `provider`, `is_stale`, `unusable`, the runner's
  reads and the page's checklist rest on; a slot keyed by objective changes
  all of them for one slot. It would need an ADR.
- **Staleness that ignores a calibration of another objective.** The runner
  would have to know which objective each reader used, and the slot would
  still hold one calibration: the page names a wall's sides with the
  document's calibration (`PlatePage`, §19), which would then be the
  40×'s for walls the 4× imaged (FM-189).

**Not here**: the plate page (the parameter shows under *Advanced*, as
`camera-calibration`'s `from_run_doc` does; a picker of documents is not
added); `plate-walls` or `goto-well` reading a calibration from another
document; staleness across documents: a `camera-calibration` run again into
the document a plan read does not make the plan stale, as for
`objective-offsets` (§20). The plan records when the calibration was
measured.

### 23.1 What was measured (2026-11-10, planning #383)

On main at `caaa60e` (pymmcore-plus 0.18.1, useq-schema 0.9.2, Python
3.13.0), with a prototype in the design session's scratchpad that replaced
`_camera_basis` by one reading `calibration_from` first:

- `profiles/demo-sample.toml` with `[sample]` as §20.1 (camera 30° and
  mirrored, plate 1.2°), the stage's `Velocity` at 100 000: `camera-calibration`
  under 20X into `cal-20x.json` (0.49950 µm per pixel, 29.967°, mirrored),
  under 40X into `cal-40x.json` (0.24975, 29.967°, mirrored), then under 10X
  (in place at open, 0.99933) and `plate-walls` (96-well, A1, H12, A12, 300 µm
  off) into `run.json`: 1.9 s in all.
- `scan-plan` (`objective` 40X, not turned in; `wells=A1`, 2 × 2) with the
  40X document: `done`, its matrix the 40X calibration's
  (`((−0.21636, 0.12475), (−0.12475, −0.21636))`), `matrix_source`
  `camera-calibration`, `assumed` only the frame's line (the demo-sample
  profile has no `[objectives]`). The same in a dry run (a dry run may read
  a real result, `RunDocument.unusable`). With the 20X document: refused,
  naming both objectives.
- After both plans, `RunDocument.unusable("plate", ...)` is `None`: the
  registration is untouched.
- The runner records every slot of `reads_optional` read at the start
  (`runner.py`, `_read_of`), so a plan with `calibration` still records
  `camera-calibration` of `run.json` as read. That is harmless: a new
  `camera-calibration` in `run.json` makes `plate-walls`, and so the plan,
  stale anyway.
- `calibration_from`'s time is the record's `finished_utc` to the second
  (`2026-11-10T19:50:30+00:00`).

### 23.2 The parameter — `scan_plan/plugin.py`

```python
class ScanPlanParams(PluginParams):  # gains
    calibration: Path | None = Field(
        None,
        description=(
            "A run document holding a camera-calibration made with the plan's "
            "objective in place, for a plate registered with another objective "
            "(relative to the working directory, as from_run_doc). Its matrix "
            "is used, rotation and mirror included."
        ),
    )
```

A second model validator: `pixel_size_um` and `calibration` both given is a
`ValueError`, `give pixel_size_um or calibration, not both`. The field comes
after `pixel_size_um`.

### 23.3 The matrix, in this order

1. `pixel_size_um` given: unchanged.
2. **`calibration` given** (new): `calibration_from(scan-plan, path,
   profile=microscope.profile.microscope.name, dry_run=ctx.dry_run)`, its
   refusals as they are. Then, `where = path.as_posix()` (FM-24, never
   resolved: FM-50), each a `PluginRunError` of `scan-plan` raised outside
   any handler (FM-98):
   - its `objective` is not the plan's: `the calibration in <where> is of
     <was>, the plan is for <now>: give calibration a run document whose
     camera-calibration was made with <now> in place` (`an unknown
     objective` for `None`, on either side, as `_why_not_used`);
   - its `image_shape_px` is not the camera's: `the calibration in <where>
     is of a frame of <its shape>, the camera gives <shape> (binning or the
     region changed): run camera-calibration into it again with this camera
     setting`.

   Otherwise its matrix and size, `matrix_source="camera-calibration"`, and
   in `assumed` only `_gap_line`'s line when there is one, as for (3). The
   document's own `camera-calibration` is not read (`upstream_or_none` is
   not called): the parameter wins, even over one of the same objective.
   The plugin logs at INFO `camera calibration of <objective> from <where>,
   measured <when>`.
3. The document's `camera-calibration` of the plan's objective and frame:
   unchanged.
4. The profile's size: unchanged, except the line of a document's
   calibration set aside because its objective differs (its own unknown
   included), when the plan's objective is not `None`, which gains a hint:
   `camera calibration not used: it is of <was>, the plan is for <now>;
   give calibration, a run document whose camera-calibration was made with
   <now> in place`. The frame-shape line, and a plan for an unknown
   objective (no turret), are unchanged.

A helper `_calibration_given(name, path, ctx, profile, objective, shape) ->
tuple[_Basis, str, str]` (the basis, `where`, `when`) holds (2); `_Basis`
does not change.

### 23.4 The result — `slots/scan_plan.py`

`ScanPlanResult` gains, after `objective_shift_um`:

```python
calibration_from: str | None = None
calibration_measured: str | None = None
```

`calibration_from` is the document the matrix came from, as typed
(`as_posix()`), and `calibration_measured` when it was measured
(`calibration_from`'s second value); both `None` when the matrix is not from
another document, and in every document written before #383. The docstring
says so.

### 23.5 The scan's advice — `scan/plugin.py`

When the camera's size is more than 10 % from a `camera-calibration` plan's,
the refusal's advice (§8, refined while planning #213) names the document
when the plan read one: `run camera-calibration into <calibration_from>,
then scan-plan, again with the stand as it is now`. Without it the text is
unchanged. The advice that sent the operator to `run.json` is the one that
makes the plate stale.

### 23.6 Docs — `docs/plugins/scan-plan.md`

The list of where the matrix comes from gains the parameter as its second
item, with the new hint on the line of item 3; a short example *Registered
at one objective, scanned at another*: the 40× calibrated into a document of
its own (`smc objective set ... --confirm`, `smc run camera-calibration
--run-doc cal-40x.json`), then `smc run scan-plan --run-doc run.json --param
objective=... --param calibration=cal-40x.json`. The parameter's row in the
parameters table.

### 23.7 Tests

- `tests/test_scan_plan_calibration_demo.py` (new; `pytest.mark.demo`): a
  module fixture as §23.1 (the profile and the three documents through
  `run_plugin`, FM-124; `skip` without the demo adapters); each test copies
  `run.json` into its `tmp_path` and passes the calibration documents by
  path.
  - `test_a_plate_registered_at_one_objective_is_planned_with_another_objectives_calibration`,
    parametrized over a real and a dry run: the plan for 40X with
    `cal-40x.json` is `done`; its `matrix_um_per_px` and `pixel_size_um`
    equal the 40X record's (read from `cal-40x.json`); the matrix is not
    `pixel_matrix(pixel_size_um)` and its determinant is negative (turned
    and mirrored: FM-203, FM-73); `matrix_source == "camera-calibration"`;
    `calibration_from` is the path as passed, `as_posix()`;
    `calibration_measured` is the 40X record's `finished_utc` to the second;
    no line of `assumed` holds `rotation 0`; `unusable("plate", ...)` is
    `None` before and after, and `unusable("scan-plan", ...)` after.
  - `test_a_calibration_of_a_third_objective_is_refused_naming_both`: the
    20X document for a 40X plan; the exact text of §23.3, the stage
    `failed`, `__context__` and `__cause__` `None` (FM-98).
- `tests/test_scan_plan_demo.py` gains (its `_seed` and `_write_calibration`
  write a calibration into any document):
  - `test_a_calibration_document_wins_over_the_documents_own` (the same
    objective in both, 0.4 µm in `run.json`, 0.2 µm and another rotation in
    the other: the plan's is the other's);
  - `test_a_calibration_document_of_another_frame_is_refused`;
  - `test_a_calibration_document_without_a_calibration_is_refused_with_its_path`
    (a document holding only a plate);
  - `test_a_dry_run_calibration_document_is_refused_for_a_real_plan`;
  - `test_pixel_size_and_calibration_together_are_refused` (the params
    model);
  - the `another-objective` and `unknown-objective` cases of
    `test_a_calibration_of_another_objective_or_frame_is_ignored_and_says_why`
    gain the hint of §23.3 (4); `transposed-frame` keeps its text.
- `tests/test_scan_demo.py` gains
  `test_a_plan_from_a_calibration_document_names_it_when_the_size_changed`:
  as `test_a_calibrated_plan_is_compared_within_ten_percent`, the
  `scan-plan` record's result rewritten with `calibration_from` set
  (`write_stage` of `StageRecord.model_validate({...})`, §20.1's pattern),
  the advice of §23.5 exact.
- `tests/unit/test_slots.py`: a `ScanPlanResult` dump without the two fields
  loads with `None`.

**Failure modes**: FM-24, FM-50, FM-73, FM-98, FM-124, FM-125, FM-189,
FM-203, and a new entry for the class this section closes: *a per-objective
value kept in a slot that holds one record per document* (the develop
session gives it the next free id).

### 23.8 Not verified (for the owner)

- At the Ti2-E (session 4): a plate registered with `plate-walls` at the 4×
  in `run.json`, a plan for the 40× with `calibration=cal40x\run.json`, a
  scan, cells, and a route whose positions land on cells at the 40×
  (session 3's three calibrations agree on 177.44°, #405, so the matrix
  differs from the 4×'s by its size only).

## 24. The plate's orientation in its holder (#434, #422)

A plate whose wells form a uniform grid lands on itself when it is turned 180°:
the well positions stay and only the names swap (row `r` becomes `R-1-r`, column
`c` becomes `C-1-c`; B3 becomes C4 on a 24-well). The samples follow the names
printed on the plate, so a turned plate that the software does not know about is
imaged at C4 under the name B3. `calibrate` sees the turn when the operator names
wells from the plate, and refuses it as a misnamed well (#414); `plate-finding`
cannot see it at all, and fits a turned plate at 0° with every name swapped and
no word. Only the operator knows which way the plate lies, so **the operator
declares it**: the orientation is how the plate was put down this time, not a
property of the stand (#414's option 2, a stand orientation in the profile, was
dropped for that reason).

This section is the layer's half (#434): the slot keeps the orientation, the
tools that fit a plate take it as a parameter and check or apply it, a pure tool
renames a registered plate without measuring it again, and one rule of the run
document lets that tool read the slot it provides. Every tool that reads `plate`
then names the wells from it with no change of its own. The page's half (the
choice, the map's back and front, the A1 corner, the switch after a
registration) is m5 §16 (#422), against the interface fixed in §24.7.
**Merging this section decides it.**

### 24.1 What was measured (2026-11-11, planning #422)

On main at `fcda44b` (useq-schema 0.9.2, pydantic 2.13, Python 3.13), with
prototypes in the design session's scratchpad:

- **A turn is always a renaming.** For each of the ten registered plates
  (`useq`'s nine and `greiner-24-well`), a plan at A1 (1234, -567) µm turned
  13°, and the same plan turned 180° about its grid's centre (A1 moved to the
  old centre of the last well, rotation + 180°): every well `(r, c)` of one lies
  on well `(R-1-r, C-1-c)` of the other, worst 4.0e-11 µm. A `useq.WellPlate`
  is a uniform grid whatever its pitches and its well shape, so #422's item 7
  ("plates with no 180° symmetry") has no case among the registered plates.
- **Session 3's hand centres** (#414), B3 (10 003, -10 051), B5 (-28 982,
  -9 919), C3 (10 031, 9 375) µm, on `greiner-24-well`: refused by `calibrate`
  at the default ±10° (`the fit turns the plate by 179.8°, beyond ±10°`); with
  the bound lifted, rotation **179.789°**, residual **44.53 µm**, scale error
  +0.07 %, A1 at (48 788, -29 656). The same result turned 180° about the
  grid's centre: rotation -0.211°, refs renamed C4, C2, B4, residual 44.53 µm
  (unchanged), and its C4 lies on the first result's B3 (3.6e-11 µm). Turned
  twice: A1 back to 6.9e-11 µm, rotation to 3e-14°.
- **`wall_position` turns a side with the plate.** On that 179.8° result,
  `wall_position(result, "B3", "+X")` lies at (-7 800, +29) µm from B3's
  centre: on a turned plate `goto-well side=+X` goes to the stage's **-X**
  wall, whereas a side is a stage direction (§19). `centre_from_walls` reads
  stage coordinates and is right on either orientation.
- **Text parameters.** `smc run ... --param turn_deg=180` against a field
  `Literal[0, 180]` is refused (`Input should be 0 or 180`: pydantic's lax mode
  does not turn the text "180" into an int literal); a string `Literal` is
  accepted, as `goto-well`'s `side` is.
- **The run document.** `RunDocument.provider(slot)` is the latest start among
  the records that provide `slot`; a record that read `plate` and provides
  `plate` is then its own provider, differs from the `ReadRecord` it holds, and
  `is_stale` says so forever (reproduced on a synthetic document). The
  registry's check 5 (§1.5) refuses such a plugin today.
- **Who reads a plate's rotation** (every use in `src/`, read for this
  section): `scan-plan` (`to_plan`, `well_geometry`; its in-well grid is
  stage-aligned at 0, 30 and 180°, measured), `route` (`abs(cos)`, `abs(sin)`
  for a square well's box), `density` and `report` (`well_geometry`, a full
  turn), `objectives.plate_for_objective` (a translation), `nearest_well`,
  the page's map (`WellView.rotation_deg`). Wells are selected and ordered by
  their row and column in `useq`'s names (`parse_wells`, `order_wells`), never
  by sorting positions. Only `calibrate`'s bound, the seed's 0°,
  `plate-finding`'s ±4° search, `wall_position` and the page's estimate assume
  a plate that is not turned.

### 24.2 Decisions

**D1. Two values, in the stage's terms.** `PlateOrientation =
Literal["not-turned", "turned-180"]`. `not-turned` is `useq`'s layout on the
stage: A1 at the -X +Y corner, columns towards +X, rows towards -Y (§2.1).
`turned-180` is that plate turned 180°: A1 at the +X -Y corner. The operator's
words ("A1 at the back left") come from the stand's directions on the page (m5
§16) and are never stored: the slot stays the same arithmetic on every stand.
Text values, not `0`/`180`, because a number literal cannot be given on the
command line (§24.1).

**D2. The slot keeps it.** `PlateResult.orientation: PlateOrientation =
"not-turned"`, after `objective`. A run document written before it reads
`not-turned`, which is what every earlier fit was checked against (`calibrate`
refused anything beyond ±45°). A model validator refuses a result whose rotation
is more than 90° from its orientation (`wrap_deg(rotation_deg -
ORIENTATION_DEG[orientation])`), so the two fields never contradict each other.
It is not in the profile.

**D3. The tools that fit take it; `calibrate` checks it.** `plate-registration`,
`plate-walls` and `plate-finding` gain `orientation: PlateOrientation =
"not-turned"`. `calibrate` takes `orientation` and compares the fitted rotation
with it: `delta = wrap_deg(rotation_deg - ORIENTATION_DEG[orientation])`.
Within ±`max_rotation_deg`, the result carries the orientation. Within
±`max_rotation_deg` of the *other* orientation, it is refused with §24.4 (1):
the plate lies the other way, **or two wells are swapped** (two references
exchanged fit at 180° exactly, so the message names both). Anything else keeps
today's misnamed-well refusal, with `delta` in it. `max_rotation_deg` keeps its
meaning (a tilt in the holder), its default (10°) and its cap (45°).

**D4. A one-well seed takes its rotation from the declaration.** One reference
sets A1 with `rotation_deg = ORIENTATION_DEG[orientation]`: A1 = the well's
position minus the nominal offset turned by that angle. Its `assumed` line is
§24.4 (3): the rotation came from the declared orientation, not from a
measurement.

**D5. `plate-finding` cannot see it, and says so.** It fits as it does today
(±4° about `not-turned`) and, when the declaration is `turned-180`, turns its
result (D6). Its `assumed` always holds §24.4 (4), on either orientation:
until now the survey assumed `not-turned` silently.

**D6. The turn is a renaming, done in one place.** `PlateResult.turned()`: A1
moves to the old centre of the last well (row `R-1`, column `C-1`, through
`well_geometry`); `rotation_deg` becomes `wrap_deg(rotation_deg + 180)`;
`orientation` becomes the other one; every well name the result holds goes
through `turned_well` (`refs[].well`, `walls.wells[].well`); `method`,
`residual_um`, `scale_error`, `n_refs`, `fit`, `objective` and the other fields
of `walls` are kept; `assumed` keeps its lines and gains §24.4 (5). Positions
are not recomputed from anything measured: nothing is measured again.
`PlateResult.with_orientation(o)` returns the result itself when it already
has `o`, and `turned()` otherwise. It is **absolute**: asking for the fit's own
orientation gives the fit's numbers back (§24.1: 6.9e-11 µm).

**D7. A pure tool turns a registered plate: `plate-orientation`.**
`requires = ()`, `reads = ("plate",)`, `provides = "plate"`, one required
parameter `orientation`. It reads the latest *other* provider of `plate` (D8)
and returns `with_orientation(params.orientation)`. It is the CLI's way to say
"the plate lies the other way" after a fit without measuring again
(`smc run plate-orientation --param orientation=turned-180`), and the page's
switch runs it (m5 §16; ADR-0006: nothing exists only in the UI). The tools
after it read its result like any `plate`; it makes them stale like any new
`plate`, which is right, since their well names changed. A fit run again later
is the newer provider and the turn is set aside with no extra rule.

**D8. A read never resolves to the reader's own record.** One rule of the run
document, so that D7's tool is not stale by construction:

- `RunDocument.provider(slot, *, excluding: str | None = None)`: the latest
  start among the records that provide `slot`, the record named `excluding` left
  out.
- `is_stale(plugin)` (and `_stale`) compares each slot that `plugin` read with
  `provider(slot, excluding=plugin)`.
- `unusable(slot, *, profile, dry_run, reader: str | None = None)` judges
  `provider(slot, excluding=reader)`.
- The runner's `check_ready`, `_reads_of` and `_read_of`, `RunContext`'s
  `_result_of`, the CLI's `_outdated` and the page's readiness check of a tool's
  `reads` pass the reading plugin's name.
- The registry's check 5 (§1.5) allows `provides` in `reads`; it still refuses it
  in `reads_optional` (an optional read of one's own slot means nothing).

For every plugin that does not read its own slot nothing changes: its record
never provides a slot it reads, so leaving it out leaves the same provider. Every
other reader of `plate` (a consumer, the page's map, `unusable` with no reader)
still sees `plate-orientation` when it is the latest. This is a rule of §1.7, not
an architecture change: no slot, model or file format changes. A record whose
reads are judged without itself cannot be its own input, so `_stale`'s recursion
keeps its `visited` guard and gains no cycle.

**D9. A wall's side stays a stage direction.** `wall_position` turns the
half-size offset by the plate's rotation **from its orientation**,
`wrap_deg(rotation_deg - ORIENTATION_DEG[orientation])`, not by `rotation_deg`:
`+X` is towards the stage's +X on either orientation (FM-189). The texts that
say "`+Y` is towards row A" (`goto_well.py`, `plate_registration/plugin.py`,
`algorithm.py`, `docs/plugins/plate-registration.md`) say "towards row A on a
plate that is not turned".

**D10. What does not change.** `goto-well`, `scan-plan`, `route`, `density`,
`report`, `nis-export`, `objective-offsets` and `objectives.py` read names and
positions through `to_plan` and `well_geometry` (§24.1), so a plate declared
`turned-180` sends `goto-well well=B3` to the printed B3 with no change to them.
`PlateResult.rotation_deg` keeps its bounds ([-180, 180]).

**D11. Not here.** A stand whose stage axes are mirrored as seen from above (no
turn maps `useq`'s layout onto it; none is known); turns of 90° (a plate does not
fit its holder that way); `[sample] rotation_deg`'s ±45° bound (the demo-sample
stand draws a plate that is not turned; the tests declare the orientation, which
is all `plate-finding` can be told); a warning when a declaration disagrees with
a previous run document.
*Superseded by §35 (#1037) on the mirrored stand: the Zeiss is one, and the layout is
derived from `[holder] back` and `right`.*

### 24.3 The interface

```python
#: smc/plugins/geometry.py
def wrap_deg(angle_deg: float) -> float:
    """``angle_deg`` brought into (-180, 180]."""
```

```python
#: smc/plugins/slots/plate.py
PlateOrientation = Literal["not-turned", "turned-180"]
ORIENTATION_DEG: Mapping[str, float] = {"not-turned": 0.0, "turned-180": 180.0}


def turned_well(plate: str, well: str) -> str:
    """The name of the well at ``well``'s place once the plate is turned 180°."""
```

```python
class PlateResult(PluginResult):  # gains, after `objective`
    orientation: PlateOrientation = "not-turned"

    def turned(self) -> PlateResult: ...
    def with_orientation(self, orientation: PlateOrientation) -> PlateResult: ...
```

`turned_well` normalises its input (`normalise_well`), finds the row and column
in `useq`'s names (never by parsing letters, §3.2) and raises `ValueError` for a
well that is not on the plate: `turned_well("24-well", "b3") == "C4"`,
`turned_well("96-well", "A1") == "H12"`, `turned_well("1536-well", "A1") ==
"AF48"` (measured).

```python
#: smc/plugins/plate_registration/algorithm.py
def calibrate(
    plate: str,
    refs: Sequence[WellRef],
    *,
    max_rotation_deg: float = MAX_ROTATION_DEG,
    orientation: PlateOrientation = "not-turned",
) -> PlateResult: ...
```

```python
class PlateRegistrationParams(PluginParams):  # gains
    orientation: PlateOrientation = Field(
        "not-turned",
        description=(
            "Which way the plate lies in its holder: not-turned (A1 at the "
            "stage's -X +Y corner) or turned-180 (A1 at the +X -Y corner)."
        ),
    )
```

`PlateWallsParams` and `PlateFindingParams` gain the same field with the same
text; `plate-walls` passes it to `calibrate`, `plate-finding` to
`with_orientation` on its result (D5).

```python
#: smc/plugins/plate_orientation.py (new), entry point `plate-orientation`
class PlateOrientationParams(PluginParams):
    orientation: PlateOrientation = Field(
        description=(
            "Which way the plate lies: not-turned or turned-180. The latest "
            "plate fit is renamed to it; nothing is measured again."
        )
    )
```

```python
class PlateOrientationPlugin:
    name = "plate-orientation"
    summary = "Say which way the registered plate lies; renames its wells."
    requires: tuple[type, ...] = ()
    reads = ("plate",)
    reads_optional: tuple[str, ...] = ()
    provides = "plate"
    Params = PlateOrientationParams
    Result = PlateResult
```

`run` is `ctx.upstream("plate", PlateResult).with_orientation(params.orientation)`
and nothing else: it touches no device and writes no file.

```python
#: smc/run/document.py
class RunDocument:  # changes
    def provider(
        self, slot: str, *, excluding: str | None = None
    ) -> StageRecord | None: ...
    def unusable(
        self,
        slot: str,
        *,
        profile: str,
        dry_run: bool,
        reader: str | None = None,
    ) -> str | None: ...
```

### 24.4 The texts

1. `calibrate`, the other orientation:
   `f"the fit turns the plate by {rotation_deg:.1f}°: it lies turned 180° from
   the declared orientation ({orientation}), or two reference wells are swapped;
   if A1 is at the other corner, declare orientation={other}, else check the
   well names"`.
2. `calibrate`, any other rotation: today's text with `delta` in place of
   `rotation_deg`, and ` from turned-180` after the angle when the declaration is
   `turned-180`: `f"the fit turns the plate by {delta:.1f}°{suffix}, beyond
   ±{max_rotation_deg:g}°: a reference well is misidentified (two references
   the same distance apart fit either way)"`. On `not-turned` it is today's text
   to the character.
3. The seed's `assumed`: `f"one reference well ({name}): rotation {deg:g}°
   assumed from the declared orientation ({orientation}), not measured"`. On
   `not-turned` it still holds `rotation 0° assumed`.
4. `plate-finding`'s `assumed`: `f"orientation {orientation} given by the
   operator: a plate turned 180° lands on itself, so the survey cannot see it"`.
5. A turn's `assumed`: `f"turned 180° to {new} after the fit: every well renamed
   (row r to R-1-r, column c to C-1-c), nothing measured again; a well named in
   a line above is the fit's name"`.

### 24.5 Docs

`docs/plugins/plate-orientation.md` (new; the docs index and the tool table
list it): what it does, when to run it (the cross on the page or a well's
printed label says the plate lies the other way), what it never does (measure),
the CLI line, and that the tools after it are then stale. `plate-registration.md`,
`plate-walls.md` and `plate-finding.md`: the parameter in their tables, the
refusal (1) in place of #414's, and the A1 corner of each value. The "`+Y` is
towards row A" lines say "on a plate that is not turned" (D9).

### 24.6 Tests

FM-73: the tests use a plate whose grid is not square (24-well, 4 × 6, and
96-well) and positions that differ in X and Y, so that a swap of rows and
columns, or a mirror in place of a turn, fails. Values are synthetic from
`useq.WellPlatePlan(..., rotation=180.0 + tilt)` unless they are session 3's.

- `tests/unit/test_plate_orientation.py` (new):
  `test_turned_well_swaps_row_and_column_on_every_registered_plate`
  (every well of every registered plate, against the indices),
  `test_a_turn_keeps_every_well_position_on_every_registered_plate` (≤ 1e-6 µm),
  `test_turning_twice_gives_the_fit_back`,
  `test_a_turn_renames_refs_and_wall_wells_and_keeps_the_residual`,
  `test_with_orientation_of_the_same_orientation_is_the_result_itself`,
  `test_a_result_whose_rotation_contradicts_its_orientation_is_refused`,
  `test_a_document_without_an_orientation_reads_not_turned`,
  `test_wrap_deg_is_in_minus_180_exclusive_to_180_inclusive` (180, -180, 540,
  -180.2, 359.8).
- `tests/unit/test_plate_registration.py` gains:
  `test_session_3_centres_register_when_declared_turned` (§24.1's values,
  rotation within 0.5° of 179.79, residual < 100 µm, `orientation ==
  "turned-180"`),
  `test_session_3_centres_declared_not_turned_are_refused_as_turned` (text (1)),
  `test_a_turned_fit_beyond_the_tilt_bound_keeps_the_misnamed_well_refusal`
  (text (2) with the suffix),
  `test_two_swapped_references_are_refused_with_the_turned_text`,
  `test_a_seed_on_a_turned_plate_places_a1_at_the_far_corner` (text (3)),
  `test_wall_position_plus_x_is_the_stage_plus_x_on_a_turned_plate` (and the
  three other sides, on both orientations).
- `tests/unit/test_run_document.py` gains:
  `test_a_stage_that_reads_its_own_slot_is_judged_on_the_other_provider`,
  `test_a_transform_after_a_fit_is_not_stale_and_its_readers_are`,
  `test_a_fit_run_again_after_the_transform_is_the_provider`,
  `test_a_failed_fit_after_the_transform_leaves_the_slot_unusable`,
  `test_excluding_a_plugin_that_does_not_provide_the_slot_changes_nothing`.
- `tests/unit/test_plugin_registry.py` gains
  `test_a_plugin_may_read_the_slot_it_provides_but_not_optionally`.
- `tests/test_plate_orientation_demo.py` (new; `demo_microscope`):
  `test_plate_orientation_renames_the_registered_plate_through_the_runner`
  (`plate-registration` with refs from a turned 24-well plan declared
  `not-turned` is refused; declared `turned-180` it is `done`; then
  `plate-orientation` to `not-turned` and back: each `done`, `unusable("plate",
  ...)` `None` after each, positions kept, names swapped),
  `test_goto_well_on_a_turned_plate_reaches_the_printed_b3` (the stage at the
  turned plan's B3 within 1 µm, and not at the not-turned plan's B3),
  `test_goto_well_side_plus_x_moves_towards_plus_x_on_a_turned_plate`,
  `test_scan_plan_after_a_turn_is_stale_and_plans_the_turned_names`.
- `tests/test_plate_finding_demo.py` gains
  `test_plate_finding_names_wells_from_the_declared_orientation`
  (the module's `_on_demo` with the `PlateSample` of
  `test_the_survey_fills_the_plate_slot_on_the_demo`, run once per
  orientation: the `turned-180` result's A1 lies on the `not-turned` result's
  last well within 1 µm, and `assumed` holds text (4) on both).

**Failure modes**: FM-73 (symmetric data), FM-189 (a side named in one frame
and applied in another, D9), FM-217 (an estimate drawn like a measurement: an
orientation that was given is said to be given), FM-165 (the label belongs to the
result, whichever branch), FM-111 (a read recorded against the provider it
used), and a new entry named by its text for the develop session to number: *a
read that resolves to the reader's own record* (a tool that reads the slot it
provides is stale forever, or reads its own previous output, unless the read
leaves its own record out).

### 24.7 For the page (#422, m5 §16)

- The page fills `orientation` itself: `PAGE_PARAMS` gains it for
  `plate-registration`, `plate-walls`, `plate-finding` and `plate-orientation`.
- The switch after a registration is `plate-orientation` through `run`, the
  path of every tool.
- Captures and a selection are names: `turned_well` renames them.
- The estimate (m5 §15 D2) uses `ORIENTATION_DEG` about the holder's centre.

### 24.8 Not verified (for the owner)

- At the Ti2-E: the Greiner plate turned, declared `turned-180`, registered
  from three wells named from the plate, and `goto-well` to a named well checked
  by eye against the printed label; then the same with the plate not turned.
- That the plate holder takes the plate either way round (#414 option 1 was
  inferred, not tried).

## 25. A run's frames for whoever runs it (#447)

Asked by #431 ("the run: progress, STOP, the frames arriving"), left out of m5
§17.4.4. During a scan started from the plate page, the page's image shows the
fields as the scan takes them. Until now a plugin handed its runner nothing but
`Progress` (§1.4), so the frames reached only the disk. This section adds one
optional `RunContext` method and one optional `run_plugin` argument (additive,
§0), the scan's call, and what the page does with it (m5 §17.4.4).

### 25.1 What was measured (2026-11-11, planning #447)

On `demo-sample` (macOS, py3.13, pymmcore-plus 0.18.1, numpy 2.5.3), the chain
of `ui_snap`'s `CHAIN` (two-corner registration, `wells=B2,B11`,
`coverage=0.4`), `scan` through `run_plugin`:

- **The scan**: 72 frames of 512 x 512 `uint16` in 17.53, 17.63, 17.69 and
  17.70 s over four runs (about 245 ms a field; the spread is 0.5 %).
- **The channel prototyped** (a one-slot holder whose `put` the scan called
  after each written frame, and a thread standing for the page that took the
  holder's frame every 100 ms, copied it, read its minimum and maximum and ran
  `display_image`): 17.68 and 17.63 s, against 17.70 and 17.71 s without it in
  the same session. 72 frames handed, 47 and 46 drawn: fields that come faster
  than the page's 100 ms are replaced before they are drawn, by design.
- **What a frame costs** on this machine: the holder's `put` 0.1 µs; a copy
  0.05 ms at 1412 x 1412 and 0.11 ms at 2048 x 2048; its minimum and maximum
  0.07 and 0.16 ms. The stand PC is slower; the order of magnitude is what
  counts against a field of hundreds of milliseconds.
- **`Camera.snap()` on the MM backend** returns an array that owns its buffer
  (`owndata`, no `base`), and a second snap does not change the first: what
  the scan holds is its own, so handing it over needs no copy.
- **The alternative, the page reading the scan folder's newest TIFF**: finding
  the newest of 3,456 files (a 96-well plate of 36 fields) took 14.0 ms per
  look (median of 10, `rglob` and `stat`), on a Mac's SSD, and grows with the
  plate; reading a 512 x 512 TIFF 0.4 ms more. Ten looks a second on the
  server's loop, and a page that must know the scan's folder layout and its
  token, for one plugin. **Not chosen.**

### 25.2 Decisions

- **D1 A callback, as `progress` is.** `run_plugin(..., on_frame=)` and
  `RunContext.show_frame(image, *, xy_um=None, label="")`. With no `on_frame`
  (`smc run`, a test, a script), `show_frame` returns before it builds anything:
  the scan pays one attribute read per field.
- **D2 Handed over, never copied by the layer.** `show_frame` passes the
  plugin's array itself. The plugin hands over an array it no longer writes to
  (the scan's `pixels` is never written after the snap); whoever keeps it
  copies it when, and only if, it shows it.
- **D3 Never validated, never fatal.** A callback that raises an `Exception` is
  logged once at WARNING, by its text (FM-98), and not called again in that
  run; the run goes on. `KeyboardInterrupt` passes (FM-71). A frame of a shape
  or dtype the page cannot show is the page's to drop (§25.5).
- **D4 The newest wins.** The page keeps one frame: the latest handed. A field
  the page has not drawn when the next one arrives is never drawn. The run's
  last frame is always kept.
- **D5 Only the frames the plugin records.** The scan shows the frame it has
  just written, after the write, never a cell-focus sweep's planes (§21.4) nor
  a failed field's; a dry run takes no frame and shows none.
- **D6 Only the scan, here.** `plate-walls`, `plate-finding`,
  `camera-calibration` and `cell-focus` take frames too and may call
  `show_frame` later, each in an issue of its own; nothing here changes them.
- **D7 The page's cross is unchanged.** The tick already draws it from the
  stand's position once a second during a run (m5 §15 D1); the frame tick
  moves it only during Live, as before.

### 25.3 The interface — `smc/plugins/api.py`, `smc/plugins/runner.py`

```python
@dataclass(frozen=True, slots=True)
class ShownFrame:
    """A frame a plugin has taken, handed to whoever runs it (m3 §25)."""

    plugin: str
    image: npt.NDArray[Any]
    xy_um: tuple[float, float] | None
    label: str
    taken_utc: datetime
```

`ShownFrame` is exported from `smc.plugins.api` beside `Progress`.
`RunContext.__init__` gains the keyword `on_frame: Callable[[ShownFrame], None]
| None = None` (a default, so a test that builds a context is unchanged), and
`run_plugin` gains `on_frame: Callable[[ShownFrame], None] | None = None`, which
it passes to the context and nowhere else.

`show_frame(image, *, xy_um=None, label="")`:

1. No callback (never given, or dropped after a failure): return.
2. `ShownFrame(self.plugin, image, xy_um, label, datetime.now(timezone.utc))`,
   handed to the callback. Not validated: no shape, dtype or finiteness check,
   no `np.asarray`.
3. An `Exception` from the callback: the callback is dropped for the rest of
   the run and one WARNING is logged on the context's logger, `the frame
   callback failed (<Type>: <message>); frames are not shown any more in this
   run`, built from the text (FM-98). `KeyboardInterrupt` passes.

The context holds the callback and nothing else of its caller: the page passes
a bound method of a small holder (§25.5), never of `PlatePage`, which holds the
stand (FM-92).

### 25.4 The scan — `smc/plugins/scan/plugin.py`

In the per-field loop (§8), after `frames.append(_write_frame(...))` and before
`walked_ok += 1` and `ctx.progress(done, total, planned.name)`:

```python
ctx.show_frame(pixels, xy_um=(readback.x_um, readback.y_um), label=planned.name)
```

`pixels` is the snap's own array (the one written), the position is the
readback the frame's record holds (not the target), and the label is the
field's name. Nothing else in the scan changes: not its result, its checkpoint,
its order of reads, its error handling.

### 25.5 The page — `smc/ui/controller.py`, `smc/ui/frames.py`

- **`_LatestShown`** (new, private, in `controller.py`): `__slots__`, its own
  `threading.Lock`, one slot.
  - `put(shown: ShownFrame) -> None`, called on the worker by the plugin: a
    frame that is 2-D with an unsigned dtype of at most 2 bytes (the test of
    `_take_frame`) replaces the slot; any other is dropped, and the first one
    dropped since the last `clear()` is logged once at WARNING: `<plugin> handed
    a <dtype> frame of shape <shape>; the page shows 2-D uint8 or uint16
    frames`. Nothing else is logged, nothing copied (FM-62, FM-178).
  - `take() -> ShownFrame | None`: the slot's frame, and the slot emptied.
  - `clear() -> None`: the slot emptied and the warning re-armed.
- `PlatePage._setup` builds `self._shown = _LatestShown()`; `_run_plugin`
  passes `on_frame=self._shown.put` to `run_plugin`.
- **`PlatePage.frame()`**, under `_lock`: `shown = self._shown.take()`; when it
  is a frame, `self._frame` becomes the `Frame` of it, numbered after the
  current one; then `self._frame` is returned as before. The `Frame` of a
  `ShownFrame`: `image` a copy made read-only (`np.array`, then
  `flags.writeable = False`, as `_take_frame` keeps a snap); `bit_depth=0`
  (not read: `display_image` then stretches against the dtype's range for a flat
  frame, its documented fallback); `exposure_ms=None` (not read);
  `pixel_size_um=0.0` (unknown, the page's convention); `xy_um` and `taken_utc`
  from the `ShownFrame`; `summary` `<plugin> <label>: <h>x<w> <dtype>, min <a>,
  max <b>`, or `<plugin>: <h>x<w> …` when the label is empty. The copy is made
  on the first session's tick that finds the frame, never on the scan's thread,
  and only for the frames that are drawn; every other session reads the same
  `Frame` (FM-151).
- **The run's end**: `_work`'s `finally`, under `_lock` and before `_ended` is
  counted, turns a frame left in the slot into `self._frame` the same way, so
  the run's last frame is kept although no tab was open.
- **A new activity**: `_start_activity`, under `_lock`, where it empties the
  progress queue, calls `self._shown.clear()`, so a frame from a run can never
  replace a later snap's.
- `Frame.exposure_ms` becomes `float | None` (`None`: not read, a plugin's
  frame); its docstring says so, and that `bit_depth` is `0` when not read.
- `plate_page.py` is not changed: the frame tick draws `frame()` when its
  number changes (FM-145), whatever took it.

### 25.6 Tests

- `tests/unit/test_plugin_runner.py`: a stub `Showing` that calls
  `ctx.show_frame` three times;
  `test_a_shown_frame_reaches_the_callback_as_the_same_array` (the `ShownFrame`'s
  `image is` the stub's array, its plugin, position, label, and a UTC
  `taken_utc`), `test_show_frame_without_a_callback_does_nothing`,
  `test_a_failing_frame_callback_is_dropped_and_the_run_goes_on` (called once,
  the WARNING's exact text, the record `done`),
  `test_a_keyboard_interrupt_in_the_frame_callback_passes_through` (re-raised,
  the record `stopped`).
- `tests/test_scan_demo.py`: `test_every_written_frame_is_shown_once_with_its_readback_and_name`
  (`on_frame=seen.append`: one per frame of the result, in order, `label` the
  frame's name, `xy_um` its `x_um, y_um`, the pixels equal to its TIFF's),
  `test_a_dry_run_shows_no_frame`, `test_a_failed_field_shows_no_frame`.
- `tests/unit/test_plate_page_run_frames.py` (new; its own stub plugin, which
  hands frames and waits on an event between them):
  `test_a_runs_frame_becomes_the_pages_frame_with_the_next_number`,
  `test_the_newest_of_several_handed_frames_is_the_one_kept`,
  `test_the_runs_last_frame_is_kept_when_no_session_read_it`,
  `test_a_snap_after_a_run_is_not_replaced_by_the_runs_frame`,
  `test_the_kept_frame_is_a_read_only_copy` (the stub writes into its array
  after `frame()`: the `Frame` is unchanged),
  `test_a_frame_the_page_cannot_show_is_dropped_and_logged_once`,
  `test_the_frame_callback_is_not_a_method_of_the_page` (FM-92: what
  `run_plugin` receives as `on_frame` is bound to a `_LatestShown`).

### 25.7 The bound (#447's acceptance)

On `demo-sample` without `--dry-run`, the chain of §25.1, three runs each, in one
session: `scan` through `run_plugin` with no `on_frame`, and `scan` through
`PlatePage.run` with a thread that calls `frame()` and `display_image` every
100 ms. **The page's median duration is at most 2 % above the direct one's**
(the noise measured is 0.5 %); the thread draws at least 30 distinct frames per
run, and after the run the page's frame is the scan's last field's. The develop
session's Report gives the six durations and the counts.

### 25.8 Not verified (for the owner)

- The image following a scan at the Ti2-E (Prime 95B frames, the stand PC's
  speed, over RDP), and a scan's duration there with the page open.

## 26. The cells' plane in the route and the export (#392)

A scan with `cell_focus` (§21) takes each frame at the cells' plane with PFS
off. The frame's `z_um` is that plane, and its `pfs_offset` is the offset of
the lock the sweep was centred on, so it names the plane PFS held, `dz_um`
below or above the cells (§21.2 D1). `route` copies both into its stops
(§11) and `nis-export` writes `pfs_offset` with PFS enabled (§14):
NIS-Elements would engage PFS at that offset and image the plane PFS held,
not the cells'. The scan's `assumed` says so (§21.6); nothing acted on it.
This section makes a route from a cell-focused scan **carry an offset that
names the cells' plane, or no offset, and say why**. It extends §3.5, §11 and
§14 additively (one optional field of `RoutePosition`, one pure module, new
`assumed` lines) and changes no layer interface and not the scan. **Merging
this section decides it.**

### 26.1 What is known (2026-11-13, planning #392)

On `main` `1594a82`, Python 3.13, pydantic 2.13.5, in throwaway scripts that
are not committed:
- **The 40×'s factor is measured.** `profiles/nikon-ti2.toml` holds
  `"3-Plan Apo LmbdD0.25 40x" = 112.6` offset units per µm since session 3
  (#401): four points under lock, at offsets 0, 4048, 5388 and 6973, gave
  117.8, 116.1 and 112.6 per interval and 116.3 over the whole span, and the
  smallest is entered. It is positive: a larger offset gives a larger Z, and
  `z_away_from_sample` is `"decreasing"`, so a larger Z is toward the sample
  (m2 §12.12.1). The 10×'s is 5.9. The two blockers the issue names (the focus
  on the cells, PR #394, and the 40×'s factor) are therefore met.
- **The factor lives in the profile and nowhere else.** The `Autofocus`
  Protocol has no read of it: `focus_by_um` uses it and moves (m2 §3.5), and at
  the 40× it is refused above 0.44 µm unless forced (`max_autofocus_offset_jog
  = 50` units, the profile's own comment). Plugins already read the profile
  through the facade (`goto-well` its holder's centre, `cell_focus.loop` its Z
  jog limit), so `microscope.profile.autofocus.offset_per_um` and
  `microscope.profile.safety.autofocus_offset_soft_limits` are readable from
  `route` with no Protocol change.
- **On the demo** (`Profile.demo()`): no factor, no offset limits, and the
  objective in place is `Nikon 10X S Fluor`. `monkeypatch.setattr(microscope,
  "profile", copy)`, the copy holding a factor and limits (`model_copy`
  twice), is read back by the next call, so a plugin test can give the stand
  a factor.
- **The frame's numbers.** `ScanFrame.pfs_offset` is read before the
  switch-off (§21.6, step 2) and `FieldFocus.dz_um` is the frame's Z command
  minus the centre, 0.0 without a peak (§21.5).
- **Prototyped** (a `RoutePosition` with the new field, the rule of §26.3;
  `mypy --strict` clean, `ruff` clean apart from the missing docstrings): a
  lock at 5388 with `dz_um = -3.0` gives 5050 (5050.2), +2.7 gives 5692
  (5692.02), −2.95 gives 5056 (5055.83), and the factor −112.6 mirrors the
  first (5726). `round()` takes a tie to the even integer (5669.5 gives
  5670), so no test value sits on one. A stop without the field dumps the
  same JSON as today's `RoutePosition`, and today's model refuses a dump that
  has it (`ValidationError`, FM-107).
- **Not measured**: anything at the Ti2-E, and that NIS-Elements engages PFS
  at the plane that an offset names the way Micro-Manager's `PFSOffset` does
  (§14 shares the unit, 9370 in the sample, and its sample never had both
  flags set).

### 26.2 Decisions

**D1. The route derives the offset from the profile's factor** (option 1 of
the issue). A stop whose frame came from a cell-focused field gets
`pfs_offset = lock offset + dz_um × factor`, rounded to a whole unit, and
says it was derived (§26.3, §26.6). Where it cannot be derived (D3 to D5),
the stop has **no** `pfs_offset` and keeps `z_um`, which is already the
cells' plane (option 2's form, per stop), and `assumed` says why.
- *Why*: an offset names a plane relative to the plate's bottom, which PFS
  follows, so it carries the cells' height to a field that an absolute Z does
  not reach (the plate's tilt, and from well to well F11's 104 µm), and the
  export keeps PFS through the acquisition.
- Not chosen: *Z only for a cell-focused scan* (option 2 as the rule). One
  flag covers the whole list (§14): the export would lose PFS for every
  position, and the acquisition's focus drift with it, to correct a plane a
  few micrometres away.
- Not chosen: *the scan carries the focus into the offset* (option 3,
  §21.2 D1's later change). It needs `focus_by_um` under lock, which the
  profile's jog limit refuses above 0.44 µm at the 40×, and a settle window
  per well. A scan that did it would record the cells' own offset and no
  distance to convert, and nothing here prevents it: it is a later issue,
  measured against this one's cost.
- Not chosen: *the scan records the derived offset in its frame*. `pfs_offset`
  there is a reading (§3.4); a derived value belongs to the stage that needs
  it, and the factor stays out of the scan's record.

**D2. The conversion.** `offset = round(lock_offset + dz_um × offset_per_um)`,
the factor's sign included. It is rounded to a whole unit because the Ti2-E
holds whole units (7927.5 reads 7927, #207) and NIS's own offsets are whole:
at most half a unit, 0.005 µm at the 40×. The value is a `float` with an
integer value.

**D3. Only when there is a distance to convert.** The frame's `focus` is
`locked`, its `pfs_offset` is not `None`, and its `cell_focus` is set with
`dz_um != 0.0`. Every other frame is as the scan recorded it and needs no
factor: no step (a scan without the feature, a field that got none), no
autofocus (`off`, `none`: no offset), and a sweep with no peak or a peak on
the centre (`dz_um` is 0.0: the frame's Z is the lock's plane and its offset
names it). §11's rule of #232 is unchanged: both values come from one frame,
the nearest that is not `unlocked` (FM-154).

**D4. The factor is the scan's objective's.** `scan.objective`, looked up by
its exact label in `[autofocus.offset_per_um]`. A stop of another objective
(the route's `objective=`) has no frame to read (§11) and nothing to convert.
A scan that recorded no objective, or a profile with no entry for it, gives
no offset: a factor measured at one objective is never used for another
(FM-214).

**D5. Bounds, each ending in no offset, never a clamp** (FM-121). The factor
is finite and non-zero (the profile's own rule, repeated: the function does
not trust its caller). `dz_um` is finite and `|dz_um| <= MAX_RANGE_UM` (50 µm,
§21.3): the scan never sweeps wider, so a larger value is a record edited
behind the runner (FM-111). The derived offset lies inside `[safety]
autofocus_offset_soft_limits`, bounds included, when the profile has them.
smc's guards do not reach NIS-Elements, which engages PFS at the offset it is
given, so the offset is the one number that must stay inside the range the
layer itself would accept (m2 §12.10, not forceable).

**D6. The factor's error is stated, not hidden.** It is one number for a
factor that falls as the offset rises (§26.1: 117.8, 116.1, 112.6), and the
smallest is entered. Within the measured offsets (0 to 6973) the derived
distance undershoots by up to 4.4 %, which is 0.22 µm at the default ±5 µm
sweep; above them it may overshoot, by an amount nobody measured (the stand's
own 40× offset is 17794). Every derived stop says so (§26.6), and §26.9 lists
it.

**D7. `z_um` is never changed.** It is the readback at the cells' plane.

**D8. A stop whose frame found no peak says so.** Its frame lies at the
sweep's centre: Z and offset agree, and name the plane PFS held, not the
cells' (§21.3's `flat`, `at-edge` and `two-peaks`). `route`
counts those stops in `assumed` (§26.6): that the plane was not found is not
something a number can say.

**D9. One stop, one frame, as before.** Averaging `dz_um` over a well's
frames is not chosen: one sweep's peak is noisy, a flat one gives 0.0, and
the nearest-frame rule of §11 serves Z and offset together. Revisit it with
the stand's numbers.

**D10. `scripts/dev/select_fields.py` is not changed here.** It builds its
stops from a frame's own offset (#343's prototype), and its follow-up is #488,
which calls `stop_focus`.

### 26.3 The interface — `slots/route.py`, `route/focus.py` (new)

```python
class OffsetFromFocus(SlotValue):
    lock_offset: float
    dz_um: float
    offset_per_um: float
```

`lock_offset` is the offset the scan read locked at the frame's field, before
the focus step switched PFS off (the frame's `pfs_offset`); `dz_um` is the
frame's `cell_focus.dz_um`; `offset_per_um` is the profile's factor, sign
included. A validator refuses `offset_per_um == 0` (`ValueError`). Exported
from `slots/__init__.py`.

```python
class RoutePosition(SlotValue):  # gains, last
    offset_from_focus: OffsetFromFocus | None = None
```

For a stop that has one, `pfs_offset` is the offset of the cells' plane,
`round(lock_offset + dz_um × offset_per_um)`. A validator refuses
`offset_from_focus` with no `pfs_offset` (`ValueError` naming both); it does
not recompute the sum. A wrap serializer drops the key when it is `None`, as
`ScanFrame.cell_focus` does (§21.5): a route from a scan without the step is
written exactly as before, still reads in an older smc, and `SCHEMA_VERSION`
stays 1. A route with a derived stop does not read in an older smc (FM-107),
as intended. `RoutePosition`'s docstring says that `pfs_offset` is the scan's
reading except for a stop that has `offset_from_focus`.

```python
StopOutcome = Literal[
    "recorded", "derived", "no-objective", "no-factor", "outside-limits", "implausible"
]
```

```python
@dataclass(frozen=True, slots=True)
class StopFocus:
    z_um: float | None
    pfs_offset: float | None
    derived: OffsetFromFocus | None
    outcome: StopOutcome
    refused_offset: float | None  # "outside-limits": the offset refused
    no_peak: bool  # the frame's own sweep found no peak (D8)
```

```python
def stop_focus(
    frame: ScanFrame | None,
    *,
    objective: str | None,
    factors: Mapping[str, float],
    offset_limits: tuple[float, float] | None,
) -> StopFocus: ...
def focus_assumed(
    stops: Sequence[StopFocus],
    *,
    total: int,
    objective: str | None,
    offset_limits: tuple[float, float] | None,
) -> tuple[str, ...]: ...
```

Pure, in `smc/plugins/route/focus.py`: it imports the slot models and
`MAX_RANGE_UM` from `smc.plugins.cell_focus.algorithm`, never a capability.
`stop_focus`, in this order:
1. `frame is None`: `recorded`, with every value `None` and `no_peak` false.
2. `no_peak` is true when the frame's `cell_focus` has `source == "swept"` and
   its sweep's `outcome != "peak"`; false otherwise.
3. D3's condition not met: `recorded`, with the frame's `z_um` and
   `pfs_offset` as they are.
4. `dz_um` not finite, or `abs(dz_um) > MAX_RANGE_UM`: `implausible`.
5. `objective is None`: `no-objective`.
6. `factors` has no entry for `objective`, or the entry is not finite or is
   zero: `no-factor`.
7. `offset = float(round(pfs_offset + dz_um * factor))`; with `offset_limits`
   set and the offset outside it, bounds included: `outside-limits`, with
   `refused_offset`.
8. Otherwise `derived`, with `derived` an `OffsetFromFocus` and `pfs_offset`
   the offset.

Steps 4 to 7 keep the frame's `z_um` and give `pfs_offset=None`,
`derived=None`. `focus_assumed` is §26.6's lines, in its order.

### 26.4 In the route — `route/plugin.py`

- Read once per run, when the imaging objective is the scan's:
  `microscope.profile.autofocus.offset_per_um` and
  `microscope.profile.safety.autofocus_offset_soft_limits`. Nothing else is
  asked of the stand: `route` still moves nothing and reads no device.
- Each stop calls `stop_focus(frame, objective=scan.objective, ...)` where it
  copied `frame.z_um` and `frame.pfs_offset` (the frame is still chosen as in
  §11), and takes `z_um`, `pfs_offset` and `offset_from_focus` from the
  result. For another objective there is no frame: the call gets `None` and
  gives today's `None`s and no line.
- `assumed` gains `focus_assumed(...)` after §11's lines, the unlocked line
  included.

### 26.5 In the export — `nis_export/plugin.py`

`z_mode` and `_nis_position` are unchanged: a derived offset is written like
any other. In `pfs-offset` mode, when `k > 0` stops have `offset_from_focus`,
`assumed` gains one line after `_BOTH_FLAGS` (§26.6). In `z` and `none` mode
no line is added: the offsets are not written, the existing lines count the
stops that have none, and the route's `assumed` says why.

### 26.6 The texts

The words that matter come first and a free text (the objective's label) is
last, so that the plate page's card, which cuts a line at 600 characters
(FM-205, FM-139), never cuts what a line says. `<n>` and `<total>` are the
stops concerned and all the route's stops, `<lo>` and `<hi>` the smallest and
largest `dz_um` of the derived stops (`{:+.2f}`), `<factor>` the factor
(`{:g}`), `<first>` the first refused offset (`{:.0f}`), and `<a>`, `<b>` the
limits (`{:g}`). Each line is added only when its count is above 0, in this
order, after §11's lines:

- derived: `<n> of <total> stops carry a pfs_offset derived for the cells'
  plane, not read with PFS locked there: their frame was taken <lo>…<hi> µm
  from the plane PFS held, and the offset is the lock's plus that distance
  times the profile's factor (one number for a factor that varies with the
  offset), rounded to a whole unit; <factor> offset units per µm for
  <objective>`;
- `no-objective`: `<n> of <total> stops have no pfs_offset: their frame was
  taken away from the plane PFS held (the focus on the cells) and the scan
  recorded no objective, so the profile's offset_per_um factor cannot be
  looked up; they keep z_um, the cells' plane`;
- `no-factor`: `<n> of <total> stops have no pfs_offset: their frame was
  taken away from the plane PFS held (the focus on the cells) and the profile
  has no [autofocus.offset_per_um] factor for the scan's objective; they keep
  z_um, the cells' plane (objective: <objective>)`;
- `outside-limits`: `<n> of <total> stops have no pfs_offset: the offset
  derived for the cells' plane (<first> for the first) lies outside the
  profile's autofocus_offset_soft_limits [<a>, <b>]; they keep z_um, the
  cells' plane`;
- `implausible`: `<n> of <total> stops have no pfs_offset: their frame's plane
  is not within 50 µm of the plane PFS held (the focus sweep's largest
  range), so the record cannot be right; run scan again; they keep z_um`
  (`50` is `{MAX_RANGE_UM:g}`);
- no peak: `<n> of <total> stops took their frame from a field whose focus
  sweep found no peak (flat, at an edge or two peaks): its plane is the
  sweep's centre, not the cells' plane`.

The export's line (`<k>` stops with `offset_from_focus`, `<n>` positions):
`<k> of <n> positions have a dPFSOffset that route derived from the scan's
lock offset and the distance of the cells' plane from it, with the profile's
factor, and not read: NIS-Elements engages PFS at a plane that was never read
locked`.

Measured on the longest forms (a 60-character label, `-50.00…+50.00`, a
factor of `-112.6`, limits `[0, 20000]`, 120 stops): 426, 240, 267, 198, 195
and 165 characters, and 235 for the export's.

### 26.7 Docs

`docs/plugins/route.md` (the stop's offset, the new lines, the profile read),
`docs/plugins/nis-export.md` (the new line, what a derived offset is),
`docs/plugins/scan.md` and `docs/plugins/focus-on-cells.md` (each says that
the route now derives the cells' plane's offset and no longer names #392 as
waiting for the factor).

### 26.8 Tests

Every expected value is written in the test from the frame's numbers and
the factor (FM-124), on a non-square frame (FM-73), and none is the number
of the tolerance it is compared with, except the offset limits, which are
tested on the bound and one unit beyond it.
- **The rule** (`tests/unit/test_route_focus.py`, new):
  - `test_a_frame_without_a_focus_step_keeps_the_scans_offset`,
    `test_a_frame_at_the_centre_keeps_the_scans_offset_and_needs_no_factor`
    (`dz_um` 0.0, no factors);
  - `test_the_offset_moves_by_the_distance_times_the_factor` (5388 with −3.0
    and 112.6: 5050; +2.7: 5692; −112.6 and −3.0: 5726; the record's three
    fields), `test_the_offset_is_rounded_to_a_whole_unit` (−2.95: 5056, up);
  - `test_no_objective_no_entry_or_a_bad_factor_gives_no_offset_and_keeps_z`
    (`None`; a label not in `factors`; 0.0, `nan`, `inf`);
  - `test_an_offset_outside_the_profiles_limits_is_left_out_from_both_sides`
    (factor 100, limits 0 to 20000: `dz_um` 10 at a lock of 19000 gives
    20000, kept, and at 19001 gives 20001, refused with its value; `dz_um`
    −10 at 1000 gives 0, kept, and at 999 gives −1, refused; with no limits
    20001 is kept);
  - `test_a_distance_beyond_the_sweeps_largest_range_is_implausible` (49.9
    kept, 50.1 refused, and a non-finite one from `model_construct`);
  - `test_an_unlocked_off_or_none_frame_is_left_as_recorded` (FM-154);
  - `test_a_sweep_without_a_peak_is_flagged_and_left_as_recorded` (the three
    outcomes; not for `peak`, not for `source == "well"`);
  - `test_z_is_the_frames_in_every_outcome`;
  - the texts: `test_each_line_is_the_one_of_the_design` (every line, exact),
    `test_the_lines_keep_their_words_before_the_objective_and_stay_short`
    (a 60-character label, at most 500 characters; a 700-character label with
    a line break, one line, the label last, FM-139, FM-205),
    `test_the_derived_range_is_the_smallest_and_largest_distance`,
    `test_a_route_without_a_focus_step_gets_no_line`.
- **The slot** (`tests/unit/test_slots.py`): `SLOTS_MAP` gains
  `OffsetFromFocus`, `SAMPLES` gain a stop with it;
  `test_a_stop_without_an_offset_from_focus_dumps_without_the_key`,
  `test_an_offset_from_focus_needs_a_pfs_offset_and_a_non_zero_factor`,
  `test_a_route_with_a_derived_stop_is_refused_by_a_model_without_the_field`.
- **The route** (`tests/test_route_demo.py`: `_seed` gains `cell_focus_of`,
  a map from `(well, field index)` to a `FieldFocus`, and a helper gives the
  stand a factor and limits through `monkeypatch`; every test already there
  stays as it is):
  - `test_a_cell_focused_frames_offset_names_the_cells_plane_in_the_stop`,
    `test_the_derived_offset_follows_the_nearest_frame_not_the_wells_first`;
  - `test_without_a_factor_the_stops_have_no_offset_keep_z_and_the_route_says_why`
    (the demo has none), `test_a_scan_that_recorded_no_objective_gives_no_offset`,
    `test_an_offset_outside_the_profiles_limits_is_left_out_and_said`;
  - `test_a_sweep_that_found_no_peak_is_counted_and_keeps_its_plane`;
  - `test_a_scan_without_the_focus_step_is_routed_exactly_as_before` (no key in
    the dump, no new line);
  - `test_another_objective_has_no_offset_and_no_focus_line`;
  - `test_an_unlocked_nearest_frame_is_still_skipped_for_a_cell_focused_one`.
- **The export** (`tests/test_nis_export_demo.py`):
  `test_derived_offsets_are_said_in_assumed_and_written_as_given` (the file's
  `dPFSOffset` read back with `decode`),
  `test_a_stop_that_lost_its_offset_makes_the_list_z_only_without_the_line`,
  and the existing tests, unedited.

**Failure modes**: FM-73, FM-98, FM-104, FM-107, FM-111, FM-118, FM-121,
FM-124, FM-139, FM-154, FM-205, FM-214.

### 26.9 Not verified (for the owner)

At the Ti2-E, 40×, after a scan with `cell_focus` (§21.10) and `route`:
- **Load the export in NIS-Elements** with the objective clear of the plate
  for the first stop, and look at one derived stop: NIS engages PFS at the
  offset, and the image is the cells' plane, as the scan's frame was (by eye,
  against the frame).
- **The factor at the offsets used.** Change the offset by a known distance
  under lock at an offset near the stops' and read Z (`smc autofocus offset`,
  `smc z get`, as #401): D6's 4.4 % and the offsets above 6973.
- That NIS-Elements takes `dPFSOffset` the way `PFSOffset` is written (§14;
  since #973 the list sets `bPFSEnabled` only, as NIS wrote it with PFS on,
  and no longer both flags).
- Whether a derived plane lands within the cells' depth of field of the
  scan's frame, per well and per plate.

## 27. A registered plate that was taken out and put back (#542)

At Ti2-E session 5 (#550, F15) the owner registered the plate with
`plate-walls` at the 10× and scanned, then lifted the plate and put it back.
Nothing noticed: `objective-offsets` at the 40× refused later only because the
plate had also turned (a spread of 64.59 µm), and the 40× scan of C3 made in
between recorded its `well_dx_um` / `well_dy_um` about (+19, −50) µm off. A
stage position stays true; what goes stale is its reading against the wells.
Experimenters lift and put back a plate without noticing (the owner).

**The check**: before the scan's first field, and as a tool of its own
(`plate-check`), re-measure the centres of two wells the registration measured,
with `plate-walls`' own loop (§20.2) at the objective in place, and compare them
with the registered centres moved into that objective's frame (§18). Beyond a
bound the scan refuses before it takes a frame. It is FM-207's case: a
registration is a reference measured before something else could change.

**Not here**: `goto-well`, `route` and `nis-export` reading the last check (a
drive is seen on Live; the other two move nothing: the operator runs
`plate-check` before them, and saying in their `assumed` when the plate was last
confirmed is a follow-up); the page's button for `plate-check` (m5, a follow-up;
the page's scans check through the scan's defaults); a plate registered by
`plate-registration`, `plate-finding` or the holder's estimate (no well was
measured, and a fit's prediction carries its residual: below); `objective-offsets`'
own moved-plate control (#389 item 1, which can call §27.4's functions); turning
the turret back to the registration's objective to check there.

### 27.1 What was measured (2026-11-18, planning #542)

On throwaway prototypes that are not committed; `main` at `b0f8a60`,
pymmcore-plus 0.18.1, useq-schema 0.9.2, numpy 2.5.3, Python 3.13.

- **Session 5's move, from the run documents** (`local/scans/2026-11-17/`,
  private; the centres are public in #542 and #550). `run.json`'s
  `plate-walls` at 11:27 UTC against `run-recheck.json`'s, both at the 10×, 24
  frames each (2 per side), 27.26 s and 26.71 s for three wells:

  | well | registered (µm) | re-measured (µm) | difference (µm) | distance |
  |---|---|---|---|---|
  | B2 | (29 601.8, −9 936.3) | (29 587.35, −9 964.71) | (−14.45, −28.41) | 31.87 |
  | B5 | (−28 924.5, −9 968.3) | (−28 941.19, −9 939.30) | (−16.69, +29.00) | 33.46 |
  | C3 | (10 056.7, 9 544.1) | (10 061.54, 9 535.32) | (+4.84, −8.78) | 10.03 |

  A rigid fit (§27.3) of B2 and B5 gives a turn of −0.0562° and a slide of
  (−15.57, +0.30) µm; of all three, −0.0566° and (−8.77, −2.73) µm. B2 and B5
  are the pair farthest apart (58.5 mm); C3 alone would have read 10 µm.
- **The plate's fit cannot be the reference.** The same registration's
  residual was 90.7 µm against a bound of 100 (F8, #541): the fit's prediction
  for a well can be that far from its measured centre, so the check compares
  measured centres with measured centres, as `objective-offsets` does (§20).
- **On the demo-sample stand** turned as §20.1 (camera 30° and mirrored, plate
  1.2°, the 10X shifted (5.0, −2.5) and the 40X (−32.5, 9.75)), `plate-walls`
  at the 10X on A1, H12 and A12 (30 frames, 1.0 s), then `measure_well` (§20.2)
  on A1 and H12 with the registered centres as the recorded ones:
  - at the 10X, its own calibration: 8 frames per well (2 per side), the
    centres within 0.020 µm of the registered ones, 0.53 s for both;
  - at the 40X, the 40X's calibration from a document of its own, the
    registered centres plus the 10X → 40X shift (−37.5, 12.25): 8 frames per
    well, within 0.017 µm, 0.56 s (21 walk offsets with a search of 1000 µm,
    step 95.9 µm; the first one finds each wall);
  - at the 40X **without** the shift: 39.46 and 39.44 µm. A check under
    another objective whose offset is not measured reads the offset as a move.
- **The registration moved in the record.** `plate-walls`' record rewritten
  with every position turned about the plate's centre (the origin) and slid,
  by `write_stage(path, StageRecord.model_validate({**record.model_dump(mode=
  "json"), "result": moved}))`, stays usable (`unusable("plate", ...)` is
  `None`). The check then reads, at A1 and H12: turned 0.06°, 61.4 and 61.5
  µm; slid (50, 0) µm, 50.0 and 50.0 µm; both, 54.6 and 96.7 µm.
- **The cost at the stand, estimated** (no check was run there): session 5's
  registration took 1.14 s per frame with its moves (27.26 s, 24 frames, 3
  wells); two wells of 8 frames and the travel between them (58 mm at 63.35
  ms/mm plus 133.8 ms per move, the session's `timings`) make **about 20 s at
  the 10×**. At the 40× a side still takes 2 frames while the wall lies within
  the first frame (a field of about 390 µm); a plate moved further takes up to
  21 frames per side.

### 27.2 Decisions

**D1. Two wells the registration measured, at the objective in place.** By
default the pair of `plate.walls.wells` farthest apart (the first such pair in
the registration's order on a tie): one well sees a slide and not a turn about
itself, and the farthest pair sees a turn at its longest lever. `plate-check`
takes `wells` (two to six) to choose others; the scan always takes the default.
Each well is measured by `measure_well` (§20.2): four walls, the frame centred
on each, the circle and its refusals, unchanged. *Not chosen*: every registered
well (half as much again for a third well that adds no lever); the scan's own
first well (its predicted centre carries the fit's residual, §27.1).

**D2. Against the registered centres, in the objective's frame.** The expected
centre of a well is `walls.wells[i].center_xy_um + shift`, `shift` the
translation of §18 into the objective in place: `(0, 0)` under the plate's own
objective, the profile's offset under another. **An unknown shift is not
guessed** (§27.1: 39.4 µm on the demo for a plate that did not move): the scan
skips the check and says so, `plate-check` refuses. The calibration is the
objective's own: the scan's plan's matrix when it was measured
(`matrix_source == "camera-calibration"`), never the profile's rotation 0,
which finds no wall on a turned camera (§17.1).

**D3. The verdict: the farther well's distance against a bound of 25 µm.**
Per well, `difference = measured − expected` and its length; the check refuses
when the largest length is above `max_shift_um`, default **25 µm** (`gt 0`, `le
500`). Session 5's move reads 31.9 and 33.5 µm at its farthest pair: refused.
What the bound leaves room for: the scatter of one objective's offset across
wells, up to 10.9 µm at session 5 (F17: wet wells against a dry one), whose mean
is the profile's, and the re-measure's own repeatability at the stand, not yet
measured (0.02 µm on the demo). What it lets through: 25 µm is 6 % of the 40×
field. A chosen value, revisited at the stand (§27.9). The turn and the slide
of §27.3 are said, never judged: the verdict is the distance a well moved.

**D4. Where it runs: at the start of every scan attempt, and as a tool.**
- **The scan** (fresh runs and `--resume` alike: a stop is when a plate is
  lifted) checks once per attempt, after every refusal before anything moves,
  in the first well of the attempt after that well's switch-off of the
  autofocus (§8, #416) and before its first field, so that no lock crosses a
  wall and the first field's engage is the one the scan already makes after
  every wall. A plate that moved ends the scan `failed` with no frame of this
  attempt. `check_plate=false` skips it, said in `assumed`.
- **`plate-check`** (`smc run plate-check`) does the same alone and fills the
  slot `plate-check`, for before a drive, a route or an NIS export. It refuses
  where the scan skips (it has nothing else to do), and switches an engaged
  autofocus off once as `plate-walls` does (§5.7 D1, D3).
- *Not chosen*: a check in `goto-well` (20 s before every drive); the scan
  reading the last `plate-check` (a check is true when it is made, and a run
  document cannot say the plate stayed put since); turning the turret to the
  plate's objective (a confirmed turn, FM-14, that a scan never makes, §8).

**D5. The record says when the registration was last confirmed.**
`PlateCheck.checked_utc` (the clock when the last well was measured), in
`ScanResult.plate_check` and in the slot `plate-check`. A refused check has no
result: its reason carries every number.

### 27.3 Algorithm — `plate_check/algorithm.py` (new)

Pure: numpy and `math` only.

```python
#: How far a wall may lie from where the registered centre puts it, at most.
DEFAULT_SEARCH_UM = 1000.0
#: The largest distance a well may have moved (D3). Chosen; revisited at the stand.
DEFAULT_MAX_SHIFT_UM = 25.0


def farthest_pair(
    centres: Sequence[tuple[str, tuple[float, float]]],
) -> tuple[str, str]: ...


def rigid_motion(
    expected: Sequence[tuple[float, float]],
    measured: Sequence[tuple[float, float]],
) -> tuple[float, tuple[float, float]]: ...
```

- `farthest_pair`: the two names whose centres are farthest apart, in the
  order given; on a tie, the first pair met in the order `(i, j)`, `i < j`.
  Fewer than two centres: `ValueError`.
- `rigid_motion`: the least-squares turn (degrees) and slide that carry
  `expected` onto `measured`, the 2-D form of Kabsch: with both sets centred on
  their means, `turn_deg = degrees(atan2(Σ (e_x m_y − e_y m_x), Σ (e_x m_x +
  e_y m_y)))` and `slide = mean(measured) − mean(expected)`. For two wells the
  turn is the angle between the two vectors that join them. Fewer than two
  points, lengths that differ, or a non-finite value: `ValueError`.

### 27.4 The slot and the loop — `slots/plate_check.py`, `plate_check/loop.py` (new)

```python
class CheckedWell(SlotValue):
    well: str
    registered_xy_um: tuple[float, float]
    expected_xy_um: tuple[float, float]
    fit: WellFit
    difference_xy_um: tuple[float, float]
    distance_um: float = Field(ge=0.0)


class PlateCheck(SlotValue):
    checked_utc: AwareDatetime
    plate: str
    plate_objective: str | None
    objective: str | None
    shift_um: tuple[float, float]
    wells: tuple[CheckedWell, ...]
    worst_um: float = Field(ge=0.0)
    max_shift_um: float = Field(gt=0.0)
    turn_deg: float
    slide_xy_um: tuple[float, float]
    frames: int = Field(ge=0)
    folder: str | None
    elapsed_s: float = Field(ge=0.0)


class PlateCheckResult(PluginResult):
    check: PlateCheck
```

`registered_xy_um` is the registration's `center_xy_um`; `expected_xy_um` it
plus `shift_um`; `fit` is `measure_well`'s; `difference_xy_um` is the fit's
centre minus `expected_xy_um`; `turn_deg` and `slide_xy_um` are `rigid_motion`'s
of the expected and the measured centres; `folder` is run-relative
(`plate-check/<token>`) or `None`. All three are exported by
`smc.plugins.slots`. `ScanResult` (§3.4) gains `plate_check: PlateCheck | None
= None` (older documents and every skipped check: `None`).

```python
@dataclass(frozen=True, slots=True)
class CheckSetup:
    plate: str
    plate_objective: str | None
    objective: str | None
    shift_um: tuple[float, float]
    refs: tuple[WellRef, ...]
    registered_xy_um: tuple[tuple[float, float], ...]
    walk: WallWalk
    offsets: tuple[float, ...]
    max_shift_um: float
    again: str
    assumed: tuple[str, ...]


class PlateMovedError(PluginRunError): ...


def prepare_check(
    stage: str,
    xy: XYStage,
    plate: PlateResult,
    wells: tuple[str, ...],
    *,
    objective: str | None,
    shift_um: tuple[float, float],
    matrix: Matrix2,
    pixel_size_um: float,
    shape: tuple[int, int],
    max_shift_um: float,
    search_um: float | None,
    settle_s: float,
    folder: Path | None,
    folder_text: str | None,
    again: str,
) -> CheckSetup: ...


def run_check(
    setup: CheckSetup,
    xy: XYStage,
    camera: Camera,
    ctx: RunContext,
    on_side: Callable[[str], None],
) -> PlateCheck: ...
```

- **`prepare_check`** moves nothing, and each refusal is a `PluginRunError`
  of `stage`, in this order: `plate.method != "wall-images"` or `walls` is
  `None`; `wells` empty means `farthest_pair` of the registration's wells, and
  a given well the registration did not measure is refused (`<well> was not
  measured by the registration: give wells among <list>`), so is one given
  twice (after `normalise_well`) and fewer than two; `check_frame` (§20.2) with
  the well's diameter; `checked_search(stage, search_um, r,
  default_um=min(DEFAULT_SEARCH_UM, r))`; the step `STEP_FRACTION × min(shape) ×
  pixel_size_um` and `check_walk_size`; `walk_offsets_um`; `check_soft_limits`
  with the expected centres, whose line becomes `assumed`. `refs` are the
  expected centres as `WellRef`s, in the order measured (the pair's order).
  The walk's `no_wall_hint`: `check that the light is on, and that the plate
  lies as it was registered: a plate moved by more than <search> µm since
  plate-walls registered it hides {well}'s wall from this check; <again>`.
- **`run_check`**: `xy.wait()`, the start read, the clock; each well through
  `measure_well` (its refusals unchanged, `walk.stage` the caller's); then the
  differences, `rigid_motion`, and `checked_utc = datetime.now(timezone.utc)`.
  Above the bound, after the last well, the refusal, the **verdict**: a
  `PlateMovedError` (a subclass of `PluginRunError` with its constructor and its
  `__reduce__`, so that the runner and every `except PluginRunError` see no
  change) of the stage, raised outside any handler, FM-98:
  `the plate moved since plate-walls registered it: <w1> lies <d1:.1f> µm from
  its registered centre (<dx:+.1f>, <dy:+.1f>) and <w2> <d2:.1f> µm (<dx:+.1f>,
  <dy:+.1f>) under <objective>, more than <bound:g> µm; it turned about
  <turn:+.3f>° and slid about (<sx:+.1f>, <sy:+.1f>) µm: <again>` (`<objective>`
  is `no turret` when `None`; with more wells, each is named in order). A
  distance is to the registered centre plus `shift_um` (§18), so **when
  `shift_um` is not `(0.0, 0.0)`** the first well's clause reads `<w1> lies
  <d1:.1f> µm from its registered centre plus the offset (<sx:+.1f>,
  <sy:+.1f>) µm to <objective> (<dx:+.1f>, <dy:+.1f>)` (`<objective>` through
  `objective_text`), and the rest of the sentence is unchanged; with a zero
  shift the text is byte for byte the one above (#576). Every other refusal of
  `run_check` is `measure_well`'s, the check's own measurement failing (a wall
  not found or lost, walls that fit no circle): a plain `PluginRunError` and not a
  `PlateMovedError`, so that a caller words the advice for each apart. A
  device's fault (a camera that stops answering) is no `PluginRunError` and keeps
  its type (FM-64). On any
  exception during the moves, `warn_left(stage, ctx, xy, start, where)` and the
  exception goes on (FM-88, FM-64), as `plate-walls`. Nothing touches the
  autofocus, the turret or Z: the caller decides (D4).
- `again`: the scan's is `register it again (plate-walls), then run scan-plan
  and scan again, without --resume: frames already taken are placed against the
  old registration`; `plate-check`'s is `register it again (plate-walls) before
  a scan, a drive to a well, a route or an NIS export`.

### 27.5 In the scan — `scan/plugin.py`

`ScanParams` gains, after `autofocus`:

```python
check_plate: bool = Field(
    True,
    description=(
        "Before the first field, re-measure two wells plate-walls measured and "
        "refuse a plate that moved more than max_plate_shift_um since (about 20 s "
        "at the 10x)."
    ),
)
max_plate_shift_um: float = Field(
    DEFAULT_MAX_SHIFT_UM,
    gt=0.0,
    le=500.0,
    description="How far a checked well may lie from its registered centre, in µm.",
)
```

`reads_optional = ("plate",)`. **Before anything moves**, after `_check_disk`
and the focus step's checks, `_prepare_plate_check(...) -> tuple[CheckSetup |
None, str | None]`: a setup, or the line that says why there is none. In this
order, each a skip, logged once at WARNING, its line in `assumed`:

| condition | line |
|---|---|
| `check_plate` is false | `the plate was not checked against its registration (check_plate=false)` |
| a dry run | `dry run: the plate was not checked against its registration` |
| no well is left (`nothing_left`, a resume whose wells are all done; checked before the plate is read) | `the plate was not checked: every well of the plan was done by an earlier attempt, so this one takes no frame` |
| `plate` not read | `the plate was not checked: plate not read: <ctx.why_not_read("plate")>` |
| not `wall-images` | `the plate was not checked: it was registered by <method>, which measures no well's walls (plate-walls does)` |
| `plan.plate_objective is None` and `plate.objective` is not | `the plate was not checked: the plan does not record the objective of the registration it was made from (an older scan-plan), and the plate record is under <plate objective>: run scan-plan again to check it` |
| `plan.plate_objective != plate.objective`, every other mismatch | `the plate was not checked: the plan was made from a registration under <a>, the plate record is under <b>` |
| `plan.objective_shift_um` is `None` | `the plate was not checked: the offset between <plate objective> and <plan objective> is not measured (the profile's [objectives]), and a check would read it as a move` |
| `plan.matrix_source != "camera-calibration"` | `the plate was not checked: the plan's camera matrix is the <source>'s, and a wall is looked for with a measured one only` |

Otherwise `prepare_check(_NAME, xy, plate, (), objective=plan.objective,
shift_um=plan.objective_shift_um, matrix=plan.matrix_um_per_px, pixel_size_um=
plan.pixel_size_um, shape=plan.image_shape_px, max_shift_um=params.
max_plate_shift_um, search_um=None, settle_s=0.0, folder=ctx.run_dir /
"plate-check" / token, folder_text=f"plate-check/{token}", again=<the scan's>)`,
`token = new_token()`; its refusals refuse the scan before anything moves.
A plate record that exists but that `ctx.upstream_or_none("plate", PlateResult)`
cannot read (an unknown or edited plate name: `PlateResult` validates it) is
not a skip: the `UpstreamError` is raised again, outside the handler (FM-98),
as `UpstreamError("scan", "plate", f"{exc.reason}; or scan with
check_plate=false, which does not read the plate")` (the same class, so the
CLI's exit code for it is unchanged), the stage `failed` and nothing moved
(#576). `useq.WellPlate.from_str` in `prepare_check` stays as it is: after
that validation it cannot be reached with a name `useq` does not know.

**In the loop**, for the first well of the attempt only, after `_check_well`
and `_switch_off_at_wall`: `run_check(setup, xy, camera, ctx, on_side)`, whose
`on_side` calls `ctx.progress(done, total, f"checking the plate: {text}")`.
Its outcomes (#576):

- **The verdict** (`PlateMovedError`): when that switch-off returned `True`,
  raised again after the handler as a `PluginRunError` with `AUTOFOCUS_LEFT_OFF`
  (§5.7 D3) appended; otherwise it passes unchanged. It never carries a way
  past: registering the plate again is its answer, and `check_plate=false`
  would scan the plate where it is not.
- **Any other `PluginRunError`** (the check could not measure: a wall not
  found or lost, walls that fit no circle), raised again after the handler as
  `reason + _CHECK_FAILED`, with `AUTOFOCUS_LEFT_OFF` after it when the scan
  switched the autofocus off. `_CHECK_FAILED` is a space and the parenthesis
  `(the plate check before the first field: check_plate=false scans without
  it)`. It does not say "nothing moved": the stage moved (the walk-refusal of
  `prepare_check` before anything moves, `_CHECK_REFUSED`, does).
- **A stop, a halt, a fault**: its type and, after the switch-off, its WARNING,
  unchanged (FM-64, FM-165).

The first field then engages the autofocus as after any wall (`after_wall`),
unchanged. `t0`, the clock of `ScanFrame.t_s` (§3.4), is read again right after
the check returns, so that `t_s` counts from the attempt's first field (from the
loop's start when no check ran); `PlateCheck.elapsed_s` holds the check's time.

**The result**: `plate_check` is the check. After `stand.assumed` come, in this
order, the check's line: `the plate was checked before the first field: <w1>
and <w2> lie within <worst:.1f> µm of their registered centres under
<objective> (bound <b:g> µm), at <checked_utc to the second>`; the check walk's
own lines (`CheckSetup.assumed`: `the stage reports no soft limits, so the
frames' moves were not checked against any travel` when the stage reports
none); the save error of a check frame, the walk's own line (§17.4 step 4); or,
when no check ran, the skip's line alone.

**For #549** (the scan's time estimate): the check adds about 20 s at the 10×
to every attempt (§27.1), not measured (§27.9); #609 measures it.

### 27.6 The tool — `plate_check/plugin.py` (new)

Entry point `plate-check = "smc.plugins.plate_check.plugin:PlateCheckPlugin"`.

```python
class PlateCheckParams(PluginParams):
    wells: tuple[str, ...] = Field((), max_length=6)
    max_shift_um: float = Field(DEFAULT_MAX_SHIFT_UM, gt=0.0, le=500.0)
    calibration: Path | None = None
    search_um: float | None = Field(None, gt=0.0, le=MAX_XY_OFFSET_UM)
    settle_ms: float = Field(0.0, ge=0.0, le=10_000.0)
    save_frames: bool = True
```

`requires = (XYStage, Camera)`, `reads = ("plate",)`, `reads_optional =
("camera-calibration",)`, `provides = "plate-check"`. No checkpoint. Its `run`
is its body through `run_saying_autofocus_left_off` (§5.7 D3). **Before
anything moves**, each a `PluginRunError` and nothing moved: a dry run (`a dry
run cannot image the walls; run it without --dry-run`); `objective_for(_NAME,
None, turret)`; `plate_for_objective(plate, objective, turret)`, whose
`shift_um` `None` is refused: `the offset between <a> and <b> is not measured
(the profile's [objectives]): check the plate with <a> in place, or measure the
offsets (objective-offsets)`; the calibration — `calibration` given:
`calibration_from(_NAME, path, ...)` (§20.3); else the run document's
`camera-calibration` (`upstream_or_none`); none: `no camera calibration of
<objective>: give calibration=<a run document whose camera-calibration was made
with it in place> (m5 §18.6)` — then `check_calibration` (§20.2) against the
objective in place and the camera's shape; `prepare_check`. Then
`ctx.raise_if_stopped()`, `switch_off_autofocus` (its line first in
`assumed`), `run_check`, and one move to the last well's fitted centre (as
`plate-walls`, §17.4 *The end*). `assumed`: the autofocus line, the soft-limits
line, the saving line, then `the plate was checked under <objective>: <w1> and
<w2> within <worst:.1f> µm of their registered centres (bound <b:g> µm)`.

### 27.7 Docs

- `docs/plugins/plate-check.md` (new): what it measures, when to run it (after
  the plate was handled, before a drive, a route or an NIS export), its cost,
  the bound and the refusal, under another objective (the profile's offset).
- `docs/plugins/scan.md`: the check at every attempt, `check_plate`,
  `max_plate_shift_um`, the skips.
- `docs/plugins/plate-walls.md`: one line beside the registration: a plate
  lifted and put back is registered again, and the scan checks it.
- `docs/design/failure-modes.md`, FM-207: the case at the stand, and this check.

### 27.8 Tests

- **Pure** (`tests/test_plate_check_algorithm.py`):
  `test_session_5s_move_reads_as_a_turn_of_minus_0_056_degrees` (B2 and B5 of
  §27.1: −0.0562° within 0.0005°, the slide within 0.01 µm),
  `test_a_pure_slide_reads_no_turn`,
  `test_the_pair_farthest_apart_is_chosen_and_a_tie_keeps_the_registrations_order`,
  `test_rigid_motion_refuses_fewer_than_two_points_and_a_nan`.
- **The tool on the demo-sample stand** (`tests/test_plate_check_demo.py`,
  §20.1's stand and documents): `test_a_plate_that_did_not_move_passes_under_its_own_objective`
  (worst below 0.1 µm, 16 frames, `checked_utc` between the clock before and
  after); `test_a_plate_that_did_not_move_passes_under_the_40x_with_the_profiles_offset`;
  `test_a_plate_moved_50_um_in_the_record_is_refused_naming_both_wells` and
  `test_a_plate_turned_0_06_degrees_in_the_record_is_refused` (the record moved
  as §27.1); `test_an_unmeasured_offset_is_refused_before_anything_moves`;
  `test_a_plate_registered_by_eye_is_refused_before_anything_moves`;
  `test_a_well_the_registration_did_not_measure_is_refused`;
  `test_a_dry_run_is_refused`;
  `test_an_engaged_autofocus_is_switched_off_before_the_first_move_and_said_first`
  (`RecordingAutofocus`).
- **The scan** (`tests/test_scan_plate_check_demo.py`):
  `test_the_scan_refuses_a_plate_moved_50_um_in_the_record_before_its_first_frame`
  and `test_the_scan_refuses_a_plate_turned_0_06_degrees_in_the_record_before_its_first_frame`
  (no frame file, the reason names both wells and the bound);
  `test_a_scan_of_a_plate_that_did_not_move_records_its_check_and_says_so`;
  `test_the_check_runs_again_on_a_resume` (a stop after the first well, the
  record moved, `--resume` refused);
  `test_check_plate_false_skips_the_check_and_says_so`;
  `test_a_dry_run_scan_does_not_check_the_plate_and_says_so`;
  `test_a_scan_under_an_objective_with_no_measured_offset_skips_the_check_and_says_so`;
  `test_a_plate_registered_by_plate_registration_is_not_checked_and_said`;
  `test_with_a_locked_autofocus_the_check_walks_with_it_off_and_the_first_field_engages_it_again`
  and `test_a_refused_check_after_the_switch_off_says_the_autofocus_was_left_off`
  (`RecordingAutofocus`: the switch-off before the check's first move).
- **#576's follow-ups**, in the same two modules:
  `test_a_check_that_finds_no_wall_names_check_plate_false` (and, after the
  switch-off, `…_ends_with_the_way_past_then_the_autofocus_sentence`; the
  verdict is asserted to hold no `check_plate`),
  `test_the_scans_default_search_is_1000_um`,
  `test_the_first_frames_t_s_does_not_count_the_check`,
  `test_the_scans_check_waits_no_settle_time`,
  `test_a_scan_on_a_stage_that_reports_no_limits_says_so_after_the_checks_line`,
  `test_a_resume_with_every_well_done_says_the_plate_was_not_checked`,
  `test_a_plan_that_records_no_registration_objective_says_so`,
  `test_a_registration_under_no_turret_is_not_called_an_older_plan`,
  `test_a_resume_with_nothing_left_never_reads_the_plate`,
  `test_without_a_check_t_s_counts_from_the_start_of_the_loop`,
  `test_a_plate_record_the_scan_cannot_read_names_check_plate_false`; and for
  the tool `test_a_plate_moved_under_the_40x_is_refused_naming_the_offset_its_distances_are_from`,
  `test_a_plate_that_moved_is_a_plate_moved_error_and_another_refusal_is_not`,
  `test_a_settle_time_is_waited_before_every_frame_of_the_check`,
  `test_a_narrower_search_is_the_one_used_and_named_in_the_refusal`.

The moved records differ from the bound by far (50.0 and 61.4 µm against 25);
the unmoved plate reads 0.02 µm.

**Failure modes**: FM-19, FM-64, FM-73, FM-88, FM-98, FM-125, FM-142, FM-165,
FM-207, FM-216, FM-223, FM-263.

### 27.9 Not verified (for the owner)

At the Ti2-E, next visit:
- **The re-measure's repeatability**: `plate-check` twice in a row at the 10×
  with the plate untouched, then at the 40× (with its own calibration and a
  measured offset): the distances it reads are the floor of the bound.
- **A lifted plate**: lift it, put it back, `plate-check`: refused, and its
  numbers against a `plate-walls` recheck's.
- **The cost**: the time of `plate-check` at the 10× and the 40× against
  §27.1's 20 s.
- **The walls at the 40× with PFS off at the plane PFS held**: found, as
  `objective-offsets` found them at session 5.

### 27.10 Walls imaged at another Z than the registration's (#1045)

Fixed by #1045's plan (design session, 2026-12-16), from the Ti2-E visit of
2026-12-09 (docs/hardware/nikon-ti2.md, *"the plate moved", and it had not*).

**What is known** (`main` `2e838fb`):

- **The check named the one cause it knows.** The map's scan refused three
  times in two minutes: `the plate moved since plate-walls registered it: B2
  lies 11.7 µm from its registered centre (+4.5, +10.8) and C5 31.2 µm (+28.0,
  -13.9) [...]`. The plate had not moved: a new registration found B2 and C5
  within 1 µm of the first, and its check passed at 0.4 µm.
- **The walls were 1.19 mm out of focus.** The registration's wall frames were
  read at Z 4251.6–4251.8 µm, the refused checks' at 3063.5–3066.2 µm: the
  recipe had locked from the offset's floor (m2 §12.15, m5 §28.13). The new
  plate's registration and its check: 4252.6–4252.8 µm.
- **Both records hold the Z of each wall frame** (`WallFrame.z_um`, §17.9.4,
  #837): the check reads Z after each frame and never moves it (§27.4), so its
  frames share one Z, and `plate-walls` moves no Z either.
- The normal differences between the two are tens of µm: the eye against a
  lock about 12 µm (Ti2-E session 10), the bottom between the wells of one
  plate up to 31 µm (#777), an engage's band 50 µm (`max_engage_excursion_um`
  at the Ti2-E). A late Z read is 8 µm (#838).

**Decisions:**

- **D6. Before the verdict, Z.** A check that would refuse (`worst_um >
  max_shift_um`), run under the registration's objective (`setup.objective ==
  setup.plate_objective`), compares the median Z of its own wall frames with the
  median Z of the registration's wall frames of the wells it measured. More than
  `Z_APART_UM = 50.0` apart, it raises **`WallsAtAnotherZError`** (a
  `PluginRunError`, not a `PlateMovedError`), with:
  `the walls were imaged at Z {check:.1f} µm, {apart:.1f} µm from the
  {registered:.1f} µm plate-walls imaged them at under {objective}, so this
  check cannot tell whether the plate moved: focus on the cells again, then
  check again; if the cells were already sharp, the registration was not:
  {again}; it measured {wells}`, where `{again}` is `setup.again`, `{objective}` is
  `objective_text(setup.objective)` and `{wells}` is the list `_moved` makes
  (`B2 lies 11.7 µm from its registered centre (+4.5, +10.8) and C5 31.2 µm
  (+28.0, -13.9)`).
  - *Amended by #1090 (2026-12-31)*: the text said `check again; out of focus
    it measured {wells}`, which blames the check. Two medians apart do not say
    which side was out of focus: a registration imaged out of focus, then
    checked in focus, sent the operator to focus again on cells already sharp.
    The text now gives both answers, the check's first, as it is the one seen
    (2026-12-09). `setup.again` is what the verdict's own refusal says to do,
    so the scan's and the tool's words stay their own.
  - The registered Z and the registered centre of a well come from one record: a
    `walls.wells` that names a well twice (no smc writes one) gives its last fit
    to both, and its frames count once.
  - The median, so that one late read among a check's frames moves nothing.
  - 50 µm: above every normal difference listed, and the case met lay 1186 µm
    away. Chosen, not measured; revisited when a check at the stand comes near
    it.
  - Unchanged, and no Z said: a check that passes (a fit that held is a fit); a
    check under another objective than the registration's (Z differs by the
    turn there); a frame record with no Z on either side (a record from before
    #837, a stand with no focus drive), which is unknown and never guessed.
  - Not chosen: *a `PlateMovedError` with a Z clause first*: the scan answers a
    `PlateMovedError` by registering again (§27.4), which is not the answer.
  - Not chosen: *refuse before the walk when Z is far from the registration's*:
    the check would refuse a plate at another plane that it can measure, and a
    check that passes says what the operator needs.
- **D7. The scan passes it as it passes the verdict** (§27.5): its own advice is
  the whole answer, `AUTOFOCUS_LEFT_OFF` is added when the scan switched the
  autofocus off, and `_CHECK_FAILED`'s way past the check (`check_plate=false`)
  is **not** added: scanning without the check would take every field out of
  focus (109 at the map of 2026-12-09). The tool (§27.6) raises it as it is.

**Interfaces:** `plate_check/loop.py`: `Z_APART_UM: Final = 50.0`, `class
WallsAtAnotherZError(PluginRunError)` (exported), and `CheckSetup` gains
`registered_z_um: float | None` (last field), set by `prepare_check` from the
registration's frames of the chosen wells (no signature change); `run_check`
raises it before `PlateMovedError`. `scan/plugin.py`: `_check_the_plate`
catches `(PlateMovedError, WallsAtAnotherZError)` in the verdict's branch.

**Tests**: `tests/test_plate_check_demo.py` and
`tests/test_scan_plate_check_demo.py`, named in #1045's plan.

**Failure modes**: FM-09 and FM-222 (one message, many causes), FM-64, FM-98,
FM-142.

## 28. The fields a selection chose, scanned at another objective (#637)

The owner, after Ti2-E session 6: use the fast 10× scan to set up the 40×
positions. A whole well at the 40× is about 1500 fields and a quarter of an
hour; the 10× says where it is worth going. #636 writes the selector
(`low-mag-survey`, algorithms §5) that `route` runs on the 10× scan with the
40× as its imaging objective; this section has `scan-plan` plan the fields
that route chose, and `scan` visit them as it visits any plan. It is
additive: a parameter of `scan-plan`, an optional field of `PlannedField` and
of `ScanPlanResult`, a slot model, a function of `objectives.py`, an optional
class attribute the runner reads, `route`'s bound on `fields_per_well`, a
line of `scan`'s `assumed` and the plan's card on the page. No layer
interface changes.

### 28.1 What was measured (2026-11-26, planning #637)

On `main` `82fdfff`, Python 3.13.0, useq-schema 0.9.2, numpy as pinned, in
throwaway scripts (not committed):

- **A plan with no grid.** `WellPlatePlan.well_points_plan` takes a
  `GridRowsColumns`, a `GridWidthHeight`, `RandomPoints` or one
  `RelativePosition`: no list of points per well. `plate.to_plan(selected_wells=
  well_indices(plate.plate, ("B3", "B2")), well_points_plan=
  useq.RelativePosition(x=0.0, y=0.0))` validates; a `ScanPlanResult` holding it,
  with `rows=1`, `columns=1`, `overlap=0.0` and fields anywhere in the wells,
  comes back equal from its JSON; its image positions are the wells' centres,
  named by the well. `well_centres_um` and `wells_to_scan` (`scan/algorithm.py`)
  read it, wells in a non-raster order included. Nothing outside `scan_plan/`
  reads `plate_plan.image_positions` or `well_points_plan`; `rows`, `columns` and
  `overlap` are read by the page's plan card only (`scan_plan_card_lines`).
- **One record per plugin (§1.7).** A 40× `scan-plan` run in the document of the
  10× scan replaces the plan the route there rests on, so the route turns stale,
  and a plan that had read that route would turn stale in its turn the next time
  route runs (`RunDocument._stale` follows the reads): a cycle. The selection is
  read from another document, as §21.12's focus map is (copy the run document
  right after the 10× scan, #688 item 5).
- **Where a stop is.** `RouteResult.objective` is the imaging objective, whose
  footprint the fields have; their positions are in the frame of the **scan's**
  objective (`route/plugin.py`, `_imaging`; §18.3: `route` to another objective
  applies no offset). The 10× scan's objective is its `scan-plan`'s `objective`.
- **`route` at a whole 40× well.** Touching fields of 402.1 × 404.1 µm (#636's 40×
  field) in a disc: 885 fields at 800 µm from the wall of a 15.66 mm well (#636
  counted 885 in C4), 1101 at 0 µm, 2029 in a disc of 10.5 mm. `order_route`
  (nearest neighbour, then 2-opt) on them in a shuffled order: 0.08 s, 0.14 s,
  0.33 s; `first_overlap`: 0.006 s, 0.010 s, 0.021 s. `choose_fields`
  (`most-cells`) with `n=2000` over a 40× lattice at a quarter field: 0.08 s on
  7 000 cells, 0.17 s on 60 000; it stops near 480 fields either way (no further
  field holds a new cell). An Apple laptop.
- **The demo.** On `demo-sample`, `XYStage.limits_um()` is `None` and every
  `ObjectiveTurret.offset()` has `xy_um=None` (no `[objectives]`).
  `tests/plate_check_stand.py`'s profile puts the 10X at `(5.0, -2.5)` and the 40X
  at `(-32.5, 9.75)` from the 20X, with the same shifts in `[sample]`: a shift
  10X → 40X of `(-37.5, 12.25)`. The Ti2-E's profile holds `xy_soft_limits_um =
  [[-49000, 49000], [-29000, 29000]]`.

### 28.2 Decisions

- **D1. The fields are a `route` of another run document, named by
  `scan-plan`'s `fields_from`.** `scan` still reads one plan and is unchanged
  but for a line (D6): the estimate, the page's map, `cells`, `density` and a
  later `route` all read the plan's fields. The route is the selection because
  `route` already runs the selector, checks its choices (algorithms §5.5) and
  records its counts and measures.
  - Not chosen: *a parameter of `scan`*: a second place that says which fields
    are imaged, free to disagree with the plan the rest reads.
  - Not chosen: *the route of the same document*: the cycle of 28.1.
  - Not chosen: *`scan-plan` calling a selector itself*: a selector reads a scan
    and its cells, which a plan of the 40× does not have, and `route` owns the
    checks.
- **D2. The wells are the plan's, the order within a well the selection's.**
  The planned wells are the wells `wells` names, in `scan-plan`'s order
  (`order_wells`, `serpentine` as today), that hold at least one stop; a well's
  fields are its stops in the route's `order`. A well is visited in one piece:
  the scan switches the autofocus off at each well's first field, checks the
  plate and anchors the map per well, and an orderer may interleave wells
  (algorithms §5.3), which the plan does not follow across wells.
  - A named well with no stop is **left out of the plan** (`wells`,
    `plate_plan`, `fields`) and listed in `selection.wells_without_fields`: the
    scan never meets a planned well with no field (§21.12.5's anchor pass and its
    check 3 index every planned well; noted at the review of PR #682). A stop of
    a well not named is left out and counted in `selection.fields_left_out`.
- **D3. XY only, moved by the offset between the two objectives.** Each stop's
  `x_um`, `y_um` plus `shift_between(source, objective, turret)` (28.4), where
  `source` is the objective of the selection's scan plan: the profile's offsets
  (m2 §13), by §18.2's rules. The stops' `z_um` and `pfs_offset` are never read:
  they are the 10× scan's (#604 item 2, #636); the Z at each field is `scan`'s,
  `cell_focus=map` with the same document as `focus_map` being the one meant
  (§21.12). A shift measured as the difference of two scans (#636: `(+64.9,
  +167.3)` µm on 2026-11-24) is never applied (FM-207).
- **D4. Everything is checked before the plan is written**, so that `scan` never
  starts on a field it should not visit: the route and the plan it rests on are
  usable; they were made on this document's registration of the plate; the
  route's fields are of the plan's objective; every centre, moved, is inside its
  well and inside the stage's soft limits; at most `MAX_FIELDS_PER_WELL` fields a
  well; at least one field. The camera matrix is the plan's own (§7.3, §23),
  unchanged.
- **D5. `route` chooses up to 2000 fields a well** (was 500): a whole 24-well
  well at the 40× is 1544 fields (§21.12), 885 inside an 800 µm margin (#636).
  The cost is measured (28.1). A plan from a selection holds at most
  `MAX_FIELDS_PER_WELL = 10_000` fields a well, the grid's own most (100 × 100,
  §7.3).
- **D6. What the records say.** The plan carries `selection` (where, when, which
  selector, the shift, the wells it left out) and each field its `stop`; `scan`'s
  `assumed` gains one line saying the rest of each well was not scanned. `cells`,
  `density` and `route` read the plan and the frames as they are: `density`'s
  area is the union of the frames taken (§10), so it is the density of what was
  scanned; a later selector reads `scan.plan.selection`.
- **D7. `fields_from` naming the document the run writes is refused before
  anything is written** (FM-272): the stage's `running` record replaces the plan
  the route rests on, the route turns stale and the plan is lost. `scan-plan`
  declares it in `reuses_from`, and a new optional class attribute names the slot
  read there (28.7), so the refusal's text says what it is.
- **D8. The page** draws a plan from a selection as any plan (its fields); its
  card names the selector instead of a grid (28.9). Choosing `fields_from` on the
  page is #634's.

### 28.3 The slot — `slots/scan_plan.py`

`PlannedField` gains, last:

```python
class PlannedField(SlotValue):  # gains
    stop: str | None = None  # the route stop it came from (D6)
```

```python
class PlanSelection(SlotValue):
    run_doc: str  # fields_from as typed, forward slashes, never resolved (FM-24, FM-50)
    route_attempt: str  # the attempt of the route record read
    measured: str  # its finished_utc to the second, or "at an unknown time"
    selector: str  # the record's params' selector; "most-cells" when it has none
    source_objective: str | None  # the objective of the selection's scan plan
    shift_um: tuple[float, float] | None  # added to every stop; None: not applied
    wells_without_fields: tuple[str, ...]  # named wells with no stop, plan order
    fields_left_out: int = Field(ge=0)  # stops of wells not named
```

`ScanPlanResult` gains, last, `selection: PlanSelection | None = None`.
`PlanSelection` is exported from `slots/__init__.py`. A wrap serializer on
`PlannedField` drops `stop` when `None`, and one on `ScanPlanResult` drops
`selection` when `None` (as `RoutePosition` and `ScanResult` do): a grid plan is
written byte for byte as before, so an older smc still reads it (FM-107). A plan
from a selection has `rows=1`, `columns=1`, `overlap=0.0`, and `plate_plan`
holds the planned wells with `well_points_plan=useq.RelativePosition(x=0.0,
y=0.0)`: `fields` is the truth, as for every plan. A field's `name` is
`<well>_<index:04d>`, `index` from 0 in each well in visiting order, so the
frames' files follow §8's rule.

### 28.4 Pure functions — `scan_plan/selection.py` (new), `objectives.py`

```python
MAX_FIELDS_PER_WELL = 10_000


@dataclass(frozen=True, slots=True)
class ChosenFields:
    wells: tuple[str, ...]  # the planned wells, in the given order
    fields: tuple[PlannedField, ...]  # in visiting order
    wells_without_fields: tuple[str, ...]  # given wells with no stop, given order
    fields_left_out: int  # stops of wells not given
    wells_left_out: tuple[str, ...]  # their wells, in the order first met


def chosen_fields(
    positions: Sequence[RoutePosition],
    wells: Sequence[str],
    *,
    shift_um: tuple[float, float],
    geometry_of: Callable[[str], WellGeometry],
    xy_limits_um: tuple[tuple[float, float], tuple[float, float]] | None,
) -> ChosenFields: ...
```

- The stops sorted by `order`; for each given well, its stops in that order;
  each centre is `(x_um + shift_um[0], y_um + shift_um[1])` (`(0.0, 0.0)` when
  the shift is not applied: the caller says so); `geometry_of(well).contains`
  (§3.2) of the centre, else `ValueError`: `field <stop> of the selection lies at
  (<x>, <y>) µm in the plan's frame, outside well <well>: check the offsets of
  the profile's [objectives], or run route again` (one decimal); with limits
  `((x_lo, x_hi), (y_lo, y_hi))`, `lo <= v <= hi` on both axes (the layer's own
  test), else `field <stop> of the selection lies at (<x>, <y>) µm, outside the
  stage's soft limits x [<x_lo>, <x_hi>], y [<y_lo>, <y_hi>] µm` (`:g`); more
  than `MAX_FIELDS_PER_WELL` stops in a given well: `the selection holds <n>
  fields in <well>, more than 10000 a well`. The first offending stop in visiting
  order is named. No stop at all in the given wells returns empty `wells` and
  `fields`: the plugin's refusal names the document.

```python
def shift_between(
    origin: str | None, target: str | None, turret: ObjectiveTurret | None
) -> tuple[tuple[float, float] | None, str | None]: ...
```

In `objectives.py`, beside `plate_for_objective` and by its rules, for
positions rather than a plate; the shift and the line, in this order:
1. `origin == target` (both `None` included): `((0.0, 0.0), None)`;
2. `origin is None`: `None`, `the selection's scan did not record its
   objective: no offset between objectives is applied for <target>`;
3. `target is None`: `None`, `the objective in use is unknown: the selection's
   positions are <origin>'s, and no offset between objectives is applied`;
4. `turret is None` or `objective_shift_um(turret.offset(origin),
   turret.offset(target))` is `None`: `None`, `the offset between <origin> and
   <target> is not measured (the profile's [objectives]): the selection's
   positions are <origin>'s, not corrected`;
5. otherwise `(shift, None)`.

### 28.5 The plugin — `scan_plan/plugin.py`

```python
class ScanPlanParams(PluginParams):  # gains, after calibration
    fields_from: Path | None = Field(
        None,
        description=(
            "A run document holding a route: plan the fields it chose instead of "
            "a grid (relative to the working directory, as from_run_doc). Copy "
            "the document after the survey scan and give the copy."
        ),
    )
```

A third model validator: with `fields_from`, `rows` or `columns` given, or
`coverage`, `overlap` or `clip_to_well` other than its default, is a
`ValueError`: `fields_from plans the fields a selection chose: <names> are not
read with it; leave them unset` (the names in field order, `, `-joined).
`ScanPlanPlugin.reuses_from = ("fields_from",)` and `reuse_slots =
{"fields_from": "route"}` (28.7).

**The run.** Unchanged up to the camera basis and `fov_um` (the wells, the
objective, the frame's plate, the shape, the matrix); with no `fields_from`,
unchanged to the end. With it, before the grid would be laid, a helper
`_selection_given(name, path, ctx, microscope, framed, wells, objective, fov_um)`,
each refusal a `PluginRunError` of `scan-plan` raised outside any handler (FM-98),
`where = path.as_posix()`, in this order:
1. **The route**, read as `calibration_from` reads a calibration (§20.3):
   `RunDocument.load` (`<where>: <reason>`), `unusable("route", profile=...,
   dry_run=ctx.dry_run)` (`in <where>: <reason or 'it holds no result'>`), the
   result validated as `RouteResult` (`the route in <where> is not one this smc
   reads; run route again there`).
2. **The selection's plan**, the same way with `scan-plan` and `ScanPlanResult`
   (`the scan plan in <where> is not one this smc reads; run scan-plan again
   there`).
3. **The registration**: that plan record's `reads["plate"]` attempt against
   `ctx.document.provider("plate")`'s: `the selection in <where> was chosen on
   another registration of the plate (<a or none> against this run's <b or
   none>)`, as §21.12.5's check 2.
4. **The footprint**: `route.objective` against the plan's `objective`: `the
   selection in <where> chose fields of <a>, the plan is for <b>: run route
   there with objective=<b>, or plan for <a>` (`an unknown objective` for
   `None`).
5. `shift_between(source_plan.objective, objective, turret)`; the limits from
   `microscope.get(XYStage)` (`None` for no stage or no limits);
   `chosen_fields(route.positions, wells, shift_um=shift or (0.0, 0.0),
   geometry_of=lambda w: well_geometry(framed.to_plan(), w), xy_limits_um=...)`,
   its `ValueError` the refusal's text.
6. No field: `the selection in <where> holds no field in the wells named
   (<params.wells>); it chose fields in <its wells, at most 8, then "… <m> more">`.

Then `plate_plan = framed.to_plan(selected_wells=well_indices(plate.plate,
chosen.wells), well_points_plan=useq.RelativePosition(x=0.0, y=0.0))`, the
estimate on `chosen.fields` as §7.4, `wells=chosen.wells`, `rows=1`,
`columns=1`, `overlap=0.0`, and `selection` filled. INFO: `<n> fields in <k> wells
chosen by <selector>, from <where> measured <when>; shift <shift or 'not
applied'>`.

**`assumed`**, in this order: the frame's lines (§18), the selection's, the
basis's, the timings', the estimate's. The selection's:
- always: `the fields are the <n> that selector '<s>' chose in <where>
  (measured <when>), each well's in the selection's order`;
- the line of `shift_between`, when it has one;
- when `wells_without_fields`: `no field was chosen in <k> of the wells named:
  <first 8>` and `, … <m> more` beyond eight;
- when `fields_left_out`: `<n> fields of the selection lie in wells not named
  and were left out: <first 8 of wells_left_out>` and `, … <m> more`;
- when `route.fov_um` differs from the plan's `fov_um` by more than
  `FOV_TOLERANCE = 0.01` (chosen) of the plan's on either axis: `the selection
  sized its fields <w> × <h> µm, the plan's are <w'> × <h'> µm: neighbouring
  fields may overlap or leave a gap` (`:.1f`);
- when no limits were read: `the stage reports no soft limits: the selection's
  fields were not checked against its travel`.

The lines that hold no path are at most `ASSUMED_LINE_CHARS` (160) with wells
of three characters (FM-205); those that hold a path are as long as it is, as
§21.12.5's.

### 28.6 `route` — `route/plugin.py`, `route/algorithm.py`

`RouteParams.fields_per_well` is `Field(10, ge=1, le=2000)`. The comment of
`_OVERLAP_BLOCK` says 2000 fields a well (4 000 000 pairs, four blocks). Nothing
else changes.

### 28.7 The runner — `runner.py`, `api.py`

A plugin may declare the optional class attribute `reuse_slots: Mapping[str,
str]` (read with `getattr`, as `reuses_from`), field to the slot it reads in
that document; a field of `reuses_from` absent from it reads the plugin's own
slot. `check_run_doc`'s refusal is unchanged for its own slot; for another
slot: `<field> names the run document this run writes (<path>), where this run
replaces the <provides> that its <slot> was made from: name a copy of it or
another run document (nothing was written)`. A `reuse_slots` key that is not in
`reuses_from` raises `AttributeError`, as a misspelt `reuses_from` name does.
`api.py`'s docstring names the attribute.

### 28.8 The scan — `scan/plugin.py`

When `plan.selection` is not `None`, `assumed` gains, last: `the plan's <n>
fields in <k> wells were chosen by selector '<s>' in <run_doc>: the rest of each
well was not scanned`. Nothing else changes: the scan visits `plan.fields`.

### 28.9 The page — `ui/guide.py`

`scan_plan_card_lines` of a plan with `selection`: the fields line is `fields:
<n>, chosen by selector '<s>' in <run_doc>`, with `; none in <k> of the wells
named` when `wells_without_fields`; the field line has no overlap (`field: <w> ×
<h> µm at <objective>`). The wells and the estimate lines are unchanged; still
four lines.

### 28.10 Docs

`docs/plugins/scan-plan.md`: the parameter's row, and a section *The fields a
selection chose, at another objective*: the 10× scan, `cells`, `route
--param objective=<40×> --param selector=... --param fields_per_well=...`, copy
the run document (`run-10x.json`), turn the 40× in (`smc objective set ...
--confirm`), `scan-plan --param objective=<40×> --param wells=all --param
fields_from=run-10x.json` (with `calibration=` as §23), `scan --param
cell_focus=map --param focus_map=run-10x.json --param autofocus=off`; what is
refused, what is assumed, and that until the profile holds the 40×'s offset
(#548) the fields land where the 10× saw the objects, uncorrected.
`docs/plugins/route.md`: the bound. `docs/plugins/scan.md`: the line of 28.8.

### 28.11 Tests

- `tests/unit/test_scan_plan_selection.py` (new, pure; stops built as
  `RoutePosition`s, a 96-well plate turned 1.5°, the shift `(-37.5, 12.25)`):
  the order within a well is the route's and the wells' the given one, with the
  route's order interleaving two wells; a named well with no stop listed and
  left out; stops of a well not named counted, their wells listed; every centre
  is the stop plus the shift, written from the numbers (FM-203); a centre outside
  its well after the shift refused by its stop, one inside before the shift; a
  centre outside the limits refused by its stop and one on the limit kept; no
  limits checks nothing; 10 001 stops in a well refused and 10 000 kept; names
  `<well>_<index:04d>` with their `stop`; the params' third validator, each
  field from both sides.
- `tests/unit/test_objective_offsets.py`: `shift_between`'s five rules and their
  exact lines.
- `tests/unit/test_slots.py`: `SAMPLES` gain `PlanSelection` and a plan with
  `selection` and a field with `stop`; a grid plan dumps neither key; a dump
  without them loads.
- `tests/unit/test_plugin_runner.py`: a reuse of another slot is refused with its
  text and the document byte-identical; a `reuse_slots` key not in
  `reuses_from` raises.
- `tests/unit/test_route_params.py`: 2000 allowed, 2001 refused, `le=2000`
  described.
- `tests/unit/test_preset_from_document.py`: a `scan-plan` case with
  `fields_from` (a path with a backslash and a space, FM-190).
- `tests/unit/test_ui_guide.py`: the card of a plan from a selection.
- `tests/test_scan_plan_selection_demo.py` (new, `pytest.mark.demo`;
  `plate_check_stand`'s profile, so the shift is non-zero and anisotropic and
  the camera turned and mirrored): the acceptance walk (registration, a 10× plan
  of two wells, `scan`, `cells detector=blobs`, `route objective=<40X>
  fields_per_well=3`, the copy, the 40X turned in, `scan-plan fields_from=`,
  `scan`): the frames are the stops, well by well in the route's order, each at
  its stop plus `(-37.5, 12.25)` within the landing tolerance, and the plan's
  `selection` names the copy as typed and the route's attempt read from its raw
  JSON (FM-124); the refusals of 28.5's steps 3, 4, 5 (a well, the limits, from a
  profile with `xy_soft_limits_um` that leaves one stop out) and 6, each with the
  stage where it was; `fields_from` naming the document refused with the
  document byte-identical (FM-272); a dry-run route refused for a real plan;
  `plate_check_stand.profile(forty=False)`: the positions unshifted and the line.
- `tests/test_scan_demo.py`: a `cell_focus=map` scan of a plan whose selection
  left one of two named wells without a field: the plan lists one well, the scan
  ends `done`, only that well is anchored, `assumed` holds 28.8's line (the
  review of PR #682).

**Failure modes**: FM-24, FM-50, FM-73, FM-98, FM-107, FM-124, FM-125, FM-190,
FM-203, FM-205, FM-207, FM-216, FM-229, FM-272 (whose *check* gains the reader
of another slot that rests on the one the stage replaces).

### 28.12 Not verified (for the owner)

At the Ti2-E, after #548 has put the 40×'s offset in the profile: a 10× scan of
two wells with PFS locked, `cells`, `route` with `low-mag-survey` (#636) at the
40×, the copy, then `scan-plan fields_from=` and `scan cell_focus=map` at the
40×: the objects the 10× chose are inside the 40× frames (at 2026-11-24's
difference of about 180 µm they would sit near a frame's edge without it), and
the time a field against §21.12.2's 0.4–0.75 s.

## 29. The 40×'s start plane against the registration's focus (#731)

At the Ti2-E (session 7, #737 F10, F16) the operator focused the 40× by eye on
a plane 47 µm above the cells on the glass, and the 40× scan, its route and its
NIS-Elements list were all taken there: nothing in smc could tell. Every 40×
plane of cells or beads seen at that stand lay *under* the 10×'s focus; the
wrong one lay *above* it. This section has `plate-walls` record the Z it ran
at, the profile say under which objective's focus another objective's glass
plane lies, and `scan` refuse a start above that focus before anything moves.
It is additive: a profile section, an optional field of `PlateResult`, a
parameter of `scan`, a pure function of `objectives.py` and lines of `scan`'s
`assumed`. It moves nothing new and reads one Z in each of the two tools. The
layer still applies no Z offset (m2 §13.2): the registration's Z is compared
with, never moved to. **Merging this section answers #731's open questions**
(29.1, 29.2). Finding the plane rather than checking it is #760; the page's
part is #759.

### 29.1 What is known (2026-12-03, planning #731)

On `main` `494ae74`, from the session reports (#550, #620, #737), the demo's
sheet of 2026-12-02 and the run documents in `local/scans/` (private), with
throwaway scripts (not committed). Z is `ZStage.position_um()`'s reading,
after the stand's own correction of a turn (−47.3 to −50.0 µm to the 40×, m2
§13.1); smc and NIS-Elements read one Z scale (F16).

- **Every 40× plane of cells or beads lay under the 10×'s focus; the one wrong
  plane lay above it.**

  | Session, well | 10× reference (µm) | 40× plane (µm) | 40× − 10× (µm) | How the 40× plane was found |
  |---|---|---|---|---|
  | 5, C3, beads in water | 4220.98, sharp under the 10×'s lock | 4161.14 | −59.8 | by eye |
  | 6, practice plate, C3, beads in water | 4227.08, by eye | 4149.96 | −77.1 | by eye |
  | 6, cells, B4 | the 10×'s lock map | 17 sweep peaks | −81.3 (median) | sweeps about the operator's focus (§21.12.1) |
  | 6, cells, C3 and C4 | the 10×'s lock map | the fixed-Z scans | −129.7, −129.2 | by eye |
  | 7, plate 1, C5 | 4195.02, by eye | 4172.02 | −23.0 | the first sharp plane met from 4150 µm |
  | 7, plate 1, C5 | 4195.02, by eye | **4222** | **+27.0** | by eye from 4015 µm: **the wrong plane**, NIS sharp at 4174 |
  | 7, plate 2, B5 | 4196.54, by eye | 4160.5–4160.9 | −35.8 | by eye from below; 903 singles in 1201 frames |
  | demo of 2026-12-02, B2 and C2 | by eye | the first sharp plane | about −20 to −25 | the owner's sheet |

- **The difference is not a constant of the stand** (#731's second question):
  −23 to −36 µm on session 7's plates and the demo, −60 to −130 µm in sessions
  5 and 6, on the same plate model. §21.12.1 found the same and decided that it
  is measured where it is used (FM-207). Only its sign held, at every visit,
  and the wrong plane is the one reading of the other sign.
- **The 10×'s own focus moves by several µm.** At C5's centre the 10× read
  4195.02 µm by eye before the turn, and 4204.2 µm (the 10× scan's reads,
  4204.18–4204.34) after the operator later focused up to the glass at the 10×.
  Against either reading, the good 40× plane lay 23 to 32 µm under it and the
  wrong one 18 to 27 µm above it.
- **The bottom differs from well to well.** Under the 10×'s lock (session 6,
  `run-10x.json`), the median Z of a well's 109 locked frames is 4261.1 (C3),
  4266.7 (B3), 4266.8 (C4) and 4272.5 µm (B4) on the cells plate, and 4236.3
  (C3) and 4267.6 µm (C2) on the practice plate: 11 µm and 31 µm across the
  wells of one plate. A reference read in one well and a start in another carry
  that difference.
- **Plate 1's frames at 4221.3 µm** (#731's third question; `scan/09d0d40b992f/C5`,
  `C5_0060` and `C5_0084` read by eye): sparse, small, round, sharp-edged
  objects of about 5 to 10 µm, and no spread cell. That fits cells or debris
  in suspension. `cells` called 55 of them single in 169 frames.
- **What smc records today.** `plate-walls` reads no Z and `PlateResult` holds
  none: no slot records a focus under the registration's objective. `scan`
  reads Z per field, and as the sweep's centre with `cell_focus` (§21.6).
- **The profile.** `[objectives.offsets] z_offset_um` exists (m2 §13.3), but
  only `smc objective offset --write` writes `[objectives]`, from
  `objective-offsets`, which measures no Z; a hand-written table is refused.
  `[condenser] for_objective` (m2 §14.6) is the shape of a map keyed by the
  turret's labels with its provenance.
- **The demo** (`Profile.demo()`, measured): Z reads 0.0 µm when the stand
  opens, soft limits [−1000, 1000] µm, jog limit 100 µm; the 10X is in place and
  the autofocus is off; `move_to_um(50.0)` reads back 50.0.
  `Profile.demo().model_copy(update=...)` with `Microscope.from_core` gives a
  stand with another section (`tests/test_condenser_demo.py`). `override(ZStage,
  ...)` takes a wrapper that defines the seven methods of `ZStage`, and refuses
  one that delegates through `__getattr__` (`TypeError`: the protocol check).
- **The texts' length.** The refusal of 29.6 with the Ti2-E's labels is 424
  characters as `str()` of the `PluginRunError` (`scan:` and the reason), under
  the 600 the page's result card shows (#754).

### 29.2 Decisions

**D1. smc checks the start against the registration's focus, by its sign
only.** It answers #731's first question with the one fact that held at every
visit: under the 40×, the cells on the glass lie under the 10×'s focus. A start
above that focus is refused before anything moves.
- Chosen: *a check of the sign* (#731's option 3), made a stop as the
  `/hardware-session` checklist has made it since #739.
- Not chosen: *the expected difference within a bound* (option 1): the
  difference ran from −23 to −130 µm (29.1), and it is a difference of two
  measurements (FM-207); any bound would be guessed.
- Not chosen now: *a sweep up from below that keeps the first plane with
  structure* (option 2), which would find the plane, not check it. No stack at
  the stand spans both planes, so its reach, its step and its rule for "the
  first plane" would all be chosen. The glass's underside lies roughly 110 µm
  under its top for a dry objective (an estimate: about 170 µm of glass over an
  index of 1.52), and a sparse field can be flat (§21.11). It is #760, after a
  visit records the stacks (29.10).

**D2. The reference is the Z `plate-walls` ran at.** The operator focuses at
the registration's objective before recording the wells (*Z_eye10* on the
demo's sheet), and the walls are imaged in that plane. `plate-walls` reads Z
once, after its autofocus switch-off and before its first move, and records it
in the plate. When that switch-off switched an autofocus off, Z is where PFS
held it: a search's (FM-154) or a stored offset's plane (FM-118), not a focus
by eye. Then no Z is recorded. `plate-registration` and `plate-finding` record
none.
- Not chosen: *a step of its own that records the focus* (a button, a
  command): one step more in a set-up the owner finds far too long (#733), for a
  Z the registration already stands at.
- Not chosen: *the 10× scan's frames*: the 40× scan often has none before it
  (session 7, plate 1).

**D3. The profile says under which objective's focus an objective's glass
plane lies.** The sign is the Ti2-E's, for its 10× and 40×. There is no data
for its 4× and none for the Zeiss. That is stand knowledge, so it is a profile
section, `[focus_plane] glass_under_focus_of`, with its provenance. A stand
whose profile names none is not asked: no check and no line. It is not in
`[objectives]`, which `smc objective offset --write` alone writes (m2 §13.3).
- Not chosen: *the direction from the magnification* (the pixel sizes). It
  comes from the stand's parfocal setting, not from the optics, and another
  stand may have the other sign or none.
- Not chosen: *a default of `scan`*: stand knowledge in a plugin.

**D4. Above is refused. At or under it passes, with a line that says what was
not measured.** `z_start > reference` refuses; equal or under passes. The
margin is 0: the nearest good plane lay about 20 µm under the reference (the
demo) and the wrong one 18 to 27 µm above it (29.1), and 0 lies between them.
The refusal names both Zs, both objectives and the way past: lower Z under the
glass and focus up to the first sharp plane, or `check_start_plane=false` when
the plane is meant. A pass is no proof that the plane is the glass's, and its
line says so.
- The bottom differs by up to 31 µm between wells (29.1), so a reference read
  in another well may refuse a good plane near it, or pass a wrong one. The
  refusal names the way past, and the next visit says how often (29.10).

**D5. `scan` checks once, before anything moves.** Dry run included: it only
reads. It comes after §8's checks, the resume refusal and the disk check, and
before §21.6's. It holds whatever `cell_focus` is: at a fixed Z every frame is
taken at the start's Z; `per-field` and `per-well` centre their sweeps on it
(§21.2 D2); `map` anchors every well on it (§21.12 D18).
- A `--resume` of a `map` scan does not check: its fields' Z come from the map
  and the anchor its first attempt read, and Z may now lie on a sweep plane
  (§21.12 D18). Any other `--resume` checks the Z read now, where its frames
  are taken.
- With the autofocus used (on and locked at the start), Z is the lock's plane,
  checked like any other: a lock at an offset set on the wrong plane holds the
  wrong plane. On and not locked is refused by §8 before this check.

### 29.3 The profile — `profile.py`, `[focus_plane]`

```python
class FocusPlaneSection(_Section):
    #: Objective label -> the label of the objective under whose focus its
    #: glass plane lies: a lower Z, as ZStage.position_um() reads it. Empty:
    #: no objective is checked (m3 §29).
    glass_under_focus_of: dict[str, str] = Field(default_factory=dict)
    #: When and in which sessions: "2026-12-01, session 7 (#737, F16) ...".
    measured: str = ""
```

`Profile` gains `focus_plane: FocusPlaneSection =
Field(default_factory=FocusPlaneSection)`. The validators, each a `ValueError`
that names the entry:
- a blank key: `glass_under_focus_of must name an objective by its turret
  label: give { "<objective>" = "<its reference objective>" }, not an empty
  one`;
- a blank value: `glass_under_focus_of[<key>] must name the objective under
  whose focus its glass plane lies, not an empty one; remove the entry to
  leave <key> unchecked`;
- a key equal to its value: `glass_under_focus_of[<key>] names <key> itself:
  an objective's glass plane is checked against another objective's focus`;
- a map with a blank `measured`: `glass_under_focus_of needs measured =
  "<date>, session N (#issue)": a relation nobody saw at the stand is a guess`.

The labels are not checked against the stand, as `[condenser]`'s are not: a
profile cannot know it. A label that names no objective is never matched, and
`scan`'s line says so (29.6).

`profiles/nikon-ti2.toml` gains, after `[condenser]`:

```toml
[focus_plane]
# Under which objective's focus each objective's glass plane lies (m3 §29): a scan at the key's
# objective refuses a start above the Z plate-walls ran at under the value's. The sign only: the
# 40x's cells or beads lay 23 to 130 µm under the 10x's focus at every visit, and the one plane
# seen above it held objects in suspension (#731). The 4x is not named: nothing is known.
glass_under_focus_of = { "3-Plan Apo LmbdD0.25 40x" = "2-Plan Fluor 10x" }
measured = "2026-12-01, session 7 (#737, F16), and the demo of 2026-12-02; sessions 5 (#550) and 6 (#620) agree"
```

The demo profiles name none. `profiles/README.md` lists the section after
`[condenser]`.

### 29.4 The plate — `slots/plate.py`, `plate_walls/plugin.py`, `objectives.py`

`PlateResult` (§3.2) gains, last:

```python
#: The Z plate-walls ran at, under `objective`: the operator's focus at the
#: registration (m3 §29). None: not recorded.
focus_z_um: float | None = None
```

A wrap serializer leaves the key out when it is `None`, as `ScanResult` leaves
out a check it did not make: a plate without it is written as before, and an
older smc still reads it (FM-107). `turned()` keeps it, since nothing moved
and its comprehension carries every field. `_translated` (`objectives.py`)
sets it to `None`: a plate moved into another objective's frame is labelled
with that objective, and the Z was read under the registration's (FM-216).

**`plate-walls`**: after `switch_off_autofocus` and `xy.position_um()`, before
the walk, when the stand has a `ZStage` (`microscope.get`) and the switch-off
switched nothing, it reads `position_um()` once. A finite read is recorded.
A `HardwareError`, or a read that is not finite, leaves it `None`, with a
WARNING: `plate-walls could not read Z for the registration's focus (<why>): a
scan at another objective will not check its start plane against it`. The
registration does not need Z, so neither ends the run. `MicroscopeHaltedError`
and `MotionStoppedError` pass (FM-64). No `assumed` line is added: `scan`
says why it did not check.

### 29.5 The comparison — `objectives.py`

Pure: a `PlateResult` and numbers in, no capability.

```python
@dataclass(frozen=True)
class StartPlane:
    objective: str  # the objective in place
    z_um: float  # Z read before anything moved
    # The objective under whose focus the profile puts objective's glass plane.
    reference: str | None
    # The Z plate-walls ran at under reference; None: not compared.
    reference_z_um: float | None
    why_not: str | None  # why it was not compared; None exactly when it was

    @property
    def above(self) -> bool: ...  # compared, and z_um > reference_z_um
    def text(self) -> str: ...


def start_plane(
    under_focus_of: Mapping[str, str],
    plate: PlateResult,
    objective: str,
    z_um: float,
) -> StartPlane | None: ...
```

**`start_plane`**:
- `None` when `under_focus_of` is empty (the stand is not asked, D3) or
  `plate.objective == objective` (one objective: nothing to compare);
- `z_um` not finite: `ValueError` (`Z <z> µm is not a number`);
- in this order, a `StartPlane` whose `why_not` is set:
  1. `objective` is not a key: `the profile's [focus_plane] does not say under
     which objective's focus the glass plane under <objective> lies`;
  2. `plate.objective` is not the key's value: `the plate was registered under
     <plate.objective, or "no named objective">, and the profile's
     [focus_plane] puts the glass plane under <objective> under <reference>'s
     focus`;
  3. `plate.focus_z_um` is `None`: with `method == "wall-images"`,
     `plate-walls recorded no Z for it (an smc before #731, a Z it could not
     read, or an autofocus it switched off)`; otherwise `a registration by
     <method> records no Z`;
- otherwise the compared `StartPlane`.

**`text()`**, the numbers to two decimals for a Z and one for a difference:
- above: `the start Z <z> µm lies <d> µm above the Z plate-walls ran at under
  <reference> (<r> µm), and the profile's [focus_plane] puts the glass plane
  under <objective> under that focus: this is probably a plane above the glass
  (#731)`;
- at or under: `the start Z <z> µm lies <d> µm under the Z plate-walls ran at
  under <reference> (<r> µm), as the profile's [focus_plane] has the glass
  plane under <objective>; whether it is the glass's first sharp plane was not
  measured` (`<d>` written with `+ 0.0`, so an equal Z reads `0.0`, not
  `-0.0`);
- not compared: `the start plane was not checked against the registration's
  focus: <why_not>`.

### 29.6 In the scan — `scan/plugin.py`

`ScanParams` gains, after `max_plate_shift_um`:

```python
check_start_plane: bool = Field(
    True,
    description=(
        "Before anything moves, at an objective whose glass plane the profile's "
        "[focus_plane] puts under the registration objective's focus, refuse a "
        "start Z above the Z plate-walls ran at (m3 §29): at the Ti2-E the plane "
        "above it held floating objects (#731)."
    ),
)
```

**Before anything moves**, dry run included, after `_check_disk` and before
§21.6's checks, one call of a module function,

```python
def _check_start_plane(
    ctx: RunContext,
    microscope: Microscope,
    plan: ScanPlanResult,
    params: ScanParams,
    *,
    resumed_map: bool,
) -> str | None: ...
```

which returns the line for `assumed` (or `None`) and raises the refusal. In
this order:
1. `plan.objective` is `None` or equals `plan.plate_objective`, or the
   profile's `glass_under_focus_of` is empty: nothing, no line.
2. `check_start_plane` false: the line `the start plane was not checked
   against the registration's focus (check_start_plane=false)`.
3. `resumed_map` (a `map` scan resumed from its checkpoint, `_resume`'s
   `resumed_map` not `None`): the line `the start plane was not checked: a
   resumed map scan keeps the anchor its first attempt read (m3 §21.12 D18)`,
   and no Z is read.
4. No `ZStage`: the line `the start plane was not checked: this stand has no
   focus drive`.
5. The plate, `ctx.upstream_or_none("plate", PlateResult)`. An `UpstreamError`
   gives the line `the start plane was not checked: the plate record cannot be
   read (<reason>)`, with no refusal: the plate check refuses it on its own
   terms (§27.5). `None` gives `the start plane was not checked: plate not
   read: <ctx.why_not_read("plate")>`. A plate whose `objective` is not
   `plan.plate_objective` gives `the start plane was not checked: the plan was
   made from a registration under <a>, the plate record is under <b>`
   (`objective_text`).
6. `z = z_stage.position_um()`. Its errors pass as §8's reads do. A read that
   is not finite is a `PluginRunError`: `the focus drive read Z <z> µm before
   the scan: not a number; nothing moved`.
7. `start_plane(profile.focus_plane.glass_under_focus_of, plate,
   plan.objective, z)`. When it is `above`, a `PluginRunError` whose reason is
   `plane.text()` followed by `; nothing moved: lower Z under the glass, focus
   up to the first sharp plane and run scan again, or run it with
   check_start_plane=false if this plane is the one meant`, raised outside any
   handler (FM-98). Otherwise its `text()` is the line.

Each line goes into `assumed` after the plate check's lines (its result's or
its skip's), before the focus step's. The lines of steps 2 to 5 and the
not-compared lines of step 7 are logged once at WARNING, as the plate check's
skips are; the compared pass at INFO. A refusal is not followed by a later
step's line: nothing ran.

### 29.7 For the page (interface for #759)

The page says the same while the operator focuses, before *Lay out the
fields*: it calls `start_plane(microscope.profile.focus_plane
.glass_under_focus_of, plate, objective, z_um)` with the plate record it holds,
the objective in place and the Z its tick already reads (no read of its own),
and shows `text()`, in the warning colour on the screen the operator looks at
when `above` (FM-270); nothing when it returns `None`. Where and in which words
is #759's plan. `check_start_plane` is in the expert view's `scan` form, as
every parameter is.

### 29.8 Docs

- `docs/plugins/scan.md`: the check, `check_start_plane`, the refusal and its
  way past, the lines;
- `docs/plugins/plate-walls.md`: the Z it records, and when it records none;
- `profiles/README.md`: `[focus_plane]`;
- `docs/design/failure-modes.md`: a new entry, *a plane chosen by eye at a
  higher objective that every later stage inherits*, its check being a
  comparison with a focus recorded under another objective, by the sign the
  profile states (the develop session takes the next free id).

### 29.9 Tests

- `tests/unit/test_profile_focus_plane.py` (new): empty by default; each of
  29.3's refusals; `profiles/nikon-ti2.toml` loads with the 40× under the 10×.
- `tests/unit/test_start_plane.py` (new), on `PlateResult`s built by hand with
  the Ti2-E's labels and Zs: 4222.0 against 4195.02 is above (`27.0 µm above`);
  4172.02 passes (`23.0 µm under`, `was not measured`); 4195.02 passes
  (`0.0 µm under`); `None` for an empty map and for one objective; each of the
  three `why_not`s, `seed` and `wall-images` both; `nan` and `inf` refused;
  the key absent from a plate's JSON without a Z, present and read back with
  one; `turned()` keeps it; `plate_for_objective` with a measured offset drops
  it, with the same objective keeps it.
- `tests/test_plate_walls_demo.py` (edit): Z moved to 3.0 µm before the run is
  recorded as `focus_z_um == 3.0`, stored in the record; an engaged
  `RecordingAutofocus` gives `None` and the key absent, with the autofocus's
  calls as today; a `ZStage` wrapper whose `position_um` raises `HardwareError`
  gives `None`, the WARNING and a run `done`; a halt from it passes.
- `tests/test_scan_start_plane_demo.py` (new), on the demo with a profile
  `model_copy` that sets `[focus_plane]` and a plate seeded under another
  objective than the plan's: Z 2.0 µm above the seeded Z is refused with
  nothing moved (the stage's moves and the camera's snaps counted, no frame
  written), dry run too, the text whole; 2.0 µm under passes with the line;
  `check_start_plane=false` passes with its line; no relation in the profile,
  and the plan at the plate's objective, give no line; a plate seeded without a
  Z gives the `why_not` line; a NaN Z read is refused; `_check_start_plane`
  called with `resumed_map=True` returns its line and reads no Z (a `ZStage`
  wrapper counts the reads).

**Failure modes**: FM-64, FM-98, FM-104, FM-107, FM-118, FM-154, FM-207,
FM-216, FM-263, FM-270 (for #759).

### 29.10 Not verified (for the owner)

At the Ti2-E: the refusal on a start focused above the glass, and a pass on the
first sharp plane met from below, in the same well as the registration's
focus and in another; how often the well-to-well difference of the bottom
(up to 31 µm, 29.1) refuses a good plane; and, for #760, `focus-on-cells`
stacks of 101 planes at 1 µm through both planes (cells, a sparse field, an
empty field) and once lower for the glass's underside.

### 29.11 Against the focus map, in a `map` scan (#777)

The recipe of m5 §28.8 locks the autofocus at the 10× before its map, so `plate-walls` switches it off
and records no Z (29.2 D2), and a `map` scan has nothing to check its start against. The map itself is a
better reference: its locked frames are the 10×'s focus **in each well**, where the plate's Z is one Z
read in the registration's last well (the bottom differs by up to 31 µm between wells, 29.1). So a `map`
scan checks the operator's start against the map's Z where the operator focused, by the same sign and the
same profile relation. **Fixed by #777's plan** (the owner, 2026-12-04); additive: a field of
`StartPlane`, a pure function, a check of `prepare_map` and one branch of `_check_start_plane`.

**D6. A `map` scan's start is compared with the map's Z under the operator, not with the plate's.** The
operator's start anchor `z_start - map.z_at(start_well, x0, y0)` (§21.12 D18, check 5) is exactly the
difference to compare: a start anchor above 0 is a start above the 10×'s focus there, refused as D4
refuses it (margin 0). The relation is the profile's `[focus_plane]`, between the scan's objective and the
map scan's objective (the copy's `ScanResult.objective`). The plate's `focus_z_um` is not read for a `map`
scan: the map's Z is measured in the very well where the operator focused.
- Not chosen: *both, the plate's and the map's*: two references that differ by the bottom's slope between
  two wells, one of which is taken in another well.
- Not chosen: *the start anchor's sign without the profile*: stand knowledge (D3).

**`objectives.py`**: `StartPlane` gains, last, `against: str = "the Z plate-walls ran at"`, the words its
`text()` uses for the reference in each of its two compared texts (`... lies <d> µm above <against> under
<reference> (<r> µm) ...`), so that §29.5's texts are unchanged byte for byte. And:

```python
def start_plane_on_map(
    under_focus_of: Mapping[str, str],
    map_objective: str | None,
    objective: str,
    z_um: float,
    map_z_um: float,
    well: str,
) -> StartPlane | None: ...
```

`None` when `under_focus_of` is empty or `map_objective == objective`; `ValueError` for a `z_um` or
`map_z_um` that is not finite (FM-104); a `why_not` when `objective` is not a key (29.5's first text) or
when `map_objective` is not the key's value: `the focus map was scanned under <map_objective, or "no named
objective">, and the profile's [focus_plane] puts the glass plane under <objective> under <reference>'s
focus`; otherwise the compared `StartPlane` with `against = f"the focus map's Z here in {well}"`.

**`scan/map_focus.py`**: `_Loaded` gains `objective: str | None` (the map scan's `ScanResult.objective`).
`prepare_map` gains the keyword `objective: str | None` (the plan's) and, **after check 5 and before check
6**, when not resumed and `groups` is not empty and `params.check_start_plane`: `start_plane_on_map(
microscope.profile.focus_plane.glass_under_focus_of, loaded.objective, objective, z_start, z_start -
start_anchor, start_well)`; `above` raises §29.6's refusal (`plane.text()` and the same tail, outside any
handler, FM-98); otherwise its `text()` (when not `None`) is kept on `MapFocus` as `start_plane_line` and
goes into `assumed` where §29.6's line goes. Dry run included: it reads nothing more than check 5 read.

**`scan/plugin.py`**: `_check_start_plane`'s step 3 becomes: a `map` scan, **resumed or not**, returns
the resumed line as today when resumed, and `None` when not (its check is `prepare_map`'s, D6). Steps 1
and 2 come first as today, so a profile with no relation, a plan at the plate's objective and
`check_start_plane=false` read as before.

**Tests** — `tests/unit/test_start_plane.py` (edit): `start_plane_on_map` with the Ti2-E's labels: a start
27.0 µm above the map is `above` and its text names `the focus map's Z here in C5`; 23.0 µm under passes;
equal passes (`0.0 µm under`); `None` for an empty relation and for a map at the scan's objective; the two
`why_not`s; `nan` refused for each Z; §29.5's texts unchanged (the `against` default).
`tests/test_scan_map_start_plane_demo.py` (new): on the demo with `[focus_plane]` set by `model_copy` and a
map document made by a locked scan of the rig (as `tests/test_scan_demo.py`'s map tests make one), a `map`
scan at the 40× started 2.0 µm above the map's Z is refused with nothing moved (moves and snaps counted),
dry run too; 2.0 µm under passes with the map's line in `assumed`; the plate's `focus_z_um` set far above
does not refuse a `map` scan (it is not read); `check_start_plane=false` passes with its line.

**Failure modes**: FM-98, FM-104, FM-207 (the difference is never carried: only its sign is checked),
FM-215 (the reference is read in the operator's own well).

## 30. The stand's measurements kept per stand and objective (#773)

ADR-0012 (*What is reused by default*) decides that a measurement of the stand is
kept on the stand's PC, outside any run folder and outside the repository, reused
by default with the date of its measurement, refused past an age limit per kind
that the profile gives, and checked on the plate before it is used. This section
fixes how, for the camera calibration, the one kind kept now: a store
(`smc/plugins/kept.py`, new), a profile section (`[kept]`), a check (pure
functions of `camera_calibration/algorithm.py` and the plugin's `from_kept`), and
what the recipe (#772) passes. It is additive: a module, a profile section with
defaults, a parameter whose default keeps today's behaviour, and one side effect of
a measurement that succeeds (it is kept). The objective offsets stay in the
profile (ADR-0012).

### 30.1 What was measured (2026-12-04, planning #773)

On `main` `d874683`, the demo stand with `SampleCamera` (384 × 512, 1 µm a pixel)
and a throwaway script (not committed). A calibration was measured with the camera
upright (step 96 µm); the camera was then replaced by one turned by the angle
named, and two probes of the kept step were taken, the content's shift searched
within a window around where the kept matrix puts it (the correlation of
`measure_shift_away_from_zero`, refined at 1/10 of a pixel the same way); the
matrix those two shifts give (`fit`) was compared with the kept one.

| Field, camera | Turn read (°) | Pixel size read (%) | Peak ratio in the window (X, Y) |
|---|---|---|---|
| textured plate, 0° | +0.000 | +0.000 | 20.2, 17.8 |
| textured plate, 0.13° (a week's drift, #737) | +0.060 | +0.000 | 17.5, 20.1 |
| textured plate, 0.4° | +0.477 | −0.003 | 17.5, 17.7 |
| textured plate, **0.9°** (sessions 5 to 6) | **+0.955** | −0.014 | 16.9, 15.0 |
| textured plate, −0.9° | −0.895 | −0.013 | 15.3, 13.9 |
| two cells over a still background (#625's camera), 0°, 6 fields | −0.17 to −0.18 | −0.52 to +0.53 | 3.5 to 4.7 |
| the same fields, **0.9°** | +1.02 to +1.08 | +0.04 to +0.09 | 3.7 to 4.7 |
| a cell left the frame on the Y probe (3 fields) | — | — | X 3.5 to 4.6, **Y 0.79 to 1.17** |
| no cell over a still background | — | — | 0.77, 0.68 |

- **A turn of 0.9° reads 0.9 to 1.1°, on a textured field and on a sparse one**;
  the kept calibration reads under 0.2° on both. A turn limit of 0.5° separates
  them on the demo with a margin of 2.5 or more either side. The demo's 96-px probe
  is the worst case: at the Ti2-E the step is a quarter of a 1200-px side, so the
  same sub-pixel error is three times smaller in degrees.
- **The pixel size of a sparse field reads ±0.5 %** (the still background pulls
  the peak by 0.3 to 0.7 px on a 96-px probe). A week's drift is 0.11 % (#737); a
  change of objective or of the magnifier lever is 50 % or more. The scale limit is
  1.5 %.
- **A window around the prediction needs no dense field.** The plain
  `measure_shift` reads every probe over the still background as zero (the camera's
  own pattern, FM-269); within the window, with zero shift excluded, two cells give
  a peak 3.5 to 4.7 times the best one outside it. A probe that lost its cells, or
  a field with none, gives a ratio near 1: unreadable, not a turned camera.
- The per-probe error `|measured − expected| / |expected|` was tried and is not
  used: on the sparse field it read 0.76 to 1.27 % with the camera upright, as much
  as a 0.4° turn on texture. The comparison of the two matrices is the measure.

### 30.2 The store — `smc/plugins/kept.py` (new)

```python
STAND_DATA_ENV = "SMC_STAND_DATA"


class KeptRecord(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    version: Literal[1] = 1
    kind: Literal["camera-calibration"]
    profile: str = Field(min_length=1)
    objective: str | None
    measured_utc: AwareDatetime
    run_doc: str | None
    result: dict[str, Any]


class KeptError(Exception):
    def __init__(self, label: str, reason: str) -> None: ...


class StandDataError(RuntimeError):
    value: str

    def __init__(self, value: str) -> None: ...


def stand_data_root() -> Path: ...
def kept_label(kind: str, profile: str, objective: str | None) -> str: ...
def kept_path(root: Path, kind: str, profile: str, objective: str | None) -> Path: ...
def keep(record: KeptRecord, *, root: Path | None = None) -> Path: ...
def read_kept(
    kind: str, *, profile: str, objective: str | None, root: Path | None = None
) -> KeptRecord | None: ...
```

- **Where.** `stand_data_root()` is `$SMC_STAND_DATA` when it is set and not
  blank (stripped; a blank one is no setting, FM-78), else
  `Path.home() / ".smc" / "stand-data"`, computed at the call, never at import.
  Outside any run folder and outside the checkout, as ADR-0012 asks. `root=None`
  in `keep` and `read_kept` means `stand_data_root()`. **The service and the
  expert's console must name the same folder**: the service runs as the lab
  account (`docs/ui/service.md`), the expert may run `smc run` as another, and two
  homes are two stores. So the service's `AppEnvironmentExtra` gains
  `SMC_STAND_DATA=C:\smc\stand-data`, and `docs/hardware/microscope-pc-setup.md`
  says to set it as a machine environment variable on a stand's PC. **A value that
  is not an absolute path, once `~` is expanded, is a `StandDataError`** (a
  `RuntimeError`, so that the two callers that already catch one for a home the OS
  cannot name catch it too; `value` is what the variable holds, as typed): a relative
  path is a different folder for each process, the service's working directory is
  not the expert's console's, and that is the two-stores failure above again, with
  the variable set. It is refused, not resolved: resolving would pin it to the
  working directory of whichever process read it first. (Added by #793; #791
  returned the relative path as it was.)
- **Layout.** `<root>/<profile slug>/<kind>@<objective slug>.json`. A slug keeps
  `[A-Za-z0-9._-]` and turns every other character into `_`, then is made one name
  on every system (#793):
  - **lower case**: `40x` and `40X` are one file on NTFS and on the default APFS
    and two on ext4, and the second `keep` replaced the first on the first two
    only. With the slug in lower case it is one file everywhere, so the second
    `keep` replaces the first on every system and a test on Linux sees what
    Windows does; `read_kept` of the first label then refuses the record (`it is of
    <profile>, 40X`), never uses it. Two turret labels of one stand that differ only
    in case are one objective to the store: the profile gives its positions
    distinct names;
  - **no trailing dot**: Windows strips it from a folder name, so `nikon.` and
    `nikon` would be one folder; each trailing dot is written `_`. A name of dots
    only (`..`) is therefore all `_`, and an empty name is `_`;
  - **no device name**: a slug whose part before its first dot is one of
    `smc.plugins.scan.algorithm.RESERVED_NAMES` (`CON`, `PRN`, `AUX`, `NUL`,
    `COM0`..`COM9`, `LPT0`..`LPT9`, any case; `con.txt` is the console too, `COM10`
    and `CONSOLE` are not) gets a `_` in front: the profile `CON` is the folder
    `_con`. The `<kind>@` prefix keeps a *file* name off the device names; the
    profile's folder has none, so the rule is for it.

  `3-Plan Apo LmbdD0.25 40x` gives `3-plan_apo_lmbdd0.25_40x`; no objective (no
  turret) is `no-objective`. A record written with capitals by #791's code is found
  where the file system folds case (NTFS, APFS: a stand's PC, the owner's Mac) and
  is not found where it does not (ext4): there it reads as nothing kept, and an
  expert measures again; nothing is renamed. The record holds the real profile and
  objective: a record whose `profile`, `kind` or `objective` is not the one asked
  (two labels with one slug, a file copied by hand) is a `KeptError` (`it is of
  <profile>, <objective>`), never another stand's calibration.
- **`kept_label`** is `kept:<profile>/<objective or "no objective">`: what a reuse
  names in `reused_from` and in its `assumed` line, a key and not a path (FM-50: an
  absolute path names a user's folder, and the run document leaves the PC).
- **`keep`** writes `record.model_dump_json(indent=2)` encoded UTF-8 through
  `smc.run.files.write_atomically(path, data)` (FM-38, FM-24: a temporary in the
  same folder, then `os.replace`, retried on `PermissionError`; parents made) and
  returns the path. It replaces the record of the same kind, profile and objective:
  **the store keeps the latest measurement only**, and the plugin does not offer
  it one that fits poorly (§30.5, §30.9). Raises `AtomicWriteError` (an `OSError`).
- **`read_kept`** returns `None` when the file does not exist. A file that cannot
  be read (`OSError`), is not UTF-8, is not JSON, does not validate as a
  `KeptRecord` (a naive `measured_utc` included, FM-125), or names another
  profile, kind or objective, is a `KeptError` with the label and a one-line
  reason (a `ValidationError`'s first problem only). The result inside is the
  caller's to validate (`CameraCalibration.model_validate`).

### 30.3 The profile's limits — `[kept]` (`smc/hardware/profile.py`)

```python
class KeptSection(_Section):
    camera_calibration_max_age_days: float = Field(14.0, gt=0.0, le=365.0)
    camera_calibration_max_turn_deg: float = Field(0.5, gt=0.0, le=10.0)
    camera_calibration_max_scale_pct: float = Field(1.5, gt=0.0, le=50.0)
    measured: str = ""


class Profile(_Section):
    kept: KeptSection = Field(default_factory=KeptSection)
```

The names carry their kind, so a later kind adds its own fields. The three defaults
are **assumed**: 14 days because the 10× drifted 0.13° in a week (#737) and a
weekly visit is the stand's rhythm; 0.5° and 1.5 % from §30.1, on the demo. The
threshold at the Ti2-E is the issue's hardware item. `profiles/nikon-ti2.toml`
gains a `[kept]` table with the three values written out and a comment that they
are assumed until a session measures the check there (#773); `measured` stays
empty until then.

### 30.4 The check — `camera_calibration/algorithm.py`

```python
CHECK_WINDOW_SHARE = 0.05


def expected_shift_px(
    matrix_um_per_px: Matrix2, dx_um: float, dy_um: float
) -> tuple[float, float]: ...


def check_window_px(expected_px: tuple[float, float]) -> int: ...


def measure_shift_near(
    reference: npt.NDArray[Any],
    moved: npt.NDArray[Any],
    expected_px: tuple[float, float],
    *,
    radius_px: int,
    exclude_px: int = FIXED_PATTERN_EXCLUDE_PX,
) -> AwayShift: ...


@dataclass(frozen=True, slots=True)
class Drift:
    turn_deg: float
    scale_pct: float
    mirrored_changed: bool


def drift(
    kept_rotation_deg: float,
    kept_pixel_size_um: float,
    kept_mirrored: bool,
    measured: Fit,
) -> Drift: ...
```

- **`expected_shift_px`** is the content's `(d_col, d_row)` for a stage move of
  `(dx_um, dy_um)`: `J @ (dx, dy)` with `J = -inv(M)` (`fit`'s convention, §4.1:
  the content moves against the stage). A matrix whose determinant is not over
  `_MIN_DETERMINANT` in absolute value is a `ValueError`.
- **`check_window_px`** is `max(2 * PEAK_SEPARATION_PX, ceil(CHECK_WINDOW_SHARE *
  hypot(*expected_px)))`: 20 px on the demo's 96-px probe (5 % is 5 px there) and
  on the Ti2-E's 300-px one (5 % is 15 px there, under the 20), 5 % of a probe
  longer than 400 px. A turn lands outside it from about 3° up (3.8° on a 300-px
  probe, 12° on a 96-px one: the content moves `2 L sin(turn / 2)`). The first
  text said 15 px on a 300-px probe, which its own formula does not give; the code
  and its docstring always said 20 (#793).
- **`measure_shift_near`** is `measure_shift_away_from_zero`'s correlation (the same
  checks of the frames, normalisation, zeroed cells within `exclude_px` of zero
  shift, refinement at `UPSAMPLE` and `response`), with the integer peak taken
  **within `radius_px` of the expected shift** (the window wraps like the surface,
  `_cells_near`). `peak_ratio` is that peak over the highest one **outside the
  window** (`inf` when that is 0 and the peak is not, 1.0 when both are). A flat
  frame gives `AwayShift(Shift(0.0, 0.0, 0.0), 1.0)`, as the away function does.
  The refinement moves into a private helper that both functions call, with no
  change to `measure_shift_away_from_zero`'s results (its tests stand). A window
  that reaches the zeroed cells (`hypot(*expected_px) - radius_px <= exclude_px`) is
  a `ValueError`.
- **`drift`**: `turn_deg` is `measured.rotation_deg - kept_rotation_deg` wrapped
  into `(-180, 180]` (the Ti2-E reads 178.3°: a turn across 180° is a small one);
  `scale_pct` is `100 * (measured.pixel_size_um / kept_pixel_size_um - 1)`;
  `mirrored_changed` is `measured.mirrored != kept_mirrored`.

### 30.5 The plugin — `camera_calibration/plugin.py`

```python
class CameraCalibrationParams(PluginParams):
    step_um: float | None = ...
    settle_ms: float = ...
    from_run_doc: Path | None = ...
    from_kept: bool = Field(
        False,
        description=(
            "Reuse the stand's kept calibration of the objective in place, checked "
            "on the plate first (two probes and a return); refused when it is too "
            "old or fails the check, and an expert then measures it again."
        ),
    )
```

A `model_validator(mode="after")` refuses `from_run_doc` with `from_kept`:
`ValueError("give from_run_doc or from_kept, not both")` (FM-128), a `ParamsError`
before anything is written. `reuses_from` does not change: `from_kept` names no
document.

**A measurement that succeeds and fits is kept.** Once the result is built (never in
a dry run, which cannot measure, and never for a reuse of either kind), `run` calls
`keep` with `KeptRecord(kind="camera-calibration", profile=<profile name>,
objective=<result.objective>, measured_utc=<now, UTC, microseconds dropped>,
run_doc=ctx.run_doc.as_posix(), result=result.model_dump(mode="json"))`. An
`OSError` from it does not fail the run (FM-34, FM-108: the measurement is the
result): a WARNING names the store's file and the error, and the result is rebuilt
(`model_validate`) with one more `assumed` line, last: `not kept for the stand
(<strerror, else the error's class name>): a from_kept will not find it`. A
`StandDataError` (§30.2) is such a failure too, its `<...>` being `SMC_STAND_DATA is
a relative path`.

**A measurement that fits poorly is not offered to `keep`** (#793, §30.9). Before
anything of the store is touched, `precision_reasons_of(result)` (new, public: the
measurement's `precision_reasons` on a `Fit` rebuilt from the result's matrix,
pixel size, rotation, mirror and residual, with `result.step_um` and
`result.image_shape_px`) is read; when it is not empty, an INFO `the camera
calibration was not kept for the stand: it fits poorly (<reasons, "; " apart>)` is
logged and the result is rebuilt (`model_validate`) with one more `assumed` line,
last: `not kept for the stand: it fits poorly, so the calibration kept before, if
any, stands`. The precision line the measurement wrote stays first, where the
page's strip reads it (FM-205). Tests that assert the exact `assumed` of a
measurement with a precision line gain that line.

**`from_kept=true`**, in this order. Each refusal is a `PluginRunError` of
`camera-calibration` whose text ends with **one next action**; `<obj>` is the
objective in place (`no objective` without a turret), `<label>` is `kept_label`,
`<date>` is the kept `measured_utc.date().isoformat()`.

1. `read_kept("camera-calibration", profile=<profile name>, objective=<obj>)`.
   `None`: `no camera calibration is kept for <profile> at <obj>: an expert runs
   camera-calibration there, on a field with cells`. A `KeptError`, or a result that
   does not validate as `CameraCalibration`: `the kept calibration at <obj> cannot
   be read (<reason>): an expert redoes it`. So is a kept step over 2000 µm
   (`its step of <step:g> µm is over 2000 µm`) and, from #793, **a kept matrix that
   cannot be inverted** (`expected_shift_px` of it raises: a hand-edited record
   whose determinant is not over `_MIN_DETERMINANT`): `its matrix cannot be
   inverted, determinant <det:.3g>`, judged by calling `expected_shift_px` on the
   matrix and not by a second copy of its test, before anything moves and in a dry
   run too. #791 let the check turn that `ValueError` into a shift of `(0, 0)`, and
   the refusal read `probes 0 px, too short ... a longer step_um`, which a longer
   step cannot cure; `_check_on_the_plate` no longer catches it, since step 1 has
   judged the matrix. The folder of the store is read here too: a `StandDataError`
   is `the stand's store is the relative path "<value, 40 characters at most>": set
   SMC_STAND_DATA to a full path and run again`, a home the OS cannot name is the
   text of #791, unchanged.
2. The frame shape: `the kept calibration at <obj> is of a <kept h> x <kept w>
   frame, the camera gives <h> x <w>: an expert redoes it at this binning`.
3. The age, against `datetime.now(timezone.utc)`. Dated more than 60 s after it:
   `the kept calibration at <obj> is dated <date>, after this PC's clock: an expert
   redoes it`. Older than `profile.kept.camera_calibration_max_age_days`: `the kept
   calibration at <obj> was measured <date>, <age:.1f> days ago, over the <limit:g>
   days the profile allows: an expert redoes it`.
4. **A dry run** stops here: nothing moves. The result (step 7) carries the line
   `not checked on the plate: a dry run moves nothing` in place of the check's.
5. **The check** is the measurement's loop with the kept step (`kept.step_um`) and
   `settle_ms`: `xy.wait()`, the start, the reference frame judged by
   `_checked_frame` before anything moves; for `+X check` then `+Y check`:
   `ctx.raise_if_stopped()`, the move, `ctx.wait_s`, a snap, `measure_shift_near(
   reference, frame, expected, radius_px=check_window_px(expected))` with
   `expected = expected_shift_px(kept.matrix_um_per_px, dx, dy)`, and
   `ctx.progress(i, 3, "+X check" | "+Y check")`. On any exception the stage is
   left where it is with `_warn_left`'s WARNING and the exception propagates
   (FM-88, FM-64). Then the return: `ctx.raise_if_stopped()`, `move_to_um(start)`,
   `ctx.wait_s`, `ctx.progress(3, 3, "return")`. A probe frame with no signal is
   then refused with the measurement's text (§4.2 step 5), the probe named
   `+X check` or `+Y check`.
6. **The judgement**, after the return, in this order:
   - a probe whose `peak_ratio` is under `MIN_PEAK_RATIO` (1.5): when
     `measure_shift_away_from_zero` on the same two frames stands out (a ratio of
     1.5 or more) and its shift lies outside the window, the camera moved: `the
     image moved <d:.0f> px from where the kept calibration of <date> puts it: the
     camera was turned or changed; an expert redoes it` (`d` the distance between
     that shift and the expected one); otherwise the field cannot tell: `the check
     could not read this field (its peaks stand <rx:.1f> and <ry:.1f> times the
     next, 1.5 asked): move to a field with cells and run again`;
   - `fit(shift_x, shift_y, step_um=kept.step_um, image_shape_px=shape)` on the two
     near shifts: a "parallel shifts" or "rigid camera" note is a refusal, `the
     check's shifts do not fit a rigid camera (did each axis move its full
     command?): an expert checks the stage`; the "barely correlate" note is not,
     since the window and its ratio have judged each peak;
   - `drift(kept.rotation_deg, kept.pixel_size_um, kept.mirrored, fitted)`: a
     `mirrored_changed` is `the camera's image is mirrored against the kept
     calibration of <date>: an expert redoes it`; `|turn_deg|` over the profile's
     limit, or `|scale_pct|` over its own, is `the camera turned <turn:+.2f>° and
     its pixel size changed <scale:+.2f> % since the kept calibration of <date>
     (<max turn:g>° and <max scale:g> % allowed): an expert redoes it`.
7. **The result** is the kept calibration, through `CameraCalibration.model_validate`
   (never `model_copy`), with `reused_from = <label>`, `return_error_um = None`, and
   `assumed` the kept result's lines **each as `measured <date>: <line>`** (`<date>` the
   UTC date of `measured_utc`, `at an unknown time` when it is not known), then, when
   the kept result has a `well`, `measured <date>: well <W> and fields_tried are of that
   measurement; this run searched no field` (#1048: the lines of the measurement of
   2026-12-07 read as this run's in B3 on 2026-12-15, and a stage in the wrong well was
   suspected), then `_REUSE_LINE` with `where` the label and
   `when` `measured_utc.isoformat(timespec="seconds")` (so that
   `measured_of_a_reuse` reads it, and a later `from_run_doc` of this run keeps the
   measurement's date, #735), then `checked on the plate: turned <turn:+.2f>°,
   pixel size <scale:+.2f> % since measured (<max turn:g>° and <max scale:g> %
   allowed)`. The kept calibration, not the check's matrix, is the result: it was
   measured on a field an expert chose; the check says only that it still holds. The
   reuse line and the check's line are this run's, unlabelled and last; the labelled
   lines are the measurement's, and a reuse of a reuse (`from_run_doc` of a document
   whose calibration has `reused_from`) keeps the lines it was given and labels none
   again, so that `measured_of_a_reuse` reads only reuse lines.

Every text above stays under 160 characters with the Ti2-E's longest objective
label (FM-205), except a `<reason>` of step 1, which is cut to 60 characters with
`…`: the full reason goes to the WARNING the refusal logs.

### 30.6 The recipe (#772)

The recipe's camera-calibration step passes `from_kept=true`. Whichever of the two
issues, #772 or #773, merges second writes that line.

### 30.7 Tests

- `tests/conftest.py` (edit): an autouse fixture sets `SMC_STAND_DATA` to a folder
  of the test's own, so that no test writes in the developer's home.
- `tests/unit/test_kept_measurements.py` (new): the store, with no stand.
- `tests/unit/test_camera_calibration_check.py` (new): §30.4 on synthetic frames.
- `tests/unit/test_profile.py` (edit): `[kept]`'s defaults and bounds, the Ti2-E's.
- `tests/test_camera_calibration_kept_demo.py` (new): §30.5 on
  `demo_microscope_with_sample`; the sparse field is #625's still background, in a
  small camera class of the module's own.
- #793 adds to the store's and the plugin's modules: two labels that differ only in
  case are one file (the test of it passes on Linux because the slug is lower case,
  not because the file system folds it), a trailing dot, a device name (a record of
  the profile `CON` is written and read back, which Windows' jobs run for real), a
  relative `SMC_STAND_DATA` (a refusal, with no folder made in the working
  directory), a measurement that fits poorly (not kept, and the previous record is
  byte for byte as it was), and a kept matrix that cannot be inverted (a refusal
  that names the matrix, with no move). `/ui-check`'s script keeps its children's
  store in its own work folder (`scripts/dev/ui_snap.py`).

**Failure modes**: FM-21, FM-24, FM-34, FM-38, FM-50, FM-64, FM-78, FM-85, FM-88,
FM-108, FM-120, FM-125, FM-128, FM-205, FM-222, FM-269, FM-288; from #793 FM-293
for the script (a tool that runs the real code writes in the real store as a
test did).

### 30.8 Not verified (for the owner)

At the Ti2-E: the check on the kept 10× and 40× calibrations, on a field of cells
and on a sparse one (2 cells a field at the 40×), the turn and the scale it reads
for a kept calibration that still holds, and whether 0.5° and 1.5 % are right
there; its time (two probes and a return, as a calibration: 4.4 s at the 10× in
session 7); and `SMC_STAND_DATA` set for both the service's account and the
expert's.

### 30.9 Not here

A history of kept measurements (the drift over months), a command that lists what
is kept, the bench's Stand screen offering the kept calibration, and the tool's
display of its age (#782) are later issues. A calibration that finds its own field
is #774 (§32).

**A measurement that fits poorly is not kept** (#793; the choice of the owner, who
decides it by merging this section). The store holds one record per kind, stand and
objective, the latest, and #791 kept every measurement that succeeded, a
measurement with a precision line (`step of 20 µm fits poorly (20 px, under a tenth
of the 384 px frame)`) included: an expert's quick probe of a short step replaced a
good record, and the next `from_kept` was refused as too short to check. The rule:

- A measurement for which `precision_reasons` gives a reason (the probe under a tenth
  of the frame, or a residual over its share of the step) is **not offered to the
  store**: the record kept before, if any, stays byte for byte as it was. The
  algorithm's own words for those reasons are that they are "reasons to measure
  again" (`precision_reasons`); the stand's default is not a calibration its
  measurer said to redo. The run's own result is still that measurement.
- The judgement is the measurement's, not a second one: it is recomputed from the
  result's own numbers (`pixel_size_um`, `residual_um`, `step_um`,
  `image_shape_px`) by the function `precision_reasons` already is, so the line
  `_measure_here` wrote and the decision to keep cannot differ.
- **A shorter step is no criterion of its own**: a step under a tenth of the frame
  is already a precision reason, and a shorter step that fits is a good measurement
  that may replace a longer one (the newest of two that fit is kept, as before).
  Nothing is compared with the kept record, so the keep reads nothing and has no
  race.
- Nothing kept and a measurement that fits poorly: nothing is kept, and a
  `from_kept` is refused as `no camera calibration is kept ...: an expert runs
  camera-calibration there`, which is the next action the precision line already
  points to (`run again with step_um=...`).

Three other ways were weighed and not taken: **keep the latest whatever it says**
(#791: a quick probe destroys the stand's good calibration, and the stand's default
is whichever expert measured last); **keep it beside the good one** (two records
per objective, which §30.2's layout, `read_kept` and the age limit have no place
for, and a new rule for which of the two a reuse reads); **replace a record only
when the kept one fits poorly too, or none is kept** (it makes a poor calibration
the stand's default when nothing better is kept, and the check on the plate then
compares the camera with it). If the owner prefers the last, the change is one read
of the store before the keep, and the second bullet stands.

## 31. Where each field's time goes in the scan (#778)

ADR-0012 (*The time budget*) and #733 take a **baseline** at the Ti2-E: one whole
well at the 40×, with the minutes per step read from the run document. The scan's
loop is sequential (move, focus, snap, encode and write, show the frame, next
field) and records one number of its own time, `t_s`, so the baseline would say
that the scan took 9 min and not where. This section fixes what the scan records
of its own time, so that each later optimisation (the write overlapped with the
next move, #784; the move, the focus) is chosen on a measured share and checked
against it. It is additive: two optional keys of the run document, a table in the
report, and six clock reads in the loop that change nothing it does. A scan that
has none of it (a dry run, a document written before) is written as before.

### 31.1 What was measured (2026-12-04, planning #778)

On `main` `bf55308`, the rig of `tests/test_scan_demo.py` (the demo stand, a
`SampleCamera` of 96 × 128 px, 12 fields in A1, A2 and B2), Python 3.13 on macOS,
with a prototype of §31.3 that was not committed.

- **The parts add up to the time between frames.** For two consecutive frames,
  `t_s[k] − t_s[k−1]` minus `write_s[k−1] + move_s[k] + focus_s[k] + snap_s[k]`
  read **8 to 43 µs** within a well and **0.65 to 1.6 ms** on the first field of a
  well (the end-of-well check and the checkpoint fall in the tail, §31.2 D2; the
  second figure is a run with a sleep of 20 ms in the stage and 10 ms in the camera). A field
  of the demo costs 13 ms (12.6 ms the move, 0.3 ms the snap, 0.3 to 0.8 ms the
  write, 0.0003 ms the focus), a change of well 0.9 s.
- **The frame's focus score costs time.** `score_frame` (`brenner`) takes 2.4 ms
  on a 1200 × 1200 frame and 5.6 ms on a 2048 × 2048 one (random 12-bit
  content, the laptop's CPU); the TIFF's encoding and atomic write 1.3 ms and
  3.0 ms on its SSD. Session 6's 0.13 s a field to write (`docs/hardware/nikon-ti2.md`)
  is another disk, and is what `write_s` will say at the stand.
- **The scan's tests fix which clock the loop may read.**
  `test_the_first_frames_t_s_does_not_count_the_check` and
  `test_without_a_check_t_s_counts_from_the_start_of_the_loop` (in
  `tests/test_scan_plate_check_demo.py`) replace the scan module's `time` with a namespace of two names, `monotonic` (one second
  a reading) and `perf_counter`, and expect the frames to read `1.0` and `2.0`:
  one more `time.monotonic()` reading shifts them, and any other name of `time`
  raises. The new reads are `time.perf_counter()` only. `time.monotonic` ticks every
  15.6 ms on Windows (§12), so a demo field's 13 ms would read 0 or 15.6.
- **`model_copy(update=…)` on the frozen `ScanFrame`** gives a record whose dump
  holds the new key; a frame validated from a document without it reads `None`.
- Two existing tests of `tests/test_scan_demo.py` say what a stored frame holds and
  change with §31.2 D3 and D5:
  `test_a_scan_writes_one_tiff_per_field_and_records_the_readback` (a frame's TIFF
  metadata equals `frame.model_dump(mode="json")`) and
  `test_a_frame_without_cell_focus_is_written_as_before` (the key set of a stored
  frame).

### 31.2 Decisions

- **D1. Four parts, one clock, consecutive marks.** The loop reads
  `time.perf_counter()` at six marks of a field and the parts are the differences:

  | Part | From | To | What it holds |
  |---|---|---|---|
  | `move_s` | the field's start (after `ctx.raise_if_stopped()`) | after the landing check | `xy.move_to_um` (the facade returns once the stage has arrived) and the comparison of its readback |
  | `focus_s` | there | just before the Z and PFS offset reads that precede the snap | the autofocus's lock read and its engage (§8, §21.6), the focus on the cells' step (a sweep's Z moves and snaps, the map's Z, §21.12), **and the frame's focus score**, which is read after the snap and counted here |
  | `snap_s` | the end of the focus part | after `camera.snap()` | the Z read, the PFS offset read, `camera.snap()` |
  | `write_s` | after the focus score (after the snap when there is none) | after `_write_frame` returns | the frame's record, the shape check, the TIFF's encoding, the atomic write |

  The marks are *started, moved, focused, snapped, scored, written*; `move_s =
  moved − started`, `focus_s = (focused − moved) + (scored − snapped)`, `snap_s =
  snapped − focused`, `write_s = written − scored`. The four partition the field
  from its start to the end of its write: no gap, no overlap. A field that fails
  has no frame and no timing. The focus step's own `FieldFocus.duration_s` is not
  `focus_s`: it runs to after the snap (§21.6), and stays as it is.
- **D2. What is not in the four.** The field's *tail* (handing the frame to the
  page with `ctx.show_frame`, `ctx.progress`, the stop check of the next field), a
  well's own work (the checks at both ends, the switch-off of the autofocus at its
  wall, the map's anchoring of the well, the checkpoint), the plate check before
  the first field, the engage after the last field, and the time of a field that
  failed. They are the difference between the scan step's time (the recipe's stamps,
  #772) and the sums; the report says so. The engage that follows a focus step is in
  the *next* field's `focus_s` (it is the next field's lock handling, §21.6).
- **D3. In the run document, not in the TIFF.** A frame's `write_s` cannot be in
  the file it measures, and a TIFF with three of the four would mislead a reader
  of the file alone. The TIFF's metadata stays the frame's record as it was before
  this section, so a file alone still says where the stage was and where that is
  in its well; the run document's record of the same frame has `timing` as well.
  The scan builds the record without it, writes the file, and **then** attaches the
  timing with `model_copy(update={"timing": …})`: the dump of the stored frame is
  the TIFF's metadata plus `timing`.
- **D4. Sums per well in the result.** `ScanResult.well_timing` holds one
  `WellTiming` per well, in the order of the well's first timed frame, with the
  sums in seconds of the four parts and `fields`, the number of frames summed,
  computed at the end from the result's own `frames`: a resumed scan sums every
  attempt's frames. A frame with no `timing` (written by an smc before this section,
  then resumed) is not summed and is not in `fields`; a well whose frames have none
  has no row. A dry run takes no frame and has no row. A total is the sum of the
  rows and is not stored.
- **D5. Written as before when absent.** `ScanFrame.timing` is left out of the dump
  when `None`, and `ScanResult.well_timing` when empty, as `cell_focus` and
  `focus_map` are (FM-107). A scan that has them has keys **that an older smc
  refuses**; `SCHEMA_VERSION` stays 1, as for `well_dx_um` (#430). The analysis
  track reads run documents with the same repository's models: a checkout older than
  this section refuses a stand's new run document until it is updated.
- **D6. Measured, so not in `assumed`.** `assumed` holds what the result rests on
  and did not measure, and 26 assertions of `tests/test_scan_demo.py` read it
  whole. The sums are read from `well_timing`; the scan also logs one INFO line,
  `ScanResult.timing_line()`.
- **D7. One text, three readers.** `ScanResult.timing_line()` (pure, on the model)
  is the sums as one sentence: the report's, the log's and the recipe's timeline's.
  Its wording is fixed in §31.3.

### 31.3 The models and the loop — `slots/scan.py`, `scan/algorithm.py`, `scan/plugin.py`

```python
class FieldTiming(SlotValue):
    """One field's time, in seconds: see §31.2 D1 for where each part starts and ends."""

    move_s: float = Field(ge=0.0)
    focus_s: float = Field(ge=0.0)
    snap_s: float = Field(ge=0.0)
    write_s: float = Field(ge=0.0)

    @property
    def total_s(self) -> float: ...  # the sum of the four


class WellTiming(SlotValue):
    """The four parts summed over a well's timed frames."""

    well: str
    fields: int = Field(ge=1)
    move_s: float = Field(ge=0.0)
    focus_s: float = Field(ge=0.0)
    snap_s: float = Field(ge=0.0)
    write_s: float = Field(ge=0.0)

    @property
    def total_s(self) -> float: ...


class ScanFrame(SlotValue):  # gains, last
    timing: FieldTiming | None = None


class ScanResult(PluginResult):  # gains, last
    well_timing: tuple[WellTiming, ...] = ()

    def timing_line(self) -> str | None: ...
```

`FieldTiming`, `WellTiming` and `sum_timing` are exported (`smc.plugins.slots`;
`smc.plugins.scan.algorithm`). The pure function, in `scan/algorithm.py`:

```python
def sum_timing(frames: Sequence[ScanFrame]) -> tuple[WellTiming, ...]: ...
```

adds each part with `math.fsum` per well, in the order of the first timed frame of
each well, and returns `()` for no timed frame.

**`ScanResult.timing_line()`** is `None` with no `well_timing`, else (one line, no
trailing stop):

`the fields' own time: <T> over <n> fields in <k> wells, <m> ms a field: move <a>
ms (<pa> %), focus <b> ms (<pb> %), snap <c> ms (<pc> %), write <d> ms (<pd> %)`

where `<T>` is `<s> s` (one decimal) under 120 s and `<s/60> min` (one decimal) from
120 s, `<n>` and `<k>` are the sums over the rows (`1 field`, `1 well` in the
singular), `<m>`, `<a>` to `<d>` are the per-field means in ms, rounded to the
nearest integer, and each percentage is that part's share of the total, rounded to
the nearest integer (the four may not add to 100).

**In the loop**, a field reads the six marks (D1) as `time.perf_counter()` into
locals set to the field's start before the `try`, so that a field that fails reads
none of them; at the append of its record:
`frames.append(written.model_copy(update={"timing": FieldTiming(...)}))`, where
`written` is what `_write_frame` returns for a record built **without** `timing`
(D3). `_run`'s result passes `well_timing=sum_timing(<the frames it returns>)`, and
the scan logs `result.timing_line()` at INFO. The loop's behaviour, its order and its
errors are unchanged.

### 31.4 The report — `report/render.py`

When `scan.well_timing` is not empty, the page gets a section **between the header
and the plate maps**: `<h2>Where the scan's time went</h2>`, a table of class
`density` with the columns *Well*, *Fields*, *Move (s)*, *Focus (s)*, *Snap (s)*,
*Write (s)* and *Per field (ms)* (the row's total over its fields, nearest integer),
one row per `well_timing` row in its order and a last row *All wells* with the sums,
the seconds to two decimals; then the paragraph (`class="note"`): *The fields' own
time. The plate check, each well's checks and checkpoint, the frames handed to the
page and the fields that failed are not in it: the scan step's time is longer by
that much.* A scan without `well_timing` gets no section and its report is written
as before. The page's list of what is on it (`docs/plugins/report.md`) gains the
item.

**The frames a resume leaves out (#815).** A scan stopped and resumed sums every
attempt's frames (D4), **except those that carry no `timing`**: the frames a scan
took under an smc older than this section, which the checkpoint holds and a newer smc
resumes. They are not a zero, so they are in no sum and in no `fields`, and the table
marks them: when some frames carry no `timing`, the *Fields* cell of a well reads
`<timed> of <frames>` (so does *All wells*'s), and the note gains one sentence after the
text above: `<n> of the scan's <m> frames carry no timing (taken by an smc that did
not record it, then resumed): they are in no row, and the per-field milliseconds are
over the fields that were timed.` (`carries` and `it is` for one.) A well all
of whose frames carry none has no row (D4), and that sentence is what says so. With
every frame timed, the section is as it is above: the cell is the number alone and the
note is the one paragraph. A scan with no timed frame at all has no section.

### 31.5 For the recipe's timeline (#772, #815)

The recipe's timeline is read with `scripts/dev/recipe_times.py <run.json>` (m5
§28.3), which prints the minutes of each step and, under the row of each step that
took a scan, `ScanResult.timing_line()` of that scan, indented by two spaces. Two
steps take one: `map` (the 10× scan), whose record is read from the copy the page
keeps beside the run document (`<stem>.focus-map.json`, m5 §25 D1; the 40× scan
replaces the 10×'s record in the document itself), and `scan` (the 40×), read from the
document's own `scan` stage. A record is read **only when it ended inside its step's
minutes** (the step's first `started` to its last `ended`, so a step that never ended
has none): a copy left by an earlier scan, or the 10×'s record still in the document
when the 40× step failed before it wrote its own, is not put under the wrong step.
Nothing is printed for a scan with no `well_timing` (a dry run, a document written
before §31), and the step's row is as it is for any step; what does not read (a copy
that is not a run document, a result that does not validate, a record outside the
step's minutes) is one line on stderr and the table still prints. #772 and #778 merged
without it, and #815 wired it: `tests/test_dev_recipe_times.py` (documents built by
hand, the sentences written out from the numbers) and the demo recipe's test read it.

### 31.6 Docs

`docs/plugins/scan.md` (*The result*: the two keys, that an older smc refuses them,
that the TIFF does not carry `timing`, what each part holds and what the four leave
out) and `docs/plugins/report.md` (the item above).

### 31.7 Tests

- `tests/unit/test_scan_field_time.py` (new): `sum_timing` and `timing_line` on
  frames built by hand, every part a different number in every field (FM-157).
- `tests/unit/test_slots.py` (edit): the models' bounds, `timing` and `well_timing`
  left out of the dump when absent, a document without them still validates.
- `tests/unit/test_report.py` (edit): the section, its numbers and its absence.
- `tests/test_scan_demo.py` (edit): a scripted clock for the attribution (each part
  has its own cost, the focus step too, FM-203), the resume, the dry run, the TIFF,
  and, `@pytest.mark.wallclock`, the real clock's sum against `t_s` (sleeps of 50, 30
  and 40 ms in the stage, the camera and the encoding; the residual of an interval
  inside a well at most 20 ms and of the whole scan at most 5 %, against the 40 µs
  observed: a part dropped from the sum shows, a stalled runner does not, FM-44); the
  two existing tests of §31.1's last point are changed.
- A clock that runs backwards must not end a night's scan: each difference is
  clamped at 0.0 before the model sees it, and a test says so.

**Failure modes**: FM-32, FM-43, FM-44, FM-106, FM-107, FM-124, FM-157, FM-203.

### 31.8 Not verified (for the owner)

At the Ti2-E, at the baseline visit: the four parts of a 40× field with the real
stage, camera and disk (session 6's 133 ms and 66.9 ms/mm, 167 ms, 0.13 s are the
figures to meet), the share that the tail takes when the scan runs under the page
(`ctx.show_frame` hands the frame to the page and to `LiveCells`), and whether the
difference between the scan step's time and the sums is small.

### 31.9 Not here

A record of the failed fields' time, of a well's own work (`well_s`), a graph of
the parts along the scan, the page's Scan screen showing the sums, and the
optimisations the numbers will choose (#784).

## 32. The camera calibration finds a field it can calibrate on (#774)

ADR-0012 (*What the recipe must do*, item 2) asks that the operator never choose a
field for the camera calibration: smc looks in a well for a field on which the
calibration passes its own test, and calibrates there. Ti2-E session 7 (#737): at
the 10× on cells the calibration was done in 4.4 s; at the 40× on a field of two
cells it failed (peaks 1.6 and 1.2 times the next, 1.5 asked), and session 6's was
reused. This section fixes the search around the measurement of §4.2. It is
additive: a pure module (`search.py`), four parameters whose defaults keep today's
behaviour, two optional result fields that are left out of the dump when unset, and
one more outcome of a failed run. A calibration with no `search_well` is the
measurement of §4.2 as it was, and the reuse's check (§30.5) does not search
(§32.9).

### 32.1 What was measured (2026-12-04, planning #774)

On `main` `16dfa78`, the demo stand with `SampleCamera` (384 × 512, 1 µm a pixel),
`PlateSample(texture_std=0)` and a throwaway script (not committed). The plugin
was run once per field, by hand, on a plate whose cells were placed.

- **A field with no cell, and one whose only cell leaves the frame on the +Y probe,
  are refused by the fit** (`the frames barely correlate: find a field with texture;
  the shifts do not fit a rigid camera: ...`), each with the stage back at the
  field's own start (0.0, 940.0 and -940.0 µm in X on the first three fields). A
  field of 40 cells within
  300 × 200 µm calibrates (response 0.99, pixel size 0.9984 µm, no `assumed` line).
  **One cell inside the frame on all three frames calibrates too** (response 0.79):
  what a search passes over is a field with no cell or whose cells leave the frame,
  not "a few cells" as such, which is §4.4's second look.
- **An attempt took 0.1 to 0.27 s on the demo** (no latency in its stage or camera).
  The Ti2-E's 4.4 s at the 10× (session 7) is the figure the time bound is chosen
  from. A probe of 20 µm on the dense field calibrates and adds `step of 20 µm fits
  poorly (...)`: the line to look for twice when attempts share a result.
- `useq`: `96-well` is 6.4 mm round, `greiner-24-well` 15.6 mm round and `384-well`
  3.4 mm square; `WellPlate.well_size` is in mm. The demo stage has no soft limits
  (`limits_um()` is `None`).
- **The reach** (§32.2) with the Ti2-E's 1412 × 1412 frame (`docs/hardware/
  nikon-ti2.md`), the profile's pixel sizes (4×: 2.739, 10×: 1.124, 40×: 0.276 µm)
  and the demo's 384 × 512 at 1 µm:

| Frame at | Half diagonal (µm) | 96-well | 24-well | 384-well |
|---|---|---|---|---|
| demo, 384 × 512 at 1 µm | 320 | 1880 | 6480 | 380 |
| Ti2-E 4× | 2735 | none (−535) | 4065 | none (−2035) |
| Ti2-E 10× | 1123 | 1077 | 5677 | none (−423) |
| Ti2-E 40× | 276 | 1924 | 6524 | 424 |

  At the 4× in a 96-well, and at the 10× in a 384-well, no frame keeps clear of
  the wall: the search tries the start alone and says so.

### 32.2 The pure part — `smc/plugins/camera_calibration/search.py` (new)

```python
RING_FRACTIONS = (0.5, 1.0)
RING_TURN_DEG = (0.0, 30.0)
POINT_ORDER_DEG = (0.0, 180.0, 60.0, 240.0, 120.0, 300.0)
WALL_MARGIN_UM = 1000.0
MAX_FIELDS = 13  # 1 + len(RING_FRACTIONS) * len(POINT_ORDER_DEG)

WHY_DARK = "dark or flat"
WHY_SATURATED = "saturated"
WHY_LEFT = "left the sample"
WHY_NO_SHIFT = "no usable shift"

SearchStop = Literal["exhausted", "time", "fields", "no-room"]


def half_diagonal_um(
    pixel_size_um: float, image_shape_px: tuple[int, int]
) -> float: ...
def reach_um(well_size_um: tuple[float, float], half_diagonal_um: float) -> float: ...
def candidate_fields(
    centre_um: tuple[float, float], reach_um: float
) -> tuple[tuple[float, float], ...]: ...
def stop_sentence(stop: SearchStop, *, max_fields: int, max_s: float) -> str: ...
def failure_reason(
    well: str,
    tried: Sequence[tuple[float, float, str]],
    *,
    seconds: float,
    sentence: str,
) -> str: ...
```

- **`half_diagonal_um`** is `0.5 * pixel_size_um * hypot(height, width)`: a camera
  turned by the stage puts a frame's corner anywhere on that circle. A pixel size
  that is not finite and positive, or a shape that is not two positive integers, is a
  `ValueError` (FM-104).
- **`reach_um`** is `min(width, height) / 2 - half_diagonal_um - WALL_MARGIN_UM`: how
  far from the well's centre a frame's centre may be and keep the whole frame clear of
  the wall. The inscribed circle of a square well (its corners are never tried), the
  frame's half diagonal, and a margin for the glued edge (ADR-0012, item 4) and for
  the holder's estimate (it lay 111 to 189 µm from the registered centres in session
  7). The **1000 µm is assumed**: the glue's width is not measured, and the profile's
  ring distances (#779) will replace it. The result may be zero or negative: no frame
  keeps clear. A size that is not finite and positive is a `ValueError`.
- **`candidate_fields(centre_um, reach_um)`** is the start itself first. Then, when
  `reach_um > 0` (`not reach_um > 0` covers `nan`: only the start), for each ring `k`
  of `RING_FRACTIONS`, inner first, the six points at radius
  `RING_FRACTIONS[k] * reach_um` and angle `POINT_ORDER_DEG[j] + RING_TURN_DEG[k]`
  (stage axes, 0° is +X, counter-clockwise), in the order of `POINT_ORDER_DEG`:
  thirteen fields at most, `MAX_FIELDS`. A `centre_um` that is not finite is a
  `ValueError`. Nothing is random: two calls give the same fields.
  - *Nearest first*: the start costs no move and is where the recipe's `goto-well`
    (or the operator) put the stage; a near field is less travel and, with the
    autofocus off, nearer the start's focal plane (§32.6).
  - *Opposite sides alternate* (0°, 180°, 60°, ...): two attempts in a row never sit
    side by side, so a patch of the well with no cell does not cost two tries.
  - *The outer ring is turned by 30°* so that no point lies on another's ray.
  - Every move of the search is a chord of the disc of radius `reach_um` around the
    start, which lies inside the well when the start is within the margin of its
    centre: no move crosses a wall (FM-223).
  - **The order and the radii are assumed** (FM-267): no real well was read. The first
    rounds at the Ti2-E record which field passed (§32.4), and the numbers come from
    them.
- **`stop_sentence`** is the sentence that opens line 2 of a failure (§32.5), for the
  stop (`"exhausted"`, `"time"`, `"fields"`, `"no-room"`): `Every field the search
  keeps in the well was tried`, `The time bound of <max_s:g> s was reached`, `The
  bound of <max_fields> fields was reached`, `No other field keeps clear of the wall
  at this objective`. (Angle brackets here stand for the value: the texts have none,
  #625.)
- **`failure_reason(well, tried, seconds=..., sentence=...)`**, `tried` being each
  field's offset from the start in µm and its `why`, is two lines joined by `\n`:
  `no field of <well> calibrates (<n> tried in <seconds:.0f> s): an expert redoes the
  calibration on the bench.`, then `<sentence>; from the start, in µm: <dx>,<dy>
  <why>; ...` with each offset as `f"{round(dx):+d}"` (never `-0`) and the fields in
  the order tried. The page puts a failure on one line (its line breaks become
  spaces), so line 1 ends with a full stop and line 2 opens with a capital. Line 1 is
  under 160 characters (the strip, FM-205) and the whole text under 600 (the card's
  clip) in the worst case: thirteen fields at ±6524 µm with the longest `why` and the
  longest stop sentence.

### 32.3 What is passed over: the field's refusals (`plugin.py`)

```python
class FieldRefused(PluginRunError):
    def __init__(self, plugin: str, reason: str, *, why: str) -> None: ...
```

A `FieldRefused` is a `PluginRunError` (every existing test and caller that catches
the base class is unchanged, and so is every text) that says the refusal is **the
field's**: another field may do. It carries `why`, one of `WHY_*`, and has a
`__reduce__` as the layer's errors do. Four refusals of the measurement become one,
at their own raise site and with their own text:

| Raised where | `why` |
|---|---|
| `_checked_frame`: no signal (`dark or flat`) | `WHY_DARK` |
| `_checked_frame`: at full scale (`saturated`) | `WHY_SATURATED` |
| the probe frame with no light (`_dark_probe_reason`) | `WHY_LEFT` |
| `fitted` not trustworthy, **no probe stood still** | `WHY_NO_SHIFT` |

Every other refusal stays a plain `PluginRunError` and **ends the search**: a frame of
another shape or with a value that is not finite (a camera's fault), and a fit that is
not trustworthy **after a probe whose readback stood still** (#614, FM-222: the stage
did not arrive, so the frames are not the cause and another field will not help).
A saturated or dark reference may be the light and not the field; the search cannot
tell, and a reference refused before any probe costs one move and one snap, so it
goes on, and the failure's line 2 shows `dark or flat` thirteen times.

These are the refusals of a measurement. A measurement that **went through** and is
read weakly is passed over too, on what it returned: §32.10 (#841).

### 32.4 The result — `slots/camera_calibration.py`

```python
class FieldTried(SlotValue):
    x_um: float
    y_um: float
    why: str | None = None


class CameraCalibration(PluginResult):
    well: str | None = None
    fields_tried: tuple[FieldTried, ...] = ()
```

`fields_tried` is each field the search tried, in order, with the stage position the
readback gave on arriving (the start's own for the first) and `why` it was passed
over; **the last one is where it calibrated, `why=None`**, and no other has none. A
validator refuses `well` without `fields_tried` or the reverse, a last entry with a
`why`, and an earlier entry without one (`ValueError`). A wrap serializer drops both
keys when unset, as `ScanFrame.cell_focus` does (§21.5), so a calibration without a
search is written exactly as before, still reads in an older smc, and
`SCHEMA_VERSION` stays 1; one with a search is refused by an older smc (FM-107), as
intended. `well` is the canonical name `well_geometry` gives (`c5` is `C5`).

A reuse (`from_run_doc`, `from_kept`) rebuilds its result from the reused one
through `model_validate` and so **keeps the field its measurement was made on**, as
it keeps the measurement's date (#735): the record describes the measurement, not
the reuse. The kept record (§30.2) holds the result, so a search's fields are in the
store too. **A reuse names them as the measurement's** (#1048): its `assumed` carries
`measured <date>: well <W> and fields_tried are of that measurement; this run
searched no field`, and the lines the measurement wrote carry the same label (§30.5
step 7), so that a result read on another day does not speak of a well it did not
look in.

### 32.5 The plugin — `plugin.py`

```python
class CameraCalibrationParams(PluginParams):
    search_well: str | None = Field(None, description=...)
    search_plate: str | None = Field(None, description=...)
    search_max_fields: int = Field(MAX_FIELDS, ge=1, le=MAX_FIELDS, description=...)
    search_max_s: float = Field(60.0, gt=0.0, le=600.0, description=...)
```

`search_well` turns the search on: the calibration is measured around where the stage
is, which is taken as the centre of that well, on the fields of §32.2. `search_plate`
is the `useq` plate name (`96-well`, `greiner-24-well`), which gives the well's size;
no plate is read from the run document (§32.6). A `model_validator(mode="after")`
raises `ValueError`, a `ParamsError` before anything is written: `give search_well
and search_plate together` when one is missing; and `give search_well to measure, or
from_run_doc or from_kept to reuse, not both` when it stands beside either (a reuse
that silently ignored the search would be a trap). `search_max_fields` and
`search_max_s` are ignored without `search_well` and the description says so (a
recorded document's params come back whole through a preset, so a validator on
"explicitly set" would refuse a plain run's own record).

**`run`** in this order: the two reuses, as today; the dry run's refusal, as today
(`a dry run cannot measure the camera`, search or not); then, with `search_well`, the
search's refusals **before any move**, each with one next action:

1. the camera reports no usable pixel size: `the search sizes its fields from the
   camera's pixel size, which this camera does not report: measure on one field first
   (leave search_well out)`;
2. `holder_estimate(search_plate, (0.0, 0.0), "not-turned")` raises `ValueError`:
   `<useq's text>; give a useq plate name (96-well, greiner-24-well)`;
3. `well_geometry(plan, search_well)` raises: `<text>; give a well of the <plate>
   plate`. Both are taken as text in the handler and raised outside it (FM-98), the
   words of `goto-well` (§5.5 D3).

The step, its `assumed` lines and `used_fallback` are worked out once, as today, from
the camera. The single-field measurement (from `xy.wait()` to the built
`CameraCalibration`) moves **verbatim** into `_measure_here`, which starts each call
from a copy of those step lines (a list shared by two attempts would repeat the
precision line) and takes a `progress(done, label)` hook: a plain run's is
`ctx.progress(done, 3, label)`, the same calls with the same arguments as now. **The
existing suite is the proof and is not edited.** The search is `_search`, which takes
the attempt as a function so that the loop is tested with no stand, and not for a
check to reuse (§32.11 D11). `run` ends with
`_kept_for_the_stand(microscope, ctx, measured)` for both paths.

**`_search`**, with `_SEARCH_CLOCK = time.monotonic` a module attribute (a test
replaces it):

1. `xy.wait()`, then `origin = xy.position_um()`. The reach is `reach_um` of the
   well's `size_um` and `half_diagonal_um` of the camera's reported pixel size and
   shape; `fields` is `candidate_fields(origin, reach)` cut to `search_max_fields`;
   `started` is `_SEARCH_CLOCK()`.
2. For field `i` (1-based) of `n = len(fields)`: when `i > 1`, first, an elapsed time
   of `search_max_s` or more (`>=`) ends the search (stop `"time"`). **The first field
   is always tried**, and a field in progress runs to its end (about 4 s at the 10×),
   so the search ends within `search_max_s` plus one attempt. Then
   `ctx.raise_if_stopped()`; and when `i > 1`, a progress event, `landed =
   xy.move_to_um(...)` and `ctx.wait_s(settle)`.
3. **A move that did not arrive is the stage's, not the field's** (FM-167, FM-222): a
   readback further than `max(10 µm, 2 % of the move)` from the target ends the run
   with a plain `PluginRunError`: `the stage read (<x:.0f>, <y:.0f>) µm after a move
   to field <i> of <n> at (<tx:.0f>, <ty:.0f>) µm: it did not arrive, so the field is
   not the cause; check the stage (its controller on, nothing else holding it)`, the
   stage left where it is.
4. `_measure_here` with the progress hook `field <i> of <n>: <label>`, the count
   being the probe's number `k` (1 to 3) after `3 * (i - 1)`, out of `3 * n`. A
   `FieldRefused` is caught **and nothing else**: the entry
   `FieldTried(x, y, why)` is kept, an INFO line says the field was passed over with
   the refusal's own full text, and the next field is tried. A `StopRequested`, a
   halt, a fault or a layer refusal (a soft limit, FM-64) propagates.
5. A field that calibrates ends the search: the result is `_measure_here`'s,
   rebuilt through `model_validate` with `well`, `fields_tried` (the last entry
   `why=None`) and `assumed` gaining **first** `field search in <well> took the
   stage's start as the well's centre, not read from a plate: field <i> calibrated,
   <i - 1> passed over` (the strip shows the first line; under 160 characters). **The
   stage goes back to the origin, as after step 6** (§32.11 D8; #774 left it on the
   field that calibrated), so that a second search starts where the first one did.
6. **No field calibrates**: after the loop (all `n` tried, or a bound), `ctx.raise_if_stopped()`,
   then, when the stage is not at the origin, `xy.move_to_um(origin)` and `ctx.wait_s(settle)`
   (the return runs only because the search ended normally, FM-88), then
   `PluginRunError(name, failure_reason(...))` with `seconds = _SEARCH_CLOCK() -
   started`. Nothing fills the slot and nothing is kept. The stop is `"fields"` when
   `search_max_fields` cut the list short, `"no-room"` when `reach_um` left only the
   start, `"time"` when the bound ended it, else `"exhausted"`.
7. **The clock is read exactly**: once at the start, once at the top of each field
   after the first, and once at the end of a failed search. A fake clock scripted for
   those reads (FM-157) is the test's mechanism.
8. On an exception that leaves the stage away from the origin (a stop, a halt, a
   fault), a WARNING from `_warn_left(ctx, xy, origin)` says where the stage is and
   where the search began, after the attempt's own; no return move is sent (FM-88).

Every new text is under 160 characters in its first line, has no angle bracket (the
plate page puts it in a pane a browser parses as HTML, #625) and names no path
(FM-288).

### 32.6 What the search does not do

- **It never touches Z, the autofocus or the light.** With PFS engaged it follows the
  glass across the well (no move leaves the reach disc, so no lock crosses a wall,
  FM-223); with it off, a field some millimetres away may be out of focus and is then
  passed over as `no usable shift`. Whether that happens at the 40× is for the
  Ti2-E.
- **It reads no plate**: the start is taken as the well's centre, and the result says
  so. Reading the registered plate would make `camera-calibration` read the slot that
  `plate-walls` needs it for. The recipe's `goto-well` (§5.5) puts the stage there; a
  field on the plastic reads dark and is passed over.
- **A field outside the soft limits** ends the run with the layer's refusal, which
  cannot be forced.
- **The recipe's wiring is #772's.** Its step is `from_kept=true` (§30.6); the search
  is what an expert's measurement on the bench, or a first calibration of a stand,
  asks for.

### 32.7 Tests (#774)

- `tests/unit/test_camera_calibration_search.py` (new): §32.2 and §32.4 with no
  stand: the reach and the order against numbers worked out by hand (not by the
  code), a non-square frame (FM-73, FM-124), the failure text's bounds, and the slot's
  invariants, its dump without a search and an older record that loads.
- `tests/test_camera_calibration_search_demo.py` (new): §32.3 and §32.5 on
  `demo_microscope_with_sample` and a `PlateSample(texture_std=0)` whose cells are
  placed: the sparse start and the dense field of the issue, the bounds, a stop, a
  fault, a stage that does not arrive, the refusals before any move, and what is kept.
- `tests/unit/test_preset_from_document.py` (edit): a case with the four parameters.

**Failure modes**: FM-64, FM-85, FM-88, FM-98, FM-104, FM-107, FM-124, FM-157,
FM-167, FM-205, FM-222, FM-223, FM-232 (a series of attempts: bounded by a count and a
time that do not move with them), FM-267 (the margin, the radii and the order are not
read from a real well), FM-269, FM-288, FM-293.

### 32.8 Not verified (for the owner)

At the Ti2-E: the search at the 10× in a well with cells and at the 40× in a well
with sparse cells (the field that passed, how many were passed over, the time, with the
autofocus on and off between fields); whether 1000 µm keeps the fields off the glued
edge, and whether the rings (0.5 and 1.0 of the reach) and their order are right for
a plate of the lab's cells; and the failure's text read at the stand.

### 32.9 Not here

The check of `from_kept` (§30.5) does not search: on a field it cannot read it says
`move to a field with cells and run again`. A recipe whose reuse starts on a sparse
field meets that. The same loop over fields is **not built** (§32.11 D11), and
`_search` is not offered to a check. A survey that ranks the fields by a cheap texture score
before the first attempt, ring distances from the profile (#779's), and skipping the
fields outside the soft limits are later issues.

### 32.10 After session 8: a field the measurement read weakly is passed over (#841)

Ti2-E session 8 (#836, F12): the 40× search accepted its first field, the one the 10×
calibration had left (no XY move was made at the 40×), and the result was kept for the
stand: `field 1 calibrated, 0 passed over`, then `sparse field: the camera's own pattern
won at zero shift ...` and `the return could not be checked`, with a response of 0.445
and the X and Y scales 1.06 % apart. §32.3 passes over a field that the measurement
**refuses**; this field the measurement **accepted and labelled weak**, and the search,
which exists to find a field the measurement is sure of, took it. This section adds
three refusals of a field, made on what the measurement returned. Everything of 32.1 to
32.9 that it does not name stands: no parameter, no field of the result and no
signature of `_measure_here` changes.

**What was measured (2026-12-07, planning #841).** Every camera calibration measured at
the Ti2-E whose result is on file: eight, from the run documents of 2026-11-10 to
2026-12-07 (the stand's kept records of session 8 are two of them). The gap is D3's.

| Date | Objective | Read by | Response | X/Y gap | Residual (µm) | Return error (µm) |
|---|---|---|---|---|---|---|
| 2026-11-10 | 10× | first look | 0.710 | 0.162 % | 0.64 | 0.0 |
| 2026-11-10 | 40× | first look | 0.835 | 0.067 % | 0.54 | 0.03 |
| 2026-11-17 | 10× | first look | 0.944 | 0.059 % | 0.44 | 0.0 |
| 2026-11-17 | 40× | first look | 0.755 | 0.931 % | 1.38 | 0.03 |
| 2026-11-24 (session 6) | 40× | first look | 0.693 | 0.424 % | 0.42 | 0.03 |
| 2026-12-01 (session 7) | 10× | **second look** | 0.118 | 0.025 % | 0.90 | unknown |
| 2026-12-07 (session 8) | 10× | first look | 0.600 | 0.028 % | 0.11 | 0.0 |
| 2026-12-07 (session 8) | 40× | **second look** | 0.445 | 1.063 % | 1.05 | unknown |

- **The flag tells a sparse read; the numbers do not.** The two results the second look
  read are exactly the two whose return is unknown (its check is blind, §4.4). Their
  response is 0.118 and 0.445, the first-look results' 0.600 to 0.944; but on the demo,
  the field of two beads over a still background that
  `test_two_beads_over_a_still_background_are_calibrated_by_the_second_look_and_it_says_so`
  uses, a second-look result has a response of 0.94 and a gap of 0.10 % (measured, on
  `main` `1239051`). So the response separates the stand's eight and none of the demo's.
- **The gap is quiet at the 10× and not at the 40×.** The 10×'s four results lie within
  0.162 %, the 40×'s are 0.067, 0.424, 0.931 and 1.063 %. The stage's own repeatability
  is not the floor: the return error of the 40× is 0.03 µm on a probe of 97.5 µm.
- **The same day, the 40×'s response over the 10×'s** is 1.18 (2026-11-10), 0.80
  (2026-11-17) and 0.74 (2026-12-07, the sparse read), so no floor relative to the lower
  objective separates them either.
- A search over a plate with a still background at the demo (a camera that adds a fixed
  pattern to a `PlateSample`, amplitude 0.25 of the pattern of the second look's tests)
  reads its two-cell start by the second look and its 40-cell field by the first;
  at 0.20 the start is read by the first look and at 0.30 the 40-cell field by the
  second. That window is too narrow to build a test on, so the tests of D6 do not use it.

- **D1. Three refusals, in this order, each with a word of its own.** After
  `attempt(progress)` returns, `weak_field(matrix_um_per_px=..., read_away=...,
  return_checked=...)` (new, in `search.py`, pure) says whether the search keeps the
  measurement, and if not, a `WeakField(why, reason)`:
  1. **`read_away`**: the second look read it. `why = WHY_SPARSE = "sparse field"`,
     `reason` `the camera's own pattern won at zero shift on this field, so only the
     second look read it: a search passes over a field that sparse`.
  2. **`not scale_gap_pct(matrix) <= MAX_SCALE_GAP_PCT`**: `why = WHY_SCALES = "scales
     differ"`, `reason` `the camera's X and Y scales are <gap:.2f> % apart, more than
     the <MAX_SCALE_GAP_PCT:g> % a search accepts`. `not <=`, so that a gap that is not a
     number is refused.
  3. **`not return_checked`** (`return_error_um is None`): `why = WHY_NO_RETURN = "no
     return check"`, `reason` `the return could not be checked on this field, so where
     the stage came back to is unknown: a search passes it over`.

  The first that applies is the one said. A second-look read has no return check by
  construction, so its cause is the sparse field, and a gap or a missing return on top
  of it is not news; a read with a gap says the gap before a return that was not
  checked. Each `why` is at most 15 characters, as the longest of the four of §32.3,
  so the failure's worst case of §32.2 is unchanged (546 characters with the `exhausted`
  sentence and thirteen fields at ±6524 µm, line 1 at 95; measured). Each
  `reason` is under 160 characters, has no angle bracket (the placeholders above stand
  for the value) and names no path (FM-205, FM-288).
- **D2. Where the search decides, and how it knows.** In `_search`, inside the `try` that
  already catches `FieldRefused`, on what `attempt` returned: a `weak_field` that is not
  `None` raises `FieldRefused(name, weak.reason, why=weak.why)` there, so the pass-over,
  the INFO line, the entry of `fields_tried` and the next field are the ones of §32.5
  step 4, in one place. `_measure_here` is not changed, so a plain run, which is the
  operator's own field, is as it was (D5). The loop reads the result, not the
  measurement's locals: `read_away` is `_BLIND_RETURN_LINE in measured.assumed`, the one
  line `_measure_here` writes only for a second-look read (an equality on a module
  constant, no parsing), and `return_checked` is `measured.return_error_um is not None`.
  The seam between the measurement and the loop is tested through a real second look
  (FM-124, D6).
- **D3. The scale gap, its bound, and what is not a bound.** `scale_gap_pct(m)` is
  `100 * abs(cx - cy) / (0.5 * (cx + cy))`, `cx = hypot(m00, m10)` and `cy = hypot(m01,
  m11)`: the lengths of the matrix's two columns, the stage's µm along one pixel of the
  camera's X and of its Y, which are one length for square pixels at any rotation and
  mirror (the issue's 1.05 % is the diagonal entries, 0.2795 against 0.2766, which
  compare only an upright camera; the columns give 1.063 %). It is `inf` when an entry is
  not finite or the columns have no length: a matrix that is no camera has no scale to
  compare. **`MAX_SCALE_GAP_PCT = 1.0`**, between the 40× of 2026-11-17 (0.931 %, no
  `assumed` line) and the sparse 40× of session 8 (1.063 %): it is **assumed** (FM-267), the two values lie 0.13 % apart, and the flag
  of D1 carries session 8's case, not this bound. The bound is the guard for a
  pattern that pulls a probe without winning it (inference: on the demo a stripe
  pattern did this, a first look read with a gap over 1 %; no stand result shows it).
  A failure that lists `scales differ` for every field of a 40× well is the number to
  bring back. **No floor on the response**, absolute or relative to the lower objective
  (the bullets above), and none on the residual, which is the same anisotropy scaled by
  the half frame and is higher on the accepted 2026-11-17 result (1.38 µm) than on the
  refused one (1.05 µm). A bound on a number that does not separate the stand's cases
  would be one chosen on the demo (FM-267).
- **D4. What a pass-over does and leaves.** It is a refusal of §32.5 step 4: the entry
  `FieldTried(x, y, why)` with the stage's readback, one INFO line `field <i> of <n>
  passed over: <reason>`, the next field, and a place in the bounds of the series (the
  count and the time do not move, FM-232). The measurement had returned the stage to
  the field's start before the fit (§4.2), so the next move starts from there. A stop, a
  halt, a fault or a layer refusal still propagates: only `FieldRefused` is caught, and
  no move is sent after (FM-64, FM-88). A search whose every field is passed over ends
  as §32.5 step 6 says, nothing kept and the stage back at its start, and line 2 of the
  failure lists the words (`+0,+0 sparse field; +940,+0 no usable shift; ...`). Thirteen
  attempts at 4.1 s a field (session 8) are 53 s before the moves between them: the
  default `search_max_s` of 60 s may end the search before the last field, and line 2
  then says `The time bound of 60 s was reached`.
- **D5. What is as it was.** A plain run on a sparse field returns the second look's
  result, labelled, and `_kept_for_the_stand` keeps it (§30.5); a reuse and the check of
  `from_kept` (§32.9) are not changed. Whether the store should refuse a calibration
  that only the second look could read is a question of its own (§30.9), not decided
  here: a plain run is a field the operator chose. **The 40× calibration kept at the
  Ti2-E in session 8 is such a read**, so the first search at the 40× replaces it.
- **D6. What the build proves.** Pure, `test_camera_calibration_search.py`: the three
  refusals and their order; the gap on the recorded matrices of 2026-11-17 (0.931 %,
  kept) and of session 8 (1.063 %, passed over) and the 10× of session 8 (0.028 %);
  the gap at any rotation and mirror and `inf` for a matrix that is no camera; the
  texts' bounds. Demo, `test_camera_calibration_search_demo.py`: a start read only by
  the second look (two beads over a still background, ratios over 3 asserted as the
  second look's own tests do) is passed over by a real search, nothing is kept and the
  stage comes back; the recorded sparse 40× of session 8, scripted in place of
  `_measure_here`, is passed over and the recorded 40× of session 6 is used on the next
  field; a stage that goes 97 % of the +Y probe (a gap of 3.2 %, measured) is passed
  over as `scales differ`; a frame after the return that is noise is passed over as
  `no return check`; a stop after a field passed over sends no move.
- **D7. Not here.** Choosing the 40× field from the 10× map's cells, where the map
  exists (#733's build, the recipe's `map` step); a dark first field and where a second
  search starts (#817); a response floor; the kept store's policy for a second-look
  read (D5); a longer probe at the 40× (its first-look gaps are 0.07, 0.42 and 0.93 %, the
  10×'s 0.03 to 0.16 %, with probes of 310 to 360 px at both).

**Not verified (for the owner).** At the Ti2-E: the search at the 40× in a well with
sparse cells (which field passed, how many were passed over as `sparse field`, `scales
differ` and `no return check`, the time); that 1.0 % lets a good 40× field pass; the
kept 40× calibration replaced by a first-look read and checked on a plate (the check of
the kept 40× was never made, #836).

### 32.11 After #799 and session 8: where a second search starts, a probe in the reach, a dark first field, the loop around the check (#817)

Items 1 to 4 of #817 and three of the notes on it are decided here: where a second
search starts, a probe that may cross the wall, a first field with no light, the
loop around the check of `from_kept`, the pixel-size WARNING of a field that is passed
over, and the digits of the scale gap. §32.1 to §32.10 stand except where §32.5 step
5 and §32.9 point here. No parameter and no field of the result is added, and
`SCHEMA_VERSION` stays 1.

**What was measured (2026-12-09, planning #817)** on `main` `61344a8`, the demo stand
with `SampleCamera` (384 × 512, 1 µm a pixel) and `PlateSample(texture_std=0)`, and a
throwaway script (not committed).

- **A search leaves the stage on the field that calibrated** (§32.5 step 5), and a
  second search from there takes that field for the well's centre. A first search
  whose cells are in its fourth field, (470, 814), ended there; the second run began
  on it, calibrated on its first field and sent the moves (566, 814), (470, 910),
  (470, 814). The reach disc is then centred 940 µm or more from the well's centre.
  On the Ti2-E's 1412 × 1412 frame in a 96-well (6400 µm round) and the profile's
  pixel sizes, the reach of §32.2 is 1078 µm at the 10× and 1924 µm at the 40×. A
  second search that starts on an outer-ring field of the first one (1078 µm and 1924
  µm from the centre) reaches 2156 µm and 3849 µm from the centre, and the frame's
  corner 3278 µm and 4124 µm, against a wall at 3200 µm: the walk of the second
  search crosses the wall at both objectives (FM-223).
- **A first field with no light**, the demo's camera returning a flat frame for every
  snap: the search sent 13 moves, tried the 13 fields and failed with `no field of A1
  calibrates (13 tried in 3 s): an expert redoes the calibration on the bench.`, line 2
  naming `dark or flat` thirteen times: not a word about the light. The reference is
  refused before any probe, so the first field cost one snap and no move. The floor
  that refuses it is 50 counts of spread at 16 bits (`frame_signal.py`); the Prime
  95B's two dark frames of session 2 spanned 11 counts and the dimmest of its 200 lit
  frames 177, so a lit field, empty or not, is not refused for it.
- **No probe is bounded in a search.** The Ti2-E's derived steps (a quarter of the
  frame at the profile's pixel sizes) are 966.9 µm at the 4×, 396.8 µm at the 10× and
  97.4 µm at the 40×; the cap is `_MAX_STEP_UM`, 2000 µm. A camera reporting 6 µm a
  pixel on the demo's 384 × 512 frame sent probes of 576 µm, to (576, 0) and (0, 576),
  and an explicit `step_um` is sent as typed, 2000 µm into the 1000 µm that
  `WALL_MARGIN_UM` keeps from the wall.
- **The pixel-size WARNING of a field the search passes over.** A camera reporting
  0.5 µm a pixel for frames at 1.0 µm, with the first field's frame after its return
  replaced by noise (passed over as `no return check`), logged `the camera reports 0.5
  µm per pixel for ..., measured 1.00209: update the profile's pixel size` for the field
  passed over and `measured 0.99896` for the field kept: two WARNINGs, the first from
  a measurement the search rejected.
- **The scale gap's text.** A gap of 1.0049 % reads `the camera's X and Y scales are
  1.00 % apart, more than the 1 % a search accepts`.

- **D8. A search ends where it began, calibrated or not.** After a field calibrates,
  the stage goes back to the origin as after a search that found nothing (§32.5 step
  6): `ctx.raise_if_stopped()`, then `xy.move_to_um(origin)` when the stage is not at
  the origin, the readback checked with `_arrived` (a return that did not arrive is a
  WARNING from `_warn_left`, as in step 6, and does not fail a measurement that was
  made, FM-34), then `ctx.wait_s(settle)`. The first field is the origin, so a
  search that calibrates there sends no move after its three. A STOP asked before the
  return ends the run `stopped` with nothing kept and the stage on the field that
  calibrated, a WARNING saying where it is and where the search began (FM-88: no
  return after a stop). `fields_tried[-1]` stays the stage's readback on arriving at
  the field that calibrated, and the first `assumed` line is unchanged.
  - *Why the layer and not the recipe alone.* The search takes where the stage stands
    for the well's centre and cannot read the plate (§32.6: the registration needs
    this calibration), so "start from the well's centre" can only mean "start where
    the caller put the stage". A layer that ends where it began makes the second
    search start where the first did, for a recipe that calibrates two objectives and
    for *Calibrate* pressed twice; the return is a chord of the reach disc, so it
    crosses no wall (FM-223).
  - *What is given up*: the stage on the field that calibrated, "where the cells were
    last seen". Session 8's 40× search began on the field the 10× had calibrated on,
    and that field was sparse at the 40× (F12, #836): it served nothing. A caller that
    wants the stage on cells goes there.
  - *The caller's part.* The first search of a run begins where the caller put the
    stage. A recipe step that searches begins with `GoTo()` (the holder's estimate of
    the well, §5.5): that line and its test belong to the issue that wires `search_well`
    into a step. None does today: the steps of the recipe pass `from_kept=true`
    (§30.6).
  - The return costs one move of at most the reach (1078 µm at the 10×); it was not
    timed at the Ti2-E (§32.8).
- **D9. A probe stays in the reach: an explicit step over `MAX_PROBE_UM` is refused, a
  derived one is capped.** `MAX_PROBE_UM = WALL_MARGIN_UM / 2` = 500 µm, in `search.py`,
  **assumed** (FM-267): the margin is what lies between the reach disc and the wall, a
  probe puts the frame up to its length beyond a field of the disc, in +X and in +Y,
  and the glue's width and the holder's estimate (111 to 189 µm in session 7) share
  that margin, so a probe of the whole margin leaves them none and half of it leaves
  half. Two cases, both with `search_well` only, both before any move and after the
  three refusals of §32.5:
  1. **An explicit `step_um` over 500 µm** is a `PluginRunError`, raised outside any
     handler (FM-98): `a probe of <step_um:g> µm may cross the wall: a search keeps its
     probes within <MAX_PROBE_UM:g> µm; give step_um of at most <MAX_PROBE_UM:g>, or
     leave it out.` (one line, 124 characters at 2000 µm, measured). A search is not
     run with another step than the one typed.
  2. **A derived step over 500 µm** is capped at 500 µm, with the `assumed` line `step
     capped at 500 µm for a search: a quarter of the field is further than a probe may
     go from a field near the wall` (116 characters) **in place of** the line that
     `_MAX_STEP_UM` gives (the search's cap is the lower, so one line says the cap that
     applied).
  - The Ti2-E's 10× (396.8 µm) and 40× (97.4 µm) keep the step they have. The 4×
    (966.9 µm) is capped: in a 96-well no frame keeps clear at the 4× and the search
    tries the start alone (§32.1), and 500 µm is 182 px at 2.739 µm a pixel, above the
    tenth of the 1412 px frame (141 px) that `precision_reasons` asks for.
  - A plain run (no `search_well`) and a reuse are as they were: their step stays
    under `_MAX_STEP_UM`.
  - *Why refuse the typed step and cap the derived one*: an operator who typed a number
    is told it was not used, and nobody typed the derived one; the cap is
    `_MAX_STEP_UM`'s own precedent (FM-121).
- **D10. A first field that reads dark ends the search before any move.** The start is
  where the caller put the stage, the well's centre by the holder's estimate. A
  reference with no light there is the light, the light path, or a stage that is not
  at the well: every other field of a disc centred on it is wrong too, and the 12 moves
  that follow cost the walk and say nothing of the cause. In `_search`, a
  `FieldRefused` with `why == WHY_DARK` on field 1 (the reference refused before any
  probe: §32.3's table gives a dark probe frame `WHY_LEFT`, so the word means no move
  was made) ends the loop: the handler keeps the text it needs and raises outside
  (FM-98) a plain `PluginRunError` of two lines, with no entry in `fields_tried`, no
  INFO line of a field passed over, nothing in the slot and nothing kept, the stage
  where it began:
  `the first field of <well> reads no light: check that the light is on and the light
  path is on the camera, then run again.` and `Nothing was moved and no other field was
  tried: a start with no light is the light or a stage that is not at the well's
  centre, and another field cures neither.` (119 and 160 characters with a four-letter
  well, measured; line 1 under 160, the whole under 600, no angle bracket, no path).
  - **Only `dark or flat`, only the first field.** A dark field after the first is
    passed over as §32.3 says (it may be the plastic), and a saturated first field goes
    on (the remedy is the exposure, §32.3, and no stand has shown it: *Not here*).
  - The floor that decides is the one of `frame_signal.py` (50 counts, a lit blank
    frame spans 177 on the Prime 95B), so an empty well's centre is not refused for it.
- **D11. The check of `from_kept` is not given the loop, and `_search` is not offered to
  it.** Three reasons. No stand has shown the need: the check of the kept 40× was never
  made (#836), so no field of cells was refused by it. The loop's judgement `weak_field`
  (§32.10) reads a **fresh** measurement: a reuse has `return_error_um = None` by
  contract, so a reuse run through `_search` is passed over on every field as `no return
  check` (the review of #852). And what a check returns is a verdict on a kept
  calibration, not a `CameraCalibration`: the loop's `attempt`, its bounds and its texts
  are another design. When a stand session shows a check refused on a sparse field, an
  issue with the numbers designs it. `_search`'s docstring says that the attempt is a
  function so that the loop is tested with no stand, and that the weak-field judgement
  is for a fresh measurement.
- **D12. The pixel-size WARNING comes from the calibration the run keeps.** The block of
  `_measure_here` that compares the camera's reported size with the measured one moves
  to `run`, after `attempt` or `_search` returned, and reads the **result's**
  `pixel_size_um`: the same condition (`_usable(reported_um)` and the 2 % tolerance),
  the same text and level, once. A field passed over logs none (its INFO line is its
  record), a plain run logs the line it logged, a reuse (it returns before) none.
  `test_a_misreported_pixel_size_is_logged` is the proof for the plain run and is not
  edited.
- **D13. The scale gap is printed above the bound it was refused for.** `weak_field`'s
  `scales differ` reason writes the gap with two decimals when that text, read back as
  a number, is above `MAX_SCALE_GAP_PCT`, else with 4, then 6, then 9 decimals, the last
  as it comes (measured: 1.0049 gives `1.0049`, 1.063 stays `1.06`, 3.2 stays `3.20`,
  `inf` stays `inf`). The sentence is otherwise §32.10 D1's, and its bounds hold. Not
  here: the short `step_um` typed by hand (about 18 px at the 10×) whose sub-pixel noise
  opens the gap past 1 % and reads `scales differ` for every field (the review of
  #852): never seen, and the default step is far from it. If it is seen, §32.10 D3's
  failure line is the number to bring back.

**Tests (#817)**:

- `tests/unit/test_camera_calibration_search.py`: `MAX_PROBE_UM` and the texts' bounds
  (D9, D10), the gap's digits (D13) at 1.0049, 1.063 and 3.2.
- `tests/test_camera_calibration_search_demo.py`: a search that calibrates on its fourth
  field leaves the stage at its start, and a second search lists the same fields as the
  first (D8); a STOP before the return ends it `stopped` with nothing kept and the stage
  on the fourth field; a return that does not arrive keeps the calibration and warns;
  an explicit step over 500 µm refused with no move, a derived one capped with its
  line, probes of 500 µm sent (D9); a flat first field ends the search with no move and
  the light's words, and a flat field after the first is passed over (D10); one
  WARNING, from the field kept, for a pixel size misreported over a field passed over as
  `no return check` (D12).
- The tests of #774 and #841 that assert the stage's place after a search are tests of
  the old rule and change with it, each named in the commit.

**Failure modes**: FM-34, FM-64, FM-88, FM-98, FM-104, FM-121, FM-157, FM-167, FM-205,
FM-222, FM-223, FM-232, FM-267, FM-288. The develop session adds an entry for *a series
whose start is where the last series ended* if the adversarial review confirms it.

**Not verified (for the owner).** At the Ti2-E: the time of the return after a
search at the 10× and at the 40×; that 500 µm is not too short a probe for a good fit at
the 4× (a 24-well, where the reach is 4065 µm); the first search's text with the light
off, read at the strip.

**Not here.** A saturated first field with the same remedy-first rule (no stand has shown
it); the check's loop (D11); reading the registered plate; the recipe's `GoTo()` before
a step that searches (the issue that wires the search into a step).

## 33. The plate registered from the holder's estimate: smc chooses the wells (#775)

ADR-0012 (*What the recipe must do*, item 3) asks that the operator neither choose the
wells of the registration nor centre them: the plate lies close to where the holder
says, so smc starts there, picks the wells it measures, registers and shows the
residual and the wells used. §17 left this as the owner's later steps ("the tool driving
to the others from the nominal pitch", "it drives blind on a plate whose rotation is
unknown"); Ti2-E session 7 (#737) gave the numbers that make the second one safe: the
holder's estimates lay 111 to 189 µm from the registered centres, against a wall search
of 1 600 µm on a 96-well and 3 900 µm on a 24-well. This section fixes the choice and the
loop around the measurement of §17. It is additive: with `refs` given, `plate-walls` is
what it was; with `refs` empty (its default) it chooses, and a refusal that §17.4 made
of an empty `refs` becomes the choice. One pure module (`choice.py`), two parameters,
two optional fields on the result that are left out of the dump when unset, and five of
the loop's refusals told apart as *a well's*.

### 33.1 What was measured (2026-12-04, planning #775)

On `main` `6b3f00c`, the demo stand with `SampleCamera` (384 × 512 at 0.65 µm, the
camera turned 30° and mirrored, as `tests/test_plate_walls_demo.py` has it), `camera-
calibration` run first, and throwaway scripts that are not committed.

- **`plate-walls` registers from the holder's estimates alone.** A 96-well sample whose
  grid centre is moved by (200, −150) µm and turned 0.3° about it, the holder at the
  origin, three references A1, H12 and A12 at their estimated centres: A1 within 0.01 µm
  of the truth, rotation 0.2999°, residual 0.013 µm, 42 frames, 0.77 s. The estimates
  lay 411, 380 and 114 µm from the measured centres, which the default search (1 600 µm)
  covers four times over.
- **A well that loses its wall is cheap.** With every frame within 5 800 µm of A1's
  estimated centre of one level, `plate-walls` refused `no wall found on A1's +X side in 17
  frames, ... the frame at the nominal wall reads 2000 to 2000 counts ... and is of one
  level` after 17 frames and 0.29 s: a lost well costs the walk of one side, because
  `+X` is the first side walked (§17.8). At the Ti2-E's 10× on the 24-well the walk is
  7 frames.
- **The Ti2-E at the 10×, with the holder at (400, −325) µm and `[safety]
  xy_soft_limits_um = [[-49000, 49000], [-29000, 29000]]`.** A frame of a well's walk
  lies at most `radius + search` from the position the well is started at (the nominal
  wall first, then up to `search` nearer or further, §17.1; the centred frame cannot be
  beyond it). With the default search that is 11 700 µm on the Greiner 24-well (radius
  7 800) and 4 800 µm on a 96-well (radius 3 200). The wells whose walk stays inside the
  travel are then **B2 to B5 and C2 to C5** on the 24-well (8 of 24; A, D and the
  columns 1 and 6 reach past the limits), and **B2 to B11, C2 to C11 and so on to G2
  to G11** on the 96-well (60 of 96). On the 12-well two (B2, B3), on the 6-well none.
  The 1 000 µm `REACH_MARGIN_UM` of m5 §19 is the operator's room after *Go to* and is
  not this reach: it would keep wells (a centre 1 000 µm inside the limits) whose wall
  walk leaves the travel by 10 700 µm on the 24-well.
- **The stand has registered from the estimates already** (`docs/hardware/nikon-ti2.md`).
  Session 6: `plate-walls` on B2, B5, C5 with every start at the holder's estimate, a
  residual of 25.5 µm; session 7: B5 and C5, 21.0 and 12.5 µm, in 17.2 s (about 8.6 s a
  well), the estimates 111 to 189 µm from the registered centres. The walls that were
  lost were liquid or bubbles at the wall (C3's: an old experiment's water, F9, #732),
  and nothing says a start was too far. The holder's own spread between two seatings of
  one plate was 285 µm (sessions 2 and 3, `[holder] measured`); the registered rotations
  of sessions 5 to 7 lie within 0.04° of the declared orientation. What was never tried
  is wells **chosen by smc**, far apart, with no one having picked them.
- **The demo's profile has no holder**: `Profile.demo().holder.plate_centre_xy_um` is
  `None` (`profiles/demo-sample.toml` puts it at the origin) and the demo stage reports
  no soft limits. A plugin reads the holder as `goto-well` does,
  `microscope.profile.holder.plate_centre_xy_um`, and the limits as
  `check_soft_limits` does, `xy.limits_um()`.
- **The worst-case frame count** (`check_walk_size`, FM-74) is `wells × 4 × (1 + 2 ×
  floor(search / step) + 1)`: at the demo's geometry 72 a well (8 steps), so 5 wells are
  360 of the 600 allowed, 8 are 576 and 9 are refused; at the Ti2-E's 10× on the 24-well
  32 a well (step 1 190 µm, 3 steps).

### 33.2 Decisions

- **D1. One plugin, two ways to name the wells.** `plate-walls` with `refs` given is
  §17 as it was: the same refusals, texts, record and `assumed`, and a `walls` with no
  new key. With `refs` empty it **chooses the wells** (D3 to D7) and records that it
  did (33.5). No new plugin, slot or `method`: the result is `PlateResult(method=
  "wall-images")`, so `scan-plan`, `plate-check`, `objective-offsets` and everything
  after read it as before. `refs` with one well, or more than six, is still the refusal
  of §17.4.
- **D2. Every well starts at its estimated centre, and nothing corrects it during the
  run.** The start of a well is its centre in `holder_estimate(plate, [holder]
  plate_centre_xy_um, orientation)`, the estimate `goto-well` drives to and the map
  draws (m3 §5.5, m5 §15). It is an estimate and the record says so (D8); the wall
  search around it (`search_um`, default half the radius) is what absorbs its error.
  The starts are **not** shifted by what the first wells measured: with the holder's
  translation error at 111 to 285 µm and its rotation within 0.04° (33.1) the search
  absorbs the error, and a corrected start would be a second place for one (33.8).
- **D3. The candidates are the wells whose whole walk the stage can make.** A well is a
  candidate when its estimated centre, plus and minus `reach = radius + search_um` on
  each axis, lies inside the stage's soft limits (`low <= v <= high` on both axes, the
  layer's own test and `check_soft_limits`'s); with `xy.limits_um()` `None` every well
  is one, and the result says that no travel was checked (the line §17.4 already has).
  `REACH_MARGIN_UM` is not used (33.1). The candidates are kept **in the plate's own
  order**, row by row (`plan.all_well_names`), which is what breaks every tie below.
  Fewer than two candidates is a refusal before anything moves (33.6).
- **D4. The order is the farthest first, chosen one well at a time.** `next_well`
  gives the next well to measure from the candidates, the wells already measured and
  the wells passed over: with none measured yet, the candidate **farthest from the
  centroid of the candidates**; otherwise the candidate whose **nearest measured well is
  farthest** (a farthest-point order). Distances are the estimated centres', in µm,
  rounded to 0.001 µm before they are compared, and the first of equal ones in the
  plate's order wins. A long baseline is what pins the rotation down (the reasoning of
  `suggested_refs`), and the third well is then the one that checks the fit. Nothing is
  random: two runs choose the same wells. The order is recomputed after every well, so a
  well passed over is replaced by the one the rule would have chosen without it. **The
  rule is assumed** (FM-267): no plate of the lab's was registered with it; the first
  rounds at the Ti2-E record which wells were measured (33.5) and the rule changes by
  an issue, not by a parameter.
  - Computed with a prototype of this section, then checked by hand for the first three:
    Ti2-E 96-well (holder (400, −325), either orientation): **B2, G11, B8, G5, C5**;
    Ti2-E Greiner 24-well, either orientation: **B2, C5, B4, C3, B3**; the demo (holder at
    the origin, no limits, 96-well, not turned): **A1, H12, A9, H4, C5**. With A1 passed
    over on the demo: **A12, H1, A4**; with B2 passed over on the 24-well: **B5, C2, B3**.
- **D5. How many.** `wells_to_measure` (default 3, 2 to 6) wells are measured and
  `spare_wells` (default 2, 0 to 3) may be passed over: at most `wells_to_measure +
  spare_wells` wells are tried, and never more than there are candidates. Three is the
  two far wells and the one that checks the fit (`docs/plugins/plate-walls.md`: two
  wells fix the rotation, a third checks it); two spares cover the C3 and B5 of
  session 7. Both are **assumed**, and the result says so when fewer wells were
  measured than asked. The series is bounded by a count fixed before the first move and
  by the frame budget (`check_walk_size` is given `wells_to_measure + spare_wells`
  wells, FM-232, FM-74); no clock is read.
- **D6. What is a well's refusal.** Five refusals of the measurement of a well are
  **the well's**: another well may do. They are `no wall found` and `the wall was lost`
  (`_measure_side`) and `the walls do not fit a circle`, `measures <D> µm across` and
  `the wall points lie ... from a circle` (`measure_well`); each keeps its text. In the
  automatic mode, and only there (a flag of the walk, 33.4), they are raised as
  `WellRefused`, a `PluginRunError` with the well and a short `why`; the run passes the
  well over and goes on. **Everything else ends the run as it does today**: a move the
  layer refused (the soft limits, which cannot be forced), a frame of another shape, a
  readback that is not a position, a halt, a stop, and every refusal of the plate's fit
  (§17.4: the spacing, the rotation, the residual). A well that a halt or a stop
  interrupts is never a well passed over (FM-64).
- **D7. The end.** After the loop: **two or more wells measured** register the plate
  (a registration of two wells is what session 7's B5 and C5 were), with a line that
  says how many were asked when fewer were measured (FM-106); **fewer than two** is a
  `PluginRunError` of one next action, with the wells and why each was passed over
  (33.3). The stage stays where it is and a WARNING says where (FM-88): nothing moves to
  put it back.
- **D8. The result says what was chosen and what was passed over.** `WallImages` gains
  `chosen: bool` and `passed_over: tuple[WellPassedOver, ...]` (33.5), and `assumed`
  gains the lines of 33.3 and 33.6, so that a start that is the holder's estimate is never read
  as a measurement (FM-217). `WellFit.recorded_xy_um` is, for a chosen well, its
  estimated centre: `center_xy_um − recorded_xy_um` is how far the holder's estimate
  lay from it, which is what the next hardware round reads to tell whether the estimates
  suffice.
- **D9. The recipe asks for the choice in a real run.** `PLATE_TO_NIS`'s registration
  runs `plate-walls` with `plate` and `orientation` and no `refs` (33.7). The wells
  clicked are the wells scanned, no longer the registration's references (m5 §28.2 D3).
  A dry run keeps D3's references: `plate-registration` measures nothing.

### 33.3 The pure part — `smc/plugins/plate_walls/choice.py` (new)

```python
LISTED = 4
MIN_WELLS = 2  # (#809) the one minimum; plugin.py's _MIN_WELLS is this value


def wall_reach_um(radius_um: float, search_um: float) -> float: ...
def candidate_wells(
    plan: useq.WellPlatePlan,
    limits: tuple[tuple[float, float], tuple[float, float]] | None,
    reach_um: float,
) -> dict[str, tuple[float, float]]: ...
def next_well(
    candidates: Mapping[str, tuple[float, float]],
    measured: Sequence[str],
    passed_over: Collection[str],
) -> str | None: ...
def chosen_line(measured: Sequence[str]) -> str: ...
def orientation_line(orientation: str) -> str: ...  # (#809)
def passed_text(passed: Sequence[tuple[str, str]]) -> str: ...
def size_why(diameter_um: float) -> str: ...  # (#809)
def is_size_why(why: str) -> bool: ...  # (#809)
def asked_line(
    measured: int,
    asked: int,
    *,
    reason: Literal["bound", "no-room", "no-well"],  # "no-well": #809
    tried: int,
) -> str: ...
def failure_reason(
    measured: int,
    passed: Sequence[tuple[str, str]],
    *,
    search_um: float,
    plate: str,  # (#809)
    diameter_um: float,  # (#809)
) -> str: ...
```

The texts and functions marked `#809` are fixed in 33.11.

- **`wall_reach_um`** is `radius_um + search_um`: the farthest from a well's start that a
  frame of its walk, or the frame centred on its wall, can lie (D3). A value that is not
  finite and positive is a `ValueError` (FM-104).
- **`candidate_wells`** returns, for every well of the plan whose centre ± `reach_um`
  keeps inside `limits` on both axes (`low <= v <= high`; every comparison made on the
  four extreme points, not on the centre), its name and its estimated centre in the
  plate's order. `limits=None` keeps every well. The positions come from one
  `all_well_positions` call, as `nominal_offsets` takes them (FM-145). A `reach_um` that
  is not finite and positive, or a centre that is not finite, is a `ValueError`. **The
  seam is tested**: every well it returns passes `check_soft_limits` of the plugin with
  the walk of the same radius and search (FM-124, FM-240).
- **`next_well`** is D4 and returns `None` when no candidate is left. It reads no plan
  and no stage: a function of numbers and names, so that the order is tested without a
  stand.
- **The texts** (each under 160 characters at its first line, no angle bracket, no
  path, FM-205, FM-288):
  - `chosen_line(["B2", "C5", "B4"])` is `wells chosen by smc from the holder's
    estimate, not centred by eye: B2, C5, B4`;
  - `passed_text([("B3", "no wall on the +X side"), ("C2", "wall lost on the -Y
    side")])` is `passed over: B3 (no wall on the +X side); C2 (wall lost on the -Y
    side)`; past `LISTED` wells it ends `; and <k> more` after the fourth;
  - `asked_line(2, 3, reason="bound", tried=5)` is `2 of the 3 wells asked were
    measured: the bound of 5 wells tried was reached`; with `reason="no-room"` the
    clause after the colon is `no other well keeps its walls inside the stage's soft
    limits`;
  - `failure_reason(0, passed, search_um=3915.0)` is two lines joined by `\n`: `no
    registration: 0 of 2 wells measured, <n> passed over: check that the light is on
    and the plate lies in its holder, then run again.` (131 characters with nine wells
    passed over) and `Started where the holder puts each well and searched within 3915
    µm of that; <passed_text>. If it fails again, an expert registers the plate on the
    bench.` The page shows a failure on one line, so line 1 ends with a full stop and line
    2 opens with a capital. The whole is under 600 characters in the worst case (nine
    wells passed over, the longest `why`) **with `AUTOFOCUS_LEFT_OFF` appended** (the
    sentence `run_saying_autofocus_left_off` adds to a refusal after the switch-off).

### 33.4 The refusals that are a well's — `plate_walls/loop.py`

```python
class WellRefused(PluginRunError):
    def __init__(self, plugin: str, reason: str, *, well: str, why: str) -> None: ...
```

with a `__reduce__` through a module-level rebuilding function (the keyword-only
arguments cannot be given by pickle; `FieldRefused` of §32.3 is the model).
`WallWalk` gains `pass_over: bool = False`, last. A helper `_refusal(walk, well, text,
why)` returns a `WellRefused` when `walk.pass_over` and the plain `PluginRunError(
walk.stage, text)` it always was otherwise, so **`objective-offsets` and `plate-check`,
which share `measure_well`, raise what they raised**, with the type their record keeps
(`PluginRunError: ...`). The five raise sites use it, each with its own text unchanged and
its `why`:

| Raised where | `why` |
|---|---|
| `_measure_side`: no frame of the walk showed a wall | `no wall on the <side> side` |
| `_measure_side`: the wall was lost in the frame centred on it | `wall lost on the <side> side` |
| `measure_well`: the points do not fit a circle | `walls do not make a circle` |
| `measure_well`: the diameter is more than 10 % off the plate's | `measures <D:.0f> µm across` |
| `measure_well`: the rms is above 2 % of the radius | `wall points off a circle` |

`<side>` is the stage direction (`+X`, ...). A `WellRefused` **never leaves `run`**: the
run document keeps an error as `<Type>: <message>` and the page prints it, so the
automatic mode catches it inside the loop and a failure that ends the run is a plain
`PluginRunError` (33.6). The kept frames of a side that is not found are written before
the refusal is raised, as today, so a well passed over keeps them in
`plate-walls/<token>/` for an expert to read (§17.8).

### 33.5 The result — `slots/plate.py`

```python
class WellPassedOver(SlotValue):
    well: str
    recorded_xy_um: tuple[float, float]
    why: str


class WallImages(SlotValue):
    ...  # the fields of §17.2, then:
    chosen: bool = False
    passed_over: tuple[WellPassedOver, ...] = ()
```

`chosen` is true when smc chose the wells from the holder's estimate; `passed_over` lists,
in the order tried, the wells that lost their wall, each with where the stage was sent
(its estimate, never a measurement) and its `why` of 33.4. A validator refuses
`passed_over` with `chosen` false (`ValueError`). A wrap serializer drops both keys when
they hold their defaults, as `PlateResult` drops `focus_z_um` (§29), so a registration
with `refs` is written byte for byte as before, still reads in an older smc and needs no
schema bump; one that was chosen is refused by an older smc (FM-107), as intended.
`WellPassedOver` joins that module's `__all__` and is **not** exported from
`smc.plugins.slots` (`tests/unit/test_slots.py` pins `set(slots.__all__) ==
SLOTS_MAP`). `PlateResult.turned()` renames the wells of `passed_over` with those of
`walls.wells`: a well named in a record is renamed with the rest (§24 D6).

### 33.6 The plugin — `plate_walls/plugin.py`

```python
class PlateWallsParams(PluginParams):
    ...  # §17.4, then:
    wells_to_measure: int = Field(3, ge=2, le=6, description=...)
    spare_wells: int = Field(2, ge=0, le=3, description=...)
```

`refs`' description gains: leave it out and smc chooses the wells from the holder's
estimate; both new parameters are ignored when `refs` are given, and their descriptions
say so (a recorded document's params come back whole through a preset, so a validator on
"explicitly set" would refuse a plain run's own record). `_MAX_WELLS` (6) stays the
refs' bound and `wells_to_measure`'s.

**Before anything moves**, the order of §17.4 is kept; two of its steps gain a branch:

3. **The references.** `refs` given: as before. `refs` empty: the holder must be named,
   else `no wells given, and the profile has no [holder] plate_centre_xy_um to start
   from: give refs, or an expert adds the holder to the profile` (136 characters). The
   plan is `holder_estimate(params.plate, centre, params.orientation)`; a `ValueError` of
   `useq` is taken as text in the handler and raised outside it (FM-98).
6. **The walk**: `check_walk_size` is given `wells_to_measure + spare_wells` wells.
7. **The soft limits.** `refs` given: as before. `refs` empty: `limits = xy.limits_um()`
   (as `((low, high), (low, high))` or `None`), `reach = wall_reach_um(radius, search)`,
   `candidates = candidate_wells(plan, limits, reach)`; fewer than two is `only <k> of
   the <plate> plate's wells keep their walls inside the stage's soft limits, and two
   are needed: give refs, or a smaller search_um` (at most 153 characters, with the
   longest plate name of the registry). `assumed` starts as the "no soft limits" line
   when `limits` is `None`, else empty.

`want = min(wells_to_measure, len(candidates))` and `bound = min(wells_to_measure +
spare_wells, len(candidates))`. The autofocus is switched off, `xy.wait()`, the start and
`focus_z_um` are read, as today; `_NO_WALL_HINT` is replaced for this mode by `check that
the light is on and that the plate lies where the holder puts it, or that no bubble,
scratch or liquid lies at {well}'s wall` (the plate is not "recorded" by anyone), and the
walk is built with `pass_over=True`.

**The loop** (`_measure_chosen`, in the `try` of `_run` that already ends in `warn_left`):

1. While fewer than `want` wells are measured and fewer than `bound` are tried:
   `name = next_well(candidates, measured, passed)`; `None` ends the loop. The well's
   start is its entry of `candidates`.
2. `measure_well(...)` on a `WellRef` of that name and start. A `WellRefused` is caught,
   **and nothing else**: a `PluginRunError` of the layer, a halt, a stop and every other
   exception propagate (FM-64). The handler keeps two strings and no exception (FM-98):
   the well passed over with its start and `why` is recorded, and an INFO line says
   `plate-walls: <well> passed over (<why>): <the refusal's full text>`. The next well's
   start is an absolute move from wherever the failed well left the stage; nothing is
   put back (FM-88, FM-291).
3. Progress is `(done, total, "<well> <side>")` after each side, `done` counting every
   side finished (a passed-over well's too) and `total` being `4 × want` plus the sides
   the wells passed over had finished before they were passed over: it never passes
   `total`, and a run in which no well is passed over ends at `(4 × want, 4 × want)`.
4. After the loop, **fewer than two measured** is `PluginRunError(name, failure_reason(
   ...))`, raised inside the `try` so that the WARNING says where the stage was left; two or
   more go to `_fit_plate`, whose residual refusal in this mode names `refs` where it
   says `record it again` (nobody recorded anything; the text is 33.11 D12's, #809).
5. The result: `WallImages(chosen=True, passed_over=...)`, `refs` the fitted centres **in
   the order measured** (not the plate's: the farthest-first order is what the page and
   a reader see), and `assumed` in this order: the autofocus line when it was switched
   off, `chosen_line(measured)`, `orientation_line(orientation)` (#809, 33.11 D10),
   `passed_text(passed)` when any, the "no soft limits"
   line when there are none, `asked_line(...)` when fewer than `wells_to_measure` were
   measured (reason `"no-room"` when `len(candidates)` cut `bound`, else `"bound"`), the
   two-wells line when two were measured, then the frames that could not be saved. The
   first line the strip shows is therefore the autofocus's when there is one, else the
   chosen wells'.

A refusal after the autofocus was switched off still ends with `AUTOFOCUS_LEFT_OFF`
(`run_saying_autofocus_left_off`), which a failure's text includes in its bound.

### 33.7 The recipe and the card

- **`smc/recipes/plate_to_nis.py`**: `_walls_pairs(facts)` returns, in a real run,
  `plate=<plate>` and `orientation=<orientation>` and no `refs`, after the checks
  `registration_refs` makes of the holder and the plate (`NO_HOLDER`, `NO_PLATE`); in a
  dry run (`facts.dry_run`) it returns what it returns today, `plate`, `refs` at the
  holder's estimates of the wells clicked, `orientation`, for `plate-registration`. The
  step's closing check, its `Run` and its dry-run swap do not change; `registration_refs`
  stays for the dry run and its docstring says so. The ask (`ASK_PLATE_ON`) still says
  to click the wells **to scan**. m5 §28.2 D3's last sentence points here.
- **`smc/ui/guide.py`**: `walls_card_lines` gains one line, between the wells' and the
  plate's, when `result.walls.passed_over` is not empty: `passed over: B2, B5` (the wells,
  joined by `, `; the card cuts a line at 80 characters). A manual registration's card is
  character for character what it was (m5 §12.6).
- **No other page change.** The bench's *Register* still takes the wells captured on the
  page; the tool (#782) is where the operator meets the choice.

### 33.8 What the registration does not do

- **It does not focus.** Z stays where the operator left it, as the walls of every
  registration have been imaged, and `focus_z_um` is recorded under the rule of §29 D2.
  ADR-0012's item 3 and m5 §28.2 D2 expect smc to focus at the 10× in the end; no focus
  method has been measured at the 10× on a plate just put down (the PFS's first lock is
  #539 and #742, `focus-on-cells` sweeps ±10 µm around a Z the operator sets), and a
  registration that engaged the PFS would lose `focus_z_um` (§29) and carry a lock across
  walls (FM-223). The recipe's *focus at the 10×* stop stays; removing it is a decision
  and a measurement of its own (#777's, with the owner).
- **It does not correct a start from what the first wells measured** (D2). If the Ti2-E
  loses far wells to a plate that lies turned in its holder (a start error grows as
  0.0175 µm per µm per degree: 870 µm at 50 mm for 1°), the follow-up is to start each
  well from the pose fitted on the wells already measured; `center_xy_um −
  recorded_xy_um` of the first rounds says whether it is needed. #809 kept it so
  (33.11 D13).
- **It does not retry a plate that fails its fit.** A well that the others do not put
  where it is, a rotation beyond the bound and a spacing off the plate's definition end
  the run as they do with `refs`; replacing the worst well would be a second loop around
  the first.
- **It does not choose wells for `plate-registration` or `plate-finding`**, nor on a
  plate with square wells (`384-well`, `1536-well`, refused as in §17.4), nor on a plate
  none of whose wells keeps its walk inside the travel (the 6-well at the Ti2-E): those
  take `refs`.
- **It never moves Z, the turret or the light** (§17), and never engages the autofocus.

### 33.9 Tests (#775)

- `tests/unit/test_plate_walls_choice.py` (new): §33.3 with no stand, against numbers
  worked out by hand: the candidates of the Ti2-E's 24-well and 96-well, a plate with no
  limits, a holder off the origin so that no axis can be swapped (FM-73); the order and
  the order after a well is passed over; ties; the texts and their bounds; every
  candidate passing `check_soft_limits`.
- `tests/unit/test_plate_walls_result.py` (new): §33.5: the dump of a registration with
  `refs`, the validator, an older record that loads, `turned()`.
- `tests/test_plate_walls_auto_demo.py` (new): §33.6 on the demo devices: the plate 200
  µm off the estimate and turned 0.3° (the issue's test), a well that loses its wall and
  is replaced, the bounds, the failure, a stop, a halt and a fault, the refusals before
  any move.
- `tests/test_plate_walls_demo.py`, `tests/test_objective_offsets_demo.py`,
  `tests/test_plate_check_demo.py` **unedited** are the proof that `refs` and the two
  tools that share `measure_well` are as they were.
- `tests/unit/test_recipe_plate_to_nis.py`, `tests/test_recipe_demo.py`,
  `tests/unit/test_ui_guide.py`: §33.7.

**Failure modes**: FM-19, FM-30, FM-32, FM-64, FM-73, FM-74, FM-85, FM-88, FM-98,
FM-104, FM-106, FM-107, FM-121, FM-124, FM-142, FM-145, FM-169, FM-205, FM-209,
FM-217, FM-223, FM-232, FM-240, FM-242, FM-248, FM-263, FM-267, FM-288, FM-291.

### 33.10 Not verified (for the owner)

At the Ti2-E, from the plate on the stage with no centring: that the holder's estimate
starts every chosen well within its search (the first and last wells' `center_xy_um −
recorded_xy_um`); that the walls of the far wells (B2 and C5 on the 24-well) are found
with Z left where the operator focused at the first well clicked (a plate's flatness);
that the farthest-first order and three wells are the right ones for the lab's plates;
the time of three wells with the travel between them (session 7: about 8.6 s a well);
the card and the strip's lines read at the stand; and `plate_centre_xy_um` kept right
after a plate is taken out and put back.

### 33.11 After #808: the orientation said, a next action by the reason, the records (#809)

The review of #808 and its develop session left five things, none blocking. This
section fixes what changes; everything of 33.1 to 33.10 that it does not name stands.
The record keeps its schema: no field is added, `WallImages.frames` is counted as its
name says.

- **D10. The orientation is said, not checked.** The well grid of every round-well plate
  of the registry is symmetric under a half turn about its centre, and the holder's
  estimate is centred on that centre, so a plate declared `not-turned` that lies
  `turned-180` starts every chosen well on its opposite's walls, fits with a residual
  near zero and names every well for its opposite (FM-217). With `refs` the operator
  named each well from the plate itself, and a wrong orientation is a rotation of 180°
  that the fit refuses; in the chosen mode no one looked. Nothing in the walk can tell
  the two apart (the walls are the same walls), and a check needs something the plate
  does not show to the walk: a marked well, or the operator's answer on the page (the
  tool of #782). So the record says it: `orientation_line(params.orientation)` is
  `the plate is taken to lie <orientation>, and nothing checked it: a plate lying the
  other way round registers as well, each well named for its opposite` (147
  characters for either value, measured), in `assumed` **right after `chosen_line`**,
  in the chosen mode only. A registration with `refs` is written byte for byte as
  before (D1). A check is an issue of its own when the lead asks for one.
- **D11. The next action follows the reason the wells were passed over.** A well's size
  is the plate's property: with the wrong plate type every chosen well is passed over
  for it, and "check that the light is on" sends the operator the wrong way.
  `size_why(diameter_um)` is `measures <D:.0f> µm across` (the `why` of 33.4's table,
  now built in one place, `choice.py`, which `loop.py` imports; `choice.py` imports
  only `algorithm.py`, so there is no cycle), and `is_size_why(why)` reads it back.
  `failure_reason` gains `plate` and `diameter_um` (the plate's nominal well, `2 ×
  radius_um`); when at least one well was passed over and **every** well passed over
  was passed over for its size, line 1 is `no registration: <m> of 2 wells measured,
  <n> passed over for a size off the <plate> plate's <diameter:.0f> µm: check the
  plate type, then run again.` (135 characters with nine wells on a 96-well, measured;
  the whole stays under 600 with `AUTOFOCUS_LEFT_OFF`: 541 at the worst, measured).
  Line 2 is unchanged. A mix of reasons keeps today's line 1. The loop does not stop
  early on a second wrong size: the bound of tries is what ends it.
- **D12. The residual's refusal in the chosen mode names `refs`.** The choice is
  deterministic, so "run it again" walks the same wells. In the chosen mode the end of
  `_fit_plate`'s residual refusal is `smc chooses the same wells each run: give refs
  centred by eye, or check the plate type` (the whole is 154 characters with a
  six-digit distance and the largest bound, measured); with `refs` it is `record it
  again, or check the plate type`, as it was.
- **D13. A plate seated turned by 2° or more is not handled, and D2 stands.** The demo
  registers at 1.5° and fails from 2.0° (#808's develop session: every far well's start
  error passes the search, and the five tries are all far wells). The registered
  rotations of Ti2-E sessions 5 to 7 lay within 0.04° of the declared orientation
  (33.1), so 1.5° is a margin of over thirty times what was seen. Starting a well from
  a pose fitted mid-run would reverse D2 and add a second place for an error, and
  choosing "away from the wells passed over" does not help a turned plate (every far
  well fails the same way). The first rounds' `center_xy_um − recorded_xy_um` decide
  (33.10): if a far well's grows towards half the search, an issue follows with those
  numbers.
- **D14. The smaller texts and records.**
  - `check_walk_size(stage, n_wells, search_um, step_um, *, fewer: str = "")` appends
    `, or <fewer>` when it is not empty; the chosen mode gives `lower wells_to_measure
    (<w>) or spare_wells (<s>)`, so a run of 6 + 3 wells on the demo reads `up to 648
    frames: use a lower magnification or a smaller search_um, or lower wells_to_measure
    (6) or spare_wells (3)`. `objective-offsets`, `plate-check` and `refs` give
    nothing and read what they read.
  - **`WallImages.frames` counts every frame of the walk, the wells passed over
    included**, as `elapsed_s` covers their time: the ratio of the two is the time of a
    frame (33.10). Measured before the change on the demo, A1's +Y lost: 39 frames
    recorded, 58 taken. `WellRefused` gains `frames: int = 0` (keyword-only, last,
    carried by `__reduce__`): the frames the well took before its refusal. `_refusal`
    gains a keyword `frames`; `_measure_side` gains a keyword `taken` (the frames of the
    well's earlier sides) and its two refusals give `taken + frames`; the three of
    `measure_well` give `taken`. `_measure_chosen` adds `refused.frames` to the series'
    count in its handler (an int, no exception kept, FM-98). With `refs` a refusal ends
    the run, so nothing changes there.
  - `asked_line`'s `reason` gains `"no-well"`, whose clause is `the plate has no other
    well to try`: the plugin gives it when fewer candidates than `wells_to_measure +
    spare_wells` cut the tries **and the stage names no soft limits**; with limits it
    stays `"no-room"`. Measured before the change on the demo (no limits, a 6-well, 6
    asked and 1 spare, A1 lost): `5 of the 6 wells asked were measured: no other well
    keeps its walls inside the stage's soft limits`, beside `NO_LIMITS_LINE`.
  - **One minimum.** `choice.MIN_WELLS = 2` replaces `_MIN_MEASURED`; `plugin.py`'s
    `_MIN_WELLS` is assigned from it (the page's copy, `WALLS_MIN_CENTRES`, is pinned
    to that name by `tests/unit/test_ui_guide.py`), and `wells_to_measure`'s `ge` is
    it. **One inside test.** `algorithm.within_limits(x_um, y_um, bounds) -> bool`
    (`bounds` is `((x_low, x_high), (y_low, y_high))`, `low <= v <= high`) is the
    test, and `loop.stage_bounds(xy)` turns `xy.limits_um()` into `bounds` or `None`;
    `check_soft_limits`, `choice._walk_inside` and `plugin._candidates` use them, so the
    seam of 33.3 is one function, not two kept in step by a test.

**Tests (#809)**: in `tests/unit/test_plate_walls_choice.py` the new texts, their
bounds and `is_size_why`; in `tests/test_plate_walls_auto_demo.py` a plate declared
the wrong way round that registers and says so, the size failure's line 1, the
residual's text, the walk bound's text, `frames` equal to the snaps with a well passed
over, and the no-limits line on a 6-well; every chosen mode's `assumed` gains the
orientation line after the chosen line. `tests/test_plate_walls_demo.py`,
`tests/test_objective_offsets_demo.py` and `tests/test_plate_check_demo.py` stay
unedited, the proof that `refs` and the two tools that share the loop are as they
were.

**Failure modes**: FM-64, FM-74, FM-98, FM-106, FM-124, FM-205, FM-217, FM-240.

### 33.12 After #809: the reason a well was out of room, the size line with a well measured (#817)

The two nits that #809's adversarial review deferred (items 7 and 8 of #817), both
about a sentence that blames something the facts do not show. §33.1 to §33.11 stand
except where this section names a text.

**What was measured (2026-12-09, planning #817)** on `main` `61344a8`, the demo stand,
and `choice.failure_reason`.

- **`no-room` is chosen on whether the stage names soft limits** (§33.11 D14). A 6-well
  plate (`PlateSample("6-well", (-39120.0, 19560.0), 0.0, seed=11)`), `wells_to_measure=6`,
  `spare_wells=1`, A1's +X wall lost, and soft limits of ±200 000 µm that cut no well, ended
  with `5 of the 6 wells asked were measured: no other well keeps its walls inside the
  stage's soft limits`: the plate has six wells for seven tries, and the limits are not what
  ended it.
- **The size line does not look at how many wells were measured** (§33.11 D11).
  `failure_reason(1, [("A1", "measures 5000 µm across"), ("A2", "measures 5100 µm
  across")], search_um=1000.0, plate="96-well", diameter_um=6400.0)` gives `no
  registration: 1 of 2 wells measured, 2 passed over for a size off the 96-well plate's
  6400 µm: check the plate type, then run again.` A well that was measured has the plate's
  size (a size off is what is passed over), so one well measured says the type is right,
  and the line sends the operator to the wrong place.

- **D15. `no-room` is the limits' reason only when the plate has the wells.** The run
  chooses `"bound"` when the candidates are at least `n_wells` (as it does), else
  `"no-room"` when the **plate** has at least `n_wells` wells (the soft limits cut the
  candidates below what the plate would give), else `"no-well"` (the plate itself has
  too few, with or without limits). `_candidates` returns the plate's well count
  (`len(estimate.all_well_positions)`) in place of the bool `limited`; `NO_LIMITS_LINE`
  stays keyed on `bounds is None`. A plate with too few wells *and* limits that cut one
  says `no-well`: the plate cannot give the wells asked whatever the limits are.
- **D16. The size line is for no well measured.** `failure_reason`'s line 1 names the
  plate type when `measured == 0` and **every** well passed over was passed over for its
  size, and is today's other line (the light, the holder) in every other case: a mix of
  reasons, or a well measured at the right size. The text of both lines is as it was.

**Tests (#817)**: in `tests/unit/test_plate_walls_choice.py`, the size line with `measured
= 1` and size whys only is the light-and-holder line, with 0 measured it is the plate
type's (the test of #809 that covers 1 measured changes with D16); in
`tests/test_plate_walls_auto_demo.py`, the 6-well run above with limits that cut none says
`the plate has no other well to try` and not the limits, and the existing
`test_fewer_wells_than_asked_for_want_of_room_say_so` (a 96-well with limits that cut
wells) still says `no other well keeps its walls inside the stage's soft limits`.

**Failure modes**: FM-106, FM-124, FM-205, FM-240.

## 34. The plate's shift between the map and the scan objectives, from two wall edges (#924)

Fixed by #924's plan (design session, 2026-12-10). Idea #912 decided that the shift
between the objective the cells are found with (the map's, the 10x) and the one they
are imaged with (the scan's, the 40x) is measured **on each plate**, by a step of the
recipe, from a well wall's edge at the top and one at the side, each imaged at both
objectives; that the value lives in the plate's run document, not the profile; and that
the profile's value only warns. m5 §30.12 D55 gave #924 the slot, the step, `nis-export`
applying the shift and `NisExportResult.offset_um`. The Ti2-E visit of 2026-12-10 that
was to show the edges at the 40x on wet wells did not take place: what only the stand
can say is in §34.6.

### 34.1 What is known (2026-12-10, `main` `bd148c5`)

- **No shift between the 10x and the 40x is applied anywhere today.** The Ti2-E's
  profile holds no `[objectives]` offset; `objective-offsets` (§20, four walls and a
  circle per well under each objective) never gave a usable one there (#548: a spread of
  10.9 µm against a bound of 2.25 µm). `route` at another objective than its scan's
  applies none and says so; `nis-export` writes the route's positions unconverted.
- **One number from the stand**: in Ti2-E session 7's scans, the same objects lay at
  40x = 10x + (+64.9, +167.3) µm (`docs/algorithms/low-mag-survey.md`, *What it is not*),
  which mixes the objectives' shift with a plate that may have moved between the two
  scans (FM-207). The Ti2-E's 40x field is 1412 px x 0.2776 µm = 392 µm (half 196 µm,
  `docs/hardware/nikon-ti2.md`): an edge centred at the 10x with that shift's 167 µm
  across it would lie 29 µm inside the 40x frame's edge, and a larger shift or a 10x
  centring off by as much puts it outside.
- **`plate-walls`' wall finder works at both demo objectives.** Measured with throwaway
  scripts (not committed) on `demo-sample` with `[sample] rotation_deg = 1.2`,
  `camera_rotation_deg = -0.93` and `objective_shift_um` set on the 40x, after
  `camera-calibration` under each objective (0.99988 µm/px at the 10x and 0.24997 at the
  40x, 512 x 512: the demo renders at the core's pixel size, not the profile's
  `[camera]`; the 40x field is 128 µm, half 64 µm): `find_wall` found 64 points in each
  of B2's `+Y` and `-X` frames at both objectives, the stage at the well's nominal wall.
  With the 40x's shift at (+16, -90), the 40x frame at the nominal `+Y` wall was all
  plastic (`why_no_wall`: "reads 717 to 885 counts ... its dark part is 0.90 of its
  bright part") and one step of 96 µm (0.75 of the frame) inwards found it.
- **The wall is a circle, and the two fields are of two widths.** A wall's position read
  as the median projection of its points on the outward direction carries the arc's
  sagitta at the median distance from the centre line, which grows with the frame's
  width: at a 96-well's radius (3200 µm), `(w / 4)^2 / 2R` is about 24 µm over the
  Ti2-E's 10x frame (1553 µm wide) and 1.5 µm over its 40x frame (computed), and the shift's
  component along the wall moves the point the frame's centre line meets. Fitted instead,
  both objectives' points of one well as two circles of **one** radius (two centres, one
  radius, least squares), the shift is the difference of the centres: on the runs above,
  (+15.94, -39.95) for a simulated (+16, -40), (+15.93, -89.95) for (+16, -90) and
  (+0.005, -0.005) for none; the radius came out at 3199.95 µm whatever it started from
  (3200 + 300 included), the fit's rms 0.16 to 0.22 µm. With the radius held at the
  plate's nominal +-50 µm instead, the shift moved by 0.5 to 1.4 µm: the radius is
  fitted, not taken from the plate.
- **A turn on the Ti2-E moves Z by itself** (-47.3 to -47.6 µm 10x to 40x, +47.0 to
  +47.35 back, sessions 5 to 8; the profile's `[safety.turn_z_step_um]`), and switches PFS
  off. The layer's `select` follows the condenser and lowers Z where the profile asks
  (m2 §14.5, §15.5); the page's ceiling (m2 §15.7) is the drive's, not the layer's.
- **The recipe's dry run ends after `map`** (`dry_run_ends_after`), so a step placed
  after it never runs in a dry run.

### 34.2 Decisions

- **D1. A plugin of its own, `objective-shift`**, provides the slot `objective-shift`.
  Not a method of `objective-offsets`: that tool writes the profile from the wells
  `plate-walls` measured, under targets it turns to with documents the expert names, and
  refuses wells that disagree so that no `done` record exists to write from (§20). This
  one measures two objectives on the wells the operator clicked, keeps its value in the
  run document, and ends `done` on what it could not measure (D5). It reuses
  `plate-walls`' loop (`measure_side`, D2) and `objective-offsets`' turn (`turn_checked`,
  D6), which move to shared functions.
- **D2. Two edges per well, each imaged at both objectives at one stage position.** The
  sides are `sides`, stage directions (FM-189), default `("+Y", "-X")`: any two that are
  not opposite give both axes. For each edge, the objective in place goes first: its
  frame is found by `plate-walls`' walk and centred on the wall (`measure_side`, the
  wall's nominal position from the plate, D7); then the turret turns and the other
  objective takes **one frame where the stage is** (`wall_here`), with no move between
  (the owner's method). Only when that frame shows no wall inside the search does the
  second objective walk and centre from the well's centre as the first did, and the edge
  records how far its two frames lie apart (`moved_um`) and an `assumed` line says that
  the stage's repeatability enters that well's shift. So the turret turns once per edge
  and the objectives alternate: the run starts with the objective in place (the target,
  in the recipe) and, with an even number of edges, ends at the target. When neither
  objective is in place, the first turn is to the target. On success the target is in
  place at the end, turned to if needed; the stage is left at the last frame.
- **D3. The well's shift is fitted** (`fit_two_centres`, pure): the wall points of both
  edges under the origin and under the target, in stage µm (`wall_points_um` of each
  frame at its own readback, with that objective's calibration matrix), fitted as two
  circles of one radius by Gauss-Newton from the well's centre and the plate's nominal
  radius; the well's shift is `target centre - origin centre`, the convention of
  `objective_shift_um` (m2 §13.2: what to add to a position found with the origin to
  have it with the target). A fit is refused for the well (a finding, D5) when it does
  not converge in `MAX_ITERATIONS = 50`, when the radius is more than
  `DIAMETER_TOLERANCE` (0.10, `plate_registration.algorithm`'s) from the plate's
  nominal, or when its rms exceeds `RMS_PIXELS = 3` pixels of the coarser objective
  (chosen: 0.16 to 0.22 µm measured on the demo at 1 µm/px). No matrix product (FM-131).
- **D4. The plate's shift is the wells' mean only when they agree.** `wells`, 1 to
  `MAX_WELLS = 4` (the recipe gives the first two wells clicked). Each well measured
  gives a shift; the spread is the largest distance between two of them
  (`objective_offsets.algorithm.spread_um`). With two or more and a spread within
  `max_spread_um` (default 5.0, the issue's), `shift_xy_um` is their mean
  (`mean_shift_um`). Over it, `shift_xy_um` is `None` and `problem` names every well's
  shift and the spread: the wells are never averaged past the bound. With one well
  measured (one clicked, or the others lost), `shift_xy_um` is that well's and an
  `assumed` line says no second well checked it.
- **D5. What the plate shows is a finding; what the stand does is a failure.** An edge
  not found by the walk, a wall lost in its centred frame, a frame at the second
  objective with no wall and a walk that finds none, a fit refused: the well's
  `problem` (the loop's `WellRefused` text, `pass_over=True`), and the run goes on to the
  next well and ends `done`, `shift_xy_um` `None` with `problem` when no well was
  measured. The frames of a side that was not found are kept as `plate-walls` keeps them
  (§17.8). The run **fails** (`PluginRunError`, nothing put back, FM-88) on: a dry run;
  no `confirm_turns`; a plate that is not usable; `origin` or `target` not on the turret,
  or the same; a well not on the plate; a calibration missing, doubled or unfit (D7); a
  walk too long or leaving the soft limits; on Windows, a run folder too long for the
  frames (all before anything turns or moves); then a turn the layer refused, a turret
  that reads another label after it, a Z still moving after it, a Z that does not come
  back (D6), a move the layer refused, a frame of another shape. A stop or a halt ends it
  where it is (`stopped`, the turret and the stage named in a WARNING).
- **D6. The turns.** `confirm_turns=true` is required on every stand (FM-14), as
  `objective-offsets` requires it; the recipe gives it, its first ask having named the
  turns (D9). Every turn is `turn_checked`: `select(label, confirm=True)`, the readback
  must be the label (FM-167, FM-188), Z read twice `Z_STILL_S` apart must not move more
  than `Z_STILL_UM` (FM-195); it returns Z after the turn. **Z must come back**: the Z
  after a turn to an objective may differ from that objective's first Z in this run (read
  before the first turn for the objective in place, after the first turn to it for the
  other) by at most `Z_RETURN_UM = 5.0` (chosen: the Ti2-E's turn steps differ by 0.6 µm a
  round trip at most), else the run fails before anything more moves: a stand that does
  not put the 40x back where it was brings it nearer the plate at every round trip. An
  engaged autofocus is switched off once, before anything moves (`plate-walls`'
  `switch_off_autofocus`, FM-223); nothing engages it again. No Z is set, no light
  touched. The page's turn ceiling (m2 §15.7) is not applied: the turns go between two
  objectives the recipe already turned to, and D6's return bound is the guard.
- **D7. The positions and the calibrations.** The wells' centres are the plate's
  (`ctx.upstream("plate")`, any method), moved into the origin's frame by
  `plate_for_objective` (§18), with its `assumed` line; the edge's nominal position is
  the centre plus the nominal radius along the side. Each objective's calibration is the
  one in `calibrations` (paths of run documents, matched by the objective they record,
  as `objective-offsets`' `_checked_calibrations`), else the run document's own
  `camera-calibration` when it is of that objective (`reads_optional`), else the run is
  refused before anything moves with what to run. Each is checked with `check_calibration`
  and `check_frame` (the frame's shape, the camera's turn). The search is `search_um`
  (default 300 µm: the stand's one number, 167 µm, and a margin) along the side, in steps
  of `STEP_FRACTION` of that objective's frame (`walk_offsets_um`).
- **D8. The profile's value warns only** (ADR-0012: the objective offsets stay in the
  profile). `profile_xy_um` is `shift_between(origin, target, turret)` (§28.4) when the
  profile has both offsets, else `None` and a line saying the profile holds none to
  compare with. When the plate's shift differs from it by more than `PROFILE_BOUND_UM =
  10.0` (chosen: twice the wells' bound), an `assumed` line says by how much and that
  the plate's is used (a plate that moved, a turret knocked, or a wall misread). Nothing
  writes the profile.
- **D9. The recipe's step, version 6 of `plate-to-nis`.** One step, `shift`, titled
  `The shift between {map} and {scan}`, after `calibrate-scan` and before `lay-out`, at
  the scan objective: `Run("objective-shift", _shift_pairs,
  skip_when=_shift_not_measured)`, closed when skipped or when `f.unusable("objective-
  shift")` is `None` (a `done` record whose `shift_xy_um` is `None` closes it: the list is
  written uncorrected and says so, m5 §30.12 D57; D24 asks that the record be a texture's).
  Its pairs: `origin=<map>`,
  `target=<scan>`, `wells=<the first SHIFT_WELLS = 2 wells clicked>`, `confirm_turns=true`
  and `calibrations=[<the scan objective's position document>]`, with the map objective's
  position document before it when the plate is not registered at the map objective
  (else the map's calibration is the run document's, `calibrate-register`'s). The
  documents come from two new `RecipeFacts` fields the session fills
  (`calibrations/position-<n>.json` of the label's position, `None` when the position is
  not known). **The explicit skip** is the profile's `[recipe] measure_objective_shift =
  false` (default `true`), read into `RecipeFacts.measure_objective_shift`: the action ends
  `done` with `not needed: <SKIP_SHIFT>`, no record is written, and the export says the
  list is not corrected. **The first ask names the turns** (FM-14): `_turns` ends `and
  later to {scan}, turning between {map} and {scan} to measure the shift between them`
  unless the step is skipped. The step reads what `scan-objective` (the turn) and
  `calibrate-scan` (the scan objective's document) make, not `focus-scan`'s answer: for
  #946's D50, `focus-scan` is not read by this step. `version` is 6; #946's is the live
  one plus one (D50), so 7.
- **D10. `nis-export` applies the shift**, and only it (m5 §30.12 D55). `reads_optional
  = ("objective-shift", "scan")`. `offset_for(route, scan, shift)` (pure) decides, in
  this order, each `None` with one `assumed` line:
  1. `route.objective` is `None` or is the scan's objective (`scan.objective`): the
     positions were found at the objective they are imaged with; nothing applies;
  2. no usable `scan` record, or it records no objective: not known where the positions
     were found;
  3. no usable `objective-shift` record: the shift between the scan's objective and the
     route's was not measured on this plate;
  4. its `origin` is not the scan's objective or its `target` not the route's: measured
     between two other objectives;
  5. its `shift_xy_um` is `None`: not measured, with its `problem`;
  6. otherwise `offset_um` is `shift_xy_um`, added to every stop's `x_um` and `y_um`,
     with a line naming the shift, the two objectives and the wells it came from.

  The route's record is not changed; the list's positions are. `NisExportResult.offset_um:
  tuple[float, float] | None = None`, left out of the written result when `None` (an
  older smc reads it, FM-107). The profile's `[objectives]` is not read here (no stand
  is needed: `nis-export` runs offline).
- **D11. Frames.** `save_frames` (default true): the frames centred on each wall, and the
  second objective's, under `objective-shift/<token>/origin/` and `.../target/`, named as
  `plate-walls` names them (`found_name`), the path checked before anything moves
  (`check_frame_paths`, FM-24). No label is in a path.
- **D12. A STOP** ends the run `stopped` where it is (no checkpoint: a run is a few
  frames); the next run measures afresh. In the recipe, the step ends `stopped` and *Try
  again* runs it from its action; `lay-out` is not reached.

### 34.3 Interface

```python
# smc/plugins/slots/objective_shift.py (slot "objective-shift")
class ShiftEdge(SlotValue):
    side: WallSide
    first: Literal["origin", "target"]  # the objective that walked and centred
    origin: WallFrame | None  # None: not found under the origin
    target: WallFrame | None
    moved_um: float | None  # between the two frames' readbacks; None unless both
    problem: str | None
```

```python
class ShiftWell(SlotValue):
    well: str
    edges: tuple[ShiftEdge, ...]  # in the order taken
    origin_centre_xy_um: tuple[float, float] | None
    target_centre_xy_um: tuple[float, float] | None
    radius_um: float | None
    rms_um: float | None
    shift_xy_um: tuple[float, float] | None  # target centre - origin centre
    problem: str | None  # None when shift_xy_um is set
```

```python
class ObjectiveShiftResult(PluginResult):
    origin: str
    target: str
    wells: tuple[ShiftWell, ...]
    shift_xy_um: tuple[float, float] | None  # the plate's; None: problem says why
    spread_um: float | None  # None with fewer than two wells measured
    max_spread_um: float = Field(gt=0.0)
    problem: str | None
    profile_xy_um: tuple[float, float] | None  # the profile's, compared only (D8)
    calibration_origin: str  # the document as typed, or "the run document"
    calibration_target: str
    frames: int = Field(ge=0)
    folder: str | None  # objective-shift/<token>, None when frames are not saved
    elapsed_s: float = Field(ge=0.0)
```

```python
# smc/plugins/objective_shift/plugin.py
class ObjectiveShiftParams(PluginParams):
    origin: str  # the objective the positions are found with (the map's)
    target: str  # the objective they are imaged with (the scan's)
    wells: tuple[str, ...] = Field(min_length=1, max_length=MAX_WELLS)
    sides: tuple[WallSide, WallSide] = DEFAULT_SIDES  # not opposite
    calibrations: tuple[Path, ...] = Field((), max_length=2)
    confirm_turns: bool = False
    search_um: float = Field(DEFAULT_SEARCH_UM, gt=0.0, le=MAX_XY_OFFSET_UM)
    max_spread_um: float = Field(DEFAULT_MAX_SPREAD_UM, gt=0.0, le=100.0)
    settle_ms: float = Field(0.0, ge=0.0, le=10_000.0)
    save_frames: bool = True
```

`ObjectiveShiftPlugin`: `name = provides = "objective-shift"`, `requires = (XYStage,
Camera, ObjectiveTurret)`, `reads = ("plate",)`, `reads_optional =
("camera-calibration",)`.

```python
# smc/plugins/objective_shift/algorithm.py (pure)
MAX_WELLS: Final = 4
DEFAULT_SIDES: Final[tuple[WallSide, WallSide]] = ("+Y", "-X")
DEFAULT_SEARCH_UM: Final = 300.0
DEFAULT_MAX_SPREAD_UM: Final = 5.0
PROFILE_BOUND_UM: Final = 10.0
RMS_PIXELS: Final = 3.0
MAX_ITERATIONS: Final = 50
Z_RETURN_UM: Final = 5.0


@dataclass(frozen=True, slots=True)
class TwoCentres:
    origin_xy_um: tuple[float, float]
    target_xy_um: tuple[float, float]
    radius_um: float
    rms_um: float


def fit_two_centres(
    origin_points_um: npt.NDArray[np.float64],
    target_points_um: npt.NDArray[np.float64],
    *,
    start_xy_um: tuple[float, float],
    start_radius_um: float,
) -> TwoCentres: ...  # ValueError: too few points, no convergence


def edge_order(
    wells: Sequence[str],
    sides: tuple[WallSide, WallSide],
    first: Literal["origin", "target"],
) -> tuple[tuple[str, WallSide, Literal["origin", "target"]], ...]: ...


def plate_shift(
    shifts: Sequence[tuple[float, float]], max_spread_um: float
) -> tuple[tuple[float, float] | None, float | None]: ...
```

```python
# smc/plugins/plate_walls/loop.py: measure_side is today's _measure_side, made public
def wall_here(
    xy: XYStage,
    camera: Camera,
    ctx: RunContext,
    walk: WallWalk,
    well: str,
    centre_xy_um: tuple[float, float],
    side: WallSide,
    save_errors: list[str],
) -> tuple[WallFrame, npt.NDArray[np.float64]] | str: ...  # str: why no wall here
```

```python
# smc/plugins/objective_offsets/turns.py (new; objective-offsets' _turn, its texts named by stage)
def turn_checked(
    stage: str,
    turret: ObjectiveTurret,
    z_stage: ZStage | None,
    target: str,
    ctx: RunContext,
) -> float | None: ...


def warn_turret_left(stage: str, ctx: RunContext, turret: ObjectiveTurret) -> None: ...
```

```python
# smc/plugins/nis_export/plugin.py
def offset_for(
    route: RouteResult, scan: ScanResult | None, shift: ObjectiveShiftResult | None
) -> tuple[tuple[float, float] | None, str]: ...
```

`NisExportResult` gains `offset_um: tuple[float, float] | None = None` (D10).
`RecipeFacts` gains `map_calibration_document: Path | None = None`,
`scan_calibration_document: Path | None = None` and `measure_objective_shift: bool =
True`; `RecipeSection` gains `measure_objective_shift: bool = True`. `plate_to_nis.py`
gains `SHIFT_WELLS: Final = 2`, `SKIP_SHIFT: Final[str]`, `_shift_pairs`,
`_shift_not_measured` and `_shift_closed`.

### 34.4 Tests

- `tests/unit/test_objective_shift_algorithm.py`: `fit_two_centres` on points drawn on
  two circles of one radius, a known shift with both components non-zero (FM-203) and
  arcs of two widths, recovers the shift within 0.01 µm and the radius from a start 300
  µm off; the projection's bias that D3 avoids, shown on the same points; refusals (too
  few points, a single arc); `plate_shift` (agree, disagree, one); `edge_order`
  alternates and ends at the target with an even count.
- `tests/test_objective_shift_demo.py` (`demo-sample`, the camera turned -0.93°, the
  plate 1.2°, shifts on both objectives so that the expected one is written out as the
  difference, FM-124): within 2 µm for a shift inside half the 40x field and for one
  beyond it (the walk); the turns counted (one per edge) and the target in place at the
  end; the profile's value compared (D8); an edge lost at the target (a camera double
  with no wall) and two wells that disagree (a double that shifts one well) end `done`
  with `shift_xy_um` `None` and the problem; Z that does not come back fails before the
  next move; a stop mid-run leaves the turret and the stage where they are.
- `tests/unit/test_nis_export_offset.py`: `offset_for`'s six rules; the written list's
  positions moved by `offset_um` exactly (`format.decode`), the route record unchanged; a
  record without `offset_um` loads.
- `tests/unit/test_recipe_plate_to_nis.py`, `tests/test_recipe_demo.py`: version 6's keys,
  the step's pairs (with and without the map's document), the skip, `_turns`; the recipe
  to the NIS file on `demo-sample` with a shift, the list moved by the measured shift; a
  STOP in `shift` and *Try again*.
- The registries: a case in `tests/test_tool_contracts_demo.py` (both stands), a
  round-trip case in `tests/unit/test_preset_from_document.py`, `TOOL_TITLES`.

### 34.5 Failure modes

FM-14, FM-24, FM-50 (the documents' paths, as `scan-plan`'s `calibration`), FM-74,
FM-88, FM-98, FM-104, FM-107, FM-124, FM-125, FM-131, FM-142, FM-167, FM-188, FM-189,
FM-195, FM-203, FM-207, FM-223, FM-236. A new entry: a position read off a curved
edge by projection, from frames of two widths (D3).

### 34.6 Not verified (the stand's check, Ti2-E)

- What a wall's edge looks like at the 40x on a wet well, at the Z a turn leaves (the
  meniscus's shadow and a dim inside beside the wall, §17.9, were seen at the 4x and the
  10x only): whether `find_wall` finds it at all. The frames are saved for that visit.
- That the two wells' shifts agree within 5 µm, and a cell chosen on a 10x frame lands
  within 20 µm of its 40x field's centre (#924's last criterion).
- That Z comes back within 5 µm over four turns, and the time of a turn there.

### 34.7 What this does not do

- No shift in the bench's 40x scan by smc (`scan-plan` at the 40x keeps the profile's
  offsets, §18); in the recipe after #946 the 40x fields reach the stand only through the
  list. No Z or autofocus offset (m5 §30.12 D56). Nothing writes the profile.

### 34.8 The shift from the texture both frames share (#1043)

Fixed by #1043's plan (design session, 2026-12-16). At the Ti2-E on 2026-12-15 the first
run at a stand ended `done`, `problem: null`, rms 2.38 µm, with (-48.1, +51.2) µm on B3,
and `nis-export` moved the list by it; the droplets seen in both frames of the same run
put the shift at about (+17, -38.5) µm (#1049). This section replaces D3's fit as the
measure: the walls place the frames, the texture inside the well gives the shift.

#### 34.8.1 What was measured (planning #1043, `main` `e4f6557`)

All with throwaway scripts (not committed) on the run's own frames
(`local/scans/2026-12-15-s12/t3/objective-shift/63a13727ffd1/`, the 10x calibration of the
run document, the 40x one of `calibrations/position-3.json`) and on the frames that
`tests/test_objective_shift_demo.py` saves on `demo-sample`.

- **Why the walls are wrong, and why `objective-offsets` was not.** At the 10x (Ph1) the
  wall is a soft dark band; at the 40x (N2, DIC) a sharp edge further out. Against the
  texture's shift, the 40x sees the `+Y` wall about 92.8 µm and the `-X` wall about
  66.0 µm further out than the 10x does. `fit_two_centres` fits **one** radius to both
  objectives from two edges each, nearly straight over the frames (a 24-well's radius is
  7750 µm), so the radius stays at its start (7749.8) and each edge's offset goes whole
  into the target's centre: (-48.1, +51.2) = (+17.95 - 66.0, -41.64 + 92.8). The rms
  stays small because each objective's points lie well on its own circle.
  `objective-offsets` (§20) fits each objective's circle from **four** walls: an edge seen
  further out on every side changes that objective's radius and cancels in its centre.
  Ti2-E session 5 measured with it (+17.51, -37.97) in B2 and (+14.51, -41.25) in C3, two
  wet wells (#548), within 4 µm of the texture's value here.
- **The texture gives the shift on both edges.** Both frames put on one stage-aligned grid
  at the coarser pixel size (each smoothed first by half a grid step), a band-pass of 1.5
  to 6 µm, the 40x frame's part inside its own wall by 25 µm matched over the 10x frame
  by normalised cross-correlation: `+Y` (+16.92, -42.96) µm, the best match 2.76 times the
  next one; `-X` (+18.99, -40.33) µm, 5.47 times. They lie 3.35 µm apart; their mean,
  (+17.95, -41.64), lies 3.8 µm from (+17, -38). 0.1 s an edge on the PC of the
  measure. What matters is cutting the wall out of the template: with a margin of 0 the
  ratios fall to 1.40 (`+Y`) and 1.11 (`-X`), with 40 µm of the plastic kept to 1.10
  and 1.03 and the best match lands 150 to 230 µm away: the wall's edge, which the two
  objectives see apart, wins along its own length. The smoothing before the grid
  changes little (2.64 and 5.24 without it); it is kept against aliasing.
- **Wrong frames do not pass.** The `-X` 40x frame matched over the `+Y` 10x frame, turned
  by 0, 90, 180 and 270°: the best match 1.01 to 1.21 times the next.
- **On `demo-sample`** (the camera turned -0.93°, the plate 1.2°, a shift of (+16, -40)
  and of (+16, -90) µm): within 0.2 µm on every edge that has texture, 3.1 to 3.6 times
  the next. The demo's 40x field is 128 µm: with the 40x's shift of -40 µm in Y, the
  `+Y` wall lies 40 µm inside the frame's centre, and nothing of the well is left
  beyond the 25 µm margin (0 px), so that edge gives no texture shift and the well's is
  the `-X` edge's. **The Ti2-E's walls reproduced on the demo**: the 40x frames' dark
  part grown by 32 px (8 µm) moves the 40x's walls 8 µm inwards; the walls' fit then
  gives (+23.9, -48.0), rms 0.19 µm, passing every bound of D3, and the texture still
  (+16.2, -39.9) and (+16.0, -40.1).
- **A crop small enough to commit gives the same numbers**: the 10x frames cropped to
  their central 480 x 480 px, the 40x frames binned 2 x 2 to 706 x 706 (their matrix
  doubled; both crops keep the frame's centre, so the readbacks stay): the same shifts
  within 0.03 µm, with a search of 60 or 120 µm. As four `.npy` files compressed by the
  standard library's `lzma` (preset 9, extreme): 1.16 MB, the largest 442 KB, under the
  500 KB of the `check-added-large-files` hook (a zlib TIFF of the `-X` 40x frame was 544
  to 575 KB, predictor or not). Water droplets on an old plate's glass: nothing of a
  sample or of the stand's PC.
- **`skimage.transform.warp`** refuses a plain function as its inverse map in 0.26 (it
  looks for the class of a bound method); a coordinate map given as an array, built
  entry by entry, works and makes no matrix product (FM-131). The whole function ran
  under `-W error::RuntimeWarning`, `mypy --strict` and `ruff` clean.

#### 34.8.2 Decisions

- **D13. The shift is measured on the texture, edge by edge** (`texture_shift`, pure, in
  `smc/plugins/objective_shift/texture.py`). For one edge, with the two frames, their
  matrices and readbacks, the side and the target's wall points (stage µm):
  1. The grid step is the coarser pixel size of the two (`sqrt(|det|)` of each matrix).
     The target is rendered on `n_t = 2 * floor(HALF_SHARE * min(shape) * its pixel size
     / step) + 1` points a side, centred on its readback, rows along +Y and columns along
     +X; the origin on `n_t + 2k` points, `k = ceil(search_um / step)`, centred on the
     **target's** readback from its own: placement `k` along both axes is a shift of
     zero, whatever `search_um` (a grid rounded apart moved the result 0.4 µm when tried).
     Each frame is smoothed first by a Gaussian of `0.5 * step / its pixel size` px when
     that is above 0.5, then sampled bilinearly (`skimage.transform.warp` with a
     coordinate map, NaN outside the frame). `HALF_SHARE = 0.45`: just inside half the
     frame, so the target's grid holds no NaN at the cameras' turn.
  2. Both grids are band-passed: the NaN filled with the grid's median, a Gaussian of
     `FINE_SIGMA_UM = 1.5` minus one of `COARSE_SIGMA_UM = 6.0`, in grid steps.
  3. The template is the target's band-passed grid **inside its own wall** by
     `TEXTURE_MARGIN_UM = 25.0`: the lines (columns for an X side, rows for a Y side)
     whose position along the outward direction is at most the median of the target's
     wall points along it minus the margin. Fewer than `MIN_TEXTURE_PX = 16` lines: no
     shift, "too little of the well inside the wall in the target's frame".
  4. `skimage.feature.match_template` over the origin's band-passed grid. A placement
     whose window holds a pixel outside the origin's frame (an integral image of its NaN
     mask), and a score that is not finite, score `-inf`. None left: no shift.
  5. The best placement, refined per axis by a parabola through it and its two
     neighbours (none at a border); the next best outside a square of
     `ceil(PEAK_EXCLUSION_UM / step)` placements around it, `PEAK_EXCLUSION_UM = 10.0`.
     Their ratio below `MIN_TEXTURE_RATIO = 1.5` (camera-calibration's bound for the
     same question): no shift, "the texture does not tell: the best match is r times the
     next, 1.5 asked".
  6. The shift is `-(placement - (k + offset of the template)) * step` on each axis:
     target minus origin, the convention of `objective_shift_um` (D3). It is measured
     with each frame at its own readback, so an edge whose second objective walked
     (`moved_um`) is measured as well.
- **D14. The well's shift is its edges' texture shifts.** Two that lie within
  `max_spread_um` of each other: their mean (`plate_shift`, D4, reused); one: that edge's,
  with an `assumed` line naming the other edge and why it gave none; two that disagree,
  or none: the well has no shift and its `problem` names each edge's value or reason.
  `max_spread_um` now bounds both the edges of a well and the wells of a plate; its
  description says so, its default stays 5.0 (the Ti2-E's two edges lay 3.35 µm apart).
  An edge with a wall problem still ends its well's edges as before (D5): the next edge
  is not taken.
- **D15. The walls' fit stays, as a record.** `fit_two_centres` and its bounds run as
  before; the difference of its centres goes to `ShiftWell.walls_shift_xy_um`, never into
  a shift. A fit refused, or a fit past its bounds, is an `assumed` line and no longer the
  well's `problem`. When the walls' and the texture's shifts of a well lie more than
  `PROFILE_BOUND_UM` apart, an `assumed` line says by how much and that the walls'
  edges do not lie at one place under the two objectives.
- **D16. The result says how it was measured.** `ObjectiveShiftResult.measured_from:
  Literal["texture"] | None = None`; this code writes `"texture"`, and a record written
  before #1043 loads with `None`: its `shift_xy_um` is the walls'. Each new optional field
  (this one, `ShiftEdge.texture`, `ShiftWell.walls_shift_xy_um`) is left out of the dump
  when `None`, as `NisExportResult.offset_um` is (FM-107).
- **D17. `nis-export` applies only a texture's shift.** `offset_for` gains a rule between
  D10's 4 and 5: `shift.measured_from != "texture"` gives no offset and the line "the
  shift between {found} and {imaged} in this run document was measured from the walls'
  edges alone, which the two objectives do not see at one place: the list is not
  corrected for it; run objective-shift again". The rules after it are renumbered 6 and
  7. The operator's tool shows the same line (it calls `offset_for`).
- **D18. The frames reach the measure in memory.** `measure_side` and `wall_here` return
  the frame they found the wall in, as snapped, as a third element; `plate-walls`'
  `measure_well` drops it. Nothing else in the loop changes.
- **D19. The overlay the operator sees is #1056** (`src/smc/ui/`, after lane S1's issues).
  Nothing here draws.
- **D20. Session 10's frames as test data.** The four frames of B3, cropped and binned as
  measured above (the 10x's rows and columns 466 to 945; the 40x's 2 x 2 means rounded
  to `uint16`, its matrix doubled), as `B3_<side>_<origin|target>.npy.xz` under
  `tests/data/objective-shift-ti2-2026-12-15/`, with a `frames.json` holding each file,
  its matrix, its readback (the run's, unchanged), the side and the objective's label,
  and the expected (+17, -38) µm; written by `scripts/dev/crop_shift_frames.py` from the
  run folder, read back and compared before it writes `frames.json`. A test on the full
  frames, skipped when absent (`SMC_SESSION10_DIR`, else `local/scans/2026-12-15-s12/t3`
  of the checkout), shows the walls' value.

#### 34.8.3 Interface

```python
# smc/plugins/objective_shift/texture.py (pure)
TEXTURE_MARGIN_UM: Final = 25.0
FINE_SIGMA_UM: Final = 1.5
COARSE_SIGMA_UM: Final = 6.0
HALF_SHARE: Final = 0.45
MIN_TEXTURE_PX: Final = 16
MIN_TEXTURE_RATIO: Final = 1.5
PEAK_EXCLUSION_UM: Final = 10.0


@dataclass(frozen=True, slots=True)
class TextureShift:
    shift_xy_um: tuple[float, float] | None  # target minus origin; None: see problem
    peak: float | None  # the best normalised correlation
    ratio: float | None  # the best over the next best
    problem: str | None


def texture_shift(
    origin_frame: npt.NDArray[Any],
    origin_matrix: Matrix2,
    origin_xy_um: tuple[float, float],
    target_frame: npt.NDArray[Any],
    target_matrix: Matrix2,
    target_xy_um: tuple[float, float],
    *,
    side: WallSide,
    target_wall_um: npt.NDArray[np.float64],
    search_um: float,
) -> TextureShift: ...  # ValueError: a frame not 2-D, a matrix that cannot be inverted
```

```python
# smc/plugins/slots/objective_shift.py
class EdgeTexture(SlotValue):
    shift_xy_um: tuple[float, float] | None
    peak: float | None
    ratio: float | None
    problem: str | None
```

`ShiftEdge` gains `texture: EdgeTexture | None = None` (`None`: the edge has a problem, or
the record is older). `ShiftWell` gains `walls_shift_xy_um: tuple[float, float] | None =
None`; its `shift_xy_um` is now the texture's (D14) and its `problem` the reason it has
none. `ObjectiveShiftResult` gains `measured_from: Literal["texture"] | None = None`. All
three are left out of the dump when `None`.

`smc/plugins/plate_walls/loop.py`: `measure_side` returns `tuple[WallFrame,
npt.NDArray[np.float64], npt.NDArray[Any]]` (the frame the wall was found in, as
snapped, last) and `wall_here` that tuple or `str`; their parameters do not change.

#### 34.8.4 Tests

- `tests/unit/test_objective_shift_texture.py`: `texture_shift` on two synthetic frames
  of one scene (8000 Gaussian dots of sigma 1.5 µm, 300 counts on 1000, in an 800 µm
  square: one per 80 µm², noise of 10 counts), the origin at 1.0 µm a pixel, the target
  at 0.25 µm turned 2°, both 512 x 512 at one readback, the target's content moved by
  (+13.7, -21.3) µm, and a plastic of 100 counts beyond a `-X` wall that the target sees
  30 µm further out than the origin. Measured: (+13.51, -21.28) µm, 2.69 times the next,
  the same with a search of 60 and 61 µm; so the shift within 0.5 µm. The target's dots
  from another seed: no shift, 1.01; the target's wall drawn at x = +36 µm, so that
  nothing of its grid lies 25 µm inside it: no shift, "too little"; the margin set to 0
  (monkeypatch): no shift, 1.00, so a mutant that drops the margin fails.
- The same module, on session 10's committed crops: each edge's texture shift and the
  mean within 5 µm of (+17, -38), the two edges within 5 µm of each other, each ratio
  above 2; and on the full frames when present: the walls' fit 50 µm or more from
  (+17, -38).
- `tests/test_objective_shift_demo.py`: the 40x frames' dark part grown by 32 px (a camera
  double) gives the plate's shift within 2 µm of (+16, -40), `walls_shift_xy_um` more than
  8 µm from it and the `assumed` line; the existing tests read the texture's shift, with
  `+Y` giving no texture at the demo's (+16, -40) (the reason in `ShiftEdge.texture`) and
  both edges at (+16, -90); `measured_from == "texture"`.
- `tests/unit/test_nis_export_offset.py`: a record with `measured_from=None` and a shift
  gives no offset and the line; the rules in their new order.

#### 34.8.5 Failure modes

FM-107 (the new fields left out when `None`), FM-124, FM-131 (the coordinate map written
out), FM-203, FM-207, FM-333, and FM-356, the entry this section added: **a feature that
two imaging modes show at two places, fitted with a parameter they share**: the wall's
edge in phase contrast and in DIC, one radius for both objectives; each fit is good, the
rms small, and the difference of the two is the difference of the modes, not the shift
(§34.8.1). The check: the quantity is measured on what both images show alike (here the
texture inside the well, the wall cut out), and a test that draws the feature at two
places for the two modes recovers the shift.

#### 34.8.6 Not verified (the stand's check, Ti2-E, January)

- The texture on another plate and another well: droplets of water on an old glass are
  what B3 showed; a fresh plate with medium and cells may show less near the wall, and
  then no shift (the list not corrected, and said).
- That a list moved by the texture's shift lands on the objects within 20 µm (#1043's
  last criterion), on two wells.
- Whether the shift changes from plate to plate (#1052).

### 34.9 What the overlay needs of the record, and the rendering it shares with the measure (#1056)

Fixed by #1056's plan (design session, 2026-12-21). The operator is shown the two frames of each
edge overlaid with the edge's shift applied (m5 §37), and D19 left the drawing to the tool. The tool
must show **what the measure saw**: the same grid, the same smoothing, the same band-pass. Two
things stand between the record of §34.8 and that picture.

- **The record does not say which matrices it measured with.** It names the calibrations
  (`calibration_origin`, `calibration_target`): `the run document` is the document's own
  `camera-calibration`, which any later run of that plugin replaces (a second objective's, the
  bench's), and a typed path is a path on the PC that ran the measure, outside the run folder
  (measured on the demo walk: `calibration_target` is the absolute path of
  `calibrations/position-1.json`, `calibration_origin` is `the run document`), which a folder copied
  to a laptop does not carry. A page that read them again would draw a picture with a matrix the
  measure did not use, or none, and the shift would not coincide: a picture that disagrees with its
  own record without a word (FM-207's family: a quantity read again from a source that changed).
- **The rendering is private to `texture_shift`.** `_on_grid`, `_smoothed` and `_band_passed` are
  `texture.py`'s, and the match runs inside `texture_shift`.

#### 34.9.1 Decisions

- **D21. The result keeps the two matrices it measured with.** `ObjectiveShiftResult` gains
  `origin_matrix_um_per_px: Matrix2 | None = None` and `target_matrix_um_per_px: Matrix2 | None =
  None`: the `matrix_um_per_px` of the calibration of each objective as the run used it (`(dx, dy) =
  M @ (d_col, d_row)`, µm), one for each objective and never one for each edge (an objective has one calibration
  in a run, D7). The plugin writes them from `objectives["origin"].calibration` and
  `objectives["target"].calibration` where it builds the result. Both are left out of the written
  record when `None`, in the serializer that already leaves `measured_from` out (FM-107), so that a
  record without them is written key for key as before; a record of #1043 loads with both `None`,
  and the overlay says it cannot be drawn for it (m5 §37 D4). A document written with them is
  refused by an older smc, as every new field is (FM-107): the stand's PC and the laptop run one
  version.
- **D22. `edge_overlay`: the measure's grid, the target moved by the shift.** In
  `smc/plugins/objective_shift/texture.py` (pure), beside `texture_shift` and built from the same
  private functions: the step is the coarser pixel size of the two matrices, the grid
  is `n_t` points a side centred on the **target's** readback (D13 step 1), each frame smoothed
  first as in D13 and sampled by `_on_grid`, both grids band-passed as in D13 step 2. The origin is
  sampled at the grid; the target is sampled at the grid **moved by `shift_xy_um`** (its centre
  `target_xy + shift`): what the origin sees at `x` the target sees at `x + shift` (D13 step 6's
  convention, `target - origin`), so with the shift of the edge the two grids coincide where the
  texture is common. Both are `NaN` wherever either of the two **sampled** grids leaves its frame,
  so the picture holds the region both frames hold and nothing else. With `shift_xy_um = (0, 0)` the
  two frames are drawn as the stage read them. No template, no wall and no match: the shift is
  given, never searched, so the overlay cannot disagree with the record about what was found.
  It raises the `ValueError`s `texture_shift` raises for the frames, the matrices and the readbacks,
  and one for a shift that is not finite.
- **D23. The overlay uses the edge's own shift, not the plate's.** The question the picture
  answers is "does the texture this edge measured coincide"; the plate's shift is the mean of its
  edges (D14), and the page says how far it lies from the edge's (m5 §37 D5).

#### 34.9.2 Interface

```python
# smc/plugins/slots/objective_shift.py (ObjectiveShiftResult gains, after measured_from)
origin_matrix_um_per_px: Matrix2 | None = None
target_matrix_um_per_px: Matrix2 | None = None
# both left out of the written record when None, in _leave_out_a_measure_not_named
```

```python
# smc/plugins/objective_shift/texture.py (pure)
@dataclass(frozen=True, slots=True)
class EdgeOverlay:
    origin: npt.NDArray[
        np.float64
    ]  # band-passed, (n, n), rows along +Y, columns along +X; NaN outside
    target: npt.NDArray[np.float64]  # the same grid, sampled at grid + shift
    step_um: float  # the grid's pixel, the coarser of the two frames' (D13)
    centre_xy_um: tuple[
        float, float
    ]  # the grid's centre, stage um: the target's readback
    shift_xy_um: tuple[float, float]  # the shift the target was moved by


def edge_overlay(
    origin_frame: npt.NDArray[Any],
    origin_matrix: Matrix2,
    origin_xy_um: tuple[float, float],
    target_frame: npt.NDArray[Any],
    target_matrix: Matrix2,
    target_xy_um: tuple[float, float],
    *,
    shift_xy_um: tuple[float, float] = (0.0, 0.0),
) -> EdgeOverlay: ...
```

#### 34.9.3 Tests

`tests/unit/test_objective_shift_overlay.py`: on the scene of §34.8.4 (target content moved by
(+13.7, -21.3) µm), the zero-lag correlation of the two band-passed grids, over the pixels both
frames hold and 5 µm or more inside both walls (`x > 5` µm for the `-X` side), is 0.992 with the
shift `texture_shift` measured ((+13.80, -21.28) µm), 0.008 with `(0, 0)` and 0.024 with the opposite
sign (measured for this section; the test asserts above 0.9 and below 0.2, so that a mutant that moves
the target the wrong way fails); on session 10's committed crops with each edge's own shift (measured
for this section, inside the wall by 25 µm: `+Y` 0.285, `-X` 0.405, against -0.025 and 0.016 unmoved,
asserted above 0.2 and below 0.1);
the grid is the one `texture_shift` uses (step and size); `NaN` where either frame does not reach;
the refusals. `tests/unit/test_objective_shift_record.py`: the two matrices round-trip, are left out
when `None`, and a record without them loads. `tests/test_objective_shift_demo.py`: the record of a
run holds each objective's calibrated matrix.

#### 34.9.4 Failure modes

FM-107 (the new fields left out when `None`), FM-131 (no matrix product on coordinates, no NaN
compared), FM-75 (`float64` throughout), FM-207, FM-356.

### 34.10 What the texture's shift left open (#1112)

Fixed by #1112's plan (design session, 2026-12-24), from the Report and the adversarial
review of #1081.

#### 34.10.1 What was measured (`main` `8e6406be`, `demo-sample` and synthetic frames)

- A plate whose `shift` step had ended `done`, its record then rewritten as before #1043
  (no `measured_from`, (-48.1, +51.2) µm): the list was written with `offset_um` `None`
  and D17's line. The walls' value is applied nowhere. A timeline of `plate-to-nis` v10 is
  refused at the click, and every timeline of v11 is written by code that holds D17.
- A step left open after its measure (its `GoTo` failed), with the same rewritten record:
  `Objective shift: already done`, the step closed, the list not corrected. With D24 the
  next click measured again and the list was moved by the new shift.
- The target's template spans `2 * HALF_SHARE` of the target's shorter side (D13). With
  two frames of 512 px, the target at 0.5 µm a pixel: an origin pixel of 0.99 times the
  target's gave the shift to 0.01 µm, 0.95 and 0.92 left no second match to compare the
  best with, 0.9 and below no placement at all. Such a run turns the turret and walks
  every edge before it says so.
- A grating of 0.95 µm, 600 counts, in the target's frame only, on §34.8.4's scene: with
  D13's smoothing the shift is 0.10 µm off at a ratio of 2.77, as without the grating;
  with no smoothing the ratio is 1.07 and there is no shift.

#### 34.10.2 Decisions

- **D24. The recipe takes only a texture's shift.** `_shift_closed` (D9) also refuses a
  usable `objective-shift` record whose `measured_from` is not `"texture"`, or that does
  not validate, and the step's `Run` is `rerun_unless_closed`, so a step that restarts
  measures it again. `Run` gains `not_taken: Callable[[RecipeFacts], str | None] | None =
  None`, its last field: why the usable record the document holds is not taken, said on the
  recipe's line while the plugin runs and at the head of the action's outcome. A step that
  has ended `done` is not opened again: no smc that writes a timeline of the live recipe
  version writes such a record, and D17 keeps its value out of the list. `version` stays
  11: the steps and their actions are the same, and a new number would refuse every plate
  in progress.
- **D25. The origin's pixel is not finer than the target's.** An origin pixel below
  `MIN_PIXEL_RATIO = 0.95` of the target's is refused by `objective-shift` before anything
  turns or moves, and by `texture_shift` before anything is sampled, by one function of
  `texture.py`. Two objectives of one magnification pass: their calibrations differ by a
  percent or two (-0.79 % from one day to another at the Ti2-E).
- **D26. D13's smoothing is held by a test** whose scene has a detail that the target
  resolves and the origin does not.

#### 34.10.3 Failure modes

FM-125 (the record read as data), FM-236 (what a step that restarts may run again),
FM-356.

## 35. A stand whose rows run toward +Y (#1037)

At the Zeiss the plate's rows run toward **+Y** with its columns toward +X (session 3,
#1036, F9): the stage's axes are mirrored, seen from above, against `useq`'s layout, so
no rotation turns one into the other. smc's plate model put every stand's rows toward
−Y (§3.2, §24 D1: `world = A1 + R(θ) · (col · pitch_x, −row · pitch_y)`), and §24 D11
left a mirrored stand out because none was known. On it, two references of one row
register with no word and every other row gets the wrong well; two of one column are
refused with the advice to declare `turned-180`, which then swaps the columns.

The owner decided (2026-12-16, on #1037) that **the mirror is derived from the
profile's `[holder] back` and `right`, with no new key**: a "rows toward +Y" key
would name the wrong fact (with A1 at the back left, the rows run toward +Y on both
stands; the columns are what differs). This section supersedes §24 D11 on a mirrored
stand and amends m5 §16 D1 and D3 (the corner words). **Merging this section decides
it.**

### 35.1 What was measured (2026-12-16, `main` `467420b`, planning #1037)

With prototypes in the design session's scratchpad, on useq-schema 0.9.2 (the venv)
and 0.9.0 (the oldest `pyproject.toml` allows, in a scratch venv):

- **`useq` takes a negative Y pitch.** `useq.WellPlate.model_validate({**plate.model_dump(),
  "well_spacing": (19.0, -19.0)})` is accepted by both releases and keeps its name
  (`24-well`). A plan of it at A1 (1000, −500) µm puts B2 at (20 000, 18 500) and D6 at
  (96 000, 56 500) at 0°, B2 at (16 412, 21 511) at 10°: `A1 + R(θ) · (col · px, +row ·
  py)`, rotation counter-clockwise as for a plate that is not mirrored. The plan's JSON
  holds `"well_spacing":[19.0,-19.0]` and validates back, so a `ScanPlanResult` keeps
  it. `well_geometry` computes `dy = −row · well_spacing[1]` from the plan's own plate,
  so it follows a negative pitch with no change.
- **The in-well grid does not mirror.** A 2 × 3 `GridRowsColumns` in B2 lays its
  fields at the same offsets from B2's centre on both plates (row 0 at +400 µm in Y):
  `useq` places it in stage µm, so the scan's fields stay stage-aligned (§24.1).
- **Session 3's four reference sets, replayed** on a synthetic mirrored 24-well plate
  (A1 (−50 000, −30 000) µm, tilt 0.4°), against today's `calibrate`: C4 and C2 `done`
  with A4 76 000 µm and B4 and D4 38 000 µm off; C4 and B4 refused with the
  `turned-180` advice, and `turned-180` then `done` with C2 and C6 76 000 µm off; C4
  and B2 refused at 53.5°, C4, C2 and B4 refused at −33.3° (both "a reference well is
  misidentified"). The issue's table, to the well. With the nominal offsets of the
  mirrored plate and the same Kabsch fit, the four sets give rotation 0.400° and A4,
  B4, D4, C2 and C6 at 0.000 µm from the truth; one reference (C4) places A1 478 µm off,
  the tilt over 68 mm, as a seed does on any stand.
- **A survey's lattice renamed.** A plate that is not mirrored fitted on the same well
  positions, with A1 moved to its old (R−1, 0) well and its rotation kept, lands on
  every well of the mirrored plate at 0.0 µm: rows reversed (row r to R−1−r), columns
  kept, rotation unchanged.
- **The handedness from the two directions** (unit vectors `r` for `right`, `b` for
  `back`; mirrored when `r.x · b.y − r.y · b.x < 0`): demo-sample (`+Y`, `+X`) not
  mirrored, Ti2-E (`−Y`, `−X`) not mirrored, Zeiss (`−Y`, `+X`) **mirrored**, `back =
  "+X"`, `right = "+Y"` mirrored, `back = "+X"`, `right = "−Y"` not.
- **Who builds a plate's positions by hand** (every site in `src/`, read for this
  section): `slots/plate.py` (`holder_estimate`, `_grid_centre_offset`),
  `plate_registration/algorithm.py` (`_plan_at_origin`, `nominal_offsets`, the seed and
  the residual's plan of `calibrate`), `plate_finding/algorithm.py` (rows at
  `−ly / pitch_y`, `_node`), `testing/synthetic.py` (`PlateSample`: its size check
  refuses a negative pitch, measured; `_locate` follows one), `testing/sample_stand.py`
  (`centred_a1_um`, `scatter_cells`, `sample_refs`), `ui/guide.py` (`_A1_STAGE_CORNER`,
  `_A1_MAP_CORNER`), `ui/controller.py` (the map's estimate and unplaced plans, the
  geometry cache's key). Three builders of a `PlateResult` name its fields one by one
  and would drop a new one: `calibrate` (twice), `plate_walls/plugin.py`,
  `plate_finding/algorithm.py`'s `to_result`. Every other reader goes through
  `PlateResult.to_plan()`, `well_center_um` or `well_geometry` of a plan built from it
  (`scan-plan`, `goto-well`'s registered path, `route`, `density`, `report`,
  `nis-export`, `well-planes`, `objective-shift`, `objectives.plate_for_objective`,
  `wall_position`, `nearest_well`, `reachable_refs`, `plate_walls/choice.py`) and
  follows. `scan_drawing.py` reads the plan's signed pitch with `max(...)`: right for
  every registered plate (square pitches), and made `abs` here.

### 35.2 Decisions

**D1. The handedness is a fact derived from `[holder] back` and `right`.**
`axes_mirrored(back, right) -> bool | None` in `smc.hardware.profile`: `None` when
either is unset, else whether the stage's axes are mirrored seen from above against
`useq`'s layout (§35.1's cross product). `HolderSection.stage_mirrored` is a property
that returns it; it is never written to a profile and adds no key. The profile's
existing rules stay: both or neither, on different axes, `directions_measured`
required. `HolderSection`'s docstring says the pair now also places the wells.

| stand | `back` | `right` | `stage_mirrored` |
|---|---|---|---|
| Ti2-E, `replay-2026-12-01` | `-Y` | `-X` | `False` (useq's layout turned 180°) |
| demo-sample | `+Y` | `+X` | `False` |
| Zeiss Observer 7, demo-zeiss (D11) | `-Y` | `+X` | **`True`** |
| demo, nikon-tie, replay-zeiss | unset | unset | `None` |

**D2. One plate model, its row sign from the layout.** `world = A1 + R(θ) · (col ·
pitch_x, s · row · pitch_y)` with `s = −1` (`useq`'s, rows toward −Y on a plate that
is not turned) or `s = +1` on a mirrored layout. The layout is carried in the
`useq.WellPlate` itself, as a negative Y `well_spacing` (§35.1), built in one place:
`plate_definition(plate, *, mirrored)`. Every plan of a placed plate is built from
it, so the consumers of D13 follow with no change of their own.

**D3. The slot keeps the layout it was fitted with.** `PlateResult.mirrored: bool =
False`, after `orientation`. It is left out of the written result when `False`, so an
older smc still reads every plate that is not mirrored (FM-107, as `focus_z_um`); a run
document written before it reads `False`, which is what every earlier fit assumed.
`to_plan()` builds its plate with `plate_definition(self.plate,
mirrored=self.mirrored)`. A consumer reads the result's own `mirrored`, never the
profile: a saved plate keeps its layout whatever the profile says later. `turned()` and
`with_orientation()` keep it (a turn is a rotation on either layout); the validator of
§24 D2 is unchanged.

**D4. The two orientations on a mirrored stand.** `not-turned` stays A1 at the stage's
−X side with columns toward +X: at −X +Y with rows toward −Y on a stand that is not
mirrored, at **−X −Y** with rows toward +Y on a mirrored one. `turned-180` is that
plate turned 180° (A1 at +X −Y, or +X +Y). `ORIENTATION_DEG` and the rotation's bounds
do not change. On the Zeiss, A1 at the back left is `not-turned`.

**D5. `calibrate` fits with the layout it is given.** `calibrate(..., mirrored: bool |
None = False)`; `nominal_offsets(plate, *, mirrored: bool = False)` builds from
`plate_definition`. The seed, the Kabsch fit, the scale check and the residual's plan
all use the mirrored offsets when `mirrored` is `True`, and the result carries
`mirrored=True`. **`None` is "the stand does not say"**: the fit is made as `False`
(today's layout), and:

- the result's `assumed` gains text (6) of §35.4 when the references **cannot tell the
  layouts apart**: when their (row, column) indices lie on one line (one reference, one
  row, one column, or a diagonal). References off one line can tell: the wrong layout
  then fits at a rotation far from the declared one, or with a residual of the order of
  a pitch, and is refused (§35.1: 53.5° and −33.3°). Two references are always on one
  line: a rigid fit of two points is exact on either layout;
- every refusal of the rotation (§24.4 texts (1) and (2)) ends with clause (7), so that
  the `turned-180` advice is never the only one a mirrored plate gets on a stand that
  does not say.

With `mirrored` given (`True` or `False`), nothing is added: the stand said it.

**D6. `plate-finding` renames its lattice.** A uniform grid lands on itself under the
mirror as under the turn, so the survey cannot see the layout. Its fit is unchanged;
then, in this order: `rows_reversed()` when the stand says `True`, then
`with_orientation(params.orientation)`. `PlateResult.rows_reversed()`: A1 moves to the
old centre of well (R−1, 0), the rotation is kept, `mirrored` flips, every well name the
result holds goes through `reversed_row_well` (row r to R−1−r, column kept), `assumed`
gains text (9). On a stand that does not say, its `assumed` always holds text (6) (why:
"the plate's survey").

**D7. The tools that fit take the layout from the stand, not from a parameter.**
`plate-registration`, `plate-walls` and `plate-finding` read
`microscope.profile.holder.stage_mirrored` in `run` and pass it on (`calibrate`, the
holder's estimate, D6). No parameter, so no tool carries a stand's branch and the
command line cannot contradict the profile. `plate-registration`'s residual refusal
(`<well> is N µm from where the others put it`) ends with clause (7) on a stand that
does not say. `plate-walls` builds its result with `mirrored=fitted.mirrored` and
gains text (6) by D5's rule on its measured wells (its `calibrate` call says it).

**D8. The holder's estimate is placed with the stand's layout.** `holder_estimate(plate,
centre_xy_um, orientation, *, mirrored: bool)`: `mirrored` is **required**, so a caller
that forgets it fails `mypy`; `_grid_centre_offset(plate, mirrored)` gives the grid
centre's offset from A1 of that layout (`(49 500, +31 500)` µm for a mirrored 96-well).
Each caller passes the stand's `stage_mirrored is True`: `goto-well` (its estimate
drive, whose `assumed` gains text (6), why "the holder's estimate", when the stand does
not say), `plate-walls`' `_holder_estimate`, `ui/guide.py`, `ui/controller.py`,
`recipes/plate_to_nis.py` (through `RecipeFacts.mirrored`); `camera_calibration`
passes `False` with a comment (it reads a well's size only).

**D9. The page names A1's corner from the layout.** In `ui/guide.py`:

- `_A1_STAGE_CORNER` is keyed by `(orientation, mirrored)`: `("-X", "+Y")`, `("+X",
  "-Y")` not mirrored; `("-X", "-Y")`, `("+X", "+Y")` mirrored. `_A1_MAP_CORNER`
  likewise (stage axes, X right, Y up): top left and bottom right; **bottom left** and
  **top right**.
- `a1_corner(orientation, back, right, *, mirrored: bool)`: a registered plate or a
  seed passes the result's own `mirrored` (D3); an estimate passes the stand's.
- `usual_orientation(back, right)`, `orientation_order` and `orientation_label` read
  the stand's own `axes_mirrored(back, right)`: on the Zeiss, `not-turned` is
  `A1 at the back left` and is first.
- `MapPose` gains `mirrored: bool = False`, which `map_title` reads with
  `_A1_MAP_CORNER`.

In `ui/controller.py` the map's plans before a registration (the estimate and the
unplaced A1 at the origin) are built with the stand's layout, and the geometry cache's
key gains the layout (`(plate, a1, rotation, mirrored)`). The map's flips (m5 §26 D2)
are unchanged: they already draw a mirrored stand as the operator faces it.
`RecipeFacts` gains `mirrored: bool` (the stand's, `None` read as `False`), filled in
`ui/session.py`. `scan_drawing.py`'s pitch is `max(abs(v) ...)`.

**D10. The demo sample draws its plate with its stand's layout.** `PlateSample` accepts
a `useq.WellPlate` with a negative Y pitch (its size check compares `abs`), and
`sample_stand`'s `centred_a1_um`, `scatter_cells`, `sample_of` and `sample_refs` take
`mirrored: bool = False` (keyword) and build from `plate_definition`. `install_sample`
passes `microscope.profile.holder.stage_mirrored is True`, and the controller's two
`sample_refs` calls pass the stand's. No `[sample]` key: a demo stand cannot say one
layout to the tools and draw another.

**D11. The profiles.** `zeiss-observer7.toml` gains `[holder] back = "-Y"`, `right =
"+X"` and `directions_measured` (session 3's C4 walls for the back, #1036; the owner's
reading of column 6 at the right with row A at the back, 2026-12-16, for the right);
`plate_centre_xy_um` stays unset (#1038). `demo-zeiss.toml` takes the Zeiss's two
directions, "by construction: the Zeiss's own (#1037), so that its sample's rows run
toward +Y as the Zeiss's do": the Zeiss-like stand of the tests and of a walk.

**D12. The texts.** §35.4. The descriptions of `orientation` and the lines that say
"`+Y` is towards row A" name both layouts.

**D13. What does not change.** `scan-plan`, `route`, `density`, `report`, `nis-export`,
`well-planes`, `objective-shift`, `objective-offsets`, `goto-well`'s registered path,
`objectives.py`, `wall_position`, `nearest_well`, `reachable_refs`,
`plate_walls/choice.py`, `turned_well`, `plate-orientation`. A wall's side stays a stage
direction (§19, §24 D9). Wells are still selected and ordered by `useq`'s names.

**D14. Not here.** `replay-zeiss-2026-12-10.toml` keeps its directions unset (its
holder centre was fitted under today's layout, #1040; it says the layout was assumed);
a check that a saved plate's `mirrored` agrees with today's profile (a Zeiss
registration does not outlive a power-on, #1038, and the result says its layout); a
line in `smc doctor`; turns of 90°.

### 35.3 The interface

```python
#: smc/hardware/profile.py
def axes_mirrored(
    back: StageDirection | None, right: StageDirection | None
) -> bool | None:
    """Whether the stage's axes are mirrored seen from above against useq's layout."""


class HolderSection(_Section):  # gains
    @property
    def stage_mirrored(self) -> bool | None: ...
```

```python
#: smc/plugins/slots/plate.py
def plate_definition(plate: str, *, mirrored: bool) -> useq.WellPlate:
    """``useq``'s plate, with its Y pitch negative when the layout is mirrored."""


def reversed_row_well(plate: str, well: str) -> str:
    """The name of the well at ``well``'s place once the rows run the other way."""


def holder_estimate(
    plate: str,
    centre_xy_um: tuple[float, float],
    orientation: PlateOrientation,
    *,
    mirrored: bool,
) -> useq.WellPlatePlan: ...


class PlateResult(PluginResult):  # gains, after `orientation`
    mirrored: bool = False

    def rows_reversed(self) -> PlateResult: ...
```

`reversed_row_well` finds the row and column in `useq`'s names as `turned_well` does and
raises `ValueError` for a well that is not on the plate: `reversed_row_well("24-well",
"b3") == "C3"`.

```python
#: smc/plugins/plate_registration/algorithm.py
def nominal_offsets(
    plate: str, *, mirrored: bool = False
) -> dict[str, tuple[float, float]]: ...


def calibrate(
    plate: str,
    refs: Sequence[WellRef],
    *,
    max_rotation_deg: float = MAX_ROTATION_DEG,
    orientation: PlateOrientation = "not-turned",
    mirrored: bool | None = False,
) -> PlateResult: ...
```

```python
#: smc/ui/guide.py
def a1_corner(
    orientation: PlateOrientation,
    back: str | None,
    right: str | None,
    *,
    mirrored: bool,
) -> str: ...
```

```python
#: smc/recipes/shape.py
class RecipeFacts:  # gains
    mirrored: bool = False
```

```python
#: smc/testing/sample_stand.py
def centred_a1_um(plate: str, *, mirrored: bool = False) -> tuple[float, float]: ...
def scatter_cells(
    section: SampleSection, *, mirrored: bool = False
) -> tuple[Blob, ...]: ...
def sample_of(section: SampleSection, *, mirrored: bool = False) -> PlateSample: ...
def sample_refs(
    section: SampleSection, *, mirrored: bool = False
) -> tuple[WellRef, ...]: ...
```

### 35.4 The texts

6. The layout assumed: `f"rows taken to run toward -Y from A1 on a plate that is not
   turned ({why}): this stand's profile sets no [holder] back and right, and a
   mirrored stand's rows run toward +Y"`, with `why` one of `"one reference well"`,
   `"the references lie on one line of the plate"`, `"the plate's survey"`, `"the
   holder's estimate"`.
7. The clause of a refusal on a stand that does not say: `"; or this stand's rows run
   toward +Y, which its profile's [holder] back and right would say"`.
8. The `orientation` parameter's description (`plate-registration`, `plate-walls`,
   `plate-finding`, `goto-well`): `"Which way the plate lies in its holder: not-turned
   (A1 at the stage's -X side, columns toward +X: at -X +Y, or at -X -Y on a stand
   whose [holder] back and right say its axes are mirrored) or turned-180 (that plate
   turned 180°)."`
9. A renaming of the rows: `"rows renamed after the survey (row r to R-1-r), as this
   stand's [holder] back and right say its rows run toward +Y; nothing measured
   again"`.
10. "`+Y` is towards row A" becomes "`+Y` is towards row A on a plate that is not
    turned on a stand whose rows run toward −Y, and away from it on a mirrored one"
    (`goto_well.py`, `plate_registration/plugin.py`, `algorithm.py`,
    `docs/plugins/plate-registration.md`).

### 35.5 Docs

`docs/plugins/plate-registration.md`, `plate-walls.md`, `plate-finding.md`,
`goto-well.md`: the layout taken from the profile, text (6), the A1 corner of each
orientation on both layouts. `docs/hardware/zeiss-observer7.md` (if it names the
holder): the directions and their provenance. m5 §16's D1 and D3 carry a line
"amended by m3 §35".

### 35.6 Tests

FM-73: a 24-well (4 × 6) plate, positions that differ in X and Y, a tilt of 0.4°, so
that a mirror in place of a turn, or swapped axes, fails. The Zeiss-like truth is a
mirrored plan from `plate_definition`; the four reference sets are §35.1's. Each layer
the layout crosses (profile, plugin, `calibrate`, result, `to_plan`, consumer) has a
test that reads it where it lands. Module names are the plan's (#1037).

### 35.7 Failure modes

FM-73, FM-107 (`mirrored` left out when `False`), FM-165 and FM-217 (the assumed layout
said in the result), FM-189 (sides stay stage directions), and a new entry named by its
text: **a convention of the model that one stand contradicts**: the plate model fixed
the rows' direction for every stand, and a stand whose axes were mirrored registered
one row without a word and named every other row wrong. The check: what a stand can
contradict is read from its profile, and a fit that cannot tell says what it assumed.

### 35.8 Not verified (the stand's check, Zeiss)

- A well of another row than the references', clicked or driven to, found under the
  objective (#863's last criterion).
- The map's A1 at the back left as the operator sees the plate.
