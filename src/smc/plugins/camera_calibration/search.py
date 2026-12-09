"""Where ``camera-calibration`` looks for a field it can calibrate on, and how it says it found none (m3 §32).

ADR-0012 asks that the operator never choose a field for the camera calibration:
smc tries fields of a well, nearest to where the stage stands first, until one
passes the calibration's own test. This module is the pure part, with no stand in
it: the reach of a frame inside a well, the fields to try in order, and the two
lines a failed search ends with. The loop that drives the stage is
``plugin.py``'s (ADR-0004).

* **The reach keeps the whole frame clear of the wall.** A camera turned by the
  stage puts a frame's corner anywhere on the circle of its half diagonal, so the
  centre of a frame may lie at most ``min(width, height) / 2`` minus that half
  diagonal minus a margin from the well's centre: a field on the glued edge reads
  as plastic and costs an attempt (ADR-0012, item 4).
* **The fields are fixed, nearest first, and the same every time.** The start is
  the first field (it costs no move and is where the stage was put), then two
  rings of six points, the opposite sides alternating so that two attempts in a
  row never sit side by side, the outer ring turned so that no point lies on
  another's ray. Nothing is random: a failure at a stand can be played again.
* **The margin, the rings and their order are assumed** (FM-267): no real well
  was read. The first rounds at the Ti2-E record which field passed, and the
  numbers come from them.
* **A failure says one next action in its first line** (FM-205): the strip of the
  page keeps 160 characters of a text and the card 600, and the angle brackets of
  a placeholder vanish there as a tag (#625), so no text here has one.
* **A field the measurement accepted and labelled weak is passed over too** (m3
  §32.10, #841): one only the second look read, one whose X and Y scales are more
  than ``MAX_SCALE_GAP_PCT`` apart, one whose return could not be checked. The search
  exists to find a field the measurement is sure of; ``weak_field`` says, from what the
  measurement returned, whether it was.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from smc.plugins.geometry import Matrix2

__all__ = [
    "MAX_FIELDS",
    "MAX_PROBE_UM",
    "MAX_SCALE_GAP_PCT",
    "POINT_ORDER_DEG",
    "PROBE_CAP_LINE",
    "RING_FRACTIONS",
    "RING_TURN_DEG",
    "WALL_MARGIN_UM",
    "WHY_DARK",
    "WHY_LEFT",
    "WHY_NO_RETURN",
    "WHY_NO_SHIFT",
    "WHY_SATURATED",
    "WHY_SCALES",
    "WHY_SPARSE",
    "SearchStop",
    "WeakField",
    "candidate_fields",
    "dark_start_reason",
    "failure_reason",
    "half_diagonal_um",
    "probe_too_long",
    "reach_um",
    "scale_gap_pct",
    "step_in_reach",
    "stop_sentence",
    "weak_field",
]

#: The rings, as fractions of the reach, inner first. **Assumed** (FM-267).
RING_FRACTIONS = (0.5, 1.0)
#: How far each ring is turned from ``POINT_ORDER_DEG``, in degrees, so that no
#: point of the outer ring lies on the ray of one of the inner ring.
RING_TURN_DEG = (0.0, 30.0)
#: The points of a ring, in the order tried (stage axes, 0 is +X, counter-clockwise):
#: a point, its opposite, then the pair 60 degrees on.
POINT_ORDER_DEG = (0.0, 180.0, 60.0, 240.0, 120.0, 300.0)
#: What the reach leaves between a frame and the wall. **Assumed**, not measured: the
#: glue's width is not known, and the holder's estimate lay 111 to 189 µm from the
#: registered centres in session 7 (#737). The profile's ring distances (#779) will
#: replace it.
WALL_MARGIN_UM = 1000.0
#: The longest probe a search sends (m3 §32.11 D9). A probe puts the frame up to its length
#: beyond a field of the reach disc, in +X and in +Y, into the margin the glue and the
#: holder's estimate share: the whole margin would leave them none, half of it leaves
#: them half. **Assumed** (FM-267): no real well was read, and that 500 µm is not too
#: short a probe for a good fit at the 4x is for the Ti2-E.
MAX_PROBE_UM = WALL_MARGIN_UM / 2.0
#: What a search says when it cut a derived step to ``MAX_PROBE_UM``: one line, in place of
#: the line of the plugin's own largest step, which a search never reaches.
PROBE_CAP_LINE = (
    f"step capped at {MAX_PROBE_UM:g} µm for a search: a quarter of the field is "
    "further than a probe may go from a field near the wall"
)
#: The start and every point of every ring.
MAX_FIELDS = 1 + len(RING_FRACTIONS) * len(POINT_ORDER_DEG)

#: Why a field was passed over: the four refusals that are the field's and not the stage's.
WHY_DARK = "dark or flat"
WHY_SATURATED = "saturated"
WHY_LEFT = "left the sample"
WHY_NO_SHIFT = "no usable shift"
#: And the three that a measurement that went through is passed over for (m3 §32.10):
#: each at most 15 characters, as the longest of the four above, so that a failure's
#: worst case is as it was (FM-205).
WHY_SPARSE = "sparse field"
WHY_SCALES = "scales differ"
WHY_NO_RETURN = "no return check"
#: The most the camera's X and Y scales may differ, in per cent of their mean, on a field a
#: search keeps. **Assumed** (FM-267): it lies between the two 40x results the Ti2-E
#: recorded, 0.931 % (kept, first look, 2026-11-17) and 1.063 % (the sparse field of
#: session 8), 0.13 % apart; the second look's flag, and not this bound, is what carries
#: session 8's case. A failure that lists ``scales differ`` for every field is the number
#: to bring back.
MAX_SCALE_GAP_PCT = 1.0

#: What ended a search: it ran out of fields, of time, hit the bound on the number of
#: fields, or the frame leaves no room in this well for more than the start.
SearchStop = Literal["exhausted", "time", "fields", "no-room"]


@dataclass(frozen=True, slots=True)
class WeakField:
    """Why a search does not keep a measurement that went through: a ``WHY_*`` word and the text of the INFO line.

    The text has no angle bracket and names no path, and its first line stays under the
    strip's 160 characters (FM-205).
    """

    why: str
    reason: str


def _is_size(value: float) -> bool:
    """Whether ``value`` can be a length: finite and positive (FM-104)."""
    return math.isfinite(value) and value > 0.0


def _is_side(value: object) -> bool:
    """Whether ``value`` can be a side of a frame in pixels: a positive integer, not a ``bool``."""
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def half_diagonal_um(pixel_size_um: float, image_shape_px: tuple[int, int]) -> float:
    """Half the frame's diagonal in µm: where a corner can lie when the camera is turned.

    Both sides of the frame count and neither is assumed the longer (FM-124): the
    diagonal does not care which way the sensor is read.

    Raises:
        ValueError: The pixel size is not finite and positive (0 means "not
            measured", FM-104), or the shape is not two positive integers.
    """
    if not _is_size(pixel_size_um):
        raise ValueError(
            f"the pixel size must be finite and positive, got {pixel_size_um!r}"
        )
    if len(image_shape_px) != 2 or not all(_is_side(side) for side in image_shape_px):
        raise ValueError(
            f"the image shape must be two positive integers, got {image_shape_px!r}"
        )
    height, width = image_shape_px
    return 0.5 * pixel_size_um * math.hypot(height, width)


def reach_um(well_size_um: tuple[float, float], half_diagonal_um: float) -> float:
    """How far from a well's centre a frame's centre may lie and keep the whole frame clear of the wall.

    The smaller side of the well over two is the inscribed circle of a square well
    (its corners are never tried) and the circle of a round one; the half diagonal
    of the frame and ``WALL_MARGIN_UM`` come off it. The result is zero or negative
    when no frame keeps clear, which the search says and does not hide: a number
    that is no distance is not turned into one.

    Raises:
        ValueError: A side of the well is not finite and positive, or the half
            diagonal is not finite or is negative.
    """
    if not all(_is_size(side) for side in well_size_um):
        raise ValueError(
            f"the well's size must be finite and positive, got {well_size_um!r}"
        )
    if not (math.isfinite(half_diagonal_um) and half_diagonal_um >= 0.0):
        raise ValueError(
            "the frame's half diagonal must be finite and not negative, "
            f"got {half_diagonal_um!r}"
        )
    return min(well_size_um) / 2.0 - half_diagonal_um - WALL_MARGIN_UM


def candidate_fields(
    centre_um: tuple[float, float], reach_um: float
) -> tuple[tuple[float, float], ...]:
    """The fields to try, in order: ``centre_um`` itself, then two rings of six points around it.

    The start first because it costs no move and, with the autofocus off, is where
    the focal plane is known. Then the inner ring (half the reach), then the outer
    (the reach), each in ``POINT_ORDER_DEG``. A reach that is not positive (``not
    reach_um > 0`` covers ``nan``) leaves the start alone. Every move between two
    of these is a chord of the disc of radius ``reach_um`` around the start, so none
    crosses a wall when the start is within the margin of the well's centre
    (FM-223). Nothing is random: two calls give the same fields.

    Raises:
        ValueError: ``centre_um`` is not finite, or ``reach_um`` is infinite.
    """
    x_um, y_um = centre_um
    if not (math.isfinite(x_um) and math.isfinite(y_um)):
        raise ValueError(f"the search's start must be finite, got {centre_um!r}")
    if math.isinf(reach_um):
        raise ValueError(f"the reach must be a distance, got {reach_um!r}")
    fields = [(x_um, y_um)]
    if not reach_um > 0.0:
        return tuple(fields)
    for fraction, turn_deg in zip(RING_FRACTIONS, RING_TURN_DEG, strict=True):
        radius_um = fraction * reach_um
        for point_deg in POINT_ORDER_DEG:
            angle = math.radians(point_deg + turn_deg)
            fields.append(
                (x_um + radius_um * math.cos(angle), y_um + radius_um * math.sin(angle))
            )
    return tuple(fields)


def probe_too_long(step_um: float) -> str:
    """What a search says to a ``step_um`` typed over ``MAX_PROBE_UM``: one line, with the next action (m3 §32.11 D9).

    The step is not used: a search is not run with another step than the one typed,
    and the operator is told so. One line, 124 characters at the largest step a profile
    lets through, no angle bracket (the page parses a text as HTML, #625) and no path.
    """
    return (
        f"a probe of {step_um:g} µm may cross the wall: a search keeps its probes "
        f"within {MAX_PROBE_UM:g} µm; give step_um of at most {MAX_PROBE_UM:g}, "
        "or leave it out."
    )


def step_in_reach(
    derived_um: float, explicit_um: float | None
) -> tuple[float, str | None]:
    """The step a search sends and the line that says it was cut, or a refusal: a probe stays in the reach (m3 §32.11 D9).

    ``explicit_um`` is what the operator typed, ``derived_um`` what the camera's field
    gives (a quarter of its smaller side). A typed step over ``MAX_PROBE_UM`` is refused
    (nobody else knows why it was typed) and a derived one is cut to it, with
    ``PROBE_CAP_LINE``: nobody typed it, and the cap of the plugin's own largest probe
    is the precedent (FM-121). A step that is no distance, typed or derived, is refused
    too (FM-104).

    Raises:
        ValueError: The step to send is not finite, or was typed and is over the bound;
            the text is the one ``probe_too_long`` writes.
    """
    step_um = derived_um if explicit_um is None else explicit_um
    if not math.isfinite(step_um):
        raise ValueError(probe_too_long(step_um))
    if step_um <= MAX_PROBE_UM:
        return step_um, None
    if explicit_um is not None:
        raise ValueError(probe_too_long(explicit_um))
    return MAX_PROBE_UM, PROBE_CAP_LINE


def dark_start_reason(well: str) -> str:
    """What a search says when the first field reads no light, in two lines (m3 §32.11 D10).

    Line 1 is the next action, the light's, and ends with a full stop; line 2 opens
    with a capital and says what was not done and why another field would not help
    (FM-205). 119 and 160 characters with a four-letter well, no angle bracket, no path.
    """
    return (
        f"the first field of {well} reads no light: check that the light is on and the "
        "light path is on the camera, then run again.\n"
        "Nothing was moved and no other field was tried: a start with no light is the "
        "light or a stage that is not at the well's centre, and another field cures "
        "neither."
    )


def stop_sentence(stop: SearchStop, *, max_fields: int, max_s: float) -> str:
    """The sentence that opens line 2 of a failure: what ended the search.

    It states a fact and not a cure (the cure is line 1's): which bound was hit, so
    that an expert who reads it knows whether more fields or more time would have
    been asked for.
    """
    if stop == "time":
        return f"The time bound of {max_s:g} s was reached"
    if stop == "fields":
        return f"The bound of {max_fields} fields was reached"
    if stop == "no-room":
        return "No other field keeps clear of the wall at this objective"
    return "Every field the search keeps in the well was tried"


def failure_reason(
    well: str,
    tried: Sequence[tuple[float, float, str]],
    *,
    seconds: float,
    sentence: str,
) -> str:
    """What a search that found no field says, in two lines: the next action, then the evidence.

    ``tried`` is each field's offset from the start in µm and why it was passed over,
    in the order tried. The page puts a failure on one line (its line breaks become
    spaces), so line 1 ends with a full stop and line 2 opens with a capital. Line 1
    stays under the strip's 160 characters (FM-205) and the whole text under the
    card's 600, in the worst case of thirteen fields at the far end of a 24-well.
    An offset is rounded to whole µm as an integer, so that ``-0.0`` never reads
    ``-0``.
    """
    offsets = "; ".join(
        f"{round(dx_um):+d},{round(dy_um):+d} {why}" for dx_um, dy_um, why in tried
    )
    return (
        f"no field of {well} calibrates ({len(tried)} tried in {seconds:.0f} s): "
        "an expert redoes the calibration on the bench.\n"
        f"{sentence}; from the start, in µm: {offsets}"
    )


def scale_gap_pct(matrix_um_per_px: Matrix2) -> float:
    """How far apart the camera's X and Y scales are, in per cent of their mean.

    The lengths of the matrix's two columns (the stage's µm along one pixel of the
    camera's X and of its Y), not its diagonal: the columns are one length for square
    pixels at any rotation and mirror, and the diagonal compares only an upright camera
    (m3 §32.10 D3). ``inf`` when an entry is not finite or the columns have no length:
    a matrix that is no camera has no scale to compare, and a caller that tests ``not
    gap <= bound`` refuses it.
    """
    (m00, m01), (m10, m11) = matrix_um_per_px
    x_um_per_px = math.hypot(m00, m10)
    y_um_per_px = math.hypot(m01, m11)
    mean = 0.5 * (x_um_per_px + y_um_per_px)
    if not (math.isfinite(mean) and mean > 0.0):
        return math.inf
    return 100.0 * abs(x_um_per_px - y_um_per_px) / mean


def _gap_text(gap_pct: float) -> str:
    """The gap with two decimals when that text, read back, is above the bound it was refused for; else more digits (m3 §32.11 D13).

    A gap of 1.0049 % printed with two decimals reads ``1.00 %`` beside "more than the
    1 %": a refusal that looks like none. Four, six, then nine decimals, the last as it
    comes: a gap too close to the bound for nine is the bound to the digits a float has
    to spare, and the text says no more than that.
    """
    text = f"{gap_pct:.2f}"
    for digits in (4, 6, 9):
        if float(text) > MAX_SCALE_GAP_PCT:
            break
        text = f"{gap_pct:.{digits}f}"
    return text


def weak_field(
    *, matrix_um_per_px: Matrix2, read_away: bool, return_checked: bool
) -> WeakField | None:
    """Whether a search passes over a field its measurement accepted, and for what first cause (m3 §32.10 D1).

    The measurement refuses a field it cannot fit; this is the second judgement, on a
    result it labelled weak: ``read_away``, the second look read it (the camera's own
    pattern won at zero shift, so the field holds almost none of the sample);
    the X and Y scales more than ``MAX_SCALE_GAP_PCT`` apart; no return check, so where
    the stage came back to is unknown. The first that applies is the one said: a
    second-look read has no return check by construction, so its cause is the sparse
    field, and a read with a gap says the gap before a return that was not checked.
    ``None`` keeps the measurement.
    """
    if read_away:
        return WeakField(
            WHY_SPARSE,
            "the camera's own pattern won at zero shift on this field, so only the "
            "second look read it: a search passes over a field that sparse",
        )
    gap_pct = scale_gap_pct(matrix_um_per_px)
    # `not <=`, so that a gap that is not a number is refused.
    if not gap_pct <= MAX_SCALE_GAP_PCT:
        return WeakField(
            WHY_SCALES,
            f"the camera's X and Y scales are {_gap_text(gap_pct)} % apart, more than "
            f"the {MAX_SCALE_GAP_PCT:g} % a search accepts",
        )
    if not return_checked:
        return WeakField(
            WHY_NO_RETURN,
            "the return could not be checked on this field, so where the stage came "
            "back to is unknown: a search passes it over",
        )
    return None
