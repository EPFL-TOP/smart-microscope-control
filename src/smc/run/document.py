"""The run document: one JSON file per experiment, written stage by stage (m3 §1.7).

Plate registration, plate finding, calibration and the scan are separate
commands run hours apart, and each one's result is the next one's input. The
document is where they meet, so it is held to the standard of a lab notebook:

* **It is never half-written.** Every write goes through a temporary file and
  ``os.replace`` (FM-38), and a replace that Windows refuses for a moment
  (antivirus, an indexer: FM-24) is retried before it is given up.
* **It is never overwritten when it cannot be read.** It may be the only record
  of an experiment; a corrupt, newer or hand-edited file is refused with its
  reason and left as it is, and ``extra="forbid"`` means a field this smc does
  not know is refused rather than loaded and rewritten without it (FM-107).
* **It says what is stale.** A stage records which attempt of which stage it
  read; once an upstream stage is run again, its readers are stale, and
  ``unusable`` says so before a downstream stage runs on an input that no
  longer matches (FM-106: a ``running``, ``stopped`` or ``failed`` record is
  never mistaken for a ``done`` one).
* **It is plain ASCII JSON.** A lone surrogate from an adapter (FM-05) and a
  ``µ`` are escaped, so no console or code page can mangle the file, and a
  byte-order mark from Notepad is accepted (FM-80).

Nothing here imports ``smc.plugins`` or ``smc.hardware``: plugins depend on the
document, not the reverse.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    SerializationInfo,
    SerializerFunctionWrapHandler,
    ValidationError,
    model_serializer,
    model_validator,
)

from smc.run.files import AtomicWriteError, retry_on_permission_error, write_atomically

__all__ = [
    "RECIPE_TEXT_CHARS",
    "RECIPE_TEXT_TAIL_CHARS",
    "SCHEMA_VERSION",
    "AskText",
    "CellChange",
    "CellLabel",
    "CellsCheck",
    "CheckedCell",
    "FieldEdit",
    "FieldEdits",
    "Mark",
    "MosaicField",
    "ReadRecord",
    "RecipeEvent",
    "RecipeTimeline",
    "RunDocument",
    "RunDocumentError",
    "StageRecord",
    "StageStatus",
    "WellMosaicRecord",
    "append_recipe_event",
    "mark_number",
    "well_sort_key",
    "write_cells_check",
    "write_field_edits",
    "write_marks",
    "write_mosaic",
    "write_stage",
]

#: A recipe event's ``text`` is cut to this many characters by the writer, never refused
#: (m5 §28.3): an ask is under 200 and a plugin's outcome may quote a path, which a run
#: document carries to the lab's share and a collaborator's laptop.
RECIPE_TEXT_CHARS = 600

#: What a cut text keeps of its end (m5 §28.11 D25, #822): the layer's own text ends with
#: its advice (``press STOP and check the stand, then press Resume``, 95 characters at
#: most) after a cause of about 100, and the page cannot put it first.
RECIPE_TEXT_TAIL_CHARS = 200

#: Between the head and the tail of a cut text; blanks on both sides so that the head's
#: last word and the tail's first never join into one token.
_CUT_MARK = " … "

#: Every change of the document's fields bumps this, and ``load`` migrates an
#: older version in code: an unknown field is refused (FM-107), so an older smc
#: cannot be left to drop what a newer one wrote.
SCHEMA_VERSION = 1


class StageStatus(str, Enum):
    """How the last attempt of a stage ended; only ``done`` is a result to read."""

    running = "running"
    done = "done"
    stopped = "stopped"
    failed = "failed"


class ReadRecord(BaseModel):
    """Which attempt of which stage a stage read a slot from."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    plugin: str
    attempt: str


class StageRecord(BaseModel):
    """The record of one plugin's last attempt, keyed by the plugin's name."""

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
    #: The name of the preset the run was given (m5 §10.4); ``params`` stay the
    #: values the run used, whatever was edited after the preset was loaded.
    preset: str | None = None
    #: True when the stage ran on ``Microscope.offline``: on a run folder copied
    #: off the stand, with no stand open (algorithms §4.3). Nothing reads it yet;
    #: it says where the result was made.
    offline: bool = False

    @model_serializer(mode="wrap")
    def _leave_out_what_is_not_set(
        self, handler: SerializerFunctionWrapHandler, info: SerializationInfo
    ) -> dict[str, Any]:
        # A record that names no preset and ran on a stand is written exactly as
        # before those fields existed, so an older smc still reads the document:
        # its model refuses a key it does not know (FM-107), and SCHEMA_VERSION
        # stays 1. Each key is left out on its own.
        data: dict[str, Any] = handler(self)
        if self.preset is None:
            data.pop("preset", None)
        if not self.offline:
            data.pop("offline", None)
        return data


#: The kinds of a recipe event (m5 §28.3): a step or an action began or ended, the
#: operator was asked to act, the operator answered by pressing *Run the recipe*.
RecipeEventKind = Literal["started", "ended", "asked", "answered"]

#: How a step or an action of a recipe ended, set on an ``ended`` event only.
RecipeEnd = Literal["done", "failed", "stopped", "refused"]


class AskText(BaseModel):
    """A question to the operator, in the parts the screen draws (m5 §30.15 D100).

    The question used to reach the screen as one sentence among the status lines, with
    three things in it (what smc found, why, what to do), so the operator had to read it
    to find the step. The recipe writes the parts once, the view draws each in its own
    place (the headline, the numbered steps, the closing press, the why), and the
    one-line ``sentence()`` is derived from them for every reader that wants a line: the
    strip, the bench's recipe line and a timeline read by another smc. Every part is one
    line so that the card never has to guess where a step ends (FM-139: it is drawn as
    text, never as HTML).
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    headline: str
    steps: tuple[str, ...] = ()
    why: str = ""

    @model_validator(mode="after")
    def _every_part_is_one_line(self) -> AskText:
        if not self.headline.strip():
            raise ValueError("a question has a headline: it is empty")
        for part in (self.headline, *self.steps, self.why):
            if "\n" in part or "\r" in part:
                raise ValueError(f"every part of a question is one line: {part!r}")
        if any(not step.strip() for step in self.steps):
            raise ValueError("a step of a question is never empty")
        return self

    def sentence(self) -> str:
        """The question as one line: ``headline: step; step. why`` (the old ask text's shape)."""
        said = self.headline
        if self.steps:
            said += ": " + "; ".join(self.steps)
        said += "."
        if self.why:
            said += " " + self.why
        return said


class RecipeEvent(BaseModel):
    """One stamp of a recipe's timeline (m5 §28.3, ADR-0012 *The time budget*).

    A hardware session reports the minutes of each step and the count of the
    operator's actions from these stamps, so each is made when it happened: the
    worker stamps a start and an end, and an ``answered`` carries the time of the
    operator's click, not the time the worker wrote it. ``action`` is ``None`` for
    the step itself. A naive ``utc`` is refused (FM-125): a stamp with no zone would
    be read as the PC's local time by one reader and as UTC by another.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    utc: AwareDatetime
    kind: RecipeEventKind
    step: str = Field(min_length=1)
    action: str | None = None
    how: RecipeEnd | None = None
    #: The ask, or the end's outcome: one line, cut by the writer to ``RECIPE_TEXT_CHARS``,
    #: keeping both ends of a longer one (m5 §28.11).
    text: str = ""
    #: What the operator chose when this ``answered`` event was stamped (m5 §30.10 D33): the
    #: plate's registered key and the wells clicked on it. A restart reads them back, for
    #: the run document holds neither before ``scan-plan`` ran. On an ``answered`` event only
    #: and left out of the file when empty, so every other event, and every document
    #: written before the fields, is written exactly as before.
    plate: str | None = None
    wells: tuple[str, ...] = ()
    #: The question's parts on an ``asked`` event (m5 §30.15 D100), ``text`` keeping their
    #: sentence. ``None`` for a question that has no parts (an older document, a recipe
    #: that never wrote any): the view then draws ``text`` as the headline. On an ``asked``
    #: event only and left out of the file when ``None``, as ``plate`` and ``wells`` are.
    ask: AskText | None = None

    @model_validator(mode="after")
    def _how_on_an_end_only(self) -> RecipeEvent:
        # An end with no "how" could not be told done from failed, and a "how" on a
        # start would be read as an end by a reader that looks at "how" alone.
        if self.kind == "ended" and self.how is None:
            raise ValueError("an ended event says how it ended (done, failed, ...)")
        if self.kind != "ended" and self.how is not None:
            raise ValueError(f"a {self.kind} event has no how; only an ended one does")
        return self

    @model_validator(mode="after")
    def _a_choice_is_an_answers(self) -> RecipeEvent:
        # A reader takes the latest event that holds a plate as the operator's choice: a
        # start's or an ask's would be read as one. Wells name wells of a plate, so they
        # cannot stand without it.
        if self.kind != "answered" and (self.plate is not None or self.wells):
            raise ValueError(
                f"a {self.kind} event holds no plate or wells; only an answered one does"
            )
        if self.wells and self.plate is None:
            raise ValueError("wells need a plate: the plate says what their names mean")
        return self

    @model_validator(mode="after")
    def _parts_are_a_questions(self) -> RecipeEvent:
        # A reader takes the last asked event's parts as the question on the screen: an
        # end's or an answer's would be drawn as one.
        if self.kind != "asked" and self.ask is not None:
            raise ValueError(
                f"a {self.kind} event holds no question's parts; only an asked one does"
            )
        return self

    @model_serializer(mode="wrap")
    def _leave_out_what_is_not_set(
        self, handler: SerializerFunctionWrapHandler, info: SerializationInfo
    ) -> dict[str, Any]:
        # An event with no choice and no parts is written exactly as before the fields
        # existed, and SCHEMA_VERSION stays 1 (m5 §28.2 D10): an older smc refuses a
        # timeline that holds them (extra="forbid", FM-107), as it refuses any timeline.
        # Each key on its own.
        data: dict[str, Any] = handler(self)
        if self.plate is None:
            data.pop("plate", None)
        if not self.wells:
            data.pop("wells", None)
        if self.ask is None:
            data.pop("ask", None)
        return data


class RecipeTimeline(BaseModel):
    """The timeline of one recipe run into this document: its name, its version and its events in order."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    recipe: str = Field(min_length=1)
    version: int = Field(ge=1)
    events: tuple[RecipeEvent, ...] = ()


class MosaicField(BaseModel):
    """One frame of a well's mosaic, in the order it was placed (m5 §30.11 D44).

    ``file`` is the frame's TIFF relative to the run folder, POSIX, ``""`` when the scan did
    not say: a reader that opens a frame by a click cannot open one without.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    name: str
    x_um: float
    y_um: float
    file: str


class WellMosaicRecord(BaseModel):
    """What a reader needs to use one well's mosaic PNG: where it is and how pixels map to the plate (m5 §30.11 D44).

    The picture is the canvas of ``smc.data.draw`` unflipped, +X to the right and +Y up: pixel
    ``(c, r)`` is centred at ``(x_min_um + (c + 0.5) * um_per_px, y_max_um - (r + 0.5) *
    um_per_px)`` in stage micrometres. ``fields`` are the frames placed, in order (a later one
    covers an earlier), and ``missing`` the plan's fields of the well that are not on it.
    ``allow_inf_nan=False``: ``model_dump(mode="json")`` writes a non-finite float as ``null``,
    which the document then refuses to load, so a bad number is refused here, before it is
    written.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    well: str
    objective: str | None
    #: ``scan/<token>/mosaic/<well>.png``, relative to the run folder, POSIX.
    file: str
    x_min_um: float
    y_max_um: float
    um_per_px: float = Field(gt=0)
    width_px: int = Field(ge=1)
    height_px: int = Field(ge=1)
    reduction: int = Field(ge=1)
    #: The camera's matrix and the frame's (height, width), which place a field's footprint.
    matrix_um_per_px: tuple[tuple[float, float], tuple[float, float]]
    image_shape_px: tuple[int, int]
    fields: tuple[MosaicField, ...]
    missing: tuple[str, ...]
    made_utc: AwareDatetime


class Mark(BaseModel):
    """An object the operator marked on a well's mosaic (timelapse §3.1, D23, D24).

    ``name`` is ``<well>_<n>``, ``n`` from 1 and never given twice in one document
    (``RunDocument.marks_given``): it names the time-lapse's folders, so a name that once
    designated a place never designates another. ``z_um`` is the Z read back with the map's
    field the mark lies in, ``field`` that field's name: the stage owns Z in the
    time-lapse's skeleton (D4), so the map's focus is the mark's.

    ``ticked`` says the time-lapse images it (§4.4 D48): a mark placed by a click is
    ticked, a proposed one (``proposed``) waits for the operator's tick. A document
    written by version 2 holds neither key and reads with the defaults, so its marks stay
    the time-lapse's positions; an older smc refuses a document that holds them (FM-107).
    """

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    name: str
    well: str = Field(min_length=1)
    x_um: float
    y_um: float
    z_um: float
    field: str
    ticked: bool = True
    proposed: bool = False

    @model_validator(mode="after")
    def _the_name_is_the_wells_and_a_number(self) -> Mark:
        # The writer reads the number back from the name to keep marks_given; a name that is
        # not "<well>_<n>" would be a number it cannot read, so it is refused here.
        mark_number(self)
        return self


def mark_number(mark: Mark) -> int:
    """The ``n`` of a mark's name ``<well>_<n>``.

    Raises:
        ValueError: The name is not its well's followed by ``_`` and a number from 1.
    """
    prefix = f"{mark.well}_"
    digits = mark.name[len(prefix) :] if mark.name.startswith(prefix) else ""
    if not (digits.isascii() and digits.isdigit()) or int(digits) < 1:
        raise ValueError(
            f"a mark's name is its well and a number from 1 ({mark.well}_1), "
            f"got {mark.name!r}"
        )
    return int(digits)


#: The kinds of a hand edit of the fields (m5 §36.2 D2).
FieldEditKind = Literal["delete", "move", "add"]


class FieldEdit(BaseModel):
    """One hand edit of the 40x fields the selector proposed (m5 §36.2 D2).

    Every point is in **the stops' frame**, the 10x scan's stage frame in which the
    selector placed the fields: the list adds the shift to them once, at the export
    (FM-207). A ``delete`` keeps where the field was (``from_um``), a ``move`` both ends,
    an ``add`` where it is and the field it follows (``after``, ``None`` for the end of
    the list), so the difference between the proposal and the list can be read later.
    A shape the kind does not have is refused: a reader that sees ``to_um`` on a delete
    could not tell which point the field is at.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    kind: FieldEditKind
    name: str = Field(min_length=1)
    well: str = Field(min_length=1)
    utc: AwareDatetime
    from_um: tuple[float, float] | None = None
    to_um: tuple[float, float] | None = None
    after: str | None = None

    @model_validator(mode="after")
    def _the_shape_of_its_kind(self) -> FieldEdit:
        wants = {
            "delete": (True, False),
            "move": (True, True),
            "add": (False, True),
        }[self.kind]
        has = (self.from_um is not None, self.to_um is not None)
        if has != wants:
            raise ValueError(
                f"a {self.kind} edit has "
                f"{'a' if wants[0] else 'no'} from_um and {'a' if wants[1] else 'no'} "
                f"to_um, got from_um={self.from_um!r}, to_um={self.to_um!r}"
            )
        if self.after is not None and self.kind != "add":
            raise ValueError(
                f"only an add edit names the field it follows, not a {self.kind}"
            )
        return self


class FieldEdits(BaseModel):
    """The user's edits of one proposal of the fields, kept apart from it (m5 §36.2 D2).

    ``proposal`` names the ``route`` record the edits were made on, so that edits of
    another choice of the fields are never applied to this one (``fields-edit`` refuses
    them). ``done`` holds the edits in the order made, ``undone`` the ones undone, the
    next to redo last. ``added_given`` is the largest number given to an added field
    per well: an undone add leaves its number taken, so a name never designates two
    places in one document.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    proposal: ReadRecord
    done: tuple[FieldEdit, ...] = ()
    undone: tuple[FieldEdit, ...] = ()
    added_given: dict[str, int] = {}


class CheckedCell(BaseModel):
    """One cell the model proposed on a judged frame (m5 §41 D6).

    ``box_px`` is ``(row0, col0, row1, col1)`` in the frame's pixels, as ``Cell.box_px``,
    and as the detector gave it: the user's judgement is over this box, never a moved one.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    box_px: tuple[float, float, float, float]
    label: str = Field(min_length=1)
    score: float


class CellChange(BaseModel):
    """One click of the user on a judged frame, in the order made (m5 §41 D4, D6).

    ``cell`` is an index: ``0..`` the proposed cells in the order proposed, then the added
    ones in the order added, never given twice. ``to`` is a class of the model, or ``None``:
    *not a cell* for a proposed one, taken away for an added one. ``at_px`` ``(row, col)``
    is set by the change that adds a cell and by no other: the user gave a point, not a box.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    cell: int = Field(ge=0)
    to: str | None
    at_px: tuple[float, float] | None = None
    utc: AwareDatetime


class CellLabel(BaseModel):
    """A cell of a judged frame as it reads now (``CellsCheck.labels``).

    ``box_px`` is ``None`` for an added cell (a point); ``at_px`` ``(row, col)`` is the box's
    middle, or that point. ``by_user`` is true once the user changed or added it.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    cell: int = Field(ge=0)
    label: str | None
    by_user: bool
    box_px: tuple[float, float, float, float] | None
    at_px: tuple[float, float]


class CellsCheck(BaseModel):
    """What the model proposed on one frame of a 40x field and what the user said of it (m5 §41 D6).

    Written at the first change or *All right* and at each one after; a proposal nobody
    touched is not written, since it is no judgement. ``frame`` is the file that holds the
    frame's pixels, relative to the run folder, and is the check's key: a label without its
    pixels trains nothing, and the editor's frames are not kept otherwise.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    field: str = Field(min_length=1)
    well: str = Field(min_length=1)
    proposal: ReadRecord
    taken_utc: AwareDatetime
    stage_um: tuple[float, float]
    #: 0: unknown.
    pixel_size_um: float = Field(ge=0.0)
    image_shape_px: tuple[int, int]
    channel: str | None
    frame: str = Field(min_length=1)
    frame_sha256: str = Field(min_length=1)
    model: str
    identity: str
    runs_on: str
    device: str
    score_threshold: float
    max_overlap: float
    seconds: float = Field(ge=0.0)
    classes: tuple[str, ...]
    proposed: tuple[CheckedCell, ...]
    changes: tuple[CellChange, ...] = ()
    accepted_utc: AwareDatetime | None = None

    @model_validator(mode="after")
    def _the_shape_of_a_check(self) -> CellsCheck:
        if min(self.image_shape_px) < 1:
            raise ValueError(f"a frame's shape is positive, got {self.image_shape_px}")
        known = set(self.classes)
        for cell in self.proposed:
            if cell.label not in known:
                raise ValueError(
                    f"{cell.label!r} is not one of the model's classes {self.classes}"
                )
        count = len(self.proposed)
        gone: set[int] = set()
        for change in self.changes:
            if change.to is not None and change.to not in known:
                raise ValueError(
                    f"{change.to!r} is not one of the model's classes {self.classes}"
                )
            if change.cell < count:
                if change.at_px is not None:
                    raise ValueError(
                        f"only the change that adds a cell has a point, not one of cell "
                        f"{change.cell}"
                    )
                if change.cell in gone:
                    raise ValueError(
                        f"cell {change.cell} was taken away and is never changed again"
                    )
            elif change.cell == count:
                if change.at_px is None or change.to is None:
                    raise ValueError(
                        f"the change that adds cell {change.cell} has a point and a class"
                    )
                count += 1
            else:
                raise ValueError(
                    f"cell {change.cell} is out of turn: the next cell added is {count}"
                )
            if change.to is None and change.cell >= len(self.proposed):
                gone.add(change.cell)
        return self

    def labels(self) -> tuple[CellLabel, ...]:
        """The cells as they read now, in the order of their index; an added cell taken away is left out."""
        now: dict[int, str | None] = {i: c.label for i, c in enumerate(self.proposed)}
        touched: set[int] = set()
        points: dict[int, tuple[float, float]] = {}
        for change in self.changes:
            if change.at_px is not None:
                points[change.cell] = change.at_px
            now[change.cell] = change.to
            touched.add(change.cell)
        labels: list[CellLabel] = []
        for index in sorted(now):
            label = now[index]
            if index < len(self.proposed):
                row0, col0, row1, col1 = self.proposed[index].box_px
                labels.append(
                    CellLabel(
                        cell=index,
                        label=label,
                        by_user=index in touched,
                        box_px=self.proposed[index].box_px,
                        at_px=((row0 + row1) / 2.0, (col0 + col1) / 2.0),
                    )
                )
            elif label is not None:
                labels.append(
                    CellLabel(
                        cell=index,
                        label=label,
                        by_user=True,
                        box_px=None,
                        at_px=points[index],
                    )
                )
        return tuple(labels)


def well_sort_key(well: str) -> tuple[int, str, int, str]:
    """A well's place in the plate's order: the row's letters, then the column's number.

    Public so that the page lists the wells of the marks' select in the order its sheet and its
    Next and Previous follow (timelapse §4.6 D70).
    """
    # A longer row name, AA, comes after Z; the column is an integer, so A2 comes before A10; a
    # name that is not letters and digits keeps a stable place at the end rather than raising in
    # a sort.
    letters = well.rstrip("0123456789")
    digits = well[len(letters) :]
    if (
        letters.isalpha()
        and letters.isascii()
        and digits.isascii()
        and digits.isdigit()
    ):
        return (len(letters), letters.upper(), int(digits), well)
    return (1 << 30, well, 0, well)


def ordered_marks(marks: Sequence[Mark]) -> tuple[Mark, ...]:
    """The marks in the order the time-lapse images them (timelapse §4.4 D51).

    By well in the plate's order (the row's letters, then the column's number as an integer:
    ``A2`` before ``A10`` before ``B1``), in a well by the mark's number. One function that the
    recipe and the page both import, so that the sheet's order, Next and Previous, and the
    time-lapse's positions cannot part.
    """
    return tuple(
        sorted(marks, key=lambda mark: (well_sort_key(mark.well), mark_number(mark)))
    )


class RunDocumentError(Exception):
    """The run document could not be read or written; ``reason`` says what to do.

    Not a ``HardwareError``: nothing is wrong with the stand. ``kept`` is the
    temporary file that holds the whole new text when only the final rename
    failed, and ``record`` the stage record that could not be written, so a
    caller can still show its result (FM-34).
    """

    def __init__(
        self,
        path: Path,
        reason: str,
        kept: Path | None = None,
        record: StageRecord | None = None,
    ) -> None:
        self.path = path
        self.reason = reason
        self.kept = kept
        self.record = record
        super().__init__(f"{path}: {reason}")

    def __reduce__(self) -> tuple[Any, ...]:
        # Rebuilt from the arguments, not the message, so the error survives a
        # worker process (pickle), as the errors of smc.hardware do.
        return (type(self), (self.path, self.reason, self.kept, self.record))


class RunDocument(BaseModel):
    """The whole document: a schema version, its creation time and one record per plugin."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: int = SCHEMA_VERSION
    created_utc: AwareDatetime
    stages: dict[str, StageRecord] = {}
    #: The timeline of the recipe run into this document (m5 §28.3), written only by
    #: ``append_recipe_event``; ``None`` for a document no recipe ran into.
    recipe: RecipeTimeline | None = None
    #: The mosaic of each well the recipe's map scan drew (m5 §30.11 D44), one record a well,
    #: written only by ``write_mosaic``; empty for a document no map scan drew into.
    mosaics: tuple[WellMosaicRecord, ...] = ()
    #: The objects the operator marked (timelapse §3.1), in the order they were placed,
    #: written only by ``write_marks``.
    marks: tuple[Mark, ...] = ()
    #: The largest number each well's marks were ever given (D23), so that a removed mark's
    #: name is never given again: ``write_marks`` keeps it.
    marks_given: dict[str, int] = {}
    #: The user's edits of the 40x fields the selector proposed (m5 §36.2 D2), written only
    #: by ``write_field_edits``; ``None`` for a document whose fields were never edited.
    field_edits: FieldEdits | None = None
    #: The ``well-objects`` attempt whose objects were written as marks (§4.4 D47), written
    #: only by ``write_proposed_marks``; ``None`` until a proposal was adopted.
    marks_proposed_from: str | None = None
    #: The user's judgements of the cells the model proposed on 40x frames (m5 §41 D6), one
    #: a frame, written only by ``write_cells_check``; empty when nothing was judged.
    cells_checks: tuple[CellsCheck, ...] = ()

    @model_serializer(mode="wrap")
    def _leave_out_what_is_not_set(
        self, handler: SerializerFunctionWrapHandler, info: SerializationInfo
    ) -> dict[str, Any]:
        # A document no recipe ran into and no mosaic was drawn for is written exactly as
        # before the fields existed, so that an older smc still reads it and SCHEMA_VERSION
        # stays 1 (m5 §28.2 D10, ``StageRecord.preset``'s rule). An older smc refuses one
        # that holds a timeline, a mosaic or a mark (FM-107), which is what the version is
        # for. Each key is left out on its own.
        data: dict[str, Any] = handler(self)
        if self.recipe is None:
            data.pop("recipe", None)
        if not self.mosaics:
            data.pop("mosaics", None)
        if not self.marks:
            data.pop("marks", None)
        if not self.marks_given:
            data.pop("marks_given", None)
        if self.field_edits is None:
            data.pop("field_edits", None)
        if self.marks_proposed_from is None:
            data.pop("marks_proposed_from", None)
        if not self.cells_checks:
            data.pop("cells_checks", None)
        return data

    @classmethod
    def new(cls) -> RunDocument:
        """An empty document; nothing is written until a stage is."""
        return cls(created_utc=datetime.now(timezone.utc))

    @classmethod
    def load(cls, path: Path) -> RunDocument:
        """Read ``path``; never a partial document.

        Raises:
            RunDocumentError: The file is missing, a folder, unreadable, not
                UTF-8, not JSON, not an object, of a schema this smc does not
                read, or does not validate. The file is left as it is.
        """
        loaded = cls._read(path, missing_ok=False)
        assert loaded is not None  # missing_ok=False raises instead
        return loaded

    @classmethod
    def load_or_new(cls, path: Path) -> RunDocument:
        """``load``, except that a missing file gives a new document.

        Only a missing file: an unreadable one raises, because the document
        may be the only record of an experiment and the next write would
        replace it. The file is created by the first ``write_stage``, never
        here.
        """
        loaded = cls._read(path, missing_ok=True)
        return loaded if loaded is not None else cls.new()

    @classmethod
    def _read(cls, path: Path, *, missing_ok: bool) -> RunDocument | None:
        try:
            if path.is_dir():
                raise RunDocumentError(
                    path, "is a folder, not a run document; name a file"
                )
            # Retried like the replace: the file was replaced a moment ago, and
            # antivirus or a sync client may hold it for a few milliseconds (FM-24).
            data = retry_on_permission_error(path.read_bytes)
        except FileNotFoundError:
            if missing_ok:
                return None
            raise RunDocumentError(path, "does not exist") from None
        except PermissionError as exc:
            raise RunDocumentError(
                path,
                f"could not be read ({exc.strerror or exc}); close any program that "
                f"holds {path.name} open and check that you may read it, then run "
                f"the stage again",
            ) from exc
        except OSError as exc:
            raise RunDocumentError(
                path, f"could not be read ({exc.strerror or exc})"
            ) from exc
        return cls._parse(path, data)

    @classmethod
    def _parse(cls, path: Path, data: bytes) -> RunDocument:
        try:
            # utf-8-sig: a byte-order mark from Notepad is accepted (FM-80).
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise RunDocumentError(
                path,
                f"is not UTF-8 text ({exc.reason} at byte {exc.start}); save it as "
                f"UTF-8, not ANSI or UTF-16, or restore it from a copy",
            ) from None
        try:
            raw = json.loads(text, parse_constant=_refuse_constant)
        except json.JSONDecodeError as exc:
            raise RunDocumentError(
                path,
                f"is not valid JSON: {exc.msg} (line {exc.lineno}, column "
                f"{exc.colno}); it was left as it is, restore it from a copy",
            ) from None
        except _NonFiniteError as exc:
            # smc writes with allow_nan=False, so a file with one was not
            # written by smc; rewriting it would raise in the middle of a run.
            raise RunDocumentError(
                path, f"contains {exc}, which JSON does not allow"
            ) from None
        if not isinstance(raw, dict):
            raise RunDocumentError(
                path, f"holds a JSON {_json_kind(raw)}, not an object"
            )
        _check_schema_version(path, raw)
        try:
            return cls.model_validate(raw)
        except ValidationError as exc:
            problems = [
                f"{'.'.join(str(part) for part in error['loc']) or 'document'}: "
                f"{error['msg']}"
                for error in exc.errors()
            ]
        more = f" (and {len(problems) - 1} more)" if len(problems) > 1 else ""
        raise RunDocumentError(
            path,
            f"{problems[0]}{more}. It was left as it is: upgrade smc if a newer "
            f"one wrote it, or restore it from a copy",
        )

    def provider(
        self, slot: str, *, excluding: str | None = None
    ) -> StageRecord | None:
        """The record that fills ``slot``: the latest start, whatever its status.

        The latest attempt decides even when it did not finish: a re-run of
        plate registration that failed leaves no usable plate, rather than the
        older one silently. A tie on the start time goes to the later plugin
        name, so the choice never depends on the order of the file.

        ``excluding`` names a plugin whose record is left out: a plugin that
        reads the slot it provides (``plate-orientation``) reads the latest
        *other* provider, never its own previous output (m3 §24 D8). For a
        plugin that does not provide ``slot`` it changes nothing.
        """
        filling = [
            r
            for r in self.stages.values()
            if r.provides == slot and r.plugin != excluding
        ]
        if not filling:
            return None
        return max(filling, key=lambda r: (r.started_utc, r.plugin))

    def is_stale(self, plugin: str) -> bool:
        """Whether ``plugin`` read an input that has been produced again since.

        True when, for a slot it read, the provider is gone, is another plugin
        or attempt than the one it read, or is itself stale; or when it read
        an optional slot as absent that now has a ``done`` provider. A record
        that read nothing is never stale.

        Each read is judged against the provider *other than* ``plugin`` (m3
        §24 D8): a record that reads the slot it provides is its own latest
        provider, and compared with itself it would be stale forever.
        """
        return self._stale(plugin, frozenset())

    def _stale(self, plugin: str, visited: frozenset[str]) -> bool:
        record = self.stages.get(plugin)
        if record is None or plugin in visited:
            return False
        visited = visited | {plugin}
        for slot, read in record.reads.items():
            current = self.provider(slot, excluding=plugin)
            if read is None:
                if current is not None and current.status is StageStatus.done:
                    return True
                continue
            if current is None:
                return True
            if (current.plugin, current.attempt) != (read.plugin, read.attempt):
                return True
            if self._stale(current.plugin, visited):
                return True
        return False

    def unusable(
        self,
        slot: str,
        *,
        profile: str,
        dry_run: bool,
        reader: str | None = None,
    ) -> str | None:
        """Why ``slot`` cannot be read by a run on ``profile``, with the fix; ``None`` if it can.

        The first row that applies wins: no provider, a provider that did not
        end ``done``, a stale provider, a provider run on another profile, a
        provider that was a dry run when this run is not. A dry run may read
        a real result.

        ``reader`` is the plugin about to read: its own record is left out of
        the providers (m3 §24 D8). ``None`` judges the latest provider of all,
        which is what every consumer of the slot reads.
        """
        provider = self.provider(slot, excluding=reader)
        if provider is None:
            return (
                f"the run document has no {slot}; smc run --list shows which plugin "
                f"provides it"
            )
        name = provider.plugin
        if provider.status is StageStatus.running:
            return (
                f"the last run of {name} is still running or was interrupted; run "
                f"it again"
            )
        if provider.status is not StageStatus.done:
            return f"the last run of {name} ended {provider.status.value}; run it again"
        if self.is_stale(name):
            return f"{name} read its inputs from an earlier run; run it again"
        if provider.profile != profile:
            return (
                f"{name} was run on {provider.profile}, this is {profile}; run "
                f"{name} again on this profile"
            )
        if provider.dry_run and not dry_run:
            return f"{name} was a dry run; run it without --dry-run"
        return None


def write_stage(path: Path, record: StageRecord) -> RunDocument:
    """Put ``record`` into the document at ``path`` and replace the file atomically.

    The file is read fresh each time (``load_or_new``) and never written from a
    copy held in memory, so the stages another writer added meanwhile
    survive. Two writes at the same instant can still lose one record: one
    writer per document is assumed and not locked (m3 §1.13). The bytes are
    ASCII, so a lone surrogate (FM-05) and ``µ`` are escaped.

    Returns:
        The document that was written.

    Raises:
        RunDocumentError: The document cannot be read (it is left as it is,
            and never replaced) or the file cannot be written. ``record`` of
            the error is the record that was not written.
    """
    try:
        current = RunDocument.load_or_new(path)
        stages = {**current.stages, record.plugin: record}
        # A copy, not a rebuild: the recipe's timeline, and any other top-level
        # field, travels with the stages (m5 §28.1).
        written = current.model_copy(update={"stages": stages})
        _write_document(path, written)
    except RunDocumentError as exc:
        raise RunDocumentError(exc.path, exc.reason, exc.kept, record) from exc
    return written


def write_mosaic(path: Path, record: WellMosaicRecord) -> RunDocument:
    """Put ``record`` into the document's ``mosaics``, replacing the same well's, and replace the file atomically (m5 §30.11 D42).

    Read fresh and written as ``write_stage`` writes (FM-38), so the stages and the timeline
    another writer added meanwhile survive: the mosaic is made after the scan returned, while
    the recipe goes on stamping its timeline. A well drawn again (a resumed scan) replaces its
    record in place, so the order of the wells is the order they were first drawn in.

    Returns:
        The document that was written.

    Raises:
        RunDocumentError: The document cannot be read (it is left as it is, and never
            replaced) or the file cannot be written.
    """
    current = RunDocument.load_or_new(path)
    kept = tuple(record if old.well == record.well else old for old in current.mosaics)
    mosaics = (
        kept
        if any(old.well == record.well for old in current.mosaics)
        else (*current.mosaics, record)
    )
    written = current.model_copy(update={"mosaics": mosaics})
    _write_document(path, written)
    return written


def write_marks(path: Path, marks: Sequence[Mark]) -> RunDocument:
    """Make ``marks`` the document's marks and replace the file atomically (timelapse §3.1, D23).

    Read fresh and written as ``write_stage`` writes (FM-38, FM-115), so the stages and the
    timeline another writer added meanwhile survive. ``marks_given`` keeps, for each well, the
    largest number any of its marks was ever given, the ones written before included: a mark
    removed here leaves its number taken, so its name never designates another place.

    Returns:
        The document that was written.

    Raises:
        RunDocumentError: The document cannot be read (it is left as it is, and never
            replaced), two marks share a name, or the file cannot be written.
    """
    return _write_marks(path, marks, proposed_from=None)


def write_proposed_marks(
    path: Path, marks: Sequence[Mark], attempt: str
) -> RunDocument:
    """``write_marks``, and name the ``well-objects`` attempt the marks were proposed from.

    The session's write of a proposal (timelapse §4.4 D47): the marks and
    ``marks_proposed_from`` go into one atomic write, so the recipe's step cannot see the
    attempt without the marks that came from it. ``write_marks`` keeps the value it reads.

    Raises:
        RunDocumentError: As ``write_marks``.
    """
    return _write_marks(path, marks, proposed_from=attempt)


def _write_marks(
    path: Path, marks: Sequence[Mark], *, proposed_from: str | None
) -> RunDocument:
    current = RunDocument.load_or_new(path)
    names = [mark.name for mark in marks]
    twice = sorted({name for name in names if names.count(name) > 1})
    if twice:
        raise RunDocumentError(
            path, f"two marks are named {', '.join(twice)}; a name designates one place"
        )
    given = dict(current.marks_given)
    for mark in marks:
        given[mark.well] = max(given.get(mark.well, 0), mark_number(mark))
    update: dict[str, Any] = {"marks": tuple(marks), "marks_given": given}
    if proposed_from is not None:
        update["marks_proposed_from"] = proposed_from
    written = current.model_copy(update=update)
    _write_document(path, written)
    return written


def write_field_edits(path: Path, edits: FieldEdits | None) -> RunDocument:
    """Make ``edits`` the document's field edits and replace the file atomically (m5 §36.2 D2).

    Read fresh and written as ``write_marks`` writes (FM-38), so the stages, the timeline
    and the marks another writer added meanwhile survive: the session writes an edit while
    the recipe waits at its question and stamps its timeline. ``None`` removes the edits
    (*Choose again* that throws them away, D14), and the file is then written as before
    any edit (FM-107).

    Returns:
        The document that was written.

    Raises:
        RunDocumentError: The document cannot be read (it is left as it is, and never
            replaced) or the file cannot be written.
    """
    current = RunDocument.load_or_new(path)
    written = current.model_copy(update={"field_edits": edits})
    _write_document(path, written)
    return written


def write_cells_check(path: Path, check: CellsCheck) -> RunDocument:
    """Put ``check`` into the document's ``cells_checks``, in the place of the one of its frame, and replace the file atomically (m5 §41 D6, D7).

    Read fresh and written as ``write_marks`` writes (FM-38, FM-115), so the stages, the
    timeline, the edits and the other frames' checks another writer added meanwhile survive.

    Returns:
        The document that was written.

    Raises:
        RunDocumentError: The document cannot be read (it is left as it is, and never
            replaced) or the file cannot be written.
    """
    current = RunDocument.load_or_new(path)
    kept = tuple(
        check if old.frame == check.frame else old for old in current.cells_checks
    )
    checks = (
        kept
        if any(old.frame == check.frame for old in current.cells_checks)
        else (*current.cells_checks, check)
    )
    written = current.model_copy(update={"cells_checks": checks})
    _write_document(path, written)
    return written


def append_recipe_event(
    path: Path, *, recipe: str, version: int, event: RecipeEvent
) -> RunDocument:
    """Add ``event`` to the timeline of ``recipe`` v``version`` in the document at ``path``, atomically (m5 §28.3).

    Read fresh and written as ``write_stage`` writes (FM-38), so the stages a plugin
    wrote meanwhile survive. The event's text is put on one line and cut to
    ``RECIPE_TEXT_CHARS`` keeping both its ends with `` … `` between (``_cut_text``), never
    refused: an outcome is the plugin's text, and its advice is at its end.
    A document that holds the timeline of another recipe, or of another version of
    this one, is refused and left as it is: two recipes' stamps in one timeline could
    not be read as either's minutes.

    Returns:
        The document that was written.

    Raises:
        RunDocumentError: The document cannot be read (it is left as it is), it
            holds the timeline of another recipe or version, or the file cannot be
            written.
    """
    current = RunDocument.load_or_new(path)
    timeline = current.recipe
    if timeline is None:
        timeline = RecipeTimeline(recipe=recipe, version=version)
    elif (timeline.recipe, timeline.version) != (recipe, version):
        raise RunDocumentError(
            path,
            f"this run document holds the timeline of {timeline.recipe} "
            f"v{timeline.version}",
        )
    update: dict[str, Any] = {"text": _cut_text(" ".join(event.text.split()))}
    if event.ask is not None:
        update["ask"] = _cut_ask(event.ask)
    added = event.model_copy(update=update)
    written = current.model_copy(
        update={
            "recipe": timeline.model_copy(update={"events": (*timeline.events, added)})
        }
    )
    _write_document(path, written)
    return written


def _cut_ask(ask: AskText) -> AskText:
    """``ask`` with each part put on one line and cut as ``text`` is (m5 §30.15 D100).

    A part is the recipe's own words and is far under the bound; the cut is the writer's
    seatbelt, so that a recipe of a third party cannot put a path of any length into a
    run document that goes to the lab's share. A part that is empty after the cut keeps
    its place: ``model_copy`` does not validate, and the parts were validated whole.
    """
    return ask.model_copy(
        update={
            "headline": _cut_text(" ".join(ask.headline.split())),
            "steps": tuple(_cut_text(" ".join(step.split())) for step in ask.steps),
            "why": _cut_text(" ".join(ask.why.split())),
        }
    )


def _cut_text(text: str) -> str:
    """``text`` (one line) as the timeline keeps it: whole up to ``RECIPE_TEXT_CHARS``, else both its ends (m5 §28.11 D25).

    A cut at the end lost what a layer text says last: the engage check's ``HardwareError``
    ends with its advice (``check the stand, then press Resume``), the page cannot put it
    first, and a cause of 100 characters took the whole over the bound (#822). So the head
    and the last ``RECIPE_TEXT_TAIL_CHARS`` characters stay, with ``_CUT_MARK`` between.

    The tail starts at a word: the scrub finds a path only where it starts (FM-259), so a
    tail that opened inside ``/home/alice/...`` would leave ``alice`` in a run document that
    goes to the lab's share. A text with no blank in its last characters (one long path) has
    no tail worth keeping and is cut at its end, as before.
    """
    if len(text) <= RECIPE_TEXT_CHARS:
        return text
    window = text[-RECIPE_TEXT_TAIL_CHARS:]
    if text[-RECIPE_TEXT_TAIL_CHARS - 1] == " ":
        tail = window
    else:
        # The window opens inside a word, or on its blank: what is before the first blank
        # is the end of a word that started in the part that is cut away.
        tail = window.partition(" ")[2]
    if not tail:
        return text[: RECIPE_TEXT_CHARS - 1] + "…"
    head_chars = RECIPE_TEXT_CHARS - len(_CUT_MARK) - RECIPE_TEXT_TAIL_CHARS
    return text[:head_chars].rstrip() + _CUT_MARK + tail


def _write_document(path: Path, document: RunDocument) -> None:
    """The document as ASCII JSON, replaced atomically (FM-38); the bytes every writer gives."""
    # `mode="json"` already turns nan and infinity into null (measured), so
    # allow_nan=False is a seatbelt: smc never writes a file `load` refuses.
    text = json.dumps(
        document.model_dump(mode="json"),
        indent=2,
        ensure_ascii=True,
        allow_nan=False,
    )
    _write(path, (text + "\n").encode("ascii"))


def _write(path: Path, data: bytes) -> None:
    """``write_atomically`` into an existing folder, its failure told as a document's.

    ``make_parents=False``: a mistyped ``--run-doc`` folder is refused, not
    created. The error says whether the new text was kept, because only the
    final rename failed, or not (FM-38).

    Raises:
        RunDocumentError: The file could not be written; it is as it was.
    """
    try:
        write_atomically(path, data, make_parents=False)
    except AtomicWriteError as exc:
        # The cause's text, as before the write moved to smc.run.files.
        why = exc.strerror or exc.cause
        if exc.kept is not None:
            raise RunDocumentError(
                path,
                f"could not be replaced ({why}); it is as it was, and the new "
                f"text is kept as {exc.kept}. Close any program that holds "
                f"{path.name} open, then run the stage again",
                kept=exc.kept,
            ) from exc
        raise RunDocumentError(
            path, f"could not be written ({why}); it is as it was"
        ) from exc


class _NonFiniteError(ValueError):
    """``json.loads`` met ``NaN`` or ``Infinity``, which smc never writes."""


def _refuse_constant(name: str) -> Any:
    raise _NonFiniteError(name)


def _json_kind(value: object) -> str:
    """The JSON name of a decoded value that is not an object."""
    if isinstance(value, list):
        return "list"
    if isinstance(value, str):
        return "string"
    if isinstance(value, bool):
        return "boolean"
    if value is None:
        return "null"
    return "number"


def _check_schema_version(path: Path, raw: dict[str, Any]) -> None:
    """Refuse a ``schema_version`` that is missing, not an integer, below 1 or too new.

    Checked before the model sees the document, so that a newer smc's file is
    reported as newer and not as a list of fields this smc does not know.
    """
    if "schema_version" not in raw:
        raise RunDocumentError(
            path,
            "has no schema_version; smc always writes one, so this file is not a "
            "run document",
        )
    version = raw["schema_version"]
    if isinstance(version, bool) or not isinstance(version, int):
        raise RunDocumentError(
            path, f"schema_version must be an integer, got {version!r}"
        )
    if version < 1:
        raise RunDocumentError(path, f"schema_version must be 1 or more, got {version}")
    if version > SCHEMA_VERSION:
        raise RunDocumentError(
            path,
            f"written by a newer smc (schema {version}); this smc reads schema "
            f"{SCHEMA_VERSION} — upgrade smc",
        )
