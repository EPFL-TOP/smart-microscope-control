"""The rules of the marks the operator places on a well's mosaic (timelapse §3.3, D23, D24, D27).

The operator marks each object to follow (an embryo) by a click on its well's mosaic, and a
click on a mark removes it (D3). What a click means is decided here, with no Panel, no stand
and no file: the session reads the run document and asks these rules, the page converts a
tap into stage micrometres and asks them too, so the tests reach every case with plain
values.

Two rules carry a decision:

* **A name is never given twice in a run** (D23): ``<well>_<n>`` with ``n`` one more than the
  largest the document ever gave in that well, removed marks included. The time-lapse names
  its folders after the marks, so a name that once designated a place never designates
  another.
* **A mark lies on an imaged field and takes its Z** (D24): the stage owns Z in the
  time-lapse's skeleton (D4), so a mark's Z is the one the map's scan read back with the frame
  it lies in. A point off every frame, or on a frame the scan read no Z for, is not marked: a
  Z made up there would send the stage to a plane nobody focused.

Version 3 adds what the proposals of ``well-objects`` need (timelapse §4.4): ``adopt_proposals``
turns the plugin's objects into marks the operator has not ticked yet (D47), ``neighbour`` is the
Next and Previous of the marks screen (D52) and ``thumbnail`` the crop of a card of its sheet
(D53). Pure like the rest: arrays and plain values in, so that the tests reach every case.

The marks are also chosen at the keyboard (timelapse §4.6): ``MARK_KEYS`` is the screen's one key
map (D66), and the screen's one status line (D69) is said by ``mark_standing_line`` when no
action has words of its own, and by ``drive_end_words`` when a drive to a mark ends. The
standing line says what comes before ``N`` when a press of it would be refused (§4.8 D81).
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from typing import Final, Literal

import numpy as np
import numpy.typing as npt
from PIL import Image

from smc.data.draw import Canvas
from smc.plugins.slots import ScanFrame, WellObject
from smc.run import Mark, MosaicField, ordered_marks
from smc.ui.field_editor import BUSY
from smc.ui.frames import SPOT_RADIUS_PX
from smc.ui.plate_drawing import MapFlips
from smc.ui.tool import LABEL_CONNECT, LABEL_END_LIVE, LIVE_ACTIVITY
from smc.ui.well_mosaic import drawn_point

__all__ = [
    "FIRST_STEP",
    "FIRST_STEP_AFTER",
    "FIRST_STEP_WHEN_IT_ENDS",
    "GOTO_MARK_DURING_LIVE",
    "GOTO_POINT",
    "MARK_AT",
    "MARK_KEYS",
    "MARK_KEYS_LINE",
    "MARK_NOT_TO_IMAGE",
    "MARK_RADIUS_PX",
    "MARK_TO_IMAGE",
    "MAX_MARKS",
    "NOT_REACHED_MARK",
    "NO_FRAME_HERE",
    "NO_MARK_DURING_LIVE",
    "NO_MARK_TO_VISIT",
    "NO_MARK_WHILE_RUNNING",
    "THUMB_PX",
    "THUMB_SIDE_UM",
    "TOO_MANY_MARKS",
    "adopt_proposals",
    "drive_end_words",
    "field_z_um",
    "mark_near",
    "mark_standing_line",
    "neighbour",
    "new_mark",
    "next_mark_name",
    "thumbnail",
]

#: A click this close to a mark, in screen pixels of the drawn picture, is on it (D27): about
#: a fingertip on a touch screen, and the circle the image view draws around the mark is that one.
MARK_RADIUS_PX: Final = SPOT_RADIUS_PX

#: What the line says of a click that marks nothing (D24).
NO_FRAME_HERE: Final = "No frame of the scan here: mark on an imaged part of the well"

#: The most marks a plate holds: the time-lapse's cap on positions
#: (``TimelapseParams.positions``, which a test pins this to). It is the marks screen's to say:
#: the marks cannot be edited once the step is answered, so a 49th mark would end the recipe on
#: a refusal in the plugin's words that no screen can undo (FM-236's shape).
MAX_MARKS: Final = 48

#: What the line says of a click that would be the next mark past ``MAX_MARKS``, or a tick
#: that would make the 49th ticked one (D48: the cap counts the ticked marks).
TOO_MANY_MARKS: Final = (
    "{n} marks are the most a time-lapse takes: click a mark to remove it before "
    "marking another object"
)

#: The side of a card's crop of the well's picture, in micrometres (D53): a 10x field at the
#: Zeiss is about 1300 um, so the card shows the field the stage will image and a margin.
THUMB_SIDE_UM: Final = 1600.0
#: The side of a card's image, in pixels.
THUMB_PX: Final = 120

#: A visit of a mark while Live goes (a click with Drive on, *Next*, *Previous*, ``N``, ``P``, a
#: card's *Go to*): the stand is the operator's until they end it (m5 §5.2), so the drive is
#: refused with what to press, as a click on the map's well is (``GOTO_REFUSED_DURING_LIVE``,
#: m5 §23.2 D6).
GOTO_MARK_DURING_LIVE: Final = (
    f"live is running, so the stage did not move: press {LABEL_END_LIVE}, then go to "
    "it again"
)

#: The keys of the marks screen (timelapse D66), read as the editor's (m5 §36 D9): letters in
#: lower case, no modifier, no repeat, and no ``Space`` and no ``Enter``, which a focused button
#: takes. ``N``, ``P``, ``D`` and ``Delete`` mean what they mean in the editor; ``K`` keeps and
#: ``D`` drops, so that a key pressed twice cannot undo itself (#1131 asked for a toggle).
MARK_KEYS: Final[Mapping[str, str]] = {
    "n": "next",
    "PageDown": "next",
    "p": "previous",
    "PageUp": "previous",
    "k": "keep",
    "d": "drop",
    "Delete": "drop",
    "Escape": "leave",
}
#: The keys, listed on the screen under the buttons (timelapse D65).
MARK_KEYS_LINE: Final = "Keys: N next, P previous, K keep, D drop, Esc leave the review"

#: Where the stage is among the marks (timelapse D52, D69): ``{state}`` is ``MARK_TO_IMAGE`` or
#: ``MARK_NOT_TO_IMAGE``.
MARK_TO_IMAGE: Final = "to image"
MARK_NOT_TO_IMAGE: Final = "not to image"
MARK_AT: Final = "{name}: {i} of {n}, {state}"
#: The line while there are marks and none is current, and ``N`` is not refused.
FIRST_STEP: Final = "press N to go to the first object"
#: The line when ``N`` would be refused and a press of the page clears the way (timelapse §4.8
#: D81): ``{press}`` is *Resume*, *Connect the stand* or *End Live*, the button's own label.
FIRST_STEP_AFTER: Final = "press {press}, then N to go to the first object"
#: The same when another activity goes, which nobody ends from this screen.
FIRST_STEP_WHEN_IT_ENDS: Final = "{running} is running: press N when it ends"
#: The line with no mark at all, and what *Next* says then.
NO_MARK_TO_VISIT: Final = "no object to go to yet: click the mosaic to add one"
#: The same while Live goes, when the mosaic is not shown (D27), and while another activity goes,
#: when a click on it is refused.
NO_MARK_DURING_LIVE: Final = (
    f"no object to go to yet: press {LABEL_END_LIVE}, then click the mosaic to add one"
)
NO_MARK_WHILE_RUNNING: Final = "no object to go to yet: {running} is running"
#: The activity of a drive to a mark (``PlatePage.goto_mark``), whose title the drive's
#: outcome starts with.
GOTO_POINT: Final = "goto-point"
#: The header's button that clears a halt (``ToolView.resume_button``, which a test pins it to).
_LABEL_RESUME: Final = "Resume"
#: A drive to a mark that did not end ``done``; ``{why}`` is the run's own words without their
#: title (timelapse D69).
NOT_REACHED_MARK: Final = "{name} was not reached: {why}"


def mark_standing_line(
    marks: Sequence[Mark],
    current: str | None,
    *,
    running: str | None = None,
    halted: bool = False,
    connected: bool = True,
    going_to: str = "the mark",
) -> str:
    """The marks screen's status line when no action has words of its own (timelapse D69, §4.8 D81).

    ``MARK_AT`` for the ``current`` mark, whatever the stand does, its place counted in the order
    the sheet shows and the time-lapse images in (``ordered_marks``). While there are marks and
    none is current (a mark removed in another tab is not current), the line says what stands
    between the operator and a press of ``N`` that works: a drive that goes (``going_to``, its
    mark), a halt, a closed stand, Live or another activity; else ``FIRST_STEP``. With no mark,
    what stands between the operator and a click on the mosaic: Live, or another activity; a
    halted or closed stand can still be marked.

    Args:
        marks: Every well's marks.
        current: The mark the stage was last taken to.
        running: The activity that goes, ``None`` when none does.
        halted: Whether a STOP holds the stand.
        connected: Whether the session holds a stand.
        going_to: The mark the drive that goes was started to.
    """
    ordered = ordered_marks(marks)
    for i, mark in enumerate(ordered, start=1):
        if mark.name == current:
            return MARK_AT.format(
                name=mark.name,
                i=i,
                n=len(ordered),
                state=MARK_TO_IMAGE if mark.ticked else MARK_NOT_TO_IMAGE,
            )
    if not ordered:
        if running == LIVE_ACTIVITY:
            return NO_MARK_DURING_LIVE
        if running is not None:
            return NO_MARK_WHILE_RUNNING.format(running=running)
        return NO_MARK_TO_VISIT
    if running == GOTO_POINT:
        return BUSY.format(name=going_to)
    if halted:
        return FIRST_STEP_AFTER.format(press=_LABEL_RESUME)
    if not connected:
        return FIRST_STEP_AFTER.format(press=LABEL_CONNECT)
    if running == LIVE_ACTIVITY:
        return FIRST_STEP_AFTER.format(press=LABEL_END_LIVE)
    if running is not None:
        return FIRST_STEP_WHEN_IT_ENDS.format(running=running)
    return FIRST_STEP


def drive_end_words(name: str, outcome: str | None, *, title: str) -> str:
    """What to say of a drive to the mark ``name`` that ended with ``outcome``, ``""`` when nothing (timelapse D69).

    A drive that ended ``done`` says nothing: the standing line says where the stage is, and
    the outcome's ``assumed: ...`` words stay in the run's record and the log. A drive that
    ended otherwise says ``name`` was not reached and why, in the run's own words without the
    tool's ``title``.

    An outcome that does not start with ``title`` is another activity's (a Live started right
    after the drive ended, seen at the next tick) and says nothing: nothing is known of the
    drive from it. A drive that ran but whose record could not be written (a run folder a sync
    client holds, FM-24) has moved the stage, so it is not said as not reached.
    """
    if not outcome or not outcome.startswith(f"{title} "):
        return ""
    rest = outcome[len(title) + 1 :]
    if rest == "done" or rest.startswith("done "):
        return ""
    if rest.startswith("ran, "):
        return f"{name}: {rest}"
    return NOT_REACHED_MARK.format(name=name, why=rest.removeprefix("failed: "))


def next_mark_name(well: str, given: Mapping[str, int]) -> str:
    """The name the next mark of ``well`` takes: one more than the largest ``given`` there (D23).

    ``given`` is the run document's ``marks_given``: the numbers of removed marks stay in it.
    """
    return f"{well}_{given.get(well, 0) + 1}"


def mark_near(
    marks: Sequence[Mark], well: str, x_um: float, y_um: float, radius_um: float
) -> Mark | None:
    """The mark of ``well`` nearest the stage point, within ``radius_um``; ``None`` when none is (D27).

    Only ``well``'s marks: two wells' mosaics are never drawn together, so a click on one is
    never meant for another's mark. The nearest of those within the radius, so that two marks
    placed close together are each reachable from their own side; a tie goes to the first
    placed.
    """
    best: Mark | None = None
    best_um = math.inf
    for mark in marks:
        if mark.well != well:
            continue
        distance = math.hypot(mark.x_um - x_um, mark.y_um - y_um)
        if distance <= radius_um and distance < best_um:
            best, best_um = mark, distance
    return best


def field_z_um(
    frames: Sequence[ScanFrame], field: str, *, skip_unlocked: bool = False
) -> float | None:
    """The Z the scan read back with ``field``'s frame; ``None`` when it has none or read none (D24).

    The last frame of that name: a resumed scan that imaged a field again keeps its later
    frame, which is also the one the mosaic draws over the earlier. With ``skip_unlocked`` a
    frame whose ``focus`` is ``unlocked`` has none either: the autofocus was on and searching,
    so its Z is wherever the search had got to (FM-154), and ``cells`` and ``route`` leave such
    a frame out for that reason. A click is a person's choice at a mosaic and keeps the Z it
    always had; a proposal is the program's and is not placed on a Z nobody can vouch for.
    """
    for frame in reversed(frames):
        if frame.name == field:
            if skip_unlocked and frame.focus == "unlocked":
                return None
            z_um = frame.z_um
            return z_um if z_um is not None and math.isfinite(z_um) else None
    return None


def new_mark(
    well: str,
    x_um: float,
    y_um: float,
    *,
    field: MosaicField | None,
    frames: Sequence[ScanFrame],
    given: Mapping[str, int],
) -> Mark | None:
    """The mark a click places at the stage point, ``None`` where nothing may be marked (D23, D24).

    ``field`` is the mosaic's field under the point (``WellMosaics.field_at`` or ``field_of``),
    ``None`` off every field; ``frames`` are the map scan's. ``None`` is returned off every field
    and on a frame with no Z, and the caller says ``NO_FRAME_HERE``.
    """
    if field is None:
        return None
    z_um = field_z_um(frames, field.name)
    if z_um is None:
        return None
    return Mark(
        name=next_mark_name(well, given),
        well=well,
        x_um=x_um,
        y_um=y_um,
        z_um=z_um,
        field=field.name,
    )


def adopt_proposals(
    marks: Sequence[Mark],
    given: Mapping[str, int],
    objects: Sequence[WellObject],
    *,
    frames: Sequence[ScanFrame],
    fields: Callable[[str, float, float], MosaicField | None],
    merge_um: float,
) -> tuple[tuple[Mark, ...], dict[str, int]]:
    """The marks after the objects of ``well-objects`` are proposed: the new ones unticked, the operator's untouched (timelapse D47).

    The marks that were proposed and never ticked are dropped first: an older proposal nobody
    chose is replaced, not piled on. A mark the operator placed (``proposed`` false) or ticked
    is **never** dropped. Each object, in the record's order, becomes a mark with ``proposed``
    true and ``ticked`` false, named by ``next_mark_name`` from ``given`` (a name is never given
    twice, removed marks included), on the field ``fields(well, x_um, y_um)`` finds and with that
    field's Z: the rule of ``new_mark``, so that a proposed mark has the Z a click at the same
    point would give (D24). An object is left out when a mark kept lies within ``merge_um`` of it
    in its well (it is that mark, placed by hand, or already chosen), and when it lies on no
    field or on a frame with no Z or whose focus was unlocked (FM-154).

    Returns:
        The marks, and how many were ``added``, ``dropped`` (the unticked proposals of before),
        left out as ``near`` a kept mark and left out as ``off_field`` (on no field, no Z or an
        unlocked frame): for the line the session logs, since a proposal that vanished is
        otherwise a silence.
    """
    kept = [mark for mark in marks if not (mark.proposed and not mark.ticked)]
    counts = {
        "added": 0,
        "dropped": len(marks) - len(kept),
        "near": 0,
        "off_field": 0,
    }
    taken = dict(given)
    for found in objects:
        field = fields(found.well, found.x_um, found.y_um)
        z_um = (
            None
            if field is None
            else field_z_um(frames, field.name, skip_unlocked=True)
        )
        if field is None or z_um is None:
            counts["off_field"] += 1
            continue
        if mark_near(kept, found.well, found.x_um, found.y_um, merge_um) is not None:
            counts["near"] += 1
            continue
        name = next_mark_name(found.well, taken)
        taken[found.well] = taken.get(found.well, 0) + 1
        kept.append(
            Mark(
                name=name,
                well=found.well,
                x_um=found.x_um,
                y_um=found.y_um,
                z_um=z_um,
                field=field.name,
                ticked=False,
                proposed=True,
            )
        )
        counts["added"] += 1
    return tuple(kept), counts


def neighbour(
    order: Sequence[str], current: str | None, step: Literal[-1, 1]
) -> str | None:
    """The name Next (``step`` 1) or Previous (``-1``) goes to from ``current`` in ``order`` (timelapse D52).

    The first name when ``current`` is ``None`` or is gone from the list (a mark removed in
    another tab): the visit starts at the beginning, whichever button was pressed. ``None`` past
    an end, and for an empty list: the buttons do not wrap, and the caller says which end it is.
    """
    if not order:
        return None
    if current is None or current not in order:
        return order[0]
    index = order.index(current) + step
    return order[index] if 0 <= index < len(order) else None


def thumbnail(
    grey: npt.NDArray[np.uint8],
    canvas: Canvas,
    flips: MapFlips,
    x_um: float,
    y_um: float,
    *,
    side_um: float = THUMB_SIDE_UM,
    out_px: int = THUMB_PX,
) -> npt.NDArray[np.uint8]:
    """The crop of a well's picture centred on a stage point, ``out_px`` pixels square (timelapse D53).

    ``grey`` is the picture **as drawn** (``drawn_grey``: flipped as the map is), so that the
    card shows the object as the mosaic beside it does; the point is placed on it by
    ``drawn_point`` with the same flips. The crop is ``side_um`` wide, the part past the
    picture's edge is black (an object near the wall has the wall's side of its card dark, and
    is never drawn from another place), and it is reduced to ``out_px`` by block means.

    Raises:
        ValueError: ``side_um`` or ``out_px`` is not positive.
    """
    if not (side_um > 0.0 and out_px >= 1):
        raise ValueError(
            f"a thumbnail needs a side above 0 and a size of at least 1 pixel, got "
            f"{side_um!r} um and {out_px!r} px"
        )
    rows, cols = grey.shape
    row, col = drawn_point(canvas, flips, x_um, y_um)
    side_px = max(1, round(side_um / canvas.um_per_px))
    top = round(row - side_px / 2.0)
    left = round(col - side_px / 2.0)
    crop = np.zeros((side_px, side_px), dtype=np.uint8)
    row_lo, row_hi = max(top, 0), min(top + side_px, rows)
    col_lo, col_hi = max(left, 0), min(left + side_px, cols)
    if row_lo < row_hi and col_lo < col_hi:
        crop[row_lo - top : row_hi - top, col_lo - left : col_hi - left] = grey[
            row_lo:row_hi, col_lo:col_hi
        ]
    reduced = Image.fromarray(crop).resize((out_px, out_px), Image.Resampling.BOX)
    return np.ascontiguousarray(np.asarray(reduced, dtype=np.uint8))
