"""The review of fields (analysis design §2): a person judges the frames of a scan.

A scan's fields are asked about one after the other, by a queue a named
strategy made, and each is judged **wanted**, **not wanted** or **unsure**
for the review's purpose, with tags from the file's vocabulary and a note.
What the person says is kept in ``<run folder>/review/fields-<reviewer>.json``,
one file per reviewer, and nowhere else: the run document is the stand's
record of what the tools did and is never written here (§1.1).

The file is keyed by the scan record's start time and each judgement by the
frame's file and the digest of the pixels seen, because a scan run again
writes other frames under other names and a scan resumed in a well writes
other pixels under the same names (FM-244). A field is shown by its
**position** in the scan's frames, never by its index in its well: the cells
of a field are those whose ``frame`` is its position (FM-248).

Nothing here imports a view library or the hardware layer
(``tests/analysis/test_analysis_imports.py``): the review is used from a
script or a notebook as it is, and its view (#677) is a module of its own.
"""

from __future__ import annotations

import hashlib
import json
import random
import re
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from types import MappingProxyType
from typing import Any, Literal

import numpy as np
import numpy.typing as npt
from pydantic import AwareDatetime, BaseModel, ConfigDict, ValidationError

from smc.data import DatasetError, Scan, load_scan
from smc.plugins.slots import (
    Cell,
    CellsResult,
    PlanSelection,
    ScanFrame,
    normalise_well,
)
from smc.run.files import retry_on_permission_error, write_atomically

__all__ = [
    "BY_HAND",
    "DEFAULT_TAGS",
    "REVIEW_FOLDER",
    "REVIEW_SCHEMA",
    "STRATEGIES",
    "FieldFilter",
    "FieldImage",
    "FieldsReview",
    "ImageJudgement",
    "ModelOutput",
    "QueueRecord",
    "ReviewError",
    "ReviewField",
    "ReviewSession",
    "Strategy",
    "Verdict",
    "WellCount",
    "frame_digest",
    "load_review",
    "review_path",
    "save_review",
]

REVIEW_FOLDER = "review"
REVIEW_SCHEMA = 1
BY_HAND = "by-hand"
DEFAULT_TAGS: tuple[str, ...] = ("out-of-focus", "bubble", "droplet", "wall", "debris")

#: A reviewer's name and a tag. ``fullmatch``, never ``match`` with ``$``: ``$``
#: also matches before a final newline, and ``"ana\n"`` is no file name.
_SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
_SLUG_RULE = (
    "a lowercase slug: a-z, 0-9 and '-', at most 32 characters, not starting with '-'"
)

_BROWSING = "browsing: no reviewer was given, so nothing is written"


class Verdict(str, Enum):
    """A person's judgement of one field; Python 3.10 has no StrEnum."""

    WANTED = "wanted"
    NOT_WANTED = "not-wanted"
    UNSURE = "unsure"


class ModelOutput(BaseModel):
    """A model's output as it was run: what a judgement with the boxes shown leaned on.

    Two cells results with the same ``model_identity`` (or, when it is
    ``None``, the same ``model_sha256``) and the same ``score_threshold`` are
    one output: the same pixels, model and threshold give the same detections
    (``inference.md`` §10 D3), so running ``cells`` again adds no output.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", protected_namespaces=())

    id: str
    model: str
    model_sha256: str
    model_identity: str | None
    score_threshold: float
    classes: tuple[str, ...]


class QueueRecord(BaseModel):
    """The fields a strategy asked about, in the order it drew them.

    The order is data, never drawn again: Python promises no ``sample``
    sequence across versions (§2.2), and a review must read the same later.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    strategy: str
    seed: int | None
    started_utc: AwareDatetime
    files: tuple[str, ...]
    follows: bool = False
    well: str | None = None


class ImageJudgement(BaseModel):
    """One person's judgement of one frame, keyed by its ``file``.

    ``well``, ``name`` and ``stop`` are copied so that the file reads without
    the scan. ``digest`` is the digest of the pixels seen (``None`` when none
    were read); ``boxes_shown`` the ``ModelOutput.id`` whose boxes were on the
    frame, ``None`` when they were hidden; ``asked_by`` the queue that asked,
    or ``BY_HAND``: labels gathered by a strategy that is not random are no
    random sample, and a later reader must be able to tell them apart.
    """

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
    """The whole review file of one reviewer on one scan.

    ``image_judgements`` is named for its level, not ``judgements``: other
    kinds of judgement (a model's detections, its misses, §2.11) are fields of
    their own beside it, and a bare name would read as all of them.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: Literal[1] = 1
    reviewer: str
    purpose: str
    tags: tuple[str, ...]
    scan_started_utc: AwareDatetime
    selection: PlanSelection | None = None
    outputs: tuple[ModelOutput, ...] = ()
    queues: tuple[QueueRecord, ...] = ()
    image_judgements: tuple[ImageJudgement, ...] = ()


class ReviewError(ValueError):
    """A review that cannot be opened or saved; the message names the file and why."""


#: Each step turns a version-``k`` dictionary into a version-``k + 1`` one, only
#: adding what the newer version has with the value that says *not recorded*
#: (§2.5). Empty in version 1.
_UPGRADES: dict[int, Callable[[dict[str, Any]], dict[str, Any]]] = {}


def frame_digest(pixels: npt.NDArray[Any]) -> str:
    """SHA-256 hex of ``f"{h}x{w}|{dtype.str}|"`` and the C-contiguous bytes of a 2-D frame.

    #635's formula (``smc.plugins.cells.store``), copied rather than imported:
    the review reads nothing of the cells plugin, and a test pins the value so
    that the two cannot drift apart unseen. The shape and the dtype are in it so
    that a 4 x 6 and a 6 x 4 frame with the same bytes are two digests.

    Raises:
        ValueError: ``pixels`` is not a 2-D array.
    """
    array = np.asarray(pixels)
    if array.ndim != 2:
        raise ValueError(
            f"a frame digest is of a 2-D array, got an array of shape {array.shape}"
        )
    height, width = array.shape
    digest = hashlib.sha256()
    digest.update(f"{height}x{width}|{array.dtype.str}|".encode("ascii"))
    digest.update(np.ascontiguousarray(array).reshape(-1).view(np.uint8))
    return digest.hexdigest()


def review_path(run_dir: Path, reviewer: str) -> Path:
    """``<run_dir>/review/fields-<reviewer>.json``.

    The reviewer is chosen, never read from the PC's login: the file travels
    with a dataset, and a name with a space, a capital or a ``..`` is a file
    name that differs between machines or leaves the folder.

    Raises:
        ReviewError: ``reviewer`` is not a slug.
    """
    if not isinstance(reviewer, str) or _SLUG.fullmatch(reviewer) is None:
        raise ReviewError(f"reviewer {reviewer!r} is not {_SLUG_RULE}")
    return Path(run_dir) / REVIEW_FOLDER / f"fields-{reviewer}.json"


def load_review(path: Path) -> FieldsReview:
    """The review in ``path``, upgraded to this smc's schema in memory, never on disk.

    Raises:
        ReviewError: The file cannot be read, is not UTF-8, is not JSON, is of
            a newer schema or of one with no upgrade, or does not validate.
    """
    path = Path(path)
    data = _read_bytes(path)
    if data is None:
        raise ReviewError(f"{path}: no such file")
    return _parse_review(path, data)


def save_review(path: Path, review: FieldsReview) -> None:
    """Write ``review`` to ``path`` in UTF-8, atomically (FM-38, FM-115).

    Raises:
        ReviewError: The file could not be written (a read-only share; Windows
            refusing to replace a file another program holds open, FM-24); it
            is as it was.
    """
    _save(Path(path), review)


def _save(path: Path, review: FieldsReview) -> bytes:
    """``save_review``, giving back the exact bytes written: the session hashes them."""
    data = (review.model_dump_json(indent=2) + "\n").encode("utf-8")
    try:
        write_atomically(path, data)
    except OSError as exc:
        raise ReviewError(f"{path}: cannot be written: {exc}") from exc
    return data


def _read_bytes(path: Path) -> bytes | None:
    """The bytes of ``path``, ``None`` when it does not exist, a ``ReviewError`` when it cannot be read.

    Read through ``retry_on_permission_error``: a sync client or an antivirus
    holds a file that was just replaced, and Windows refuses the read for a
    moment (FM-24).
    """
    try:
        return retry_on_permission_error(path.read_bytes)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise ReviewError(f"{path}: cannot be read ({exc.strerror or exc})") from exc


def _hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _parse_review(path: Path, data: bytes) -> FieldsReview:
    """The review held in ``data``, read from ``path``; the version is judged on the raw JSON.

    Modelled on ``smc.data.dataset._read_manifest``: a newer smc's file is
    reported as newer, and not as a list of fields this smc does not know
    (FM-107); a byte-order mark from Notepad is accepted (FM-80).
    """
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ReviewError(
            f"{path}: is not UTF-8 text ({exc.reason} at byte {exc.start})"
        ) from None
    try:
        raw: Any = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ReviewError(
            f"{path}: is not valid JSON: {exc.msg} (line {exc.lineno}, column "
            f"{exc.colno})"
        ) from None
    if not isinstance(raw, dict):
        raise ReviewError(
            f"{path}: holds a JSON {type(raw).__name__}, not an object: this is "
            f"not a review"
        )
    version = raw.get("schema_version")
    if isinstance(version, bool) or not isinstance(version, int):
        raise ReviewError(
            f"{path}: schema_version must be an integer, got {version!r}: smc "
            f"always writes one, so this is not a review it wrote"
        )
    if version > REVIEW_SCHEMA:
        raise ReviewError(
            f"{path}: written by a newer smc (schema {version}); this smc reads "
            f"schema {REVIEW_SCHEMA}: upgrade smc"
        )
    missing = [k for k in range(version, REVIEW_SCHEMA) if k not in _UPGRADES]
    if missing:
        raise ReviewError(
            f"{path}: schema {version} has no upgrade to schema {REVIEW_SCHEMA}: "
            f"not a review this smc wrote"
        )
    for k in range(version, REVIEW_SCHEMA):
        raw = _UPGRADES[k](raw)
        raw["schema_version"] = k + 1
    try:
        return FieldsReview.model_validate(raw)
    except ValidationError as exc:
        raise ReviewError(f"{path}: {_first_problem(exc)}") from None


def _first_problem(error: ValidationError) -> str:
    """Pydantic's first error, as one line: where and what."""
    first = error.errors()[0]
    where = ".".join(str(part) for part in first["loc"]) or "the file"
    return f"{where}: {first['msg']} ({error.error_count()} problem(s) in all)"


# --- The queues (§2.6) -------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Strategy:
    """A named way to order the fields a queue asks about."""

    name: str
    takes_seed: bool
    order: Callable[[Sequence[str], int | None], tuple[str, ...]]


def _in_order(files: Sequence[str], seed: int | None) -> tuple[str, ...]:
    """The files as given: the scan's order."""
    return tuple(files)


def _random_order(files: Sequence[str], seed: int | None) -> tuple[str, ...]:
    """A seeded random order; the queue stores it, so it is drawn once only."""
    if seed is None:
        raise ReviewError("the random strategy needs a seed")
    return tuple(random.Random(seed).sample(list(files), len(files)))


STRATEGIES: Mapping[str, Strategy] = MappingProxyType(
    {
        "in-order": Strategy("in-order", False, _in_order),
        "random": Strategy("random", True, _random_order),
    }
)


# --- The session (§2.7) ------------------------------------------------------


@dataclass(frozen=True, slots=True)
class FieldFilter:
    """Which fields to list: all criteria given must hold (``None`` is any)."""

    well: str | None = None
    verdict: Verdict | Literal["unjudged"] | None = None
    label: str | None = None
    tag: str | None = None


@dataclass(frozen=True, slots=True)
class ReviewField:
    """A field as the review shows it: its position, frame, stop, cells and judgement."""

    position: int
    frame: ScanFrame
    stop: str | None
    cells: tuple[Cell, ...]
    judgement: ImageJudgement | None


@dataclass(frozen=True, slots=True)
class FieldImage:
    """A field's pixels as read now, their digest, and whether its judgement was of other pixels."""

    pixels: npt.NDArray[Any]
    digest: str
    stale: bool


@dataclass(frozen=True, slots=True)
class WellCount:
    """How many fields a well has, and how many of each verdict."""

    well: str
    fields: int
    wanted: int
    not_wanted: int
    unsure: int

    @property
    def unjudged(self) -> int:
        """The fields of the well with no judgement."""
        return self.fields - self.wanted - self.not_wanted - self.unsure


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _scan_started(scan: Scan) -> datetime | None:
    """The scan record's start: the scan's identity (§2.3). ``None`` when the document has none."""
    record = scan.document.provider("scan")
    return None if record is None else record.started_utc


def _given_tags(tags: Sequence[str]) -> tuple[str, ...]:
    """A vocabulary as given: each a slug, no repeat."""
    if isinstance(tags, str):
        raise ReviewError(f"tags must be a list of tags, got the string {tags!r}")
    out = tuple(tags)
    for tag in out:
        if not isinstance(tag, str) or _SLUG.fullmatch(tag) is None:
            raise ReviewError(f"tag {tag!r} is not {_SLUG_RULE}")
    repeated = sorted({tag for tag in out if out.count(tag) > 1})
    if repeated:
        raise ReviewError(f"tags given twice: {', '.join(repeated)}")
    return out


def _judgement_tags(
    vocabulary: tuple[str, ...], tags: Sequence[str]
) -> tuple[str, ...]:
    """A judgement's tags, checked against the vocabulary, without repeats, in its order."""
    if isinstance(tags, str):
        raise ReviewError(f"tags must be a list of tags, got the string {tags!r}")
    given = list(tags)
    for tag in given:
        if tag not in vocabulary:
            raise ReviewError(
                f"tag {tag!r} is not in this review's vocabulary "
                f"({', '.join(vocabulary) or 'none'})"
            )
    return tuple(tag for tag in vocabulary if tag in given)


def _same_output(output: ModelOutput, result: CellsResult) -> bool:
    if output.score_threshold != result.score_threshold:
        return False
    if output.model_identity is not None or result.model_identity is not None:
        return output.model_identity == result.model_identity
    return output.model_sha256 == result.model_sha256


def _output_for(
    outputs: tuple[ModelOutput, ...], result: CellsResult
) -> tuple[tuple[ModelOutput, ...], str]:
    """The outputs with the cells result's among them, and its ``id`` (``m1``, ``m2``, ...)."""
    for output in outputs:
        if _same_output(output, result):
            return outputs, output.id
    added = ModelOutput(
        id=f"m{len(outputs) + 1}",
        model=result.model,
        model_sha256=result.model_sha256,
        model_identity=result.model_identity,
        score_threshold=result.score_threshold,
        classes=result.classes,
    )
    return (*outputs, added), added.id


def _put(
    judgements: tuple[ImageJudgement, ...], new: Sequence[ImageJudgement]
) -> tuple[ImageJudgement, ...]:
    """One judgement per file: a judged file is replaced in place, a new one appended."""
    fresh = {judgement.file: judgement for judgement in new}
    out = [fresh.pop(j.file, j) for j in judgements]
    out.extend(j for j in new if j.file in fresh)
    return tuple(out)


class ReviewSession:
    """One person's review of one scan, kept equal to its file.

    Every write re-reads the file and refuses when it changed since this
    session read or wrote it (another window, a sync tool), and the session
    takes the new review only once the file holds it: what a view shows is
    what the file holds. The writes share one lock, because every tab of a
    served view, and a host's thread giving ``refresh`` a newer scan, share
    the session.
    """

    scan: Scan
    path: Path | None
    read_only: bool

    def __init__(
        self,
        scan: Scan,
        *,
        path: Path | None,
        review: FieldsReview | None,
        digest: str | None,
        read_only: bool,
        clock: Callable[[], datetime],
    ) -> None:
        """Use ``open`` or ``from_scan``: this one checks nothing."""
        self.scan = scan
        self.path = path
        self.read_only = read_only
        self._review = review
        self._digest = digest
        self._clock = clock
        self._lock = threading.Lock()
        self._index()

    # --- Opening ---------------------------------------------------------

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
    ) -> ReviewSession:
        """The review of the scan in ``run_doc`` (``load_scan``'s ``DatasetError`` propagates)."""
        return cls.from_scan(
            load_scan(run_doc),
            reviewer=reviewer,
            purpose=purpose,
            tags=tags,
            read_only=read_only,
            clock=clock,
        )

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
    ) -> ReviewSession:
        """The review of ``scan``, as given: nothing of the run document is read again.

        ``reviewer=None`` browses: nothing is read or written. A new review
        is written at once, so that a folder that cannot be written is found
        when the review opens and not at its first verdict.

        Raises:
            ReviewError: A reviewer that is not a slug; a file of another scan,
                of another purpose, of a newer schema or unreadable; a new
                review with no purpose; tags that are not slugs or repeat.
        """
        if reviewer is None:
            return cls(
                scan, path=None, review=None, digest=None, read_only=True, clock=clock
            )
        path = review_path(scan.run_dir, reviewer)
        started = _scan_started(scan)
        if started is None:
            raise ReviewError(
                f"{path}: the run document holds no scan record, so the scan "
                f"this review would judge has no identity"
            )
        data = _read_bytes(path)
        if data is not None:
            review = _parse_review(path, data)
            if review.scan_started_utc != started:
                raise ReviewError(
                    f"{path}: is the review of the scan started at "
                    f"{review.scan_started_utc.isoformat()}, and this scan started "
                    f"at {started.isoformat()}: its judgements are of another "
                    f"scan's frames"
                )
            if purpose is not None and purpose.strip() != review.purpose.strip():
                raise ReviewError(
                    f"{path}: this review's purpose is {review.purpose!r}; choose "
                    f"another reviewer name for another purpose"
                )
            session = cls(
                scan,
                path=path,
                review=review,
                digest=_hash(data),
                read_only=read_only,
                clock=clock,
            )
            if not read_only and tags is not None:
                added = tuple(t for t in _given_tags(tags) if t not in review.tags)
                if added:
                    session._commit(
                        lambda r: r.model_copy(update={"tags": r.tags + added})
                    )
            return session
        if read_only:
            empty = FieldsReview(
                reviewer=reviewer,
                purpose="",
                tags=DEFAULT_TAGS,
                scan_started_utc=started,
                selection=scan.plan.selection,
            )
            return cls(
                scan, path=path, review=empty, digest=None, read_only=True, clock=clock
            )
        aim = "" if purpose is None else purpose.strip()
        if not aim:
            raise ReviewError(
                f"{path}: a new review needs a purpose, a sentence that says what "
                f'a wanted field is ("fields with at least three single cells")'
            )
        review = FieldsReview(
            reviewer=reviewer,
            purpose=aim,
            tags=DEFAULT_TAGS if tags is None else _given_tags(tags),
            scan_started_utc=started,
            selection=scan.plan.selection,
        )
        data = _save(path, review)
        return cls(
            scan,
            path=path,
            review=review,
            digest=_hash(data),
            read_only=False,
            clock=clock,
        )

    def refresh(self, scan: Scan) -> tuple[int, ...]:
        """Take a newer ``Scan`` of the same scan, and give the positions of the fields it added.

        The queues that follow the scan get the new fields of their well,
        written under the lock; nothing is written when none follows.

        Raises:
            ReviewError: Another scan, fewer frames, or a frame whose file
                differs; or the file changed or cannot be written. The
                session keeps its scan.
        """
        with self._lock:
            mine, theirs = _scan_started(self.scan), _scan_started(scan)
            if mine != theirs:
                raise ReviewError(
                    f"refresh: the scan given started at "
                    f"{'an unknown time' if theirs is None else theirs.isoformat()}, "
                    f"this review's at "
                    f"{'an unknown time' if mine is None else mine.isoformat()}: "
                    f"another scan"
                )
            old, new = self.scan.result.frames, scan.result.frames
            if len(new) < len(old):
                raise ReviewError(
                    f"refresh: the scan given has {len(new)} frames and this "
                    f"review's {len(old)}: a scan only grows"
                )
            for position, (was, now) in enumerate(
                zip(old, new[: len(old)], strict=True)
            ):
                if was.file != now.file:
                    raise ReviewError(
                        f"refresh: frame {position} is {now.file} in the scan "
                        f"given and {was.file} in this review's: a scan only grows"
                    )
            added = new[len(old) :]
            review = self._review
            if added and review is not None and not self.read_only:
                follow = self._following(review, added)
                if follow is not None:
                    self._commit_locked(lambda r: follow)
            self.scan = scan
            self._index()
            return tuple(range(len(old), len(new)))

    @staticmethod
    def _following(
        review: FieldsReview, added: Sequence[ScanFrame]
    ) -> FieldsReview | None:
        """``review`` with the new frames appended to the queues that follow, ``None`` if none changes."""
        changed = False
        queues: list[QueueRecord] = []
        for queue in review.queues:
            if queue.follows:
                more = tuple(
                    frame.file
                    for frame in added
                    if (queue.well is None or frame.well == queue.well)
                    and frame.file not in queue.files
                )
                if more:
                    queue = queue.model_copy(update={"files": queue.files + more})
                    changed = True
            queues.append(queue)
        return review.model_copy(update={"queues": tuple(queues)}) if changed else None

    # --- Reading ---------------------------------------------------------

    @property
    def review(self) -> FieldsReview | None:
        """The review as its file holds it; ``None`` when browsing."""
        return self._review

    @property
    def unknown_files(self) -> tuple[str, ...]:
        """The judgements' and the queues' files that are no frame of the scan, each once."""
        review = self._review
        if review is None:
            return ()
        seen: dict[str, None] = {}
        for file in (j.file for j in review.image_judgements):
            if file not in self._positions:
                seen.setdefault(file, None)
        for queue in review.queues:
            for file in queue.files:
                if file not in self._positions:
                    seen.setdefault(file, None)
        return tuple(seen)

    def fields(self, flt: FieldFilter | None = None) -> tuple[ReviewField, ...]:
        """The fields ``flt`` keeps, in the scan's order (every field for ``None``).

        Raises:
            ReviewError: A well the scan lacks, a verdict that is none, a
                label its classes lack, or a tag outside the vocabulary.
        """
        keep = self._keeper(flt or FieldFilter())
        return tuple(
            self._field(position, frame)
            for position, frame in enumerate(self.scan.result.frames)
            if keep(position, frame)
        )

    def field(self, position: int) -> ReviewField:
        """The field at ``position`` in the scan's frames."""
        return self._field(position, self._frame_at(position))

    def image(self, position: int) -> FieldImage:
        """The field's pixels read now, their digest, and whether its judgement is stale.

        A judgement is stale when it has a digest and it is not this one: a
        scan resumed in the well wrote other pixels under the same file name.

        Raises:
            ReviewError: ``position`` is not a field of the scan.
            DatasetError: The frame cannot be read.
        """
        frame = self._frame_at(position)
        pixels = self.scan.image(frame)
        digest = frame_digest(pixels)
        judgement = self._judged.get(frame.file)
        stale = (
            judgement is not None
            and judgement.digest is not None
            and judgement.digest != digest
        )
        return FieldImage(pixels=pixels, digest=digest, stale=stale)

    def next_position(
        self, position: int | None, flt: FieldFilter | None = None
    ) -> int | None:
        """The first field of ``flt`` after ``position`` (the first of all for ``None``)."""
        if position is not None:
            self._frame_at(position)
        for found in self.fields(flt):
            if position is None or found.position > position:
                return found.position
        return None

    def counts(self) -> tuple[WellCount, ...]:
        """One count per well of the plan, in its order, a well with no field included."""
        out: list[WellCount] = []
        for well in self.scan.wells:
            frames = [f for f in self.scan.result.frames if f.well == well]
            verdicts = [
                j.verdict
                for j in (self._judged.get(f.file) for f in frames)
                if j is not None
            ]
            out.append(
                WellCount(
                    well=well,
                    fields=len(frames),
                    wanted=verdicts.count(Verdict.WANTED),
                    not_wanted=verdicts.count(Verdict.NOT_WANTED),
                    unsure=verdicts.count(Verdict.UNSURE),
                )
            )
        return tuple(out)

    def next_in_queue(self, queue: str) -> int | None:
        """The position of the queue's first file with no judgement, whoever gave it.

        Raises:
            ReviewError: The file has no such queue.
        """
        record = self._queue(queue)
        for file in record.files:
            position = self._positions.get(file)
            if position is not None and file not in self._judged:
                return position
        return None

    def table(self) -> dict[str, npt.NDArray[Any]]:
        """The judged fields as columns, one row per judgement of a frame of the scan, in its order.

        In the style of ``smc.data.cells_table``: ``pandas.DataFrame(table())``
        is the table, and no row gives the same columns, empty.
        """
        review = self._review
        models = {} if review is None else {o.id: o.model for o in review.outputs}
        rows = [
            (position, frame, self._judged[frame.file])
            for position, frame in enumerate(self.scan.result.frames)
            if frame.file in self._judged
        ]

        def text(values: Sequence[str]) -> npt.NDArray[Any]:
            return np.array(list(values), dtype=str)

        def number(values: Sequence[float | None]) -> npt.NDArray[Any]:
            return np.array(
                [np.nan if v is None else v for v in values], dtype=np.float64
            )

        return {
            "position": np.array([p for p, _, _ in rows], dtype=np.int64),
            "well": text([j.well for _, _, j in rows]),
            "name": text([j.name for _, _, j in rows]),
            "file": text([j.file for _, _, j in rows]),
            "stop": text([j.stop or "" for _, _, j in rows]),
            "verdict": text([j.verdict.value for _, _, j in rows]),
            "tags": text([",".join(j.tags) for _, _, j in rows]),
            "note": text([j.note for _, _, j in rows]),
            "asked_by": text([j.asked_by for _, _, j in rows]),
            "boxes_shown": text(
                [
                    "" if j.boxes_shown is None else models.get(j.boxes_shown, "")
                    for _, _, j in rows
                ]
            ),
            "judged_utc": text([j.judged_utc.isoformat() for _, _, j in rows]),
            "x_um": number([f.x_um for _, f, _ in rows]),
            "y_um": number([f.y_um for _, f, _ in rows]),
            "well_dx_um": number([f.well_dx_um for _, f, _ in rows]),
            "well_dy_um": number([f.well_dy_um for _, f, _ in rows]),
        }

    # --- Writing ---------------------------------------------------------

    def start_queue(
        self,
        strategy: str,
        *,
        seed: int | None = None,
        flt: FieldFilter | None = None,
        follows: bool = False,
    ) -> QueueRecord:
        """Write a queue of the fields ``flt`` keeps, in the order ``strategy`` draws.

        Raises:
            ReviewError: An unknown strategy; a seed given to one that takes
                none, or none (or a negative one) to one that needs it; a
                following queue that is not ``in-order`` or filters on more
                than a well; or any refusal of a write.
        """
        self._writable()
        chosen = STRATEGIES.get(strategy)
        if chosen is None:
            raise ReviewError(
                f"strategy {strategy!r} is not one of {', '.join(STRATEGIES)}"
            )
        if chosen.takes_seed:
            if seed is None or isinstance(seed, bool) or not isinstance(seed, int):
                raise ReviewError(
                    f"strategy {strategy!r} needs a seed, an integer of 0 or more "
                    f"(the strategies: {', '.join(STRATEGIES)})"
                )
            if seed < 0:
                raise ReviewError(
                    f"strategy {strategy!r}'s seed must be 0 or more, got {seed}"
                )
        elif seed is not None:
            raise ReviewError(
                f"strategy {strategy!r} takes no seed (the strategies: "
                f"{', '.join(STRATEGIES)})"
            )
        flt = flt or FieldFilter()
        if follows:
            if strategy != "in-order":
                raise ReviewError(
                    f"a queue that follows the scan is in-order only, not {strategy!r}"
                )
            if flt.verdict is not None or flt.label is not None or flt.tag is not None:
                raise ReviewError(
                    "a queue that follows the scan is filtered by a well only: a "
                    "verdict, a label or a tag changes after the queue starts"
                )
        made: list[QueueRecord] = []

        def build(review: FieldsReview) -> FieldsReview:
            files = [found.frame.file for found in self.fields(flt)]
            record = QueueRecord(
                id=f"q{len(review.queues) + 1}",
                strategy=strategy,
                seed=seed,
                started_utc=self._now(),
                files=chosen.order(files, seed),
                follows=follows,
                well=self._well(flt.well) if follows and flt.well is not None else None,
            )
            made.append(record)
            return review.model_copy(update={"queues": (*review.queues, record)})

        self._commit(build)
        return made[0]

    def judge(
        self,
        position: int,
        verdict: Verdict,
        *,
        tags: Sequence[str] = (),
        note: str = "",
        boxes_shown: bool,
        asked_by: str = BY_HAND,
    ) -> ImageJudgement:
        """Judge the field at ``position``; on disk when this returns.

        The digest is of the pixels read here (``None`` when the frame cannot
        be read: a broken frame is a field one can still not want).

        Raises:
            ReviewError: Browsing or read-only; a position outside the scan; a
                tag outside the vocabulary; a queue the file lacks; the file
                changed since this session read it, or cannot be written.
        """
        self._writable()
        frame = self._frame_at(position)
        chosen = self._verdict(verdict)
        try:
            digest: str | None = frame_digest(self.scan.image(frame))
        except DatasetError:
            digest = None
        made: list[ImageJudgement] = []

        def build(review: FieldsReview) -> FieldsReview:
            if asked_by != BY_HAND and asked_by not in {q.id for q in review.queues}:
                raise ReviewError(
                    f"{self.path}: asked_by {asked_by!r} is neither {BY_HAND!r} nor "
                    f"a queue of this review "
                    f"({', '.join(q.id for q in review.queues) or 'none'})"
                )
            outputs, shown = review.outputs, None
            result = self.scan.cells_result
            if boxes_shown and self.scan.cells is not None and result is not None:
                outputs, shown = _output_for(outputs, result)
            judgement = ImageJudgement(
                file=frame.file,
                well=frame.well,
                name=frame.name,
                stop=self._stops.get((frame.well, frame.name)),
                digest=digest,
                verdict=chosen,
                tags=_judgement_tags(review.tags, tags),
                note=note.strip(),
                boxes_shown=shown,
                asked_by=asked_by,
                judged_utc=self._now(),
            )
            made.append(judgement)
            return review.model_copy(
                update={
                    "outputs": outputs,
                    "image_judgements": _put(review.image_judgements, [judgement]),
                }
            )

        self._commit(build)
        return made[0]

    def judge_many(
        self,
        positions: Sequence[int],
        verdict: Verdict,
        *,
        tags: Sequence[str] = (),
        note: str = "",
    ) -> tuple[ImageJudgement, ...]:
        """Judge several fields at once, by a rule: one write, no pixels read.

        Each is ``BY_HAND``, with no digest and no boxes: a rule applied from
        a script looked at no frame. Every position is checked before anything
        is built; a position given twice is judged once.

        Raises:
            ReviewError: As ``judge``; a position outside the scan writes nothing.
        """
        self._writable()
        chosen = self._verdict(verdict)
        unique = sorted(dict.fromkeys(positions))
        frames = [self._frame_at(position) for position in unique]
        if not frames:
            return ()
        made: list[ImageJudgement] = []

        def build(review: FieldsReview) -> FieldsReview:
            now = self._now()
            kept = _judgement_tags(review.tags, tags)
            made.extend(
                ImageJudgement(
                    file=frame.file,
                    well=frame.well,
                    name=frame.name,
                    stop=self._stops.get((frame.well, frame.name)),
                    digest=None,
                    verdict=chosen,
                    tags=kept,
                    note=note.strip(),
                    boxes_shown=None,
                    asked_by=BY_HAND,
                    judged_utc=now,
                )
                for frame in frames
            )
            return review.model_copy(
                update={"image_judgements": _put(review.image_judgements, made)}
            )

        self._commit(build)
        return tuple(made)

    def clear(self, position: int) -> None:
        """Remove the field's judgement; an unjudged field writes nothing.

        Raises:
            ReviewError: As ``judge``.
        """
        self._writable()
        file = self._frame_at(position).file
        if file not in self._judged:
            return

        def build(review: FieldsReview) -> FieldsReview | None:
            kept = tuple(j for j in review.image_judgements if j.file != file)
            if len(kept) == len(review.image_judgements):
                return None
            return review.model_copy(update={"image_judgements": kept})

        self._commit(build)

    # --- Inside ----------------------------------------------------------

    def _index(self) -> None:
        """The lookups that follow the scan and the review: rebuilt after every swap."""
        frames = self.scan.result.frames
        self._positions = {frame.file: k for k, frame in enumerate(frames)}
        review = self._review
        self._judged = (
            {} if review is None else {j.file: j for j in review.image_judgements}
        )
        self._stops = {(f.well, f.name): f.stop for f in self.scan.plan.fields}
        by_position: dict[int, list[Cell]] = {}
        for cell in self.scan.cells or ():
            by_position.setdefault(cell.frame, []).append(cell)
        self._cells = {k: tuple(v) for k, v in by_position.items()}

    def _now(self) -> datetime:
        return self._clock().astimezone(timezone.utc)

    def _frame_at(self, position: int) -> ScanFrame:
        frames = self.scan.result.frames
        if isinstance(position, bool) or not isinstance(position, int):
            raise ReviewError(f"position {position!r} is not an integer")
        if not 0 <= position < len(frames):
            raise ReviewError(
                f"position {position} is not a field of this scan (it has "
                f"{len(frames)}, numbered from 0)"
            )
        return frames[position]

    def _field(self, position: int, frame: ScanFrame) -> ReviewField:
        return ReviewField(
            position=position,
            frame=frame,
            stop=self._stops.get((frame.well, frame.name)),
            cells=self._cells.get(position, ()),
            judgement=self._judged.get(frame.file),
        )

    def _well(self, well: str) -> str:
        """The scan's own name of a well as a person types it (``b2``, ``B02``)."""
        names = {normalise_well(name): name for name in self.scan.wells}
        try:
            found = names.get(normalise_well(well))
        except ValueError:
            found = None
        if found is None:
            raise ReviewError(
                f"well {well!r} is not in this scan ({', '.join(self.scan.wells)})"
            )
        return found

    @staticmethod
    def _verdict(verdict: Verdict | str) -> Verdict:
        try:
            return Verdict(verdict)
        except ValueError:
            raise ReviewError(
                f"verdict {verdict!r} is not one of "
                f"{', '.join(v.value for v in Verdict)}"
            ) from None

    def _queue(self, queue: str) -> QueueRecord:
        review = self._review
        records = () if review is None else review.queues
        for record in records:
            if record.id == queue:
                return record
        raise ReviewError(
            f"queue {queue!r} is not in this review "
            f"({', '.join(r.id for r in records) or 'none'})"
        )

    def _keeper(self, flt: FieldFilter) -> Callable[[int, ScanFrame], bool]:
        """The test a field passes for ``flt``, every part of it checked first."""
        well = None if flt.well is None else self._well(flt.well)
        verdict: Verdict | Literal["unjudged"] | None = None
        if flt.verdict == "unjudged":
            verdict = "unjudged"
        elif flt.verdict is not None:
            verdict = self._verdict(flt.verdict)
        label = flt.label
        no_cells = False
        if label is not None:
            result = self.scan.cells_result
            if self.scan.cells is None or result is None:
                no_cells = True
            elif label not in result.classes:
                raise ReviewError(
                    f"label {label!r} is not a class of this scan's cells "
                    f"({', '.join(result.classes)})"
                )
        tag = flt.tag
        if tag is not None:
            vocabulary = () if self._review is None else self._review.tags
            if self._review is not None and tag not in vocabulary:
                raise ReviewError(
                    f"tag {tag!r} is not in this review's vocabulary "
                    f"({', '.join(vocabulary)})"
                )

        def keep(position: int, frame: ScanFrame) -> bool:
            if well is not None and frame.well != well:
                return False
            judgement = self._judged.get(frame.file)
            if verdict == "unjudged" and judgement is not None:
                return False
            if verdict not in (None, "unjudged") and (
                judgement is None or judgement.verdict != verdict
            ):
                return False
            if label is not None and (
                no_cells
                or not any(c.label == label for c in self._cells.get(position, ()))
            ):
                return False
            return not (
                tag is not None and (judgement is None or tag not in judgement.tags)
            )

        return keep

    def _writable(self) -> None:
        if self._review is None or self.path is None:
            raise ReviewError(_BROWSING)
        if self.read_only:
            raise ReviewError(
                f"{self.path}: this review is open to look only; nothing is written"
            )

    def _commit(self, build: Callable[[FieldsReview], FieldsReview | None]) -> None:
        with self._lock:
            self._commit_locked(build)

    def _commit_locked(
        self, build: Callable[[FieldsReview], FieldsReview | None]
    ) -> None:
        """Re-read the file, build the new review, save it, and only then keep it.

        The lock is held by the caller. A file whose bytes differ from the
        ones this session read or wrote (another window, a sync tool, the file
        deleted) is never overwritten; a review that was not written is not
        kept either.
        """
        path, review = self.path, self._review
        assert path is not None
        assert review is not None
        try:
            data: bytes | None = retry_on_permission_error(path.read_bytes)
        except FileNotFoundError:
            data = None
        except OSError as exc:
            raise ReviewError(
                f"{path}: cannot be read ({exc.strerror or exc}); nothing written"
            ) from exc
        if data is None or _hash(data) != self._digest:
            raise ReviewError(
                f"{path}: changed since this review read it; nothing written; "
                f"open the review again"
            )
        new = build(review)
        if new is None:
            return
        written = _save(path, new)
        self._review = new
        self._digest = _hash(written)
        self._index()
