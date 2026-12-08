"""The pure side of the FOV experiment notebook: candidates, conflicts, the review file, NIS.

A prototype beside ``fov_experiment.py`` (#632, #785), never imported by ``smc``. It
tests two principles at the Ti2-E before anything is designed for them:

1. **10x -> 40x candidates with the user's criteria.** The 40x fields are chosen on a
   10x scan's cells, with a wall margin (the field keeps off the well's wall) and an
   *edge margin* (a cell counts only when it lies that far inside the 40x frame, so
   that drift, the 10x->40x mapping error or the cell's own movement does not take it
   out of view). The choice is written as a ``route`` in a **copy** of the 10x run
   document, which ``smc run scan-plan --param fields_from=<copy>`` plans at the 40x.
2. **A review of the 40x frames and of the model's boxes**, with *conflicts*: places
   where the model (or two models) gave overlapping boxes different classes, larger
   overlap first. The judgements are kept in a sidecar file in the 40x run folder,
   keyed by frame file and pixel digest, so they stay attached to the data.

Everything that decides "inside", "overlap" or "where on the stage" is ``smc``'s own
(``route.algorithm``, ``geometry``, ``cells.overlap``, ``route.focus``); the new rules
(edge margin, conflicts) are written here and nowhere else.
"""

from __future__ import annotations

import importlib.util
import json
import math
import sys
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Protocol

import numpy as np
import numpy.typing as npt

from smc.data import Scan
from smc.hardware.profile import Profile
from smc.plugins.cells.overlap import bbox_iomin, bbox_iou
from smc.plugins.geometry import Matrix2, footprint, fov_of, stage_of_pixel
from smc.plugins.nis_export.format import NisPosition, decode, encode
from smc.plugins.route.algorithm import (
    _inverse_of,
    _pixel_offsets,
    allowed,
    order_route,
    path_length_um,
)
from smc.plugins.route.focus import stop_focus
from smc.plugins.slots import Cell, RoutePosition, RouteResult, ScanFrame, WellGeometry
from smc.run import RunDocument
from smc.run.files import write_atomically

REPO = Path(__file__).resolve().parents[2]

#: The last key and click each notebook view has acted on, by widget id (survives cell re-runs).
NAV_SEEN: dict[int, dict[str, Any]] = {}

# ============================================================== 1. the parameters


@dataclass(frozen=True)
class Criteria:
    """What the user asks of a 40x field, in the notebook's set-up section.

    ``edge_margin_um`` defaults to two cell diameters (~10 um each, the distance of two
    touching cells in ``low-mag-survey``'s note): chosen, not measured. ``wall_margin_um``
    is ``route``'s own parameter, separate: the whole 40x footprint keeps that far from
    the well's wall.
    """

    wells: tuple[str, ...]
    objective: str
    labels: tuple[str, ...] = ("cell",)
    min_cells: int = 1
    max_cells: int | None = None
    max_other: int | None = None
    max_edge_cells: int | None = None
    edge_margin_um: float = 20.0
    wall_margin_um: float = 300.0
    exclude_centre_um: float = 0.0
    fields_per_well: int = 10
    step_fraction: float = 0.25
    #: "most-overall": the best fields of all the wells, ``total_fields`` of them (at most
    #: ``fields_per_well`` in one well); "per-well": ``fields_per_well`` in each well.
    allocation: str = "most-overall"
    total_fields: int = 40


Reason = Literal[
    "removed",
    "chosen",
    "wall",
    "centre",
    "too-few",
    "too-many",
    "other",
    "edge",
    "overlap",
    "spare",
]

REASON_TEXT: dict[str, str] = {
    "chosen": "chosen",
    "wall": "its frame enters the wall margin",
    "centre": "its frame enters the excluded centre",
    "too-few": "fewer wanted cells than min_cells inside the edge margin",
    "too-many": "more wanted cells than max_cells",
    "other": "more cells of other classes than max_other",
    "edge": "more cells in the edge band than max_edge_cells",
    "overlap": "overlaps a field chosen before it",
    "spare": "good, but the budget (fields in all / per well) is spent",
    "removed": "removed by you",
}


@dataclass
class Candidate:
    """One 40x field centre on the lattice, what it holds and what became of it."""

    well: str
    x_um: float
    y_um: float
    counts: dict[str, int]
    wanted: int
    other: int
    edge: int
    reason: Reason = "too-few"
    rank: int | None = None
    cell_ids: tuple[int, ...] = ()
    edge_ids: tuple[int, ...] = ()


@dataclass
class WellChoice:
    """The candidates of one well, with the geometry the map draws."""

    well: str
    geometry: WellGeometry
    candidates: list[Candidate]
    chosen: list[Candidate]
    cells: list[Cell]


# ============================================================== 2. the 40x camera


def imaging_matrix(scan: Scan, objective: str, profile: Profile) -> tuple[Matrix2, str]:
    """The 40x camera's matrix: the scan's, scaled by the profile's pixel sizes (``route``'s ``_imaging_with``).

    Offline there is no turret, so the sizes are the profile's ``[camera]
    pixel_size_um``, as ``route --offline`` reads them; the ratio is what matters.
    """
    scan_objective = scan.plan.objective
    if objective == scan_objective:
        return scan.matrix_um_per_px, "the scan's own camera"
    sizes = profile.camera.pixel_size_um
    if objective not in sizes or scan_objective not in sizes:
        raise ValueError(
            f"the profile has no pixel size for "
            f"{objective!r} or {scan_objective!r}: {sorted(sizes)}"
        )
    scale = sizes[objective] / sizes[scan_objective]
    (m00, m01), (m10, m11) = scan.matrix_um_per_px
    return (
        ((m00 * scale, m01 * scale), (m10 * scale, m11 * scale)),
        f"the field of {objective} is the scan's scaled by the profile's pixel sizes "
        f"({scale:.4f})",
    )


def profile_of(scan: Scan, name: str | None = None) -> Profile:
    """The profile the scan was taken with (or ``name``): by name over SMC_PROFILES, else the repository's ``profiles/``."""
    wanted = name or scan.profile
    try:
        return Profile.load(wanted)
    except Exception:
        return Profile.load(REPO / "profiles" / f"{wanted}.toml")


def pixel_size_of(matrix: Matrix2) -> float:
    """The side of one pixel in um, rotation and mirror aside."""
    (m00, m01), (m10, m11) = matrix
    return math.sqrt(abs(m00 * m11 - m01 * m10))


# ============================================================== 3. the candidates


def _lattice(geometry: WellGeometry, step_um: float) -> npt.NDArray[np.float64]:
    cx, cy = geometry.center_um
    half = max(geometry.size_um) / 2.0
    k = int(half // step_um)
    offsets = np.arange(-k, k + 1, dtype=np.float64) * step_um
    xs, ys = np.meshgrid(cx + offsets, cy + offsets)
    return np.column_stack([xs.ravel(), ys.ravel()])


def choose(
    scan: Scan,
    criteria: Criteria,
    matrix: Matrix2,
    *,
    cells: Sequence[Any] | None = None,
    removed: Iterable[tuple[str, float, float]] = (),
    progress: Callable[[str], None] | None = None,
) -> list[WellChoice]:
    """The 40x fields of each well that meet the criteria, best first, never overlapping.

    For each well: a lattice of field centres (``step_fraction`` of the 40x field's
    shorter side); the footprint test of ``route.algorithm.allowed`` for the wall
    margin and the excluded centre; the cells counted with ``route``'s own pixel
    offsets, a wanted cell counting only when it lies ``edge_margin_um`` inside the
    frame on both axes; then a greedy choice by most wanted cells, fewest others, no
    two footprints overlapping, at most ``fields_per_well``.
    """
    all_cells = list(cells) if cells is not None else scan.cells
    if all_cells is None:
        raise ValueError(
            "this 10x scan has no cells: run `smc run cells` on it first "
            f"({scan.cells_absent or 'no cells record'})"
        )
    shape = scan.image_shape_px
    height, width = shape
    inverse = _inverse_of(matrix)
    px_um = pixel_size_of(matrix)
    margin_px = criteria.edge_margin_um / px_um
    if 2 * margin_px >= min(width, height):
        raise ValueError(
            f"edge_margin_um={criteria.edge_margin_um} leaves nothing of a "
            f"{min(width, height) * px_um:.0f} um field"
        )
    fov_w, fov_h = fov_of(matrix, shape)
    step_um = criteria.step_fraction * min(fov_w, fov_h)
    corners0 = np.array(footprint(0.0, 0.0, matrix=matrix, image_shape_px=shape))
    wanted_labels = set(criteria.labels)
    out: list[WellChoice] = []
    for well in criteria.wells:
        if well not in scan.geometry:
            raise ValueError(f"well {well} is not in the scan: {list(scan.wells)}")
        geometry = scan.geometry[well]
        cells = [c for c in all_cells if c.well == well]
        centres = _lattice(geometry, step_um)
        # The wall margin on all four corners at once (``allowed``'s first test).
        inside = np.ones(len(centres), dtype=bool)
        for cx, cy in corners0:
            inside &= geometry.contains_many(
                centres[:, 0] + cx,
                centres[:, 1] + cy,
                margin_um=criteria.wall_margin_um,
            )
        xy = np.array([(c.x_um, c.y_um) for c in cells], dtype=np.float64).reshape(
            -1, 2
        )
        is_wanted = np.array([c.label in wanted_labels for c in cells], dtype=bool)
        labels = sorted({c.label for c in all_cells})
        candidates: list[Candidate] = []
        for (x, y), ok in zip(centres.tolist(), inside.tolist(), strict=True):
            if not ok:
                continue  # never drawn: thousands of them lie outside the well
            if criteria.exclude_centre_um > 0 and not allowed(
                x,
                y,
                geometry,
                matrix=matrix,
                image_shape_px=shape,
                exclude_centre_um=criteria.exclude_centre_um,
                wall_margin_um=criteria.wall_margin_um,
            ):
                candidates.append(Candidate(well, x, y, {}, 0, 0, 0, "centre"))
                continue
            if len(cells) == 0:
                continue
            d_col, d_row = _pixel_offsets(xy[:, 0] - x, xy[:, 1] - y, inverse)
            held = (np.abs(d_col) <= width / 2.0) & (np.abs(d_row) <= height / 2.0)
            if not held.any():
                continue
            core = (np.abs(d_col) <= width / 2.0 - margin_px) & (
                np.abs(d_row) <= height / 2.0 - margin_px
            )
            band = held & ~core
            counts = {
                label: int(
                    sum(1 for i in np.flatnonzero(core) if cells[i].label == label)
                )
                for label in labels
            }
            candidates.append(
                Candidate(
                    well,
                    x,
                    y,
                    counts,
                    wanted=int((core & is_wanted).sum()),
                    other=int((held & ~is_wanted).sum()),
                    edge=int((band & is_wanted).sum()),
                    cell_ids=tuple(int(i) for i in np.flatnonzero(core & is_wanted)),
                    edge_ids=tuple(int(i) for i in np.flatnonzero(band)),
                )
            )
        _rate(candidates, criteria, frozenset(removed))
        out.append(WellChoice(well, geometry, candidates, [], cells))
        if progress is not None:
            progress(f"{well}: {len(candidates)} candidates")
    _allocate(out, criteria, inverse, shape)
    return out


# ============================================================== 3b. cells from the 10x pixels


@dataclass(frozen=True)
class SurveyObject:
    """A dark object of a 10x frame found by ``low-mag-survey``'s own detection, shaped like a ``Cell``.

    ``label`` is by size, with the survey's measured limits: ``cell`` (8-25 um), ``large``
    (30 um and up: a clump, a bubble or debris), ``other`` between or below. ``box_px``
    only carries the size, in the 10x frame's pixels, for the map.
    """

    well: str
    x_um: float
    y_um: float
    label: str
    score: float
    diameter_um: float
    box_px: tuple[float, float, float, float]


def survey_objects(
    scan: Scan, well: str, *, cache_dir: Path | None = None
) -> list[SurveyObject]:
    """Every dark object of ``well``'s 10x frames (``low_mag_survey.survey_well``), cached beside the run."""
    from smc.selection.api import SelectionInput
    from smc.selection.low_mag_survey import LowMagSurveyParams, survey_well

    params = LowMagSurveyParams()
    started = _scan_started(scan)
    path = None if cache_dir is None else cache_dir / f"survey-{well}.json"
    if path is not None and path.exists():
        kept = json.loads(path.read_text(encoding="utf-8"))
        if kept.get("scan_started_utc") == started:
            return [
                SurveyObject(**{**o, "box_px": tuple(o["box_px"])})
                for o in kept["objects"]
            ]
    data = SelectionInput(
        scan=scan,
        labels=("cell",),
        fields_per_well=1,
        wall_margin_um=0.0,
        exclude_centre_um=0.0,
        objective=scan.plan.objective,
        matrix_um_per_px=scan.matrix_um_per_px,
        image_shape_px=scan.image_shape_px,
    )
    survey = survey_well(data, well, params)
    px = scan.pixel_size_um
    out = []
    for x, y, d, c in zip(
        survey.x_um.tolist(),
        survey.y_um.tolist(),
        survey.diameter_um.tolist(),
        survey.min_contrast.tolist(),
        strict=True,
    ):
        if params.cell_min_diameter_um <= d <= params.cell_max_diameter_um:
            label = "cell"
        elif d >= params.large_min_diameter_um:
            label = "large"
        else:
            label = "other"
        out.append(
            SurveyObject(
                well,
                float(x),
                float(y),
                label,
                float(c),
                float(d),
                (0.0, 0.0, d / px, d / px),
            )
        )
    if path is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        write_atomically(
            path,
            json.dumps(
                {"scan_started_utc": started, "objects": [asdict(o) for o in out]}
            ).encode("utf-8"),
        )
    return out


def candidate_key(c: Candidate) -> tuple[str, float, float]:
    """A candidate's identity across re-runs: its well and its lattice point, to 0.1 um."""
    return (c.well, round(c.x_um, 1), round(c.y_um, 1))


def _rate(
    candidates: list[Candidate],
    criteria: Criteria,
    removed: frozenset[tuple[str, float, float]] = frozenset(),
) -> None:
    """Each candidate's verdict on the field rules; the eligible ones are ``spare`` until allocated.

    A field the user removed is never chosen: the next best takes its place in the budget.
    """
    for c in candidates:
        if c.reason == "centre":
            continue
        if candidate_key(c) in removed:
            c.reason = "removed"
            continue
        if c.wanted < criteria.min_cells:
            c.reason = "too-few"
        elif criteria.max_cells is not None and c.wanted > criteria.max_cells:
            c.reason = "too-many"
        elif criteria.max_other is not None and c.other > criteria.max_other:
            c.reason = "other"
        elif criteria.max_edge_cells is not None and c.edge > criteria.max_edge_cells:
            c.reason = "edge"
        else:
            c.reason = "spare"


def _overlaps(
    c: Candidate, chosen: Sequence[Candidate], inverse: Any, shape: tuple[int, int]
) -> bool:
    height, width = shape
    for o in chosen:
        d_col, d_row = _pixel_offsets(
            np.array([c.x_um - o.x_um]), np.array([c.y_um - o.y_um]), inverse
        )
        if abs(float(d_col[0])) < width and abs(float(d_row[0])) < height:
            return True
    return False


def _allocate(
    wells: list[WellChoice], criteria: Criteria, inverse: Any, shape: tuple[int, int]
) -> None:
    """Pick the fields: the densest first, never two overlapping, by the criteria's allocation.

    ``most-overall`` walks every well's eligible fields together, best first, until
    ``total_fields`` (no well above ``fields_per_well``); ``per-well`` gives each well its
    ``fields_per_well`` best. Then one trajectory over all the wells (``order_trajectory``).
    """

    def key(c: Candidate) -> tuple[Any, ...]:
        return (-c.wanted, c.other, c.edge, c.well, c.y_um, c.x_um)

    by_well = {w.well: w for w in wells}
    if criteria.allocation == "per-well":
        for w in wells:
            for c in sorted((c for c in w.candidates if c.reason == "spare"), key=key):
                if len(w.chosen) >= criteria.fields_per_well:
                    break
                if _overlaps(c, w.chosen, inverse, shape):
                    c.reason = "overlap"
                    continue
                c.reason = "chosen"
                w.chosen.append(c)
    else:
        pool = sorted(
            (c for w in wells for c in w.candidates if c.reason == "spare"), key=key
        )
        total = 0
        for c in pool:
            if total >= criteria.total_fields:
                break
            w = by_well[c.well]
            if len(w.chosen) >= criteria.fields_per_well:
                continue
            if _overlaps(c, w.chosen, inverse, shape):
                c.reason = "overlap"
                continue
            c.reason = "chosen"
            w.chosen.append(c)
            total += 1
    order_trajectory(wells)


def order_trajectory(wells: list[WellChoice]) -> list[Candidate]:
    """One path over every chosen field, well after well.

    The wells in the given order, each entered at the field
    nearest the previous well's last stop, then ``route``'s nearest-neighbour + 2-opt inside it.
    Sets ``rank`` (global) and reorders each well's ``chosen``; returns the whole path.
    """
    path: list[Candidate] = []
    previous: tuple[float, float] | None = None
    for w in wells:
        if not w.chosen:
            continue
        pts = [(c.x_um, c.y_um) for c in w.chosen]
        start = (
            0
            if previous is None
            else min(
                range(len(pts)),
                key=lambda i: (
                    (pts[i][0] - previous[0]) ** 2 + (pts[i][1] - previous[1]) ** 2
                ),
            )
        )
        order = order_route(pts, start=start)
        w.chosen = [w.chosen[i] for i in order]
        path.extend(w.chosen)
        previous = pts[order[-1]]
    for rank, c in enumerate(path):
        c.rank = rank
    return path


def trajectory(wells: Sequence[WellChoice]) -> list[Candidate]:
    """The chosen fields of all the wells in visiting order (after ``choose``)."""
    return sorted(
        (c for w in wells for c in w.chosen),
        key=lambda c: c.rank if c.rank is not None else 1 << 30,
    )


# ============================================================== 4. what the map draws


def well_outline(
    geometry: WellGeometry, margin_um: float = 0.0
) -> list[tuple[float, float]]:
    """The well's wall, or the wall shrunk by ``margin_um``, as a closed polyline in stage um."""
    cx, cy = geometry.center_um
    if geometry.circular:
        r = geometry.size_um[0] / 2.0 - margin_um
        if r <= 0:
            return []
        return [
            (
                cx + r * math.cos(2 * math.pi * k / 128),
                cy + r * math.sin(2 * math.pi * k / 128),
            )
            for k in range(129)
        ]
    angle = math.radians(geometry.rotation_deg)
    cos, sin = math.cos(angle), math.sin(angle)
    hu, hv = (
        geometry.size_um[0] / 2.0 - margin_um,
        geometry.size_um[1] / 2.0 - margin_um,
    )
    if hu <= 0 or hv <= 0:
        return []
    pts = [
        (cx + cos * u - sin * v, cy + sin * u + cos * v)
        for u, v in ((-hu, -hv), (hu, -hv), (hu, hv), (-hu, hv))
    ]
    return [*pts, pts[0]]


def field_corners(
    x_um: float,
    y_um: float,
    matrix: Matrix2,
    shape: tuple[int, int],
    inset_um: float = 0.0,
) -> list[tuple[float, float]]:
    """The stage corners of a 40x frame at ``(x, y)``, or of its inner rectangle ``inset_um`` from each edge."""
    if inset_um <= 0:
        return list(footprint(x_um, y_um, matrix=matrix, image_shape_px=shape))
    px = inset_um / pixel_size_of(matrix)
    height, width = shape
    # footprint's own corners (the outer edges of the edge pixels), moved px inwards.
    return [
        stage_of_pixel(x_um, y_um, col, row, matrix=matrix, image_shape_px=shape)
        for col, row in (
            (-0.5 + px, -0.5 + px),
            (width - 0.5 - px, -0.5 + px),
            (width - 0.5 - px, height - 0.5 - px),
            (-0.5 + px, height - 0.5 - px),
        )
    ]


# ============================================================== 5. the hand-off to the 40x


def _select_fields_module() -> Any:
    """``scripts/dev/select_fields.py``, whose ``route-prototype`` record and copy are reused as they are."""
    name = "smc_select_fields"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(
        name, REPO / "scripts" / "dev" / "select_fields.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def route_of(
    choices: Sequence[WellChoice],
    criteria: Criteria,
    matrix: Matrix2,
    shape: tuple[int, int],
    assumed_matrix: str,
) -> RouteResult:
    """The chosen fields as the ``RouteResult`` that ``scan-plan fields_from`` and ``nis-export`` read.

    Z and the autofocus offset are unknown at the 40x (the 10x frames were taken with
    another objective), as ``route``'s own result says for ``objective=``; the 40x scan
    takes its plane from the focus map (``cell_focus=map``).
    """
    positions: list[RoutePosition] = []
    uncovered: dict[str, int] = {}
    wanted = set(criteria.labels)
    for choice in choices:
        total = sum(1 for c in choice.cells if c.label in wanted)
        uncovered[choice.well] = total - sum(c.wanted for c in choice.chosen)
    for choice in [c for c in choices if c.chosen]:
        for k, c in enumerate(choice.chosen):
            positions.append(
                RoutePosition(
                    order=len(positions),
                    well=choice.well,
                    name=f"{choice.well}_f{k:03d}",
                    x_um=c.x_um,
                    y_um=c.y_um,
                    z_um=None,
                    pfs_offset=None,
                    counts={label: c.counts.get(label, 0) for label in criteria.labels},
                    offset_from_focus=None,
                    score=float(c.wanted),
                    measures={"other": float(c.other), "edge": float(c.edge)},
                )
            )
    points = [(p.x_um, p.y_um) for p in positions]
    return RouteResult(
        objective=criteria.objective,
        matrix_um_per_px=matrix,
        image_shape_px=shape,
        fov_um=fov_of(matrix, shape),
        labels=criteria.labels,
        positions=tuple(positions),
        uncovered=uncovered,
        distance_um=path_length_um(points, range(len(points))),
        travel_s=None,
        assumed=(
            "chosen by the FOV experiment notebook (prototype), not by route",
            assumed_matrix,
            f"a cell counts when it lies {criteria.edge_margin_um:g} um inside the frame "
            "(edge margin, chosen: two cell diameters)",
            "no offset between the two objectives is applied",
            f"z_um and pfs_offset are unknown for {criteria.objective}: the focus map gives them",
        ),
    )


def _route_record(
    sf: Any, doc: RunDocument, result: RouteResult, params: dict[str, Any]
) -> Any:
    """``select_fields``' ``route-prototype`` record, reading the 10x ``scan-plan`` and ``scan`` only.

    The 10x choice is made on the pixels (``low-mag-survey``'s objects), never on a
    model's cells, so the 10x document has no ``cells`` stage and the record does not
    read one; it goes stale, as ``route``'s does, when the scan or its plan runs again.
    """
    import smc
    from smc.run import ReadRecord, StageRecord, StageStatus

    reads = {}
    for slot in ("scan-plan", "scan"):
        provider = doc.provider(slot)
        if provider is None:
            raise ValueError(f"the 10x run document has no {slot}")
        reads[slot] = ReadRecord(plugin=provider.plugin, attempt=provider.attempt)
    scan_record = doc.provider("scan")
    now = datetime.now(timezone.utc)
    return StageRecord(
        plugin=sf.RECORD_NAME,
        provides="route",
        attempt=uuid.uuid4().hex,
        status=StageStatus.done,
        started_utc=now,
        finished_utc=now,
        profile=scan_record.profile,
        dry_run=scan_record.dry_run,
        smc_version=smc.__version__,
        plugin_version=None,
        params=params,
        result=result.model_dump(mode="json"),
        reads=reads,
    )


def write_selection(
    run_doc: Path,
    choices: Sequence[WellChoice],
    criteria: Criteria,
    matrix: Matrix2,
    shape: tuple[int, int],
    assumed_matrix: str,
) -> tuple[Path, Path]:
    """Write ``<run>-fov.json`` (a copy of the 10x document with the route) and ``selection/fov-experiment.json``.

    The copy is what the 40x ``scan-plan`` is given; the JSON keeps the criteria and
    every chosen field beside the 10x data it was chosen on.
    """
    sf = _select_fields_module()
    result = route_of(choices, criteria, matrix, shape, assumed_matrix)
    if not result.positions:
        raise ValueError("no field was chosen: loosen the criteria")
    doc = RunDocument.load(run_doc)
    params = {"criteria": _jsonable(asdict(criteria)), "notebook": "fov_experiment"}
    record = _route_record(sf, doc, result, params)
    copy = run_doc.with_name(f"{run_doc.stem}-fov.json")
    sf.write_copy(run_doc, copy, record)
    summary = {
        "schema_version": 1,
        "written_utc": _now(),
        "run_doc": run_doc.name,
        "copy": copy.name,
        "criteria": _jsonable(asdict(criteria)),
        "fields": [
            {
                "name": p.name,
                "well": p.well,
                "x_um": p.x_um,
                "y_um": p.y_um,
                "counts": p.counts,
                "measures": p.measures,
            }
            for p in result.positions
        ],
        "uncovered": result.uncovered,
    }
    out = run_doc.parent / "selection" / "fov-experiment.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    write_atomically(out, json.dumps(summary, indent=1).encode("utf-8"))
    return copy, out


# ============================================================== 6. detections and conflicts


@dataclass(frozen=True)
class Box:
    """One raw detection of a frame, before the cells stage's in-frame suppression."""

    output: str  # "m1", "m2": which model output (review file's ModelOutput ids)
    index: int
    label: str
    score: float
    box_px: tuple[float, float, float, float]  # row0, col0, row1, col1


@dataclass(frozen=True)
class Conflict:
    """Two boxes of one frame that overlap with different classes."""

    file: str
    a: Box
    b: Box
    overlap: float
    measure: str

    @property
    def key(self) -> str:
        return (
            f"{self.file}|{self.a.output}:{self.a.index}|{self.b.output}:{self.b.index}"
        )


class ConflictSource(Protocol):
    """Finds conflicts in one frame's boxes, from one model or from several.

    Pluggable: the notebook picks one by name from ``CONFLICT_SOURCES``.
    """

    name: str

    def find(self, file: str, boxes: Sequence[Box]) -> list[Conflict]: ...


def _overlap(measure: str, a: Box, b: Box) -> float:
    fn = bbox_iomin if measure == "iomin" else bbox_iou
    return float(fn(a.box_px, b.box_px))


@dataclass
class ClassesOfOneModel:
    """One model's boxes of different classes that overlap: what the cells stage's suppression decides silently.

    ``iomin`` (the intersection over the smaller box) is the suppression's own measure:
    it catches a ``single`` inside a ``doublet``, which IoU would miss.
    """

    min_overlap: float = 0.3
    measure: str = "iomin"
    output: str = "m1"
    name: str = "classes-of-one-model"

    def find(self, file: str, boxes: Sequence[Box]) -> list[Conflict]:
        mine = [b for b in boxes if b.output == self.output]
        out = []
        for i, a in enumerate(mine):
            for b in mine[i + 1 :]:
                if a.label == b.label:
                    continue
                ov = _overlap(self.measure, a, b)
                if ov >= self.min_overlap:
                    out.append(Conflict(file, a, b, ov, self.measure))
        return out


@dataclass
class TwoModels:
    """Boxes of two model outputs that overlap with different classes (v2 against v3, #736)."""

    min_overlap: float = 0.3
    measure: str = "iomin"
    first: str = "m1"
    second: str = "m2"
    name: str = "two-models"

    def find(self, file: str, boxes: Sequence[Box]) -> list[Conflict]:
        one = [b for b in boxes if b.output == self.first]
        two = [b for b in boxes if b.output == self.second]
        out = []
        for a in one:
            for b in two:
                if a.label == b.label:
                    continue
                ov = _overlap(self.measure, a, b)
                if ov >= self.min_overlap:
                    out.append(Conflict(file, a, b, ov, self.measure))
        return out


CONFLICT_SOURCES: dict[str, type] = {
    "classes-of-one-model": ClassesOfOneModel,
    "two-models": TwoModels,
}


def all_conflicts(
    source: ConflictSource, boxes_by_file: Mapping[str, Sequence[Box]]
) -> list[Conflict]:
    """Every frame's conflicts, the largest overlap first (then by file, for a stable order)."""
    found = [
        c for file, boxes in boxes_by_file.items() for c in source.find(file, boxes)
    ]
    return sorted(found, key=lambda c: (-c.overlap, c.file, c.a.index, c.b.index))


class DetectionCache:
    """Raw detections of one model per frame, kept beside the 40x run and keyed by pixel digest and model identity.

    A stand-in for #724 (each frame's detections kept before the merge) that keeps them
    before the in-frame suppression too: that is where the conflicts are.
    """

    def __init__(self, run_dir: Path, output: str, model: Any) -> None:
        self.dir = run_dir / "review" / "fov-experiment-detections" / output
        self.output = output
        self.model = model

    def boxes(
        self, frame: ScanFrame, pixels: npt.NDArray[Any], digest: str
    ) -> list[Box]:
        path = self.dir / f"{Path(frame.file).stem}.json"
        if path.exists():
            kept = json.loads(path.read_text(encoding="utf-8"))
            if (
                kept["digest"] == digest
                and kept["model_identity"] == self.model.identity
            ):
                return [self._box(d) for d in kept["detections"]]
        found = self.model.detector.detect(pixels)
        detections = [
            {
                "index": i,
                "label": d.label,
                "score": round(float(d.score), 4),
                "box_px": [
                    round(float(v), 1)
                    for v in (d.row0_px, d.col0_px, d.row1_px, d.col1_px)
                ],
            }
            for i, d in enumerate(sorted(found, key=lambda d: -d.score))
        ]
        kept = {
            "file": frame.file,
            "digest": digest,
            "model": self.model.name,
            "model_sha256": self.model.weights_sha256,
            "model_identity": self.model.identity,
            "detections": detections,
        }
        self.dir.mkdir(parents=True, exist_ok=True)
        write_atomically(path, json.dumps(kept, indent=1).encode("utf-8"))
        return [self._box(d) for d in detections]

    def cached(self, frame: ScanFrame, digest: str) -> list[Box] | None:
        path = self.dir / f"{Path(frame.file).stem}.json"
        if not path.exists():
            return None
        kept = json.loads(path.read_text(encoding="utf-8"))
        if kept["digest"] != digest or kept["model_identity"] != self.model.identity:
            return None
        return [self._box(d) for d in kept["detections"]]

    def _box(self, d: Mapping[str, Any]) -> Box:
        return Box(
            self.output,
            int(d["index"]),
            str(d["label"]),
            float(d["score"]),
            tuple(float(v) for v in d["box_px"]),
        )  # type: ignore[arg-type]


# ============================================================== 7. the review file


FieldVerdict = Literal["good", "bad", "unsure"]
BoxVerdict = Literal["right", "wrong-class", "not-an-object"]


class ReviewFile:
    """The user's judgements on a 40x scan, in ``<run>/review/fov-experiment-<reviewer>.json``.

    Shaped like analysis.md §2.11's schema 2 (field verdicts, detection verdicts keyed
    by ``(output, file, index)``) plus the conflicts' resolutions, so that it migrates to
    ``smc.analysis`` once #725 lands. Every judgement carries the frame's pixel digest:
    a judgement whose digest no longer matches its frame is stale and not counted.
    Written whole and atomically after each judgement.
    """

    def __init__(
        self, run_doc: Path, scan: Scan, reviewer: str, outputs: Mapping[str, Any]
    ) -> None:
        slug = (
            "".join(
                ch if ch.isalnum() or ch in "-_" else "-"
                for ch in reviewer.strip().lower()
            )
            or "reviewer"
        )
        self.path = run_doc.parent / "review" / f"fov-experiment-{slug}.json"
        self.data: dict[str, Any] = {
            "schema_version": 1,
            "kind": "fov-experiment-review (prototype; analysis.md §2.11 shape)",
            "reviewer": reviewer,
            "run_doc": run_doc.name,
            "scan_started_utc": _scan_started(scan),
            "outputs": dict(outputs),
            "fields": {},
            "detections": {},
            "conflicts": {},
            "exports": [],
        }
        if self.path.exists():
            kept = json.loads(self.path.read_text(encoding="utf-8"))
            if kept.get("scan_started_utc") != self.data["scan_started_utc"]:
                raise ValueError(
                    f"{self.path.name} is the review of another scan "
                    f"({kept.get('scan_started_utc')}); move it away or use another reviewer name"
                )
            for key in ("fields", "detections", "conflicts", "exports"):
                self.data[key] = kept.get(key, self.data[key])
            self.data["outputs"] = {**kept.get("outputs", {}), **dict(outputs)}

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        write_atomically(self.path, json.dumps(self.data, indent=1).encode("utf-8"))

    def judge_field(
        self, file: str, digest: str, verdict: FieldVerdict | None, note: str = ""
    ) -> None:
        if verdict is None:
            self.data["fields"].pop(file, None)
        else:
            self.data["fields"][file] = {
                "verdict": verdict,
                "note": note,
                "digest": digest,
                "judged_utc": _now(),
            }
        self.save()

    def field(self, file: str, digest: str) -> dict[str, Any] | None:
        j = self.data["fields"].get(file)
        return j if j is not None and j["digest"] == digest else None

    def judge_box(
        self,
        file: str,
        digest: str,
        box: Box,
        verdict: BoxVerdict | None,
        true_label: str | None = None,
    ) -> None:
        key = f"{box.output}|{file}|{box.index}"
        if verdict is None:
            self.data["detections"].pop(key, None)
        else:
            self.data["detections"][key] = {
                "output": box.output,
                "file": file,
                "index": box.index,
                "verdict": verdict,
                "label": box.label,
                "true_label": true_label if verdict == "wrong-class" else None,
                "score": box.score,
                "box_px": list(box.box_px),
                "digest": digest,
                "judged_utc": _now(),
            }
        self.save()

    def box(self, file: str, digest: str, box: Box) -> dict[str, Any] | None:
        j = self.data["detections"].get(f"{box.output}|{file}|{box.index}")
        return j if j is not None and j["digest"] == digest else None

    def resolve(
        self,
        conflict: Conflict,
        digest: str,
        resolution: str | None,
        label: str | None = None,
    ) -> None:
        if resolution is None:
            self.data["conflicts"].pop(conflict.key, None)
        else:
            self.data["conflicts"][conflict.key] = {
                "file": conflict.file,
                "a": asdict(conflict.a),
                "b": asdict(conflict.b),
                "overlap": round(conflict.overlap, 4),
                "measure": conflict.measure,
                "resolution": resolution,
                "label": label,
                "digest": digest,
                "judged_utc": _now(),
            }
        self.save()

    def resolution(self, conflict: Conflict, digest: str) -> dict[str, Any] | None:
        j = self.data["conflicts"].get(conflict.key)
        return j if j is not None and j["digest"] == digest else None

    def counts(self) -> dict[str, int]:
        verdicts = [j["verdict"] for j in self.data["fields"].values()]
        return {
            "good": verdicts.count("good"),
            "bad": verdicts.count("bad"),
            "unsure": verdicts.count("unsure"),
            "boxes judged": len(self.data["detections"]),
            "conflicts resolved": len(self.data["conflicts"]),
        }


# ============================================================== 8. NIS


def nis_positions(
    scan: Scan, frames: Sequence[ScanFrame], profile: Profile
) -> tuple[list[NisPosition], str, list[str]]:
    """The good 40x frames as NIS positions: the frame's readback XY, its Z and autofocus offset as ``route`` gives a stop.

    The offset goes through ``route.focus.stop_focus`` with the profile's factors and
    limits, so a frame taken with the focus on the cells gets the cells' plane's
    offset, or none (m3 §26). The mode is ``nis-export``'s: offsets only when every
    position has one, else Z when every position has one, else XY alone.
    """
    factors = dict(profile.autofocus.offset_per_um)
    limits = profile.safety.autofocus_offset_soft_limits
    stops = []
    notes: list[str] = []
    for frame in frames:
        focus = stop_focus(
            frame, objective=scan.plan.objective, factors=factors, offset_limits=limits
        )
        stops.append((frame, focus))
    if stops and all(f.pfs_offset is not None for _, f in stops):
        mode = "pfs-offset"
    elif stops and all(f.z_um is not None for _, f in stops):
        mode = "z"
    else:
        mode = "none"
    derived = sum(f.derived is not None for _, f in stops)
    if mode == "pfs-offset" and derived:
        notes.append(
            f"{derived} of {len(stops)} offsets were derived from the scan's lock offset and the "
            "cells' plane with the profile's factor, never read locked"
        )
    positions = [
        NisPosition(
            name=f"{frame.well}_{Path(frame.file).stem}",
            x_um=frame.x_um,
            y_um=frame.y_um,
            z_um=focus.z_um if mode != "none" else None,
            pfs_offset=focus.pfs_offset if mode == "pfs-offset" else None,
        )
        for frame, focus in stops
    ]
    return positions, mode, notes


def write_nis(path: Path, positions: Sequence[NisPosition]) -> bytes:
    """Encode, write atomically, and read the file back: a list that does not decode is never left."""
    data = encode(list(positions))
    back = decode(data)
    if len(back) != len(positions):
        raise ValueError(
            f"the XML decodes to {len(back)} positions, not {len(positions)}"
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    write_atomically(path, data)
    return data


# ============================================================== helpers


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _scan_started(scan: Scan) -> str | None:
    record = scan.document.provider("scan")
    return (
        None
        if record is None or record.started_utc is None
        else record.started_utc.isoformat()
    )


def _jsonable(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, Path):
        return value.name
    return value


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def frames_in_order(scan: Scan) -> list[ScanFrame]:
    return list(scan.frames())


def as_iterable(x: Iterable[Any]) -> list[Any]:
    return list(x)


__all__ = [
    "CONFLICT_SOURCES",
    "REASON_TEXT",
    "Box",
    "Candidate",
    "ClassesOfOneModel",
    "Conflict",
    "Criteria",
    "DetectionCache",
    "ReviewFile",
    "TwoModels",
    "WellChoice",
    "all_conflicts",
    "choose",
    "field_corners",
    "final_selection",
    "imaging_matrix",
    "nis_positions",
    "order_trajectory",
    "pixel_size_of",
    "profile_of",
    "route_of",
    "trajectory",
    "well_outline",
    "write_nis",
    "write_selection",
]

_ = field  # dataclasses.field kept for later fields with defaults


# ============================================================== 9. the 40x final selection


GOALS: dict[str, dict[str, float]] = {
    "most singles": {"single": 1.0},
    "most doublets": {"doublet": 1.0},
    "most cells (single + doublet)": {"single": 1.0, "doublet": 1.0},
}


@dataclass(frozen=True)
class FinalParams:
    """How the final fields are picked among the 40x frames (the 40x stage's job)."""

    weights: Mapping[str, float]
    min_target: int = 1
    max_debris: int | None = None
    allocation: str = "most-overall"
    total_fields: int = 20
    per_well: int = 10
    only_good: bool = False
    edge_margin_um: float = 20.0
    score_min: float = 0.5
    max_overlap: float = 0.7


@dataclass
class FrameRating:
    frame: ScanFrame
    counts: dict[str, int]
    edge: int
    score: float
    target: int
    verdict: str | None
    reason: str = ""
    rank: int | None = None


def objects_of(
    file: str,
    digest: str,
    boxes: Sequence[Box],
    review: ReviewFile,
    shape: tuple[int, int],
    edge_px: float,
    score_min: float,
    max_overlap: float,
) -> tuple[list[tuple[Box, str]], list[tuple[Box, str]]]:
    """The objects of one frame, one label each, with the user's corrections; (counted, in the edge band).

    A resolved conflict decides first (which box is kept, with which label); the other boxes
    go through the cells stage's own suppression (``select_survivors``, intersection over the
    smaller box, the more confident kept); then a box judged ``not-an-object`` is dropped and
    one judged ``wrong-class`` takes its true label. A box whose centre lies within the edge
    margin of the frame is in the edge band and not counted.
    """
    from smc.plugins.cells.overlap import OverlapCandidate, select_survivors

    keep: set[tuple[str, int]] = set()
    drop: set[tuple[str, int]] = set()
    relabel: dict[tuple[str, int], str] = {}
    for j in review.data["conflicts"].values():
        if j["file"] != file or j["digest"] != digest:
            continue
        a, b = (j["a"]["output"], j["a"]["index"]), (j["b"]["output"], j["b"]["index"])
        r = j["resolution"]
        if r == "a":
            keep.add(a)
            drop.add(b)
        elif r == "b":
            keep.add(b)
            drop.add(a)
        elif r == "both":
            keep.update((a, b))
        elif r == "neither":
            drop.update((a, b))
    for j in review.data["detections"].values():
        if j["file"] != file or j["digest"] != digest:
            continue
        k = (j["output"], j["index"])
        if j["verdict"] == "not-an-object":
            drop.add(k)
        elif j["verdict"] == "wrong-class" and j.get("true_label"):
            relabel[k] = j["true_label"]
            keep.add(k)
        elif j["verdict"] == "right":
            keep.add(k)
    pool = [
        b
        for b in boxes
        if (b.output, b.index) not in drop
        and ((b.output, b.index) in keep or b.score >= score_min)
    ]
    forced = [b for b in pool if (b.output, b.index) in keep]
    rest = [b for b in pool if (b.output, b.index) not in keep]
    cands = [
        OverlapCandidate(ref=i, bbox=b.box_px, score=b.score)
        for i, b in enumerate(rest)
    ]
    cands += [
        OverlapCandidate(
            ref=len(rest) + i, bbox=b.box_px, score=b.score, protected=True
        )
        for i, b in enumerate(forced)
    ]
    kept, _ = select_survivors(cands, max_overlap, prefer="score")
    allb = rest + forced
    survivors = [allb[i] for i in sorted(i for i in kept if isinstance(i, int))]
    height, width = shape
    counted, band = [], []
    for b in survivors:
        label = relabel.get((b.output, b.index), b.label)
        r = (b.box_px[0] + b.box_px[2]) / 2.0
        c = (b.box_px[1] + b.box_px[3]) / 2.0
        inside = (
            edge_px <= c <= width - 1 - edge_px and edge_px <= r <= height - 1 - edge_px
        )
        (counted if inside else band).append((b, label))
    return counted, band


def final_selection(
    frames: Sequence[ScanFrame],
    boxes_of: Callable[[ScanFrame], Sequence[Box] | None],
    digest_of: Callable[[ScanFrame], str],
    review: ReviewFile,
    params: FinalParams,
    shape: tuple[int, int],
    um_per_px: float,
) -> list[FrameRating]:
    """Rate every detected 40x frame by the goal's weights and pick the final fields by the allocation."""
    edge_px = params.edge_margin_um / um_per_px
    ratings: list[FrameRating] = []
    for f in frames:
        boxes = boxes_of(f)
        if boxes is None:
            continue
        dig = digest_of(f)
        counted, band = objects_of(
            f.file,
            dig,
            boxes,
            review,
            shape,
            edge_px,
            params.score_min,
            params.max_overlap,
        )
        counts: dict[str, int] = {}
        for _, label in counted:
            counts[label] = counts.get(label, 0) + 1
        score = sum(params.weights.get(k, 0.0) * v for k, v in counts.items())
        target = sum(v for k, v in counts.items() if params.weights.get(k, 0.0) > 0)
        j = review.field(f.file, dig)
        r = FrameRating(
            f, counts, len(band), score, target, j["verdict"] if j else None
        )
        if r.verdict == "bad":
            r.reason = "judged bad"
        elif params.only_good and r.verdict != "good":
            r.reason = "not judged good"
        elif target < params.min_target:
            r.reason = "too few of the goal's classes"
        elif (
            params.max_debris is not None
            and counts.get("debris", 0) > params.max_debris
        ):
            r.reason = "too much debris"
        else:
            r.reason = "eligible"
        ratings.append(r)
    pool = sorted(
        (r for r in ratings if r.reason == "eligible"),
        key=lambda r: (-r.score, -r.target, r.counts.get("debris", 0)),
    )
    per: dict[str, int] = {}
    chosen: list[FrameRating] = []
    for r in pool:
        if params.allocation == "most-overall" and len(chosen) >= params.total_fields:
            break
        if per.get(r.frame.well, 0) >= params.per_well:
            continue
        per[r.frame.well] = per.get(r.frame.well, 0) + 1
        r.reason = "final"
        chosen.append(r)
    # The visiting order: the scan's own order (it is the stage's path already).
    order = {f.file: i for i, f in enumerate(frames)}
    for rank, r in enumerate(sorted(chosen, key=lambda r: order[r.frame.file])):
        r.rank = rank
    return ratings
