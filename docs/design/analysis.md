# Analysis design — `src/smc/analysis/`, the analysis track's package, and its first module: the review of fields

- **Status**: design for issue #654. §0, §1 and §3 to §5: 2026-11-25, agreed
  by both leads in #678. §2: reworked 2026-11-30 after the collaborator's
  review of #678 (judgements at two levels, a queue of what to ask, the view
  left to its build). It is built by #676 (§1, §2.1 to §2.7, §2.9), #677 (§2.8,
  §2.10) and #725 (§2.11, after the stand's #724); the
  wanted fields reach NIS-Elements through the stand's #723 (§2.8).
- **Owner**: the design session; the document is the owner's to decide, like
  every file of `docs/design/` (ADR-0010). **Executors**: the analysis
  track's `/develop` sessions, planned by its lead.
- **Rule**: as in the other design documents, this one is the contract
  between issues built in parallel. Names, module paths and signatures below
  are fixed; an executor who needs to change one stops and comments on its
  issue (`## Plan deviation`). M1's conventions and CLI rules hold where this
  document does not say otherwise.

Read first: [ADR-0010](../adr/0010-two-tracks.md) (two tracks; the
conditions on an interface of the analysis track),
[ADR-0011](../adr/0011-where-the-models-run.md) (a model's name and identity)
and [`algorithms.md`](algorithms.md) §2 (the dataset), §3 (the loader) and §7
(where things go).

## 0. Scope

`src/smc/analysis/` holds the analysis track's own modules: what works on
acquired data and is not a selection algorithm (those stay in
`src/smc/selection/`, `algorithms.md` §5). Its interface is in it too: the
pages a person uses to look at a scan, judge it and compare what tools
found, served beside the plate page and never inside it.

The first module is **the review of fields** (§2): a person is asked about
the fields of a scan, sees each frame with what a model found on it, and
judges the image and the model's output on it. The later modules are named in
§3 and designed when their issues come.

Out of scope: anything that drives or needs a microscope (the stand track's),
the plate page and its screens (`src/smc/ui/`, m5), and the question of a
notebook as a front of smc (#632, §4).

## 1. The package

### 1.1 Rules

- **It reads acquired data through the interfaces between the tracks**:
  `smc.data` (`load_scan`, `Scan`), the models of `smc.plugins.slots`
  (`ScanFrame`, `Cell`, `CellsResult`, `PlanSelection`) and `smc.run`
  (`RunDocument`, `smc.run.files.write_atomically`). It imports nothing of
  `smc.hardware`, `smc.testing`, `pymmcore_plus` or `pymmcore`, and of `smc.ui`
  only the view components that the stand track makes free of the hardware
  layer for it (§2.8); never `smc.ui.controller` or `smc.ui.plate_page`.
- **It never writes a stage record** (`smc.run.write_stage`). The run
  document is the stand's record of what the tools did, and a dataset's
  `smc dataset check` would report its `run.json` as changed. A module writes
  only under a folder of the run folder that it names (`review/` for §2).
- **A module's pure part imports no view library**: its models, files and
  state are tested everywhere and used from a script or a notebook. The view
  is one module per view, `<module>_view.py`, imported by its command inside
  the command.
- **A view library comes from an extra.** Panel comes from the `ui` extra
  (`panel>=1.9,<2`, the page's pin): no second pin of the same library. A view
  that needs another library adds it to an extra by a pull request of its
  own, which the owner approves (`pyproject.toml` is a stand path). The pure
  part needs only the base install.
- **Its commands are a `typer` sub-app, `smc analysis`**, in
  `src/smc/analysis/cli.py`, added to `src/smc/cli.py` by one line,
  `app.add_typer(analysis_app, name="analysis")`. That line is the one
  crossing of this design onto a stand path: it is agreed here, and the pull
  request that adds it asks for the owner's approval (#677).
  `smc.analysis.cli` loads no view library and no Pillow when it is imported,
  so `smc --help` and `import smc.cli` stay as light as today
  (`tests/test_kit_imports.py` already checks that `smc.cli` loads no PIL).

`src/smc/analysis/__init__.py` re-exports the review's public names
(`ReviewSession`, `FieldsReview`, `ImageJudgement`, `ModelOutput`,
`QueueRecord`, `Verdict`, `FieldFilter`, `ReviewField`, `FieldImage`,
`WellCount`, `ReviewError`, `STRATEGIES`, `BY_HAND`), never a view.

### 1.2 The import guard

`tests/analysis/test_analysis_imports.py`, written by #676:

- `test_analysis_modules_never_import_the_hardware_layer`: an AST walk over
  every `.py` of `src/smc/analysis/`, refusing relative imports as
  `tests/test_kit_imports.py` does, finds no import of `smc.hardware`,
  `smc.testing`, `smc.ui`, `pymmcore_plus` or `pymmcore` (a name or any of
  its submodules). The test holds a tuple `UI_VIEWS_ALLOWED`, empty in
  #676; #677 puts in it `smc.ui.image_view` when its view uses it (§2.8), and
  nothing else of `smc.ui`.
- `test_the_review_loads_no_panel_and_no_pymmcore_plus`: a subprocess imports
  `smc.analysis` and `smc.analysis.review` and finds neither `panel` nor
  `pymmcore_plus` in `sys.modules`. (`smc.hardware` itself may be there:
  `smc.plugins.slots` imports `smc.hardware.microscope`, `algorithms.md` §1.)

`tests/analysis/` has no `__init__.py`, as `tests/` has none: every module's
basename is unique under `tests/`. A module there imports the helpers of
`tests/` (`select_fields_seed.seed_run`) as `tests/unit/` does, through
`tests/conftest.py`'s folder on `sys.path` (measured, §2.2).

## 2. The review of fields

### 2.1 The task

A person (either lead, a biologist) opens a scan with no microscope: a run
folder at the stand, or a dataset on a laptop. The review **asks** them about
fields, one after the other, and they judge two different things:

- **The image**, whatever any model found on it: is it a field they want
  (**wanted**, **not wanted**, **unsure**) for the review's **purpose**, and
  what is in it or wrong with it (**tags**: `out-of-focus`, `bubble`,
  `droplet`, `wall`, `debris`, …), with a note if they wish. This level is
  built first (#676, #677).
- **A model's output on it**: for each detection of a model on that frame,
  right, the wrong class (and which one), or not an object; and the objects
  the model **missed**, each added with its box and its class. This level is
  built when the per-frame detections exist (§2.11, #725, after the
  stand's #724).

The purpose is a sentence written when the review starts ("fields with at
least three single cells and no debris, for the 40×") and kept in the file,
so that the verdicts can be read later by someone else. The tags are a
vocabulary fixed in the file too, so that a tag means one thing in a review.

**What to ask is a queue** (§2.6), made by a named **strategy**: every field
in the scan's order, or a seeded random order. Each judgement records the
queue that asked for it, because labels gathered where models disagree or
are unsure are no random sample: a precision computed on them alone is
biased, and a random queue beside them is what corrects it. A field can also
be judged by hand, outside any queue (`by-hand`). The strategies that make
the review an active-learning loop (where models disagree, where a model is
unsure) come with several models (#600, §3).

The review judges **the acquired frames of any scan**, a 10× survey or a
40× scan, at the stand or long after. It serves two uses with the same file,
session and view:

- **Choosing the fields of an experiment.** A 10× scan and its cells; `route`
  with a selector (#636's `low-mag-survey`) proposes the 40× fields and the
  path between them; `scan-plan` with `fields_from` and `scan` image them at
  40×; the review of that 40× scan keeps or rejects each field (`wanted`,
  `not-wanted`). The wanted fields go to NIS-Elements as a position list
  through `nis-export` (#723, §2.8's last part), in the scan's order,
  at the positions and the focus the 40× scan read. Later, smc may drive the
  experiment from the same verdicts (§3).
- **Analysis after the experiment**: the same review on a run folder or a
  dataset, of the images and of what a model found on them.

Both levels of judgement serve both uses. What it is for:

- **A ground truth for a selection.** A selector (#570; #636's
  `low-mag-survey`) is judged by the fields it chose against the fields a
  person wanted. That comparison is a later module (§3); the review makes the
  wanted fields exist, and records for a scan of a selection where each field
  came from (`PlanSelection`, the field's `stop`), so that a verdict can be
  read against the selector's own score for that field.
- **A ground truth for a model**, which #600 asks for ("quand on passe en
  revue les FOV"): its detections judged on each frame, its misses added
  (§2.11). An image judged with the boxes hidden says nothing of a model's
  boxes, and the file records whether they were shown.

The review does not choose fields to image (`route`'s job) and does not write
the cells file.

### 2.2 Measured

On `main` at `1559560` (2026-11-25, planning #654), the main checkout's
`.venv` (Python 3.13, pydantic 2.13.5, Panel 1.10.0), with a scan seeded by
`tests/select_fields_seed.py`'s `seed_run` (wells A1 and B2, 2 × 2 fields
each, one cell):

- **A field has two numbers.** `ScanFrame.index` is the field's number
  within its well; `Cell.frame` and `Scan.cells_of(frame=…)` use the
  **position**, the index into `ScanResult.frames`. B2's first field has
  `index` 0 and position 4 (FM-248). The review shows a field by its
  position and keys a judgement by the frame's `file`.
- `ScanFrame.file` is the frame's path relative to the run folder, in POSIX
  form (`scan/t/A1_0000.tif`); a dataset keeps the same relative paths
  (`algorithms.md` §2).
- The `scan` stage record's `started_utc` is an `AwareDatetime`.
  `scrub_document` rewrites only `params`, `result`, `checkpoint` and `error`,
  so a dataset and the run folder it came from carry the same time. A pydantic
  model with an `AwareDatetime` field comes back equal from
  `model_dump_json` and `model_validate_json`, and a naive time is refused.
- `smc dataset check` ignores the files of the folder that its manifest does
  not list ("the collaborator's own outputs live beside the dataset"), so a
  `review/` folder in a dataset leaves the check green. `export_dataset` copies
  the frames and the cells file only: a review does not travel with an export.
- `smc.run.files.write_atomically(path, data, *, make_parents=True)` writes
  a temporary file in the same folder and `os.replace`s it onto the target
  (FM-38, FM-115).
- Nothing in smc writes a person's judgement of a field or of a cell today.
  Cell corrections are made in another repository's page, on the COCO export
  of `scripts/dev/cells_check.py`.
- A test module under a new `tests/analysis/` imports
  `select_fields_seed` and passes (a probe, removed).

On `main` at `85342c3` (2026-11-30, reworking §2), the same venv:

- **The model is named by the cells result** (ADR-0011, #684): `model` is the
  card's name (or the weights' file name in a result recorded before #684),
  `model_sha256` the weights', `model_identity` the weights and the
  pre-processing as run (`<sha256>+<sha256>`, `inference.md` §4), and
  `score_threshold` the threshold the stage ran with. `model_identity` is
  `None` in a result recorded before #684: the seeded scan's is `None`, its
  `model` `m.pth`, its `score_threshold` `0.5`, its classes `single`,
  `doublet`, `debris`. A card has no version yet (#705). `Cell` has no model
  field.
- **The per-frame detections are not kept.** `cells` runs the model on each
  frame, suppresses overlaps within the frame (`suppress_in_frame`), then
  merges the views of one cell on two overlapping frames
  (`merge_across_fields`, `merge_radius_um`): it keeps the view farthest from
  its frame's edge and drops the other. The cells file holds the survivors
  only, each with its own `frame`. A cell in the overlap of fields A and B,
  kept from A, has no box on B, and a review of the model's output on B would
  read it as a miss. Only a scan run with #635's listener keeps a frame's
  detections, in `cells/live/*.jsonl`, and those are the detector's output
  before the in-frame suppression. Hence the stand's #724 (§2.11).
- **Where the fields came from.** `Scan.plan` is the `ScanPlanResult`; its
  `selection` is a `PlanSelection` (the route's run document as typed, the
  selector, the source objective, the shift) for a plan made from a
  selection, `None` for a grid; each `PlannedField.stop` names the route stop
  the field came from, `None` in a grid. The seeded scan's plan is a grid
  (`selection` `None`, every `stop` `None`). A frame and its planned field
  share `well` and `name`. `PlanSelection`'s config is `extra="forbid"`.
- **The frame's digest.** #635's `frame_digest(pixels)` (in
  `smc.plugins.cells.store`, PR #721) is the SHA-256 of
  `f"{h}x{w}|{dtype.str}|"` in ASCII then the C-contiguous bytes. For
  `numpy.arange(6, dtype=numpy.uint16).reshape(2, 3)` it is
  `86d80193af9ed5538903b4004af9aa6cd546af4956eaac506325af6979e1a2eb`
  (computed here from the formula; #721's code is the same).
- **#631's image view is merged**: `smc.ui.image_view.ImageView`, which
  imports `panel`, `bokeh` and of smc only `smc.ui.frames` (numpy). Imported
  in a fresh interpreter it loads no `smc.hardware`, `pymmcore*`,
  `smc.ui.controller` or `smc.ui.plate_page`. It draws a frame with boxes
  (`smc.ui.frames.Box`), its zoom and its scale bar.
- **A scan in progress is not loaded.** `load_scan` refuses a document whose
  `scan` did not end `done` (FM-106). `Scan.from_results(run_dir, document,
  plan=…, result=…, cells_result=…, cells=…)` builds a `Scan` from results
  already read and checks none of them: the seeded scan's `ScanResult` copied
  with its first two frames gives a `Scan` of two fields with the same `scan`
  record time as the whole one (eight fields). That is how a test, or a host,
  gives `refresh` a scan that grows (§2.7).
- `random.Random(7).sample(["a", "b", "c", "d", "e"], 5)` is
  `["c", "b", "d", "a", "e"]` on 3.13. Python promises the same sequence of
  `random()` for a seed across versions, not of `sample`: the queue stores the
  order it drew (§2.6), so a review never depends on it.
- §2.4's to §2.7's Python blocks, put together as one module with stub
  bodies, pass `ruff check` (docstrings aside) and `mypy --strict`.

### 2.3 What it reads

- `load_scan(run_doc)` gives the `Scan`; a `DatasetError` ends the opening
  (the command exits 2).
- **The fields** are `scan.result.frames`, in the scan's order, grouped by
  `scan.wells` (the plan's order). A well with no frame is listed with no
  field. A failed field (`ScanResult.failed`) has no frame and is not listed.
- **A field's stop** is the `stop` of the plan's field with the frame's `well`
  and `name` (`None` when the plan has none or no such field).
- **The cells of a field** are `scan.cells_of(frame=position)` when
  `scan.cells` is not `None`. Otherwise the field has no box, and the view
  says `scan.cells_absent`. These are the boxes the image level shows; the
  model-output level reads the per-frame detections instead (§2.11).
- **The classes** are `scan.cells_result.classes`; **the model** is
  `scan.cells_result`'s `model`, `model_sha256`, `model_identity` and
  `score_threshold`.
- **A frame's pixels** are `scan.image(frame)`, read when the field is shown,
  never at open. A `DatasetError` there is shown on that field; the review
  goes on, and the field can still be judged (a broken frame is a field one
  does not want).
- **The scan's identity** is `scan.document.provider("scan").started_utc`.

### 2.4 What it writes: the review file

`<run folder>/review/fields-<reviewer>.json`, **one file per reviewer**, so
that two people review the same scan without writing the same file. The
reviewer is a slug matching `^[a-z0-9][a-z0-9-]{0,31}$`, always given to
write: a name that travels with a dataset is chosen, never read from the PC's
login.

```python
REVIEW_FOLDER = "review"
REVIEW_SCHEMA = 1
BY_HAND = "by-hand"
DEFAULT_TAGS: tuple[str, ...] = ("out-of-focus", "bubble", "droplet", "wall", "debris")


class Verdict(str, Enum):
    """A person's judgement of one field; Python 3.10 has no StrEnum."""

    WANTED = "wanted"
    NOT_WANTED = "not-wanted"
    UNSURE = "unsure"


class ModelOutput(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", protected_namespaces=())

    id: str
    model: str
    model_sha256: str
    model_identity: str | None
    score_threshold: float
    classes: tuple[str, ...]


class QueueRecord(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    strategy: str
    seed: int | None
    started_utc: AwareDatetime
    files: tuple[str, ...]
    follows: bool = False
    well: str | None = None


class ImageJudgement(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    file: str
    well: str
    name: str
    stop: str | None
    digest: str | None
    verdict: Verdict
    tags: tuple[str, ...] = ()
    note: str = ""
    boxes_shown: str | None
    asked_by: str
    judged_utc: AwareDatetime


class FieldsReview(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: Literal[1] = 1
    reviewer: str
    purpose: str
    tags: tuple[str, ...]
    scan_started_utc: AwareDatetime
    selection: PlanSelection | None = None
    outputs: tuple[ModelOutput, ...] = ()
    queues: tuple[QueueRecord, ...] = ()
    judgements: tuple[ImageJudgement, ...] = ()


class ReviewError(ValueError):
    """A review that cannot be opened or saved; the message names the file and why."""


def frame_digest(pixels: npt.NDArray[Any]) -> str: ...
def review_path(run_dir: Path, reviewer: str) -> Path: ...
def load_review(path: Path) -> FieldsReview: ...
def save_review(path: Path, review: FieldsReview) -> None: ...
```

- **One image judgement per `file`** (`ScanFrame.file`, the key). A new
  judgement of a judged field replaces it in place; a first one is appended.
  The file keeps no history. `well`, `name` are the frame's, `stop` the
  field's (§2.3), copied so that the file reads without the scan.
- **`digest`** is `frame_digest` of the pixels the person saw, `None` when
  they were not read (a frame that could not be read; `judge_many`, §2.7).
  `frame_digest` is #635's formula, copied into `smc.analysis.review` (the
  review imports nothing of `smc.plugins.cells`); a test pins it on §2.2's
  array. A scan resumed in the middle of a well writes new pixels under the
  same file names (m3 §8): a judgement whose digest differs from the frame's
  pixels now is **stale** (§2.7), shown as such and never silently counted as
  a judgement of these pixels.
- **`tags`** are the file's vocabulary, `FieldsReview.tags`, each a slug like
  the reviewer's; a judgement's tags are a subset, in the vocabulary's order,
  without repeats.
- **`boxes_shown`** is the `id` of the `ModelOutput` whose boxes were on the
  frame when the judgement was given, `None` when the boxes were hidden or
  the scan has no cells. A judgement with `None` leans on no model's output.
- **`ModelOutput`** is a model's output as it was run: the cells result's
  `model` (the card's name), `model_sha256`, `model_identity` and
  `score_threshold`, and its `classes`. Two results with the same
  `model_identity` (or, when it is `None`, the same `model_sha256`) and the
  same `score_threshold` are the same output: the same pixels, the same
  model and the same threshold give the same detections (`inference.md` §10
  D3), so running `cells` again does not make another output. `id` is `m1`,
  `m2`, … in the order of first use in this file. The list leaves room for
  several models on one scan (#600); a card's version (#705) is a field that
  a later schema adds (§2.5).
- **`selection`** is `scan.plan.selection`, copied when the file is created.
- **`asked_by`** is a `QueueRecord.id` (`q1`, `q2`, …) or `BY_HAND`.
- `judged_utc`, `scan_started_utc` and `started_utc` are aware UTC times.
- `review_path` raises `ReviewError` for a reviewer that is not a slug
  (`""`, `"Ana B"`, `"../x"`).
- `save_review` writes `review.model_dump_json(indent=2) + "\n"`, encoded in
  UTF-8, with `write_atomically` (imported into `smc.analysis.review`'s
  namespace, so that a test replaces it there); its `OSError` becomes a
  `ReviewError` naming the file and the error.

The run document is never written. The review file is the review's only
state on disk.

### 2.5 Older files: read and upgraded

`extra="forbid"` holds **within** a version: a field this smc does not know
is refused. A file of an **older** version is read and upgraded, never
refused:

```python
_UPGRADES: dict[int, Callable[[dict[str, Any]], dict[str, Any]]] = {}
```

- `load_review` decodes the file as `utf-8-sig` (a byte-order mark from
  Notepad is accepted, FM-80), parses it, and reads `schema_version` on the
  raw JSON before the model sees it (as `load_cells` does). A version above
  `REVIEW_SCHEMA` is a `ReviewError` naming the file and both versions ("written
  by a newer smc"); a version that is not an integer of 1 or more, or has no
  upgrade path, is a `ReviewError`. A version below it goes through
  `_UPGRADES[k]` for each `k` from it to `REVIEW_SCHEMA - 1`, each turning a
  version-`k` dictionary into a version-`k + 1` one; then the model validates.
- An upgrade only adds what the newer version has, with the value that says
  *not recorded* (`()` for a list, `None` for a field), never a guess.
- An upgraded file is written back in the current version at its next write
  (a judgement), not when it is opened: a session opened only to look leaves
  the file as it was. The session's hash (§2.7) is of the bytes it read.
- `_UPGRADES` is empty in version 1; §2.11 adds the first (1 → 2).
- `load_review` raises `ReviewError` naming the file for a file that cannot
  be read, is not UTF-8, is not JSON, or does not validate (with pydantic's
  first error).

### 2.6 The queue: what to ask

```python
@dataclass(frozen=True, slots=True)
class Strategy:
    name: str
    takes_seed: bool
    order: Callable[[Sequence[str], int | None], tuple[str, ...]]


STRATEGIES: Mapping[str, Strategy] = {
    "in-order": Strategy("in-order", False, _in_order),
    "random": Strategy("random", True, _random_order),
}
```

- A **queue** is the fields a strategy asks about, in the order it asks.
  `start_queue` (§2.7) takes the files of the fields a `FieldFilter` keeps (all
  by default), in the scan's order, gives them to the strategy's `order`, and
  writes a `QueueRecord`: the `id` (`q1`, `q2`, … in the file's order), the
  strategy's name, the seed, the time, and **the files in the order drawn**.
  The order is data, never recomputed: a review does not depend on a
  library's random stream staying the same across versions (§2.2).
- `in-order` returns the files as given and takes no seed. `random` returns
  `random.Random(seed).sample(files, len(files))` and needs a seed, an integer
  of 0 or more. A seed given to `in-order`, none given to `random`, or a name
  not in `STRATEGIES` is a `ReviewError` naming the strategies.
- A queue's **next field** is the first of its files with no judgement in the
  file, whoever asked for it (§2.7's `next_in_queue`). A random queue's
  **sample** is the prefix of its order up to its last judged field: which
  fields the prefix holds does not depend on who judged them, so a by-hand
  judgement of a field of the prefix leaves the sample random. A later module
  reads it so; the review only keeps the order.
- Starting a queue never changes another; several queues live in one file.
- **A queue that follows the scan** (`follows=True`, `in-order` only) is for a
  scan still being taken (§2.7's `refresh`): each field that arrives later
  is appended to it, in the scan's order, when it is in the queue's `well`
  (any well when `None`). Its filter can therefore only be a well: a
  `FieldFilter` with a verdict, a label or a tag is refused for a following
  queue, since those change after the queue starts. A queue that does not
  follow never changes after it is written.
- The strategies of an active-learning loop (where models disagree, where a
  model is unsure) and a queue of detections rather than of fields come with
  #600 (§3). The queue's items are field files in version 1; a later version
  may add a `kind` to `QueueRecord`, through §2.5.

### 2.7 The state: `ReviewSession`

`src/smc/analysis/review.py`, with the models above:

```python
@dataclass(frozen=True, slots=True)
class FieldFilter:
    well: str | None = None
    verdict: Verdict | Literal["unjudged"] | None = None
    label: str | None = None
    tag: str | None = None


@dataclass(frozen=True, slots=True)
class ReviewField:
    position: int
    frame: ScanFrame
    stop: str | None
    cells: tuple[Cell, ...]
    judgement: ImageJudgement | None


@dataclass(frozen=True, slots=True)
class FieldImage:
    pixels: npt.NDArray[Any]
    digest: str
    stale: bool


@dataclass(frozen=True, slots=True)
class WellCount:
    well: str
    fields: int
    wanted: int
    not_wanted: int
    unsure: int

    @property
    def unjudged(self) -> int: ...


class ReviewSession:
    scan: Scan
    path: Path | None
    read_only: bool

    @classmethod
    def open(
        cls,
        run_doc: Path | str,
        *,
        reviewer: str | None,
        purpose: str | None = None,
        tags: Sequence[str] | None = None,
        read_only: bool = False,
        clock: Callable[[], datetime] = _utc_now,
    ) -> ReviewSession: ...

    @classmethod
    def from_scan(
        cls,
        scan: Scan,
        *,
        reviewer: str | None,
        purpose: str | None = None,
        tags: Sequence[str] | None = None,
        read_only: bool = False,
        clock: Callable[[], datetime] = _utc_now,
    ) -> ReviewSession: ...

    def refresh(self, scan: Scan) -> tuple[int, ...]: ...

    @property
    def review(self) -> FieldsReview | None: ...
    @property
    def unknown_files(self) -> tuple[str, ...]: ...
    def fields(self, flt: FieldFilter | None = None) -> tuple[ReviewField, ...]: ...
    def field(self, position: int) -> ReviewField: ...
    def image(self, position: int) -> FieldImage: ...
    def next_position(
        self, position: int | None, flt: FieldFilter | None = None
    ) -> int | None: ...
    def counts(self) -> tuple[WellCount, ...]: ...
    def start_queue(
        self,
        strategy: str,
        *,
        seed: int | None = None,
        flt: FieldFilter | None = None,
        follows: bool = False,
    ) -> QueueRecord: ...
    def next_in_queue(self, queue: str) -> int | None: ...
    def judge(
        self,
        position: int,
        verdict: Verdict,
        *,
        tags: Sequence[str] = (),
        note: str = "",
        boxes_shown: bool,
        asked_by: str = BY_HAND,
    ) -> ImageJudgement: ...
    def judge_many(
        self,
        positions: Sequence[int],
        verdict: Verdict,
        *,
        tags: Sequence[str] = (),
        note: str = "",
    ) -> tuple[ImageJudgement, ...]: ...
    def clear(self, position: int) -> None: ...
    def table(self) -> dict[str, npt.NDArray[Any]]: ...
```

**Opening** (`open`, `from_scan`):

1. `open` is `from_scan(load_scan(run_doc), …)`; `load_scan`'s `DatasetError`
   propagates. `from_scan` takes a `Scan` that its caller built, so that a
   host that holds the scan already (a front that runs the chain, §4) opens a
   review without reading the run document again; it checks the scan as
   given and re-reads nothing.
2. **`reviewer=None` is browsing**: no file is read or written, `path` and
   `review` are `None`, `read_only` is true, every field is unjudged, and
   `purpose` and `tags` are ignored. A reviewer is checked by `review_path`
   (`ReviewError` for a name that is not a slug), and the path is
   `review_path(scan.run_dir, reviewer)`.
3. **An existing file** is loaded (§2.5). Its `scan_started_utc` must equal
   the scan record's `started_utc`, compared as times, never as strings;
   otherwise `ReviewError` naming the file and both times: its judgements were
   given on another scan's frames, since a scan run again writes new files
   under a new token (FM-244). A `purpose` given and different from the
   file's is a `ReviewError` ("this review's purpose is …; choose another
   reviewer name for another purpose"); none given takes the file's. `tags`
   given add the ones the file lacks, at the end of its vocabulary (written
   at once unless read-only); a tag is never removed.
4. **A missing file** needs a non-empty `purpose` (`ReviewError` otherwise)
   and is written at once, with `tags` (`DEFAULT_TAGS` when `None`; each a
   slug, no repeat, `ReviewError` otherwise), `selection` from the plan, and
   no output, queue or judgement, so that a folder that cannot be written is
   found when the review opens and not at its first verdict.
5. **`read_only=True`** with a reviewer reads the file and writes nothing: a
   missing file is an empty review with no purpose needed (`""`), and every
   write (`judge`, `judge_many`, `clear`, `start_queue`) is a `ReviewError`
   ("this review is open to look only"). Tags given are ignored.
6. The session keeps the SHA-256 of the bytes it read or wrote.

**A scan that grows** (`refresh`). The review of a 40× scan can start before
the scan ends: whoever holds the newer `Scan` (more frames of the same scan)
gives it to `refresh`, which returns the positions of the fields it added.

- The new scan must have the same `scan` record's `started_utc`, and its first
  frames must be the session's frames, each with the same `file`, in the same
  order: a scan only grows. Anything else is a `ReviewError` naming both
  counts or the first frame that differs, and the session keeps its scan.
- The judgements are untouched, and the queues that follow the scan (§2.6)
  get the new fields of their well, written under the lock of **Writing**
  below (nothing is written when no queue follows, or in a read-only or
  browsing session). A new field's judgement in the file, if any, is shown
  from then on.
- How a `Scan` of a scan in progress is built is not this module's:
  `load_scan` refuses a scan whose last run did not end `done` (FM-106), by
  design. A reader of a scan in progress is the stand's, with #632's
  decision (§4). Until then `refresh` is driven by a host that builds the
  `Scan` itself (`Scan.from_results`), and by the tests.

**Reading**:

- `fields(flt)` lists the fields in the scan's order (`None` or an empty
  filter: every field); `well` keeps the fields of that well (`ReviewError`
  for a well the scan does not have), `verdict` those with that verdict or,
  with `"unjudged"`, those with none, `label` those with at least one cell of
  that class (`ReviewError` for a class `cells_result.classes` lacks; none
  when the scan has no cells), `tag` those whose judgement has that tag
  (`ReviewError` for a tag outside the vocabulary). A stale judgement counts
  as the judgement it is: staleness is known only once the pixels are read.
  `field(position)` raises `ReviewError` for a position outside the scan.
- `image(position)` reads `scan.image(frame)` (its `DatasetError`
  propagates), digests it, and says whether the field's judgement is
  **stale**: it has a digest and it is not this one. A judgement with no
  digest is never stale.
- `next_position(position, flt)` is the first field of `flt` after
  `position` in the scan's order (the first of all when `position` is
  `None`), or `None` when there is none.
- `next_in_queue(queue)` is the position of the first file of the queue with
  no judgement, `None` when every one has one; `ReviewError` for a queue the
  file does not have. A file of the queue that is no frame of the scan is
  skipped.
- `counts()` gives one `WellCount` per well of `scan.wells`, in that order,
  a well with no field included.
- `unknown_files` are the judgements and queue files whose `file` is no frame
  of the scan (only an edit by hand makes one, since the scan's time
  matched): kept in the file, never shown, counted on the view.
- **`table()`** is the judged fields as columns, one row per judgement of a
  frame of the scan, in the scan's order, in the style of `smc.data`'s
  `cells_table`: `position` (`int64`), `well`, `name`, `file`, `stop` (`""`
  for none), `verdict`, `tags` (joined by `,`), `note`, `asked_by`,
  `boxes_shown` (the output's `model`, `""` for none), `judged_utc` (ISO
  8601) as `str`; `x_um`, `y_um`, `well_dx_um`, `well_dy_um` as `float64`
  (`nan` for a `None`). No row gives the same columns, empty.
  `pandas.DataFrame(session.table())` is the table; pandas is not a
  dependency.

**Writing** (`judge`, `judge_many`, `clear`, `start_queue`, and `refresh`
when a queue follows), under one `threading.Lock` held from the read to the
swap, because every tab of a served view, and a host's own thread giving
`refresh` a newer scan, share the session:

1. Read the file's bytes again. When they differ from the kept hash (another
   window, another program, a sync tool, the file deleted), write nothing and
   raise `ReviewError` ("… changed since this review read it; nothing
   written; open the review again").
2. Build the new `FieldsReview`:
   - `judge`: the judgement with `clock()` as `judged_utc`, the field's
     `stop`, the tags checked against the vocabulary (`ReviewError` naming
     the unknown tag) and put in its order, the note stripped of surrounding
     white space, `asked_by` checked (`BY_HAND` or a queue of the file), and
     the digest of the frame's pixels, read again here (`None` when
     `scan.image` raises `DatasetError`). With `boxes_shown=True` and cells
     in the scan, the cells result's `ModelOutput` (§2.4: found by identity
     and threshold, or added with the next `id`) and its `id`; otherwise
     `None`.
   - `judge_many`: one judgement per position, all with one `clock()`,
     `BY_HAND`, `boxes_shown` `None` and `digest` `None` (no pixels are read:
     a rule applied from a script, "every field within 600 µm of the wall is
     not wanted", looked at no frame). Every position is checked before
     anything is built: one outside the scan is a `ReviewError` and nothing
     is written. A position given twice is judged once.
   - `clear`: without the field's judgement; a no-op on an unjudged field,
     which writes nothing.
   - `start_queue`: the queue of §2.6 appended. `follows=True` with another
     strategy than `in-order`, or with a filter that has more than a well,
     is a `ReviewError`.
   - `refresh`: the following queues with their new fields appended.
3. `save_review`. A `ReviewError` there (a read-only share; Windows refusing
   to replace a file another program holds open, FM-24) propagates.
4. Only then swap the kept review and hash. A judgement that was not written
   is not kept in memory either: what the view shows is what the file holds.

A note is saved with a verdict, never alone.

### 2.8 The view and the command (#677)

**The contract is the pure part**: `ReviewSession` and the file (§2.4 to
§2.7). The view drives the session and holds no state of its own on disk;
**which library draws it is #677's plan's choice**, made on what a labelling
interface needs. A live microscope view and a labelling page want different
things; #631's `smc.ui.image_view.ImageView` (Panel and Bokeh, the `ui`
extra, §2.2) is the first option to weigh, and a view built on it puts
`smc.ui.image_view` in `UI_VIEWS_ALLOWED` (§1.2). Another library comes in by
§1.1's rule.

`src/smc/analysis/review_view.py` is the only module of the review that
imports a view library. Whatever it is built with, the view:

- **asks from a queue**: the person starts a queue (a strategy, a seed for
  `random`, a filter) or continues one of the file's; after a judgement the
  view shows `next_in_queue`, and at the queue's end it says so and stays.
  Browsing by hand (a well, a filter, *Previous*, *Next*) judges with
  `BY_HAND`;
- shows the frame as large as the page allows, zoom and pan, a scale bar
  from `scan.pixel_size_um` (the scan's camera, FM-124); the field's cells as
  boxes in their class's colour (`smc.data.draw.CLASS_COLOURS`, so that a
  drawing and the review agree), each with its class and its score to two
  decimals; **the boxes on or off**, a toggle, whose state is what `judge`
  receives as `boxes_shown`. A frame that cannot be read shows the
  `DatasetError`'s text in its place;
- shows the field (well, name, `n of N` in its well, its position, its
  `stop` when it has one, `focus`, `z_um`), its cells per class, the model
  (`model`, the first 12 characters of `model_identity` or of
  `model_sha256`, and the threshold); for a scan of a selection, the
  selection (`selector`, `run_doc`, `measured`); a **stale** judgement says
  so ("judged on other pixels") until it is judged again;
- takes the verdict, the tags and the note **from the keyboard first**
  (`w`, `n`, `u` for the verdicts; `1` to `9` toggle the vocabulary's first
  nine tags; `b` the boxes; the arrows for *Previous* and *Next* when
  browsing), with buttons for each as well;
- **ignores a second verdict within 0.5 s of the one before** (FM-245): a
  double-click or a held key would otherwise judge the next field, which the
  reviewer has not seen;
- shows a `ReviewError` at a write on a red line (*Not saved: …*) and stays
  on the field;
- gives every tab of a served page the one `ReviewSession`, each tab its own
  field, queue and filter;
- shows in a notebook too: `docs/algorithms/review.md` has the cell that
  does it, with the library #677 chose;
- **is a component a host embeds**, not only a page `smc analysis review`
  serves: `ReviewView(session, *, on_judged=None)`, its widget given by one
  method, the way #631's `ImageView` is embedded by the plate page. A host
  that runs the chain (a front of smc, §4) puts it beside its own views,
  gives the session a newer scan with `refresh` and calls the view's
  `refresh()` to show it, and hears each written judgement through
  `on_judged(judgement)` (called after the write, never for one that failed).
  The view never imports a host; a host's choice of front does not change
  the view's contract.

The left column's counts (`counts()`, per well `judged / fields` and the
number wanted, the unknown files' count when there are any) and the
placement of the parts are #677's plan's.

`smc analysis review RUN_DOC [--reviewer NAME] [--purpose TEXT] [--port 5007]`,
in `src/smc/analysis/cli.py`:

- opens the session; with no `--reviewer` it **browses** (§2.7: nothing
  written, the verdicts disabled, and the page says so); a `DatasetError` or a
  `ReviewError` prints its message and exits 2; without the view's extra it
  prints the advice `smc ui` prints and exits as `smc ui` does;
- serves the view on `localhost` only, port 5007 by default (the page's is
  5006, so both run side by side), with no browser opened; prints the URL and
  the review file's path; ends on Ctrl-C;
- has no `--profile` and no `--dry-run`: it opens no `Microscope` and reads no
  stand;
- imports `review_view` inside the command (`importlib.import_module`).

`src/smc/cli.py` gains the one line of §1.1.

**The wanted fields out: the stand's #723.** The position list that
NIS-Elements loads drives the stand once the operator loads it, and
`nis-export` holds what that file's safety rests on (positions unconverted,
one Z mode for the list, what is assumed said in `assumed`, m3 §14). So the
review writes no position file of its own: #723 makes `nis-export`
take its fields from a review, as the stand's plan fixes it. What the review
asks of it:

- the fields are the frames of the run document's `scan` that the named
  reviewer's file (§2.4) judges `wanted`, **in the scan's order** (a scan of
  a selection is already in the route's order); a stale judgement (§2.4) or a
  file of another scan (FM-244) is refused or named, never exported silently;
- each position is the frame's own reading (`x_um`, `y_um`, `z_um`,
  `pfs_offset`): the 40× scan's, not the 10× route's;
- the review file is read through `smc.analysis.review.load_review`, the one
  reader of its format, or the stand's plan says why not.

Running the orderer again over the kept fields, for a shorter path, is
later (§3).

### 2.9 Tests of the file, the queue and the state (#676)

`tests/analysis/test_analysis_review.py`, on scans seeded by `seed_run` in
`tmp_path` (wells A1 and B2, cells placed with `cell_at`, frames written):

- `test_a_new_review_needs_a_purpose_and_is_written_when_it_opens`
- `test_a_new_review_has_the_default_tags_and_tags_given_later_are_added`
- `test_a_reviewer_name_that_is_not_a_slug_is_refused`
- `test_a_review_of_another_scan_is_refused_naming_both_times`
- `test_a_purpose_that_differs_from_the_files_is_refused`
- `test_browsing_writes_nothing_and_refuses_every_write`
- `test_read_only_reads_the_file_and_refuses_every_write`
- `test_a_judgement_is_on_disk_when_judge_returns` (a second session opened on
  the same file reads it)
- `test_a_second_judgement_replaces_the_first_and_clear_removes_it`
- `test_a_tag_outside_the_vocabulary_is_refused_and_tags_keep_its_order`
- `test_the_cells_of_a_field_are_those_of_its_position_not_of_its_index_in_the_well`
  (FM-248: a cell on B2's first field, position 4 and index 0, is on that
  field and on no field of A1)
- `test_boxes_shown_names_the_output_and_none_when_hidden_or_without_cells`
- `test_the_same_model_and_threshold_is_one_output_and_another_threshold_is_another`
  (the cells result rewritten with `score_threshold` 0.5 then 0.7: `m1` then
  `m2`; with 0.5 again: `m1`)
- `test_a_scan_without_cells_is_reviewed_with_no_boxes_and_says_why`
- `test_the_digest_is_the_frames_and_pinned` (§2.2's array and value)
- `test_a_judgement_on_other_pixels_is_stale_and_one_without_digest_never_is`
  (a frame rewritten with other pixels after the judgement)
- `test_a_frame_that_cannot_be_read_is_judged_with_no_digest`
- `test_judge_many_writes_once_reads_no_pixels_and_refuses_a_bad_position_whole`
- `test_an_in_order_queue_asks_the_filtered_fields_in_the_scans_order`
- `test_a_random_queue_needs_a_seed_and_stores_the_order_it_drew` (the stored
  order is read back, not drawn again: a test replaces `random.Random` after
  `start_queue` and the queue is unchanged)
- `test_next_in_queue_skips_fields_judged_by_anyone_and_ends_with_none`
- `test_from_scan_opens_the_review_of_a_scan_it_is_given`
- `test_refresh_adds_the_new_fields_and_a_following_queue_asks_them` (a
  `Scan.from_results` with the seeded scan's first two frames, then with all
  of them)
- `test_refresh_refuses_another_scan_and_frames_that_changed_and_keeps_its_scan`
- `test_a_following_queue_is_in_order_only_and_filtered_by_well_only`
- `test_a_judgement_names_the_queue_that_asked_and_an_unknown_queue_is_refused`
- `test_the_stop_and_the_selection_are_copied_from_a_plan_of_a_selection` (the
  seeded plan given a `PlanSelection` and a `stop` per field)
- `test_a_file_changed_by_another_writer_is_not_overwritten_and_the_judgement_is_not_kept`
- `test_a_failed_write_raises_naming_the_file_and_keeps_the_last_saved_review`
  (`write_atomically` replaced in `smc.analysis.review` by one that raises
  `PermissionError`)
- `test_a_newer_schema_is_refused_naming_both_versions`
- `test_an_older_schema_is_upgraded_on_load_and_written_back_only_at_a_write`
  (`_UPGRADES` given, by monkeypatch, a step from a version 0 file made for
  the test, which adds `tags`; the bytes on disk unchanged until a `judge`)
- `test_a_note_with_accents_comes_back_as_written` (`"cellules fusionnées"`,
  UTF-8 on every platform)
- `test_filters_by_well_by_verdict_by_unjudged_by_label_and_by_tag`
- `test_next_position_follows_the_filter_and_ends_with_none`
- `test_counts_follow_the_plans_wells_and_include_a_well_with_no_field`
- `test_the_table_has_a_row_per_judgement_and_its_columns_when_empty`
- `test_a_judgement_of_a_file_the_scan_lacks_is_kept_and_counted_never_shown`
- `test_a_review_folder_in_a_dataset_leaves_its_check_green` (`export_dataset`,
  a review written in the dataset, `check_dataset` still green: the review
  relies on §2.2's fact about `check`, and this test says so if it changes)

And §1.2's two tests in `tests/analysis/test_analysis_imports.py`.
`docs/algorithms/review.md` (new) says what the review is for, the file and
its fields, the queues and why each judgement names its queue, and how to
read a review in Python (`table()`, `judge_many`).

### 2.10 Tests of the view and the command (#677)

- `tests/analysis/test_analysis_review_view.py`, with no browser: a verdict
  writes the file and shows the queue's next field; a second verdict within
  0.5 s is ignored; a `ReviewError` shows the red line and keeps the field;
  the boxes toggle is what `judge` receives; a stale judgement is shown as
  such; the boxes drawn are the cells of the field's position (FM-248); a
  browsing session shows no verdict that writes; `on_judged` hears each
  written judgement and none that failed; after `refresh`, the view's
  `refresh()` shows the new fields and a following queue moves to them.
- `tests/analysis/test_cli_analysis_review.py`: exit 2 for a run document
  `load_scan` refuses, for a reviewer that is not a slug, for a new review
  with no purpose; no `--reviewer` browses and writes nothing; `smc analysis
  --help` lists `review`; a subprocess that imports `smc.cli` finds no
  `panel` (nor the view's library) in `sys.modules`.
- A look at the served page, at 1280 × 800: #677's plan names how (a
  Playwright screenshot as `/ui-check` takes them; `/ui-check` itself serves
  the plate page only).

### 2.11 The model's output (#725, after #724)

The second level judges **a model's output on one frame**, detection by
detection. It needs what §2.2 found missing: each frame's own detections,
before the merge across fields.

**What the review needs from the stand (#724).** The `cells` stage
keeps, for every frame it detected, the detections **after the in-frame
suppression and before the merge** (what `to_cells` received), each with its
**index** in that frame's list, a fixed order; for each, the index of the
`Cell` it became in the cells file, or that the merge dropped it (and for
which kept cell); and the frame's `frame_digest`. `smc.data` reads them for
one frame of a `Scan`, `None` for a cells result recorded before. The file,
its names and the reader are #724's plan's to fix in the stand's
design (m3 §9.3); #725's plan copies them into this section
before its build.

**What the file gains (schema 2).** The judgements of a model's output are
**per detection**, keyed by the output, the frame and the detection's index:

```python
class DetectionVerdict(str, Enum):
    RIGHT = "right"
    WRONG_CLASS = "wrong-class"
    NOT_AN_OBJECT = "not-an-object"


class DetectionJudgement(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    output: str
    file: str
    digest: str
    index: int
    box_px: tuple[float, float, float, float]
    label: str
    score: float
    verdict: DetectionVerdict
    true_label: str | None
    asked_by: str
    judged_utc: AwareDatetime


class MissedObject(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    output: str
    file: str
    digest: str
    box_px: tuple[float, float, float, float]
    label: str
    asked_by: str
    judged_utc: AwareDatetime


class OutputChecked(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    output: str
    file: str
    digest: str
    asked_by: str
    judged_utc: AwareDatetime
```

- `FieldsReview` gains `detections`, `missed` and `checked`, three tuples,
  `()` by default, and `schema_version: Literal[2]`; `_UPGRADES[1]` adds the
  three as `()` (§2.5).
- **The key** of a `DetectionJudgement` is `(output, file, index)`: one per
  key, a new one replaces it. `box_px`, `label` and `score` are the
  detection's, copied, so the file reads without the cells and a key whose
  detection is no longer the same (another box at that index) is found and
  reported, never silently re-attached. `digest` is the frame's digest from
  #724, so a judgement is of those pixels (stale otherwise, as in
  §2.4).
- `true_label` is set for `wrong-class` only, a class of the output's
  `classes` other than `label`; `None` otherwise.
- A `MissedObject` is an object the model did not find on that frame: a box
  in the frame's pixels and a class of the output's `classes`, added by the
  person. Several per frame; removed one by one.
- **`OutputChecked`** says that on that frame every detection of that output
  was judged and every miss added: only a checked frame counts for a recall,
  since an unjudged detection or a miss not yet added is not a zero. Any later
  change of that frame's judgements for that output removes it.
- A review judged at this level shows the frame's own detections (all of
  them, the dropped ones marked "counted on field k"), never the merged cells
  of §2.3.
- Read-only for scripts: a table of the detection judgements in the style of
  `table()`, and the pairs a precision and a recall are computed from, are
  #725's to name.

`ReviewSession`'s methods for this level, the view's part and the tests are
fixed in this section by #725's plan once #724's names
are known; nothing of §2.4 to §2.7 changes for it but the schema version.

### 2.12 Failure modes

- **FM-248** (two numberings): a field's position and its index in its well;
  §2.9's test.
- **FM-38**, **FM-115**: the file is written by `write_atomically`.
- **FM-24**: Windows refuses to replace a file another program holds open;
  the write fails as a `ReviewError` and nothing given before is lost.
- **FM-244**: what the review says is keyed by the scan record's time; a
  review of another scan is refused. Within one scan, a frame rewritten by a
  resume is told by its digest (§2.4).
- **FM-80**: a review file saved by Notepad with a byte-order mark is read.
- **FM-124**: the scale bar is the scan's camera (`Scan` already holds it).
- **FM-245**: a double-click or a held key on a verdict.
- **FM-107**: an older smc reading a newer file refuses it by its version and
  says so (§2.5), rather than listing unknown fields.
- Text is read and written as UTF-8 (`PLW1514`); a note may hold accents.

## 3. Later modules, not designed here

- **Several models' outputs** (#600, after #599): one `ModelOutput` per model
  in a review, the view choosing whose boxes it shows; and the strategies of
  an active-learning loop (where the models disagree, where a model is
  unsure), with a queue of detections (object crops in a grid) beside the
  queue of fields.
- **A selection against the verdicts**: the fields a selector or `route`
  chose against the wanted ones, per well, read with the selector's own
  `score` and `measures` from the route's run document that `selection`
  names; how a selector is judged.
- **A model against the judgements**: precision and recall from §2.11's
  checked frames, a random queue's sample apart from the others.
- **The COCO export** of the judgements, so that `scripts/dev/cells_check.py`'s
  `measure` reads them and the other repository's review page is replaced.
- **The kept fields reordered**: the orderer run again over the wanted
  fields, for a shorter path than the scan's order; and smc driving the
  experiment from the verdicts (a `scan-plan` from a review's wanted fields),
  rather than NIS-Elements from #723's list. Both are the stand's.
- **A review carried back** to the stand's run folder: by hand (copy
  `review/`) until a need appears. An export that carries it is a change of
  `smc.data`, an issue of the stand track.

## 4. Not decided here

- **#632** (a notebook as a front of smc): the review's pure part is used
  from a notebook as it is, and its view shows in one (§2.8). The
  collaborator will propose a notebook as a front of the whole chain (a 10×
  scan, `low-mag-survey`'s candidates on the plate, a click that moves the
  stage, *Next* that takes the 40× fields, judged as they come) in an issue of
  their own, the library included. This design is its groundwork, and decides
  nothing of it: what the review gives such a front is here (a session from a
  `Scan` it holds, `refresh` as the scan grows, a queue that follows it, a
  view it embeds with `on_judged`); what the front needs of the stand (a scan
  in progress read as a `Scan`, the stage moved through the `Microscope`
  facade and its guards, which process holds a stand) is #632's and the
  stand's.
- Whether a selector may read a review while it runs: not now; a review is
  read by the module that judges a selection (§3).

## 5. The issues and their order

| Issue | What | Depends on | Edits |
|---|---|---|---|
| #676 | §1, §2.3 to §2.7, §2.9: the file, the queue, the session, the import guard, the page in the guide | this design merged | `src/smc/analysis/__init__.py`, `review.py`; `tests/analysis/`; `docs/algorithms/review.md` |
| #677 | §2.8, §2.10: the view and `smc analysis review` | #676 | `src/smc/analysis/review_view.py`, `cli.py`; `src/smc/cli.py` (one line, the owner's approval); `tests/analysis/`; `docs/algorithms/review.md` |
| #723 | §2.8's last part: `nis-export` takes the wanted fields of a review, in the scan's order (stand track) | #676 | the stand's: `src/smc/plugins/nis_export/`, m3 §14 |
| #724 | §2.11's need: `cells` keeps each frame's detections, `smc.data` reads them (stand track) | #721 merged (it edits `cells`' plugin) | the stand's: `src/smc/plugins/cells/`, `src/smc/plugins/slots/cells.py`, `src/smc/data/`, m3 §9.3 |
| #725 | §2.11: the model's output, schema 2 | #676, #677, #724 | `src/smc/analysis/review.py`, `review_view.py`; `tests/analysis/`; `docs/algorithms/review.md`; this section, by its plan |

#676, #677 and #725 are issues of the analysis track (`track:
analysis`), planned by its lead; #723 and #724 are the
stand's, planned by the owner. #723 comes first of the two: it ends the
chain of choosing an experiment's fields (§2.1).
