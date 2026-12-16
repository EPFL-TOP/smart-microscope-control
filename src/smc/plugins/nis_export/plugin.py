"""``nis-export`` writes the route as an XY position list that NIS-Elements 6.20 loads (m3 §14).

The file's format is ``format.py`` and is pure. This reads the ``route`` record and
moves nothing, so a dry run writes an export like any other. What it decides, because the
file drives the stand once the operator loads it in NIS-Elements and nothing in either
program says that the two agree:

* **Positions are written unconverted.** X, Y and Z are Micro-Manager's readings in µm
  and the offset is the autofocus's own unit. Whether NIS-Elements shares their origin
  and direction is not measured, so there is no sign flip and no offset here, and the
  result says so in ``assumed`` (unknown beats guessed). The owner compares one stop with
  ``smc stage`` at the stand (#198).
* **The plate's shift between objectives is added, and only it** (m3 §34 D10). The
  positions are where the cells were found, at the scan's objective; when the route is
  imaged at another, ``objective-shift``'s measured shift between the two is added to
  every X and Y of the list (``offset_for``), and the route's record is not changed.
  Anything less than a measured shift for those two objectives adds nothing and says so
  on ``assumed``'s second line: an unknown is never a shift of zero.
* **A point's name is the list's, not the route's.** ``xy<NNN>_<route name>``, ``NNN`` the
  1-based position in the list: the route's ``k`` restarts in every well, and NIS-Elements
  names the file it splits per position after this name, so two wells gave two files of one
  name (#919). ``route`` and its records keep their names; the report and the plate page too.
* **Z follows what the scan knew.** Every stop with a Z and an offset gives
  ``pfs-offset``; every stop with a Z, ``z``; otherwise ``none``. One flag covers the whole
  list, so a single stop without a Z (a well whose frames were all ``unlocked``, FM-154)
  takes the Z of the others out as well, and the result counts how many stops lacked it.
* **A ``pfs-offset`` list is the pair NIS-Elements wrote with PFS on** (#973): ``bPFSEnabled``
  true, ``bIncludeZ`` false, each stop's offset, and every ``dZPosition`` written as 0. The
  owner's export of two positions in two wells is that pair, and the first sample's (PFS
  off) is its mirror; both flags true was never seen in a file. The stops' Z is in the
  route and the scan, not in this list. Only a ``z`` list carries Z.
* **A derived offset is written like any other, and said once.** A stop's ``pfs_offset`` is
  the scan's reading, or, when the route has ``offset_from_focus`` for it, the offset of
  the cells' plane that the route computed from a factor (m3 §26). The file cannot tell
  the two apart and NIS-Elements engages the autofocus at either, so in ``pfs-offset``
  mode ``assumed`` counts the positions that carry a derived one.
* **A new file for every run**, as for ``report``: a ``done`` result's file is never
  rewritten (m3 §2.3). Only an ``out`` the operator names is written where they say, and
  refused when it exists unless ``overwrite`` is true. Its folder is never created, so a
  mistyped one is refused. It is recorded by its absolute path, which may name the
  person's account (FM-50); that is the operator's own choice here.
* Nothing is checkpointed: a stop ends it before the write and leaves no file, and a
  write that fails says what is kept and to run ``nis-export`` again.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, ClassVar, Literal

from pydantic import Field, field_validator

from smc.plugins.api import PluginParams, RunContext
from smc.plugins.errors import PluginRunError
from smc.plugins.nis_export.format import SUFFIX, NisPosition, encode
from smc.plugins.slots import (
    NisExportResult,
    ObjectiveShiftResult,
    RoutePosition,
    RouteResult,
    ScanResult,
)
from smc.run.files import (
    AtomicWriteError,
    new_token,
    relative_to_run,
    write_atomically,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from smc.hardware.microscope import Microscope

__all__ = ["NisExportParams", "NisExportPlugin"]

_NAME = "nis-export"

#: What the export rests on that was not measured; read at the stand (#198).
_FRAME = (
    "x_um, y_um and z_um are Micro-Manager's readings in µm and pfs_offset is "
    "PFSOffset's own unit, written unconverted: that NIS-Elements shares their "
    "origin and direction is not measured"
)
#: ``pfs-offset`` mode's line (m3 §14, decided by #973): the pair NIS-Elements wrote itself
#: with PFS on. What a record written before #973 says instead is that both flags were set.
_PFS_ONLY = (
    "the list carries each position's autofocus offset and no Z (bPFSEnabled true, "
    "bIncludeZ false, dZPosition written as 0), as in the list NIS-Elements exported "
    "with PFS on (2026-12-11); that NIS-Elements drives each position to its offset "
    "is not verified"
)


class NisExportParams(PluginParams):
    """Where the list goes, and whether it may replace a file that is there."""

    out: Path | None = Field(
        None,
        description=(
            "The file to write, ending in .xml (a folder NIS-Elements reads); "
            "default nis-export/<token>.xml in the run folder."
        ),
    )
    overwrite: bool = Field(False, description="Replace out when it exists.")

    @field_validator("out")
    @classmethod
    def _ends_in_xml(cls, value: Path | None) -> Path | None:
        """Refuse an ``out`` that is not an ``.xml`` file, ``out=`` (the current folder) included."""
        if value is not None and value.suffix.lower() != SUFFIX:
            raise ValueError(f"out must end with {SUFFIX}, not {value.name!r}")
        return value


class NisExportPlugin:
    """Writes the route's positions, in order, as a multipoint list for NIS-Elements."""

    name = _NAME
    summary = "Write the route as an XY position list (multipoint) that NIS-Elements 6.20 loads."
    Params = NisExportParams
    Result = NisExportResult
    requires: tuple[type, ...] = ()
    provides = "nis-export"
    reads: tuple[str, ...] = ("route",)
    #: The scan says where the positions were found, ``objective-shift`` by how much they
    #: move to where they are imaged (m3 §34 D10).
    reads_optional: tuple[str, ...] = ("objective-shift", "scan")
    #: Never drives the stand, so ``smc run nis-export --offline`` runs it (algorithms §4).
    offline: ClassVar[bool] = True

    def run(
        self,
        microscope: Microscope,
        params: NisExportParams,
        ctx: RunContext,
    ) -> NisExportResult:
        """Write the list and name its file: ``nis-export/<token>.xml``, or ``out``.

        Raises:
            PluginRunError: The route has no positions or is not numbered ``0..n-1``,
                a position cannot be written (the message says to run ``route``
                again), ``out`` cannot be resolved, is a folder, or exists without
                ``overwrite``, or the file cannot be written (the message says
                what is kept).
            StopRequested: The operator stopped it, before the write.
        """
        route = ctx.upstream("route", RouteResult)
        stops = route.positions
        _require_numbered(stops)
        offset_um, offset_line = offset_for(
            route,
            ctx.upstream_or_none("scan", ScanResult),
            ctx.upstream_or_none("objective-shift", ObjectiveShiftResult),
        )
        mode = _z_mode(stops)
        names = _point_names(stops)
        positions = [
            _nis_position(name, stop, mode, offset_um)
            for name, stop in zip(names, stops, strict=True)
        ]

        problem = ""
        data = b""
        try:
            data = encode(positions)
        except ValueError as exc:
            problem = f"{exc}; run route again"
        if problem:
            # Raised outside the handler: nothing here keeps the encoder's error (FM-98).
            raise PluginRunError(_NAME, problem)

        target = _target(params)
        ctx.raise_if_stopped()
        file = _write(ctx, data, target)
        ctx.logger.info(
            "NIS-Elements export written: %s (%d positions, z_mode %s)",
            file,
            len(positions),
            mode,
        )
        frame_line, *rest = _assumed(stops, mode)
        return NisExportResult(
            file=file,
            positions=len(positions),
            z_mode=mode,
            offset_um=offset_um,
            # The shift's line right after the frame's: the list's XY is what it changes.
            assumed=(frame_line, offset_line, *rest),
        )


def _require_numbered(stops: Sequence[RoutePosition]) -> None:
    """Refuse a route with no stop, or whose stops are not numbered ``0..n-1`` in order.

    The file is written in the list's order, which is the route's order: a record edited
    or replaced behind the runner (FM-111) would be exported in an order its ``order``
    fields contradict.
    """
    if not stops:
        raise PluginRunError(
            _NAME,
            "the route has no positions, so there is nothing to export; run route "
            "again with wells that hold cells of the wanted labels",
        )
    for index, stop in enumerate(stops):
        if stop.order != index:
            raise PluginRunError(
                _NAME,
                f"the route's position {index} has order {stop.order}; run route again",
            )


def _z_mode(stops: Sequence[RoutePosition]) -> Literal["z", "pfs-offset", "none"]:
    """What the export carries: the offset when every stop has Z and an offset, else Z, else nothing.

    The rule did not change with #973: ``pfs-offset`` still asks for the Z of every stop (a
    stop with an offset and no Z gives ``none``), but the list written then carries the
    offset only.
    """
    if all(stop.z_um is not None for stop in stops):
        if all(stop.pfs_offset is not None for stop in stops):
            return "pfs-offset"
        return "z"
    return "none"


def _point_names(stops: Sequence[RoutePosition]) -> tuple[str, ...]:
    """The name each point is written under: ``xy<NNN>_<route name>``, ``NNN`` its place in the list.

    NIS-Elements splits an acquisition into one file per position and names each after its
    ``strName``. A route's ``k`` starts again at 0 in every well (``B2_r004`` and ``C2_r004``),
    so the route's names alone made two files of one name and one loader's cell ID for two
    fields (HSClass002, #919). The list is what numbers its positions across the wells, and this
    plugin defines the list, so the number is written here: the 1-based position, which is
    NIS-Elements' own XY index, zero-padded to ``max(3, len(str(n)))`` digits so that the names
    sort in list order up to the 100 000 positions the format allows. The route's name stays
    inside it, so the well and the stop still lead back to the report; ``route`` is not touched.
    """
    width = max(3, len(str(len(stops))))
    return tuple(
        f"xy{position:0{width}d}_{stop.name}"
        for position, stop in enumerate(stops, start=1)
    )


def offset_for(
    route: RouteResult, scan: ScanResult | None, shift: ObjectiveShiftResult | None
) -> tuple[tuple[float, float] | None, str]:
    """The shift to add to every position of the list, and the line that says why or why not (m3 §34 D10).

    The route's positions are where the cells were found, in the frame of the scan they
    were found in (``scan.objective``); the list is imaged at ``route.objective``. In
    this order, each ``None`` with its line:

    1. ``route.objective`` is ``None`` or the scan's: found at the objective they are
       imaged with; nothing applies.
    2. No usable ``scan`` record, or it records no objective: not known where the
       positions were found.
    3. No usable ``objective-shift`` record: not measured on this plate.
    4. Its ``origin`` is not the scan's objective or its ``target`` not the route's:
       measured between two other objectives.
    5. Its ``measured_from`` is not ``"texture"`` (a record written before #1043, whose
       shift is the walls' fit): the two objectives do not see the wall at one place, so
       that value is not applied (m3 §34.8 D17).
    6. Its ``shift_xy_um`` is ``None``: not measured, with its ``problem``.
    7. Otherwise its ``shift_xy_um``, with the line naming it, the two objectives and
       the wells it came from.

    Unknown is never a shift of zero (m3 §18): the list then carries the route's own
    positions and says that they are not corrected. The profile's ``[objectives]`` is
    not read: ``nis-export`` runs with no stand.
    """
    imaged = route.objective
    if imaged is None:
        return None, (
            "the route names no objective it is imaged at: no shift between objectives "
            "is applied to the list"
        )
    if scan is not None and scan.objective == imaged:
        return None, (
            f"the positions were found at {imaged}, the objective they are imaged at: "
            "no shift between objectives applies"
        )
    if scan is None or scan.objective is None:
        return None, (
            f"no scan record says which objective the positions were found at: the list "
            f"is not corrected for the shift to {imaged}"
        )
    found = scan.objective
    if shift is None:
        return None, (
            f"the shift between {found} and {imaged} was not measured on this plate "
            "(objective-shift): the list is not corrected for it"
        )
    if shift.origin != found or shift.target != imaged:
        return None, (
            f"objective-shift measured the shift between {shift.origin} and "
            f"{shift.target}, not between {found} and {imaged}: the list is not "
            "corrected for it"
        )
    if shift.measured_from != "texture":
        # A record of before #1043: its shift is the walls' fit, which the Ti2-E's 40x and
        # 10x do not see at one place (-48.1, +51.2 µm where the texture gave +17, -38).
        return None, (
            f"the shift between {found} and {imaged} in this run document was measured "
            "from the walls' edges alone, which the two objectives do not see at one "
            "place: the list is not corrected for it; run objective-shift again"
        )
    if shift.shift_xy_um is None:
        return None, (
            f"the shift between {found} and {imaged} was not measured: "
            f"{shift.problem or 'objective-shift gave none'}; the list is not "
            "corrected for it"
        )
    dx, dy = shift.shift_xy_um
    wells = [w.well for w in shift.wells if w.shift_xy_um is not None]
    return (dx, dy), (
        f"every position is moved by the plate's shift ({dx:+.2f}, {dy:+.2f}) µm "
        f"between {found}, where the cells were found, and {imaged}, measured by "
        f"objective-shift on {', '.join(wells) or 'no well'}"
    )


def _nis_position(
    name: str,
    stop: RoutePosition,
    mode: str,
    offset_um: tuple[float, float] | None,
) -> NisPosition:
    # No offset leaves the route's numbers untouched (a -0.0 stays one): the list is
    # written as before the shift existed.
    x_um, y_um = stop.x_um, stop.y_um
    if offset_um is not None:
        x_um, y_um = x_um + offset_um[0], y_um + offset_um[1]
    return NisPosition(
        name=name,
        x_um=x_um,
        y_um=y_um,
        # Only the ``z`` list carries Z: a ``pfs-offset`` list is the pair NIS-Elements wrote
        # with PFS on, bIncludeZ false and bPFSEnabled true (#973), so ``encode`` writes 0.
        z_um=stop.z_um if mode == "z" else None,
        pfs_offset=stop.pfs_offset if mode == "pfs-offset" else None,
    )


def _derived_line(derived: int, count: int) -> str:
    """The line for the positions whose ``dPFSOffset`` the route derived and nobody read (m3 §26.6).

    NIS-Elements engages the autofocus at the offset it is given, with none of
    smc's guards, so a plane that was computed from a factor and never read
    locked is said once, in the export's own words. Said only in ``pfs-offset``
    mode: in the others the offsets are not written.
    """
    return (
        f"{derived} of {count} positions have a dPFSOffset that route derived from "
        f"the scan's lock offset and the distance of the cells' plane from it, with "
        f"the profile's factor, and not read: NIS-Elements engages PFS at a plane "
        f"that was never read locked"
    )


def _assumed(stops: Sequence[RoutePosition], mode: str) -> tuple[str, ...]:
    """The frame of the coordinates, then what the chosen mode takes from the stops."""
    count = len(stops)
    if mode == "pfs-offset":
        derived = sum(stop.offset_from_focus is not None for stop in stops)
        if derived:
            return (_FRAME, _PFS_ONLY, _derived_line(derived, count))
        return (_FRAME, _PFS_ONLY)
    if mode == "z":
        lacking = sum(stop.pfs_offset is None for stop in stops)
        return (
            _FRAME,
            f"{lacking} of {count} positions have no pfs_offset: the export carries Z "
            f"without the autofocus (bPFSEnabled false, dPFSOffset written as 0)",
        )
    lacking = sum(stop.z_um is None for stop in stops)
    return (
        _FRAME,
        f"{lacking} of {count} positions have no z_um: the export carries neither Z "
        f"nor an autofocus offset (bIncludeZ and bPFSEnabled false, both written as 0); "
        f"NIS-Elements keeps the focus it has",
    )


def _target(params: NisExportParams) -> Path | None:
    """The file ``out`` names, resolved from the current folder, or ``None`` for the default.

    A folder is refused with or without ``overwrite``, and an existing file without it. An
    ``OSError`` from the filesystem is the same refusal as one from ``resolve``: Windows
    re-raises a few network errors out of both (a share that drops, FM-116).
    """
    if params.out is None:
        return None
    problem = ""
    target = params.out
    try:
        target = params.out.resolve()
        is_folder = target.is_dir()
        exists = target.exists()
    except OSError as exc:
        problem = (
            f"cannot resolve out {params.out} ({exc.strerror or exc}); check the path, "
            f"then run nis-export again"
        )
    else:
        if is_folder:
            problem = (
                f"{target.as_posix()} is a folder; out names the file to write, "
                f"ending in {SUFFIX}"
            )
        elif exists and not params.overwrite:
            problem = (
                f"{target.as_posix()} exists; pass overwrite=true to replace it, or "
                f"choose another out"
            )
    if problem:
        # Raised outside the handler: nothing here keeps the filesystem's error (FM-98).
        raise PluginRunError(_NAME, problem)
    return target


def _shown(ctx: RunContext, path: Path) -> str:
    """``path`` relative to the run folder when it is inside it, else its absolute POSIX path."""
    try:
        return relative_to_run(ctx.run_dir, path)
    except (ValueError, OSError):
        return path.as_posix()


def _write(ctx: RunContext, data: bytes, target: Path | None) -> str:
    """Write the list and return the name the result records.

    The write is all or nothing (FM-38). Only the rename failing, which on Windows is a
    program holding the file (NIS-Elements may), leaves the whole new list in a temporary
    file that the message names. The default file is under a new token and its folder is
    made; an ``out`` is where the operator chose and its folder must be there.
    """
    if target is None:
        path = ctx.run_dir / "nis-export" / f"{new_token()}{SUFFIX}"
        file = relative_to_run(ctx.run_dir, path)
        make_parents = True
    else:
        path = target
        file = target.as_posix()
        make_parents = False
    where = _shown(ctx, path)
    problem = ""
    try:
        write_atomically(path, data, make_parents=make_parents)
    except AtomicWriteError as exc:
        reason = exc.strerror or exc
        if exc.kept is not None:
            problem = (
                f"cannot write {where} ({reason}); the whole export is kept as "
                f"{_shown(ctx, exc.kept)}; close any program that holds {where} "
                f"(NIS-Elements may), then run nis-export again"
            )
        else:
            problem = (
                f"cannot write {where} ({reason}); check that its folder exists and "
                f"can be written, then run nis-export again"
            )
    if problem:
        # Raised outside the handler: nothing here keeps the write's error (FM-98).
        raise PluginRunError(_NAME, problem)
    return file
