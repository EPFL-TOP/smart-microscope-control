"""The labels of a run: what smc proposed and what the user made of it (algorithms §2.6, ADR-0016).

``<stem>.labels.jsonl`` lies beside the run document ``<stem>.json``: JSON lines, ASCII,
appended and flushed, never rewritten, so that a label travels with the images it names and
survives a reload, a STOP and a second *Choose again*. The run document forgets by design;
this file does not. It is **the contract with the analysis track**, and a change of the
format needs both leads. The tool writes it (m5 §42); this module is the lines, the writer
and the reader.

A line is one of: a **proposal** (what smc proposed, with what made it), a **frame** (the
pixels a judgement names and how a place is found in them), a **judgement** (what the user
made of one item), ``undone``/``redone`` (a judgement taken back, or made again),
``checked`` (every cell of a frame declared right) and ``shown`` (an item the user was
shown by itself). What the user did is said, never why: a deleted field may overlap
another, and an object left unticked is not "not an object".

Nothing in it names a person, a host or a path: the writer scrubs the parameters it copies
(``smc.data.scrub``), so that the file can be copied as it is.

Only the standard library, pydantic and ``smc.run.files``: the tool, the export and a
script of the analysis track all read it.
"""

from __future__ import annotations

import json
import threading
from collections import Counter
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Final, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    ValidationError,
    model_validator,
)

from smc.run.files import append_lines, retry_on_permission_error

__all__ = [
    "LABELS_VERSION",
    "CellJudgement",
    "Checked",
    "FieldJudgement",
    "Label",
    "LabelBook",
    "LabelCounts",
    "LabelFrame",
    "LabelLine",
    "Matrix",
    "ObjectJudgement",
    "Point",
    "Proposal",
    "ProposedItem",
    "RunLabels",
    "Shown",
    "Undone",
    "label_id",
    "labels_path",
    "parse_labels",
    "read_labels",
]

LABELS_VERSION: Final = 1
Point = tuple[float, float]
#: ``((m00, m01), (m10, m11))``, µm per pixel: the run document's camera matrix.
Matrix = tuple[Point, Point]

#: What upgrades a line of an older version to the next one, by the version it was
#: written in; empty while there is one version (L7). A newer smc appends to an older
#: file, so the version is on each line and not on the file.
_UPGRADES: dict[int, Callable[[dict[str, Any]], dict[str, Any]]] = {}

#: The verdicts that add an item: an item added and then taken away is no label (L3).
_ADDS = frozenset({"added", "missed"})
_REMOVES = frozenset({"deleted", "removed", "withdrawn"})


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class ProposedItem(_Model):
    """One thing smc proposed, as it proposed it.

    ``item`` is a field's or a mark's name, or a cell's index as text; ``at_um`` a field's
    or an object's centre in the stage frame of the scan the proposal was made on (L1);
    ``box_px`` ``(row0, col0, row1, col1)`` a cell's; ``label`` a cell's class;
    ``measures`` the selector's numbers, or an object's ``diameter_um`` and ``depth``.
    """

    item: str
    well: str
    at_um: Point | None = None
    box_px: tuple[float, float, float, float] | None = None
    label: str | None = None
    score: float | None = None
    measures: dict[str, float] = {}


class Proposal(_Model):
    """What smc proposed at once, and what made it (§2.6).

    ``id`` is ``route:<attempt>``, ``well-objects:<attempt>`` or ``cells:<the frame's file>``.
    Copied into the file when it is made or first judged, so that it does not depend on the
    run document keeping it. ``matrix_um_per_px`` and ``image_shape_px`` are a fields
    proposal's: a field's own footprint.
    """

    v: Literal[1] = 1
    line: Literal["proposal"] = "proposal"
    id: str
    of: Literal["fields", "cells", "objects"]
    utc: AwareDatetime
    smc_version: str
    plugin: str
    plugin_version: str | None = None
    params: dict[str, Any] = {}
    algorithm: str | None = None
    algorithm_params: dict[str, Any] = {}
    identity: str | None = None
    classes: tuple[str, ...] = ()
    scan: str | None = None
    file: str | None = None
    digest: str | None = None
    matrix_um_per_px: Matrix | None = None
    image_shape_px: tuple[int, int] | None = None
    items: tuple[ProposedItem, ...]


class LabelFrame(_Model):
    """A frame that a judgement names: its file, its digest and its geometry (L1).

    A place of an item is found on it at the place plus ``shift_um``, against ``stage_um``,
    through ``matrix_um_per_px``. ``file`` is relative to the run folder, POSIX. ``None``
    means not known or not recorded, never zero: ``shift_um`` of a 40x frame whose list
    shift was not measured, ``digest`` of pixels that could not be read.
    """

    v: Literal[1] = 1
    line: Literal["frame"] = "frame"
    file: str
    digest: str | None
    well: str
    taken_utc: AwareDatetime | None = None
    objective: str | None = None
    channel: str | None = None
    #: 0: unknown.
    pixel_size_um: float
    image_shape_px: tuple[int, int]
    matrix_um_per_px: Matrix | None = None
    stage_um: Point
    shift_um: Point | None = None


class _Judgement(_Model):
    """What every judgement says: which item of which proposal, on which frame, when."""

    v: Literal[1] = 1
    id: str
    utc: AwareDatetime
    proposal: str | None
    item: str
    well: str
    file: str | None = None
    digest: str | None = None


class FieldJudgement(_Judgement):
    """A 40x field deleted, moved or added (the shape of ``FieldEdit``)."""

    line: Literal["field"] = "field"
    verdict: Literal["deleted", "moved", "added"]
    from_um: Point | None = None
    to_um: Point | None = None
    after: str | None = None

    @model_validator(mode="after")
    def _the_shape_of_its_verdict(self) -> FieldJudgement:
        wants = {
            "deleted": (True, False),
            "moved": (True, True),
            "added": (False, True),
        }[self.verdict]
        if (self.from_um is not None, self.to_um is not None) != wants:
            raise ValueError(
                f"a {self.verdict} field has {'a' if wants[0] else 'no'} from_um and "
                f"{'a' if wants[1] else 'no'} to_um, got from_um={self.from_um!r}, "
                f"to_um={self.to_um!r}"
            )
        if self.after is not None and self.verdict != "added":
            raise ValueError(f"only an added field names the field it follows: {self}")
        return self


class CellJudgement(_Judgement):
    """What the user said of one cell of a frame.

    ``label`` is the class now, ``None`` for *not a cell* and for a cell that was added and
    then taken away; ``at_px`` ``(row, col)`` the point of a missed one: the user gave a
    point, never a box.
    """

    line: Literal["cell"] = "cell"
    verdict: Literal["right", "wrong-class", "not-an-object", "missed", "withdrawn"]
    label: str | None = None
    at_px: Point | None = None

    @model_validator(mode="after")
    def _the_shape_of_its_verdict(self) -> CellJudgement:
        named = self.verdict in ("right", "wrong-class", "missed")
        if (self.label is not None) != named:
            raise ValueError(
                f"a {self.verdict} cell has {'a' if named else 'no'} label, got "
                f"{self.label!r}"
            )
        if (self.at_px is not None) != (self.verdict == "missed"):
            raise ValueError(
                f"only a missed cell has a point, got at_px={self.at_px!r} for "
                f"{self.verdict}"
            )
        return self


class ObjectJudgement(_Judgement):
    """What the user did with one object of a well's picture."""

    line: Literal["object"] = "object"
    verdict: Literal["ticked", "unticked", "added", "removed"]
    at_um: Point


class Checked(_Model):
    """The user declared every cell of a frame right, as shown; until a later ``cell`` line of it (L4)."""

    v: Literal[1] = 1
    line: Literal["checked"] = "checked"
    utc: AwareDatetime
    proposal: str
    file: str
    digest: str | None = None


class Shown(_Model):
    """The user was shown this item by itself; an item never shown was not judged by being left."""

    v: Literal[1] = 1
    line: Literal["shown"] = "shown"
    utc: AwareDatetime
    proposal: str | None = None
    item: str


class Undone(_Model):
    """A judgement of a field taken back (``undone``) or made again (``redone``): ``of`` is its ``id``."""

    v: Literal[1] = 1
    line: Literal["undone", "redone"]
    utc: AwareDatetime
    of: str


LabelLine = (
    Proposal
    | LabelFrame
    | FieldJudgement
    | CellJudgement
    | ObjectJudgement
    | Checked
    | Shown
    | Undone
)

_LINES: Final[dict[str, type[_Model]]] = {
    "proposal": Proposal,
    "frame": LabelFrame,
    "field": FieldJudgement,
    "cell": CellJudgement,
    "object": ObjectJudgement,
    "checked": Checked,
    "shown": Shown,
    "undone": Undone,
    "redone": Undone,
}


def labels_path(run_doc: Path) -> Path:
    """``<stem>.labels.jsonl`` beside the run document: a folder can hold several documents."""
    return run_doc.with_name(f"{run_doc.stem}.labels.jsonl")


def label_id(line: str, item: str, utc: datetime) -> str:
    """The name of a judgement: the same for an edit read back from the run document, so that an undo after a restart names it."""
    return f"{line}/{item}@{utc.isoformat()}"


@dataclass(frozen=True, slots=True)
class Label:
    """One item as it reads now: what a script trains or measures on.

    ``at_um`` is where it is now (a deleted field's: where it was), ``at_px`` a missed
    cell's point. ``proposed`` is ``None`` when the user added it.
    """

    of: Literal["field", "cell", "object"]
    well: str
    item: str
    verdict: str
    label: str | None
    proposed: ProposedItem | None
    proposal: Proposal | None
    frame: LabelFrame | None
    at_um: Point | None
    at_px: Point | None
    utc: datetime


class LabelCounts(BaseModel):
    """The labels in force by kind and verdict, and what they name."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    fields: dict[str, int]
    cells: dict[str, int]
    objects: dict[str, int]
    #: Frames the labels in force name.
    frames: int
    checked: int
    shown: int


@dataclass(frozen=True, slots=True)
class RunLabels:
    """A labels file read: its lines in the file's order, and what could not be read."""

    lines: tuple[LabelLine, ...]
    #: ``"line 12: ..."``: a line that cannot be read is a problem, not an end (L6).
    problems: tuple[str, ...]

    def labels(self) -> tuple[Label, ...]:
        """The items as they read now, in the order first judged, then the right cells of the checked frames.

        Of the judgements of one item, the last one that is not taken back (L3). An item
        that was added and then deleted, removed or withdrawn is no label. A proposed cell
        nobody touched is ``right`` on a checked frame and **unknown** on any other, where it
        is not given (L4).
        """
        proposals: dict[str, Proposal] = {}
        frames = self._frames()
        taken_back: dict[str, bool] = {}
        items: dict[
            tuple[str, ...],
            list[FieldJudgement | CellJudgement | ObjectJudgement],
        ] = {}
        for line in self.lines:
            if isinstance(line, Proposal):
                proposals.setdefault(line.id, line)
            elif isinstance(line, Undone):
                taken_back[line.of] = line.line == "undone"
            elif isinstance(line, FieldJudgement | CellJudgement):
                # A second choice of the fields reuses the names, so an item is named
                # within its proposal (L2).
                key = (line.line, line.proposal or "", line.item)
                items.setdefault(key, []).append(line)
            elif isinstance(line, ObjectJudgement):
                # A mark's name is never given twice in a document.
                items.setdefault((line.line, line.item), []).append(line)
        found: list[Label] = []
        for judged in items.values():
            in_force = [j for j in judged if not taken_back.get(j.id, False)]
            if not in_force:
                continue
            last = in_force[-1]
            added = any(j.verdict in _ADDS for j in in_force)
            if last.verdict == "withdrawn" or (added and last.verdict in _REMOVES):
                continue
            named = next((j.proposal for j in in_force if j.proposal), None)
            proposal = None if named is None else proposals.get(named)
            found.append(_label_of(last, proposal, frames))
        found.extend(self._right_cells(proposals, frames, items))
        return tuple(found)

    def checked_frames(self) -> tuple[LabelFrame, ...]:
        """The frames declared all right and not judged since (L4)."""
        frames = self._frames()
        return tuple(frames[key] for key in self._checked() if key in frames)

    def counts(self) -> LabelCounts:
        """The labels in force by verdict, the frames they name, the frames checked and the items shown."""
        labels = self.labels()
        by_kind: dict[str, Counter[str]] = {
            kind: Counter() for kind in ("field", "cell", "object")
        }
        for label in labels:
            by_kind[label.of][label.verdict] += 1
        return LabelCounts(
            fields=dict(by_kind["field"]),
            cells=dict(by_kind["cell"]),
            objects=dict(by_kind["object"]),
            frames=len(
                {
                    (label.frame.file, label.frame.digest)
                    for label in labels
                    if label.frame is not None
                }
            ),
            checked=len(self.checked_frames()),
            shown=len(
                {(s.proposal, s.item) for s in self.lines if isinstance(s, Shown)}
            ),
        )

    def _frames(self) -> dict[tuple[str, str | None], LabelFrame]:
        frames: dict[tuple[str, str | None], LabelFrame] = {}
        for line in self.lines:
            if isinstance(line, LabelFrame):
                frames.setdefault((line.file, line.digest), line)
        return frames

    def _checked(self) -> dict[tuple[str, str | None], Checked]:
        checked: dict[tuple[str, str | None], Checked] = {}
        for line in self.lines:
            if isinstance(line, Checked):
                checked[(line.file, line.digest)] = line
            elif isinstance(line, CellJudgement) and line.file is not None:
                # A correction made after *All right* takes the check back.
                checked.pop((line.file, line.digest), None)
        return checked

    def _right_cells(
        self,
        proposals: dict[str, Proposal],
        frames: dict[tuple[str, str | None], LabelFrame],
        touched: dict[tuple[str, ...], list[Any]],
    ) -> list[Label]:
        found: list[Label] = []
        for key, check in self._checked().items():
            proposal = proposals.get(check.proposal)
            if proposal is None or proposal.of != "cells":
                continue
            for item in proposal.items:
                if ("cell", check.proposal, item.item) in touched:
                    continue
                found.append(
                    Label(
                        of="cell",
                        well=item.well,
                        item=item.item,
                        verdict="right",
                        label=item.label,
                        proposed=item,
                        proposal=proposal,
                        frame=frames.get(key),
                        at_um=None,
                        at_px=None,
                        utc=check.utc,
                    )
                )
        return found


def _label_of(
    last: FieldJudgement | CellJudgement | ObjectJudgement,
    proposal: Proposal | None,
    frames: dict[tuple[str, str | None], LabelFrame],
) -> Label:
    proposed = (
        None
        if proposal is None
        else next((i for i in proposal.items if i.item == last.item), None)
    )
    label: str | None = None
    at_um: Point | None = None
    at_px: Point | None = None
    if isinstance(last, FieldJudgement):
        at_um = last.from_um if last.verdict == "deleted" else last.to_um
    elif isinstance(last, CellJudgement):
        label, at_px = last.label, last.at_px
    else:
        at_um = last.at_um
    return Label(
        of=last.line,
        well=last.well,
        item=last.item,
        verdict=last.verdict,
        label=label,
        proposed=proposed,
        proposal=proposal,
        frame=None if last.file is None else frames.get((last.file, last.digest)),
        at_um=at_um,
        at_px=at_px,
        utc=last.utc,
    )


def parse_labels(data: bytes) -> RunLabels:
    """The lines of a labels file's bytes; never raises: a line that cannot be read is a problem (L6)."""
    lines: list[LabelLine] = []
    problems: list[str] = []
    for number, raw in enumerate(data.split(b"\n"), start=1):
        if not raw.strip():
            continue
        try:
            lines.append(_parse_line(raw))
        except (ValueError, RecursionError) as exc:
            problems.append(f"line {number}: {_why(exc)}")
    return RunLabels(tuple(lines), tuple(problems))


def _parse_line(raw: bytes) -> LabelLine:
    value = json.loads(raw.decode("utf-8"))
    if not isinstance(value, dict):
        raise ValueError("it is not a JSON object")
    version = value.get("v")
    if type(version) is not int:
        raise ValueError("it has no version")
    if version > LABELS_VERSION:
        raise ValueError(
            f"written by a newer smc (labels version {version}, this one reads "
            f"{LABELS_VERSION}): upgrade smc to read it"
        )
    while version < LABELS_VERSION:
        upgrade = _UPGRADES.get(version)
        if upgrade is None:
            raise ValueError(f"labels version {version} cannot be upgraded")
        value, version = upgrade(value), version + 1
    kind = value.get("line")
    model = _LINES.get(kind) if isinstance(kind, str) else None
    if model is None:
        raise ValueError(f"an unknown line {kind!r}")
    return model.model_validate(value)  # type: ignore[return-value]


def _why(exc: BaseException) -> str:
    """Why a line could not be read, on one line, without the line's own values."""
    if isinstance(exc, ValidationError):
        first = exc.errors()[0]
        where = ".".join(str(part) for part in first["loc"])
        return f"{where or 'the line'}: {first['msg']}"
    return str(exc).splitlines()[0] if str(exc) else type(exc).__name__


def read_labels(path: Path) -> RunLabels:
    """The labels file at ``path``; no file, no line.

    Raises:
        OSError: The file is there and cannot be read.
    """
    try:
        data = retry_on_permission_error(path.read_bytes)
    except FileNotFoundError:
        return RunLabels((), ())
    return parse_labels(data)


def _once(line: LabelLine) -> tuple[str, ...] | None:
    """The key of a line that the file holds once (L8), or ``None`` for a line written every time."""
    if isinstance(line, Proposal):
        return ("proposal", line.id)
    if isinstance(line, LabelFrame):
        return ("frame", line.file, line.digest or "")
    if isinstance(line, Shown):
        return ("shown", line.proposal or "", line.item)
    return None


def _named(line: LabelLine, proposals: Mapping[str, str]) -> LabelLine:
    """``line`` with its object's proposal filled in, when it was built with none known.

    ``object_proposals`` answers from what could be read when the line was built, and a file
    that another program held then may open now.
    """
    if isinstance(line, ObjectJudgement | Shown) and line.proposal is None:
        found = proposals.get(line.item)
        if found is not None:
            return line.model_copy(update={"proposal": found})
    return line


def _text(line: LabelLine) -> str:
    # ASCII: pydantic's own dump leaves a non-ASCII character as it is.
    return json.dumps(
        line.model_dump(mode="json"), ensure_ascii=True, separators=(",", ":")
    )


class LabelBook:
    """The writer of one run document's labels (L8).

    It leaves out a ``proposal``, a ``frame`` and a ``shown`` that the file has already,
    which it reads once, at its first write, so that a page or a service that starts again on
    the same document goes on in the same file. The lines of one call go in one append. A
    proposal that a failed write left out goes with the next one, since later lines name it.
    It has its own lock, which ``stop()`` never takes (FM-70), and it takes no other.
    """

    def __init__(self, run_doc: Path) -> None:
        """A writer for ``run_doc``'s labels; nothing is read or written yet."""
        self._path = labels_path(run_doc)
        self._lock = threading.Lock()
        self._keys: set[tuple[str, ...]] | None = None
        self._objects: dict[str, str] = {}
        self._unsent: tuple[Proposal, ...] = ()

    def write(self, *lines: LabelLine) -> str:
        """Append ``lines`` that the file does not hold already; ``""``, or why not. Never raises ``OSError``."""
        with self._lock:
            lines = (*self._unsent, *lines)
            try:
                keys = self._read()
                proposals = dict(self._objects)
                for line in lines:
                    if isinstance(line, Proposal) and line.of == "objects":
                        proposals.update({item.item: line.id for item in line.items})
                fresh: list[LabelLine] = []
                new: set[tuple[str, ...]] = set()
                for line in lines:
                    line = _named(line, proposals)
                    key = _once(line)
                    if key is not None:
                        if key in keys or key in new:
                            continue
                        new.add(key)
                    fresh.append(line)
                append_lines(self._path, [_text(line) for line in fresh])
            except OSError as exc:
                self._unsent = tuple(
                    {p.id: p for p in lines if isinstance(p, Proposal)}.values()
                )
                # The text, never the error (FM-98).
                return exc.strerror or type(exc).__name__
            self._unsent = ()
            keys |= new
            for line in fresh:
                self._remember(line)
        return ""

    def object_proposals(self) -> dict[str, str]:
        """A proposed mark's name to the id of its proposal; a mark no proposal of the file names is not in it.

        Read from the file when nothing was written yet. A file that cannot be read gives
        what is known, and the next ``write`` says why.
        """
        with self._lock:
            with suppress(OSError):
                self._read()
            return dict(self._objects)

    def _read(self) -> set[tuple[str, ...]]:
        """The keys of the lines the file has, read once; the caller holds ``_lock``."""
        if self._keys is None:
            found = read_labels(self._path)
            keys: set[tuple[str, ...]] = set()
            for line in found.lines:
                key = _once(line)
                if key is not None:
                    keys.add(key)
                self._remember(line)
            self._keys = keys
        return self._keys

    def _remember(self, line: LabelLine) -> None:
        if isinstance(line, Proposal) and line.of == "objects":
            for item in line.items:
                self._objects[item.item] = line.id
