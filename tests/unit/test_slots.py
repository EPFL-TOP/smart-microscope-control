"""The slot models (m3 §3): what every stage reads and writes must round-trip and refuse the unknown.

One table of samples drives the checks that must hold for every model, so that
a model added later cannot dodge them: the first test fails until it has a row.
A sample is the JSON form of a result, written by hand: ``full`` has every
optional field filled and ``sparse`` has every optional ``None``.
"""

from __future__ import annotations

import ast
import copy
import json
import math
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import useq
from pydantic import BaseModel, ValidationError

import smc
from smc.plugins import slots
from smc.plugins.slots import (
    EDGE_WORDS,
    IMAGE_SIDES,
    AlgorithmUse,
    AnchorTry,
    CameraCalibration,
    Cell,
    CellFocusResult,
    CellsFile,
    CellsResult,
    CheckedWell,
    CorrectionRecord,
    DensityResult,
    DensityWell,
    EdgeTexture,
    FailedField,
    FieldFocus,
    FieldTiming,
    FocusAnchor,
    FocusMapUse,
    FocusSweep,
    LatticeFit,
    MeasuredOffset,
    NisExportResult,
    ObjectiveOffsetsResult,
    ObjectiveShiftResult,
    OffsetFromFocus,
    OffsetWell,
    OperatorFocus,
    PlannedField,
    PlanSelection,
    PlateCheck,
    PlateCheckResult,
    PlateResult,
    ReportResult,
    RoutePosition,
    RouteResult,
    ScanFrame,
    ScanPlanResult,
    ScanResult,
    ShiftEdge,
    ShiftWell,
    SlotValue,
    SweepSoFar,
    TargetMeasure,
    TimelapseCheckpoint,
    TimelapseResult,
    TimingsResult,
    TrackStepRecord,
    Visit,
    WallFrame,
    WallImages,
    WallTouch,
    WellFit,
    WellObject,
    WellObjectsResult,
    WellPlane,
    WellPlanesCheckpoint,
    WellPlanesResult,
    WellRef,
    WellTiming,
    holder_estimate,
    refuse_image_side,
    well_geometry,
    why_words,
)
from smc.plugins.slots.plate import ORIENTATION_DEG, PlateOrientation

Sample = tuple[dict[str, Any], dict[str, Any]]  # (full, sparse)

_MATRIX = [[0.275, 0.0], [0.0, -0.275]]

_REF = {"well": "A1", "x_um": 1234.5, "y_um": -987.6}
_FIT = {
    "score": 0.93,
    "polarity": 1,
    "runner_up": "B2",
    "margin": 0.12,
    "n_samples": 40,
    "n_inside": 31,
    "notes": ["two samples on the rim"],
}
_WALL_FRAME: dict[str, Any] = {
    "side": "+X",
    "x_um": 17967.4,
    "y_um": -9737.3,
    "n_points": 173,
    "frames": 3,
    "file": "B3_+X.tif",
}
_WELL_FIT: dict[str, Any] = {
    "well": "B3",
    "recorded_xy_um": [10200.0, -9700.0],
    "center_xy_um": [10182.0, -10087.9],
    "diameter_um": 15298.0,
    "size_error": -0.0194,
    "rms_um": 41.9,
    "n_points": 696,
    "walls": [
        _WALL_FRAME,
        {**_WALL_FRAME, "side": "+Y", "y_um": -2337.6, "frames": 2},
        {**_WALL_FRAME, "side": "-X", "x_um": 2468.0},
        {**_WALL_FRAME, "side": "-Y", "y_um": -17738.5},
    ],
}
_WALLS: dict[str, Any] = {
    "objective": "Nikon 10X Plan Fluor",
    "pixel_size_um": 1.1,
    "image_shape_px": [1412, 1412],
    "search_um": 3900.0,
    "wells": [_WELL_FIT],
    "frames": 11,
    "folder": "plate-walls/0123456789ab",
    "elapsed_s": 64.5,
}
_PLATE: dict[str, Any] = {
    "assumed": ["well pitch from the plate definition"],
    "plate": "96-well",
    "a1_center_xy_um": [1234.5, -987.6],
    "rotation_deg": 0.25,
    "method": "references",
    "residual_um": 12.5,
    "scale_error": 0.002,
    "n_refs": 2,
    "refs": [_REF, {"well": "H12", "x_um": 100000.0, "y_um": -63000.0}],
    "fit": _FIT,
    "walls": _WALLS,
    "objective": "Nikon 10X Plan Fluor",
}

_CALIBRATION: dict[str, Any] = {
    "assumed": ["rotation of the stage taken as 0"],
    "objective": "Nikon 40X Plan Fluor ELWD",
    "image_shape_px": [1200, 1412],
    "matrix_um_per_px": _MATRIX,
    "pixel_size_um": 0.275,
    "rotation_deg": 1.5,
    "mirrored": False,
    "residual_um": 0.05,
    "response": 0.8,
    "return_error_um": 0.2,
    "step_um": 20.0,
    "reused_from": "camera-calibration of 2026-10-20",
}
_PLANNED = {
    "well": "A1",
    "index": 3,
    "name": "A1_0003",
    "x_um": 1100.5,
    "y_um": -990.25,
}
_PLANNED_STOP = {**_PLANNED, "stop": "A1-07"}
_SELECTION: dict[str, Any] = {
    "run_doc": "runs/run-10x.json",
    "route_attempt": "0123456789ab",
    "measured": "2026-11-26T08:15:02+00:00",
    "selector": "low-mag-survey",
    "source_objective": "Nikon 10X Plan Fluor",
    "shift_um": [-37.5, 12.25],
    "wells_without_fields": ["C4"],
    "fields_left_out": 3,
}
_PLATE_PLAN = useq.WellPlatePlan(
    plate=useq.WellPlate.from_str("96-well"),
    a1_center_xy=(1000.0, 2000.0),
    rotation=0.5,
    selected_wells=([1, 0], [2, 2]),
    well_points_plan=useq.GridRowsColumns(
        rows=2, columns=3, overlap=(10.0, 10.0), fov_width=388.3, fov_height=330.0
    ),
).model_dump(mode="json")
_SCAN_PLAN: dict[str, Any] = {
    "assumed": [],
    "plate_plan": _PLATE_PLAN,
    "wells": ["B3", "A3"],
    "objective": "Nikon 40X Plan Fluor ELWD",
    "pixel_size_um": 0.275,
    "matrix_um_per_px": _MATRIX,
    "matrix_source": "camera-calibration",
    "image_shape_px": [1200, 1412],
    "fov_um": [388.3, 330.0],
    "overlap": 0.1,
    "rows": 2,
    "columns": 3,
    "fields": [_PLANNED],
    "estimate_s": 1830.5,
    "estimate_without_autofocus_s": 1790.25,
    "plate_objective": "Nikon 10X Plan Fluor",
    "objective_shift_um": [-37.5, 12.25],
    "calibration_from": "cal-40x.json",
    "calibration_measured": "2026-11-10T19:50:30+00:00",
}

_FRAME: dict[str, Any] = {
    "well": "A1",
    "index": 0,
    "name": "A1_0000",
    "file": "scan/0123456789ab/A1_0000.tif",
    "x_um": 1000.5,
    "y_um": 2000.25,
    "z_um": 1500.0,
    "focus": "locked",
    "pfs_offset": 512.0,
    "t_s": 12.5,
}
_SWEEP: dict[str, Any] = {
    "score": "brenner",
    "centre_um": 1500.0,
    "z_um": [1499.0, 1500.0, 1501.0],
    "scores": [0.12, 0.31, 0.2],
    "outcome": "peak",
    "best_z_um": 1500.2,
}
_WELL_PLANE_REFERENCE: dict[str, Any] = {
    "well": "B2",
    "source": "reference",
    "z_um": 1500.0,
    "pfs_offset": 120.0,
}
_WELL_PLANE: dict[str, Any] = {
    "well": "B3",
    "source": "sweep",
    "z_um": 1515.1,
    "pfs_offset": 270.0,
    "dz_um": 15.2,
    "sweep": _SWEEP,
    "asked": "confirm",
}
_WELL_PLANES: dict[str, Any] = {
    "assumed": ["the sweep's ±30 µm at 2 µm is assumed, not measured at 10x"],
    "objective": "10x",
    "reference": "B2",
    "planes": [_WELL_PLANE_REFERENCE, _WELL_PLANE],
}
_SWEEP_SO_FAR: dict[str, Any] = {
    "well": "B3",
    "score": "brenner",
    "centre_um": 1500.0,
    "z_um": [1499.0, 1500.0, 1501.0],
    "scores": [0.12, 0.31, 0.2],
    "left_out_um": [1502.0, 1504.0],
    "best_z_um": 1500.2,
    "error": "2 planes next to the peak at 1500.20 µm did not land",
}
_WELL_PLANES_CHECKPOINT: dict[str, Any] = {
    "planes": [_WELL_PLANE_REFERENCE],
    "asked_well": "B3",
    "asked": "confirm",
    "sweep": _SWEEP,
    "dz_um": 15.2,
    "sweep_offset": 270.0,
    "left_z_um": 1515.1,
    "range_um": 30.0,
    "failed_sweep": _SWEEP_SO_FAR,
}
_FIELD_FOCUS: dict[str, Any] = {
    "source": "swept",
    "sweep": _SWEEP,
    "dz_um": 0.2,
    "frame_score": 0.3,
    "duration_s": 0.25,
}
#: A field whose Z came from the 10x lock map (m3 §21.12.4), with its check sweep
#: around the map's Z (``map_check_every``): the full sample of ``FieldFocus``.
_FIELD_FOCUS_MAP: dict[str, Any] = {
    "source": "map",
    "sweep": {**_SWEEP, "centre_um": 1500.25},
    "dz_um": 0.0,
    "frame_score": 0.3,
    "duration_s": 0.5,
    "map_z_um": 1581.5,
    "anchor_um": -81.25,
}
#: The same field without a check: its frame at the map's Z, no sweep.
_FIELD_FOCUS_MAP_UNCHECKED: dict[str, Any] = {
    **_FIELD_FOCUS_MAP,
    "sweep": None,
    "duration_s": 0.05,
}
_ANCHOR_TRY: dict[str, Any] = {
    "name": "B4_0771",
    "x_um": 1000.5,
    "y_um": 2000.25,
    "map_z_um": 1581.5,
    "sweep": {**_SWEEP, "centre_um": 1500.25},
    "error": None,
}
#: A try whose move landed and whose sweep failed: its readback, no sweep.
_ANCHOR_TRY_FAILED: dict[str, Any] = {
    **_ANCHOR_TRY,
    "name": "B4_0772",
    "sweep": None,
    "error": "FocusDriveOffTarget: Z read 1499.20 µm after a move to 1500.00 µm",
}
#: A try whose move failed: nothing read.
_ANCHOR_TRY_UNMOVED: dict[str, Any] = {
    "name": "B4_0773",
    "x_um": None,
    "y_um": None,
    "map_z_um": None,
    "sweep": None,
    "error": "SafetyRefusedError: the move is outside the soft limits",
}
_FOCUS_ANCHOR: dict[str, Any] = {
    "well": "B4",
    "source": "swept",
    "anchor_um": -81.25,
    "tries": [_ANCHOR_TRY, _ANCHOR_TRY_FAILED],
    "duration_s": 17.5,
}
#: A well the operator did not focus in, whose sweeps found no peak (m3 §21.12.2
#: D23, #688): not scanned, so it has no anchor.
_FOCUS_ANCHOR_NONE: dict[str, Any] = {
    "well": "C3",
    "source": "none",
    "anchor_um": None,
    "tries": [_ANCHOR_TRY_FAILED, _ANCHOR_TRY_UNMOVED],
    "duration_s": 3.5,
}
_FOCUS_MAP_USE: dict[str, Any] = {
    "run_doc": "C:/runs/2026-11-24/run-10x.json",
    "scan_attempt": "b50d0123abcd",
    "measured": "2026-11-24T13:40:05+00:00",
    "start_anchor_um": -81.75,
    "start_well": "B4",
    "anchors": [
        _FOCUS_ANCHOR,
        {
            "well": "C4",
            "source": "start",
            "anchor_um": -81.75,
            # A flat sweep's best_z_um is None: the start anchor's try is a
            # failed one, whose None is the sweep's (by design).
            "tries": [{**_ANCHOR_TRY_FAILED, "name": "C4_0771"}],
            "duration_s": 0.5,
        },
    ],
}
#: The operator's focus in a well the scan asked for (m3 §21.12.8 D25): every
#: number a different one, so that a field swapped for another reads as a
#: different record; the anchor is z_um - map_z_um = -9.25.
_OPERATOR_FOCUS: dict[str, Any] = {
    "x_um": 9100.5,
    "y_um": 50.25,
    "z_um": 1572.25,
    "map_z_um": 1581.5,
}
#: A well no sweep anchored, focused by the operator when the scan asked: its
#: tries are the "none" anchor's, kept (D25).
_FOCUS_ANCHOR_OPERATOR: dict[str, Any] = {
    **_FOCUS_ANCHOR_NONE,
    "well": "C5",
    "source": "operator",
    "anchor_um": -9.25,
    "tries": [{**_ANCHOR_TRY_FAILED, "name": "C5_0771"}],
    "operator": _OPERATOR_FOCUS,
}
#: A checkpoint an ``unanchored=ask`` attempt ended with (D24): C3 waits for the
#: operator's focus (a well not reached yet, so no anchor of its own here: a
#: "none" anchor's None would empty the full sample), C5 already holds it.
_FOCUS_MAP_USE_ASKED: dict[str, Any] = {
    **_FOCUS_MAP_USE,
    "anchors": [*_FOCUS_MAP_USE["anchors"], _FOCUS_ANCHOR_OPERATOR],
    "asked_well": "C3",
}
#: One field's time (m3 §31): every part a different number, so that a part
#: swapped for another in a model reads as a different record (FM-157).
_FIELD_TIMING: dict[str, Any] = {
    "move_s": 0.125,
    "focus_s": 0.0625,
    "snap_s": 0.375,
    "write_s": 0.1875,
}
#: A well's four parts summed over two of its fields (m3 §31.3).
_WELL_TIMING: dict[str, Any] = {
    "well": "A1",
    "fields": 2,
    "move_s": 0.25,
    "focus_s": 0.125,
    "snap_s": 0.75,
    "write_s": 0.375,
}
#: A frame of a scan that ran the focus on the cells (m3 §21.6), that
#: records its place in its well (m3 §8, #430) and where its time went (m3
#: §31): the full sample of ``ScanFrame``.
_FRAME_FOCUSED: dict[str, Any] = {
    **_FRAME,
    "z_um": 1500.2,
    "cell_focus": _FIELD_FOCUS,
    "well_dx_um": 12.5,
    "well_dy_um": -7.25,
    "timing": _FIELD_TIMING,
}
_CELL_FOCUS: dict[str, Any] = {
    "assumed": [],
    "folder": "cell-focus/0123456789ab",
    "objective": "Nikon 40X Plan Fluor ELWD",
    "x_um": 1000.5,
    "y_um": 2000.25,
    "autofocus": "locked",
    "pfs_offset": 512.0,
    "sweep": _SWEEP,
    "files": [
        "cell-focus/0123456789ab/000.tif",
        "cell-focus/0123456789ab/001.tif",
        "cell-focus/0123456789ab/002.tif",
    ],
    "best_file": "cell-focus/0123456789ab/best.tif",
    "z_um": 1500.2,
    "relocked": True,
}
_FAILED = {
    "well": "A1",
    "index": 1,
    "name": "A1_0001",
    "x_um": 1100.0,
    "y_um": 2000.0,
    "error": "HardwareError: the stage did not answer",
}
_SCAN: dict[str, Any] = {
    "assumed": [],
    "folder": "scan/0123456789ab",
    "objective": "Nikon 40X Plan Fluor ELWD",
    "pixel_size_um": 0.275,
    "matrix_um_per_px": _MATRIX,
    "image_shape_px": [1200, 1412],
    "exposure_ms": 10.0,
    "frames": [_FRAME],
    "failed": [_FAILED],
}

_CELL: dict[str, Any] = {
    "well": "A1",
    "x_um": 1010.5,
    "y_um": 2010.25,
    "label": "single",
    "score": 0.91,
    "frame": 0,
    "box_px": [100.0, 200.0, 140.5, 240.5],
}
_CELLS_FILE = {"schema_version": 1, "cells": [_CELL]}
_CELLS: dict[str, Any] = {
    "assumed": [],
    "file": "cells/0123456789ab.json",
    "model": "cell-classes-v2",
    "model_sha256": "0" * 64,
    "model_identity": "0" * 64 + "+" + "1" * 64,
    "model_runs_on": "local:cpu",
    "classes": ["single", "doublet", "debris"],
    "device": "cpu",
    "score_threshold": 0.5,
    "merge_radius_um": 8.0,
    "frames": 12,
    "counts": {"A1": {"single": 1, "doublet": 0, "debris": 0}},
    "merged": 3,
    "seconds_per_frame": 0.34,
}

_DENSITY_WELL: dict[str, Any] = {
    "well": "A1",
    "fields": 305,
    "failed_fields": 2,
    "area_mm2": 31.2,
    "counts": {"single": 40, "doublet": 3},
    "outside_well": 5,
    "per_mm2": {"single": 1.28, "doublet": 0.09},
}
_DENSITY: dict[str, Any] = {
    "assumed": [],
    "labels": ["single", "doublet"],
    "area_grid_um": 50.0,
    "wells": [_DENSITY_WELL],
}
_STOP: dict[str, Any] = {
    "order": 0,
    "well": "A1",
    "name": "A1_0003",
    "x_um": 1100.5,
    "y_um": -990.25,
    "z_um": 1500.0,
    "pfs_offset": 512.0,
    "counts": {"single": 2},
}
#: A stop whose offset route derived for the cells' plane (m3 §26.3): a lock at
#: 5388, the frame 3.0 µm from it and a factor of 112.6 give 5050 (5050.2, rounded).
_OFFSET_FROM_FOCUS: dict[str, Any] = {
    "lock_offset": 5388.0,
    "dz_um": -3.0,
    "offset_per_um": 112.6,
}
_STOP_DERIVED: dict[str, Any] = {
    **_STOP,
    "pfs_offset": 5050.0,
    "offset_from_focus": _OFFSET_FROM_FOCUS,
}
#: The selector a route ran, every default resolved (m5 §30.12 D54).
_ALGORITHM_USE: dict[str, Any] = {
    "name": "most-cells",
    "params": {"min_cells": 1, "candidate_step_fraction": 0.5},
}
_ROUTE: dict[str, Any] = {
    "assumed": [],
    "objective": "Nikon 40X Plan Fluor ELWD",
    "matrix_um_per_px": _MATRIX,
    "image_shape_px": [1200, 1412],
    "fov_um": [388.3, 330.0],
    "labels": ["single"],
    "positions": [_STOP, {**_STOP_DERIVED, "order": 1}],
    "uncovered": {"A1": 0},
    "distance_um": 9000.0,
    "travel_s": 1.5,
    "selector": _ALGORITHM_USE,
    "orderer": {"name": "nearest", "params": {}},
}
_TIMINGS: dict[str, Any] = {
    "assumed": ["refocus_ms assumed from the autofocus datasheet"],
    "move_overhead_ms": 30.0,
    "move_ms_per_mm": 12.5,
    "refocus_ms": 250.0,
    "snap_ms": 100.0,
    "channel_ms": {"DAPI": 120.0},
    "channel_switch_ms": 80.0,
    "samples": 8,
}
_REPORT = {"assumed": [], "file": "report/0123456789ab.html"}
_NIS = {
    "assumed": [],
    "file": "nis/0123456789ab.xml",
    "positions": 12,
    "z_mode": "pfs-offset",
}
# One well measured under the registration's objective and again under a target
# (m3 §20.4): the delta is the fit's centre minus the origin, by hand.
_OFFSET_WELL: dict[str, Any] = {
    "well": "B3",
    "origin_xy_um": [10187.0, -10090.4],
    "delta_xy_um": [-5.0, 2.5],
    "fit": {**_WELL_FIT, "recorded_xy_um": [10187.0, -10090.4]},
}
_OFFSET_TARGET: dict[str, Any] = {
    "objective": "Nikon 10X Plan Fluor",
    "calibration": "cal-10x.json",
    "calibration_measured": "2026-11-09T10:15:03+00:00",
    "pixel_size_um": 1.1,
    "z_after_turn_um": 4195.2,
    "wells": [_OFFSET_WELL],
    "shift_xy_um": [-5.0, 2.5],
    "spread_um": 0.0,
    "max_spread_um": 5.5,
    "frames": 44,
    "folder": "objective-offsets/0123456789ab/1",
}
_MEASURED_OFFSET: dict[str, Any] = {
    "objective": "Nikon 10X Plan Fluor",
    "xy_offset_um": [-5.0, 2.5],
}
_CHECKED_WELL: dict[str, Any] = {
    "well": "B3",
    "registered_xy_um": [10182.0, -10087.9],
    "expected_xy_um": [10144.5, -10075.65],
    "fit": {**_WELL_FIT, "recorded_xy_um": [10144.5, -10075.65]},
    "difference_xy_um": [-14.45, -28.41],
    "distance_um": 31.87,
}
_PLATE_CHECK: dict[str, Any] = {
    "checked_utc": "2026-11-17T14:05:12+00:00",
    "plate": "96-well",
    "plate_objective": "Nikon 10X Plan Fluor",
    "objective": "Nikon 40X Plan Fluor ELWD",
    "shift_um": [-37.5, 12.25],
    "wells": [_CHECKED_WELL],
    "worst_um": 31.87,
    "max_shift_um": 25.0,
    "turn_deg": -0.0562,
    "slide_xy_um": [-15.57, 0.3],
    "frames": 16,
    "folder": "plate-check/0123456789ab",
    "elapsed_s": 19.8,
}
_PLATE_CHECK_RESULT: dict[str, Any] = {
    "assumed": ["the plate was checked under Nikon 40X Plan Fluor ELWD"],
    "check": _PLATE_CHECK,
}
_OBJECTIVE_OFFSETS: dict[str, Any] = {
    "assumed": ["the offsets are for the magnifier lever as it was during this run"],
    "plate_objective": "Nikon 4X Plan Fluor",
    "reference": "Nikon 4X Plan Fluor",
    "reference_in_profile": True,
    "measures": [_OFFSET_TARGET],
    "offsets": [_MEASURED_OFFSET],
    "objective_in_place": "Nikon 10X Plan Fluor",
    "elapsed_s": 61.5,
}
# What the texture of an edge's two frames said (m3 §34.8.3).
_EDGE_TEXTURE: dict[str, Any] = {
    "shift_xy_um": [16.9, -43.0],
    "peak": 0.35,
    "ratio": 2.76,
    "problem": "the texture does not tell: the best match is 1.2 times the next",
}
# One edge of B3 imaged at the 10x and then at the 40x where the stage was (m3 §34.3).
_SHIFT_EDGE: dict[str, Any] = {
    "side": "+Y",
    "first": "origin",
    "origin": {**_WALL_FRAME, "side": "+Y", "y_um": -2337.6, "frames": 2},
    "target": {**_WALL_FRAME, "side": "+Y", "y_um": -2337.6, "frames": 1},
    "moved_um": 0.0,
    "problem": "the wall's frame at the target was taken again",
    "texture": _EDGE_TEXTURE,
}
_SHIFT_WELL: dict[str, Any] = {
    "well": "B3",
    "edges": [_SHIFT_EDGE, {**_SHIFT_EDGE, "side": "-X", "first": "target"}],
    "origin_centre_xy_um": [10182.0, -10087.9],
    "target_centre_xy_um": [10198.0, -10127.9],
    "radius_um": 3199.95,
    "rms_um": 0.18,
    "shift_xy_um": [16.0, -40.0],
    "problem": "one edge was walked at the target",
    "walls_shift_xy_um": [-48.1, 51.2],
}
_OBJECTIVE_SHIFT: dict[str, Any] = {
    "assumed": ["only B3 gave a shift: no second well checked it"],
    "origin": "Nikon 10X S Fluor",
    "target": "Nikon 40X Plan Fluor ELWD",
    "wells": [_SHIFT_WELL],
    "shift_xy_um": [16.0, -40.0],
    "spread_um": 0.4,
    "max_spread_um": 5.0,
    "problem": "C3's edge +Y was not found at the target",
    "profile_xy_um": [15.0, -38.5],
    "calibration_origin": "the run document",
    "calibration_target": "calibrations/position-3.json",
    "frames": 8,
    "folder": "objective-shift/0123456789ab",
    "elapsed_s": 42.0,
    "measured_from": "texture",
}

_TRACK_STEP = {
    "dx_px": -12.5,
    "dy_px": 6.25,
    "dz_planes": 0.5,
    "state": "tracking",
    "rois": [{"col0_px": 10.0, "row0_px": 20.0, "col1_px": 200.0, "row1_px": 220.0}],
    "took_s": 0.04,
}
_CORRECTION = {
    "step_um": [12.0, -6.0, 1.25],
    "applied_um": [12.0, -6.0, 1.25],
    "clamped": False,
}
_VISIT = {
    "t": 1,
    "position": "B4_1",
    "target_um": [-40488.0, 22494.0, 12.5],
    "readback_um": [-40488.02, 22494.01, 12.5],
    "drift_um": [12.0, -6.0, 0.0],
    "files": [
        "timelapse/0123456789ab/B4_1/t0001_DAPI.tif",
        "timelapse/0123456789ab/B4_1/t0001_FITC.tif",
    ],
    "started_s": 600.0,
    "took_s": 3.5,
    "late_s": 1.5,
    "step": _TRACK_STEP,
    "correction": _CORRECTION,
    "problem": "the tracker failed (RuntimeError: no answer)",
}
_TIMELAPSE_CHECKPOINT = {
    "token": "0123456789ab",
    "time_points_done": 2,
    "drift_um": {"B4_1": [12.0, -6.0, 0.0]},
    "epochs": {"B4_1": 1},
    "stopped_at": [2, "B4_1"],
}
_TIMELAPSE = {
    "assumed": ["the light source was not switched off"],
    "folder": "timelapse/0123456789ab",
    "positions": ["B4_1", "B4_2"],
    "channels": ["DAPI", "FITC"],
    "time_points_planned": 3,
    "time_points_done": 3,
    "overruns": [[1, 1.5]],
    "drift_um": {"B4_1": [12.0, -6.0, 0.0], "B4_2": [11.5, -6.5, 0.0]},
    "tracker": "synthetic",
    "tracker_identity": "synthetic:phase-correlation:v1",
    "tracked": {"B4_1": "tracking", "B4_2": "off"},
    "pixel_size_um": 0.65,
    "calibration_objective": "Nikon 10X S Fluor",
    "visits": 6,
    "visits_failed": 2,
    "first_failure": [1, "B4_2", "outside the soft limits"],
}
_WELL_OBJECT: dict[str, Any] = {
    "well": "B2",
    "x_um": -7003.0,
    "y_um": 3282.0,
    "diameter_um": 480.0,
    "depth": 0.96,
}
#: The objects of each scanned well (timelapse §4.4 D45): the detection with its defaults
#: resolved, the scan's objective, the wells looked at and what was not looked at.
_WELL_OBJECTS: dict[str, Any] = {
    "assumed": ["the objects are the dark parts that the detection finds"],
    "detector": {
        "name": "dark-objects",
        "params": {"background_sigma_um": 500.0, "min_contrast": 0.15},
    },
    "objective": "Fluar 5x/0.25 M27",
    "wells": ["B2", "B3"],
    "objects": [_WELL_OBJECT, {**_WELL_OBJECT, "well": "B3", "depth": 0.5}],
    "notes": ["B3: 2 frames could not be read"],
}

#: Every model of ``smc.plugins.slots`` with a full and a sparse sample. A module
#: that lands later adds its rows here (the first test fails until it does).
SAMPLES: dict[type[BaseModel], Sample] = {
    WellRef: (_REF, _REF),
    WallTouch: (
        {"well": "A1", "side": "-X", "x_um": 1200.5, "y_um": -980.0},
        {"well": "A1", "side": "-X", "x_um": 1200.5, "y_um": -980.0},
    ),
    LatticeFit: (
        _FIT,
        {
            "score": 0.5,
            "polarity": -1,
            "runner_up": None,
            "margin": None,
            "n_samples": 0,
            "n_inside": 0,
        },
    ),
    WallFrame: ({**_WALL_FRAME, "z_um": 4215.64}, {**_WALL_FRAME, "file": None}),
    WellFit: (_WELL_FIT, {**_WELL_FIT, "walls": []}),
    WallImages: (
        _WALLS,
        {**_WALLS, "objective": None, "wells": [], "frames": 0, "folder": None},
    ),
    PlateResult: (
        _PLATE,
        {
            "plate": "384-well",
            "a1_center_xy_um": [0.0, 0.0],
            "rotation_deg": 0.0,
            "method": "seed",
            "residual_um": None,
            "scale_error": None,
            "n_refs": 0,
        },
    ),
    CameraCalibration: (
        _CALIBRATION,
        {
            **_CALIBRATION,
            "objective": None,
            "return_error_um": None,
            "reused_from": None,
        },
    ),
    PlannedField: (_PLANNED_STOP, _PLANNED),
    PlanSelection: (
        _SELECTION,
        {
            **_SELECTION,
            "source_objective": None,
            "shift_um": None,
            "wells_without_fields": [],
            "fields_left_out": 0,
        },
    ),
    ScanPlanResult: (
        {**_SCAN_PLAN, "fields": [_PLANNED_STOP], "selection": _SELECTION},
        {
            **_SCAN_PLAN,
            "objective": None,
            "matrix_source": "profile",
            "wells": [],
            "fields": [],
            "estimate_s": None,
            "estimate_without_autofocus_s": None,
            "plate_objective": None,
            "objective_shift_um": None,
            "calibration_from": None,
            "calibration_measured": None,
        },
    ),
    ScanFrame: (
        _FRAME_FOCUSED,
        {**_FRAME, "z_um": None, "focus": "none", "pfs_offset": None},
    ),
    FailedField: (_FAILED, _FAILED),
    ScanResult: (
        {
            **_SCAN,
            "frames": [
                _FRAME,
                _FRAME_FOCUSED,
                {**_FRAME_FOCUSED, "cell_focus": _FIELD_FOCUS_MAP},
            ],
            "plate_check": _PLATE_CHECK,
            "focus_map": _FOCUS_MAP_USE,
            "well_timing": [_WELL_TIMING],
        },
        {**_SCAN, "objective": None, "frames": [], "failed": []},
    ),
    FieldTiming: (_FIELD_TIMING, {**_FIELD_TIMING, "snap_s": 0.0}),
    WellTiming: (_WELL_TIMING, {**_WELL_TIMING, "fields": 1, "focus_s": 0.0}),
    FocusSweep: (
        {**_SWEEP, "left_out_um": [1502.0]},
        {**_SWEEP, "outcome": "two-peaks", "best_z_um": None},
    ),
    FieldFocus: (
        _FIELD_FOCUS_MAP,
        {**_FIELD_FOCUS, "source": "well", "sweep": None},
    ),
    AnchorTry: (_ANCHOR_TRY, _ANCHOR_TRY_UNMOVED),
    FocusAnchor: (_FOCUS_ANCHOR, _FOCUS_ANCHOR_NONE),
    OperatorFocus: (_OPERATOR_FOCUS, _OPERATOR_FOCUS),
    FocusMapUse: (
        _FOCUS_MAP_USE_ASKED,
        # A checkpoint written before #688 holds no start_well.
        {**_FOCUS_MAP_USE, "anchors": [_FOCUS_ANCHOR_NONE], "start_well": None},
    ),
    CellFocusResult: (
        _CELL_FOCUS,
        {
            **_CELL_FOCUS,
            "objective": None,
            "x_um": None,
            "y_um": None,
            "autofocus": "none",
            "pfs_offset": None,
            "sweep": {**_SWEEP, "outcome": "flat", "best_z_um": None},
            "files": [],
            "best_file": None,
            "relocked": None,
        },
    ),
    Cell: (_CELL, _CELL),
    CellsFile: (_CELLS_FILE, {"cells": []}),
    CellsResult: (
        _CELLS,
        # The sparse one is also a result recorded before #684: no identity, no place.
        {
            **_CELLS,
            "counts": {},
            "seconds_per_frame": None,
            "model_identity": None,
            "model_runs_on": None,
        },
    ),
    DensityWell: (
        _DENSITY_WELL,
        {**_DENSITY_WELL, "area_mm2": 0.0, "counts": {}, "per_mm2": None},
    ),
    DensityResult: (_DENSITY, {**_DENSITY, "wells": []}),
    OffsetFromFocus: (_OFFSET_FROM_FOCUS, _OFFSET_FROM_FOCUS),
    # The stop's own sample stays the plain one: a derived stop with no
    # `pfs_offset` is refused, which the generic "unknown is None" test below
    # would try. The derived stop is in `_ROUTE`, so every generic check meets it.
    RoutePosition: (_STOP, {**_STOP, "z_um": None, "pfs_offset": None}),
    AlgorithmUse: (_ALGORITHM_USE, {"name": "nearest", "params": {}}),
    # The sparse one is also a route recorded before D54: no selector, no orderer.
    RouteResult: (
        _ROUTE,
        {
            **_ROUTE,
            "objective": None,
            "positions": [],
            "travel_s": None,
            "selector": None,
            "orderer": None,
        },
    ),
    TimingsResult: (
        _TIMINGS,
        {
            **{
                k: v
                for k, v in _TIMINGS.items()
                if k not in ("channel_ms", "channel_switch_ms")
            },
            "refocus_ms": None,
        },
    ),
    ReportResult: (_REPORT, _REPORT),
    NisExportResult: (_NIS, {**_NIS, "positions": 0, "z_mode": "none"}),
    OffsetWell: (_OFFSET_WELL, {**_OFFSET_WELL, "fit": {**_WELL_FIT, "walls": []}}),
    TargetMeasure: (
        _OFFSET_TARGET,
        {**_OFFSET_TARGET, "z_after_turn_um": None, "wells": [], "folder": None},
    ),
    MeasuredOffset: (_MEASURED_OFFSET, _MEASURED_OFFSET),
    ObjectiveOffsetsResult: (
        _OBJECTIVE_OFFSETS,
        {**_OBJECTIVE_OFFSETS, "assumed": [], "measures": [], "offsets": []},
    ),
    EdgeTexture: (
        _EDGE_TEXTURE,
        {"shift_xy_um": None, "peak": None, "ratio": None, "problem": "too little"},
    ),
    # The sparse ones are also records written before #1043: no texture, no walls' shift,
    # no `measured_from`, none of them in the dump (FM-107).
    ShiftEdge: (
        _SHIFT_EDGE,
        {
            **_SHIFT_EDGE,
            "target": None,
            "moved_um": None,
            "problem": "no wall at the target",
            "texture": None,
        },
    ),
    ShiftWell: (
        _SHIFT_WELL,
        {
            **_SHIFT_WELL,
            "edges": [],
            "origin_centre_xy_um": None,
            "target_centre_xy_um": None,
            "radius_um": None,
            "rms_um": None,
            "shift_xy_um": None,
            "walls_shift_xy_um": None,
        },
    ),
    ObjectiveShiftResult: (
        _OBJECTIVE_SHIFT,
        {
            **_OBJECTIVE_SHIFT,
            "assumed": [],
            "wells": [],
            "shift_xy_um": None,
            "spread_um": None,
            "problem": None,
            "profile_xy_um": None,
            "folder": None,
            "measured_from": None,
        },
    ),
    CheckedWell: (
        _CHECKED_WELL,
        {**_CHECKED_WELL, "fit": {**_WELL_FIT, "walls": []}, "distance_um": 0.0},
    ),
    PlateCheck: (
        _PLATE_CHECK,
        {
            **_PLATE_CHECK,
            "plate_objective": None,
            "objective": None,
            "wells": [],
            "folder": None,
        },
    ),
    PlateCheckResult: (
        _PLATE_CHECK_RESULT,
        {**_PLATE_CHECK_RESULT, "assumed": []},
    ),
    WellPlane: (_WELL_PLANE, _WELL_PLANE_REFERENCE),
    WellPlanesResult: (
        _WELL_PLANES,
        {**_WELL_PLANES, "objective": None, "planes": [_WELL_PLANE_REFERENCE]},
    ),
    # The sparse checkpoint is a STOP between two wells: no question waits (#926).
    WellPlanesCheckpoint: (
        _WELL_PLANES_CHECKPOINT,
        {
            "planes": [_WELL_PLANE_REFERENCE],
            "left_z_um": 1500.0,
            "range_um": 30.0,
        },
    ),
    # The sparse curve is a drive that never landed: no plane, no peak (#1044, D82).
    SweepSoFar: (
        _SWEEP_SO_FAR,
        {
            **_SWEEP_SO_FAR,
            "z_um": [],
            "scores": [],
            "left_out_um": [],
            "best_z_um": None,
        },
    ),
    # A visit with nothing tracked and nothing read back: the move failed (D19).
    TrackStepRecord: (_TRACK_STEP, {**_TRACK_STEP, "rois": [], "state": "lost"}),
    CorrectionRecord: (_CORRECTION, {**_CORRECTION, "clamped": True}),
    Visit: (
        _VISIT,
        {
            **_VISIT,
            "readback_um": [None, None, None],
            "files": [],
            "step": None,
            "correction": None,
            "problem": "SafetyRefusedError: outside the soft limits",
        },
    ),
    # The sparse checkpoint is the end of a time point: no STOP to say where.
    TimelapseCheckpoint: (
        _TIMELAPSE_CHECKPOINT,
        {**_TIMELAPSE_CHECKPOINT, "stopped_at": None},
    ),
    TimelapseResult: (
        _TIMELAPSE,
        {
            **_TIMELAPSE,
            "assumed": [],
            "channels": ["current"],
            "overruns": [],
            "tracker": "",
            "tracker_identity": "",
            "tracked": {"B4_1": "off", "B4_2": "off"},
            "pixel_size_um": None,
            "calibration_objective": None,
            "visits": 0,
            "visits_failed": 0,
            "first_failure": None,
        },
    ),
    # The scan did not say its objective, no well was looked at (a dry run) and nothing found.
    WellObject: (_WELL_OBJECT, _WELL_OBJECT),
    WellObjectsResult: (
        _WELL_OBJECTS,
        {
            **_WELL_OBJECTS,
            "assumed": [],
            "objective": None,
            "wells": [],
            "objects": [],
            "notes": [],
        },
    ),
}

#: Models that hold no float at all, so the finite-number walk has nothing to hit.
NO_FLOAT: set[type[BaseModel]] = {ReportResult, NisExportResult}


def _leaves(
    value: Any, path: tuple[Any, ...] = ()
) -> Iterator[tuple[tuple[Any, ...], Any]]:
    """Every scalar of a JSON-like value with its path (dict keys and list indices)."""
    if isinstance(value, dict):
        for key, item in value.items():
            yield from _leaves(item, (*path, key))
    elif isinstance(value, list | tuple):
        for index, item in enumerate(value):
            yield from _leaves(item, (*path, index))
    else:
        yield path, value


def _with(sample: dict[str, Any], path: tuple[Any, ...], leaf: Any) -> dict[str, Any]:
    """A deep copy of ``sample`` with the value at ``path`` replaced; the sample is not touched."""
    changed = copy.deepcopy(sample)
    node: Any = changed
    for step in path[:-1]:
        node = node[step]
    node[path[-1]] = leaf
    return changed


def _without(sample: dict[str, Any], path: tuple[Any, ...]) -> dict[str, Any]:
    changed = copy.deepcopy(sample)
    node: Any = changed
    for step in path[:-1]:
        node = node[step]
    del node[path[-1]]
    return changed


def _none_by_design(dump: dict[str, Any], path: tuple[Any, ...]) -> bool:
    """Whether a ``None`` at ``path`` is one a full sample cannot fill.

    An anchor try holds exactly one of its sweep and its error (m3 §21.12.4), so
    the other is ``None`` in every try, the fullest included.
    """
    parent: Any = dump
    for step in path[:-1]:
        parent = parent[step]
    pair = {"sweep": "error", "error": "sweep"}
    other = pair.get(path[-1]) if path else None
    # The first well's plane is the operator's own lock (m5 §30.13): nothing was swept or
    # asked there, so every plane list, the fullest included, holds those three as None.
    if (
        path
        and isinstance(parent, dict)
        and parent.get("source") == "reference"
        and path[-1] in ("dz_um", "sweep", "asked")
    ):
        return True
    return (
        other is not None
        and isinstance(parent, dict)
        and "map_z_um" in parent
        and "name" in parent
        and parent.get(other) is not None
    )


def _error_types(model: type[BaseModel], data: dict[str, Any]) -> list[str]:
    with pytest.raises(ValidationError) as raised:
        model.model_validate(data)
    return [error["type"] for error in raised.value.errors()]


def _exported_models() -> set[type[BaseModel]]:
    found: set[type[BaseModel]] = set()
    for name in slots.__all__:
        item = getattr(slots, name)
        if isinstance(item, type) and issubclass(item, BaseModel):
            found.add(item)
    # SlotValue is the base of the values, with no field of its own to sample.
    return found - {SlotValue}


MODELS = pytest.mark.parametrize("model", list(SAMPLES), ids=lambda m: m.__name__)


# --- what every model must do ----------------------------------------------------


def test_every_exported_slot_model_has_a_sample() -> None:
    assert _exported_models() == set(SAMPLES)


@MODELS
def test_every_slot_model_round_trips_through_json(model: type[BaseModel]) -> None:
    full, sparse = SAMPLES[model]
    for sample in (full, sparse):
        original = model.model_validate(sample)
        assert model.model_validate(original.model_dump(mode="json")) == original
    # The full sample must really be full, or the round trip proves little.
    full_dump = model.model_validate(full).model_dump(mode="json")
    assert [
        path
        for path, leaf in _leaves(full_dump)
        if leaf is None and not _none_by_design(full_dump, path)
    ] == []


@MODELS
def test_every_float_of_every_slot_model_refuses_nan_and_inf(
    model: type[BaseModel],
) -> None:
    full, _ = SAMPLES[model]
    dump = model.model_validate(full).model_dump(mode="json")
    floats = [path for path, leaf in _leaves(dump) if isinstance(leaf, float)]
    if model in NO_FLOAT:
        assert floats == []
        return
    assert floats, (
        f"{model.__name__} has no float leaf: add it to NO_FLOAT or fix the sample"
    )
    for path in floats:
        for bad in (math.nan, math.inf, -math.inf):
            with pytest.raises(ValidationError):
                model.model_validate(_with(dump, path, bad))


@MODELS
def test_every_slot_model_refuses_an_unknown_key(model: type[BaseModel]) -> None:
    # FM-107: a key this smc does not know is refused, never dropped and rewritten.
    full, _ = SAMPLES[model]
    types = _error_types(model, {**full, "bogus_key": 1})
    assert types == ["extra_forbidden"]


@MODELS
def test_every_slot_model_is_frozen(model: type[BaseModel]) -> None:
    # A result read from the run document is not edited in place: the record
    # that holds it says what the run produced.
    full, _ = SAMPLES[model]
    loaded = model.model_validate(full)
    field = next(iter(type(loaded).model_fields))
    with pytest.raises(ValidationError) as raised:
        setattr(loaded, field, getattr(loaded, field))
    assert [error["type"] for error in raised.value.errors()] == ["frozen_instance"]


# --- ranges ----------------------------------------------------------------------

#: (model, path in the full sample, values refused, values accepted). Each refused
#: value differs from the bound it is compared with, and each accepted one is on
#: it (or, for ``gt``, as close above it as a test can be).
RANGES: list[tuple[type[BaseModel], tuple[Any, ...], list[Any], list[Any]]] = [
    (LatticeFit, ("score",), [-0.1, 1.5], [0.0, 1.0]),
    (LatticeFit, ("n_samples",), [-1], [0]),
    (LatticeFit, ("n_inside",), [-1], [0]),
    # On its bounds a plate is turned (m3 §24 D2): the sample is `not-turned`,
    # so the bounds are accepted in the test that follows the table.
    (PlateResult, ("rotation_deg",), [-180.5, 180.5], []),
    (PlateResult, ("residual_um",), [-0.1], [0.0]),
    (PlateResult, ("n_refs",), [-1], [0]),
    (WallFrame, ("n_points",), [-1], [0]),
    (WallFrame, ("frames",), [0, -1], [1]),
    (WellFit, ("diameter_um",), [0.0, -1.0], [1e-6]),
    (WellFit, ("rms_um",), [-0.1], [0.0]),
    (WellFit, ("n_points",), [-1], [0]),
    (WallImages, ("pixel_size_um",), [0.0, -1.0], [1e-6]),
    (WallImages, ("search_um",), [0.0, -1.0], [1e-6]),
    (WallImages, ("frames",), [-1], [0]),
    (WallImages, ("elapsed_s",), [-0.1], [0.0]),
    (CameraCalibration, ("pixel_size_um",), [0.0, -1.0], [1e-6]),
    (CameraCalibration, ("rotation_deg",), [-180.5, 180.5], [-180.0, 180.0]),
    (CameraCalibration, ("residual_um",), [-0.1], [0.0]),
    (CameraCalibration, ("response",), [-0.1, 1.5], [0.0, 1.0]),
    (CameraCalibration, ("return_error_um",), [-0.1], [0.0]),
    (CameraCalibration, ("step_um",), [0.0, -1.0], [1e-6]),
    (PlannedField, ("index",), [-1], [0]),
    (PlanSelection, ("fields_left_out",), [-1], [0]),
    (ScanPlanResult, ("pixel_size_um",), [0.0, -1.0], [1e-6]),
    (ScanPlanResult, ("overlap",), [-0.1, 1.0, 1.5], [0.0, 0.999]),
    (ScanPlanResult, ("rows",), [0, -1], [1]),
    (ScanPlanResult, ("columns",), [0, -1], [1]),
    # `estimate_s` on its bound is a test of its own below: the full sample's
    # second figure is above 0, which a first figure of 0 would refuse (#549).
    (ScanPlanResult, ("estimate_s",), [-0.1], []),
    (ScanPlanResult, ("estimate_without_autofocus_s",), [-0.1], [0.0]),
    (ScanFrame, ("index",), [-1], [0]),
    (ScanFrame, ("t_s",), [-0.1], [0.0]),
    (FieldFocus, ("duration_s",), [-0.1], [0.0]),
    (FieldTiming, ("move_s",), [-0.1], [0.0]),
    (FieldTiming, ("focus_s",), [-0.1], [0.0]),
    (FieldTiming, ("snap_s",), [-0.1], [0.0]),
    (FieldTiming, ("write_s",), [-0.1], [0.0]),
    (WellTiming, ("fields",), [0, -1], [1]),
    (WellTiming, ("move_s",), [-0.1], [0.0]),
    (WellTiming, ("focus_s",), [-0.1], [0.0]),
    (WellTiming, ("snap_s",), [-0.1], [0.0]),
    (WellTiming, ("write_s",), [-0.1], [0.0]),
    (FocusAnchor, ("duration_s",), [-0.1], [0.0]),
    (FailedField, ("index",), [-1], [0]),
    (ScanResult, ("pixel_size_um",), [0.0, -1.0], [1e-6]),
    (ScanResult, ("exposure_ms",), [-0.1], [0.0]),
    (Cell, ("score",), [-0.1, 1.5], [0.0, 1.0]),
    (Cell, ("frame",), [-1], [0]),
    (CellsResult, ("frames",), [-1], [0]),
    (CellsResult, ("merged",), [-1], [0]),
    (CellsResult, ("seconds_per_frame",), [-0.1], [0.0]),
    (DensityWell, ("fields",), [-1], [0]),
    (DensityWell, ("failed_fields",), [-1], [0]),
    (DensityWell, ("area_mm2",), [-0.1], [0.0]),
    (DensityWell, ("outside_well",), [-1], [0]),
    (DensityResult, ("area_grid_um",), [0.0, -1.0], [1e-6]),
    (RoutePosition, ("order",), [-1], [0]),
    (RouteResult, ("distance_um",), [-0.1], [0.0]),
    (RouteResult, ("travel_s",), [-0.1], [0.0]),
    (TimingsResult, ("move_overhead_ms",), [-0.1], [0.0]),
    (TimingsResult, ("move_ms_per_mm",), [-0.1], [0.0]),
    (TimingsResult, ("refocus_ms",), [-0.1], [0.0]),
    (TimingsResult, ("snap_ms",), [-0.1], [0.0]),
    (TimingsResult, ("channel_switch_ms",), [-0.1], [0.0]),
    (TimingsResult, ("samples",), [-1], [0]),
    (NisExportResult, ("positions",), [-1], [0]),
    (TargetMeasure, ("pixel_size_um",), [0.0, -1.0], [1e-6]),
    (TargetMeasure, ("spread_um",), [-0.1], [0.0]),
    (TargetMeasure, ("max_spread_um",), [0.0, -1.0], [1e-6]),
    (TargetMeasure, ("frames",), [-1], [0]),
    (ObjectiveOffsetsResult, ("elapsed_s",), [-0.1], [0.0]),
    (CheckedWell, ("distance_um",), [-0.1], [0.0]),
    (PlateCheck, ("worst_um",), [-0.1], [0.0]),
    (PlateCheck, ("max_shift_um",), [0.0, -1.0], [1e-6]),
    (PlateCheck, ("frames",), [-1], [0]),
    (PlateCheck, ("elapsed_s",), [-0.1], [0.0]),
]


def _range_cases(index: int) -> list[Any]:
    cases = []
    for model, path, refused, accepted in RANGES:
        values = (refused, accepted)[index]
        cases.extend(
            pytest.param(
                model,
                path,
                value,
                id=f"{model.__name__}.{'.'.join(map(str, path))}={value}",
            )
            for value in values
        )
    return cases


@pytest.mark.parametrize(("model", "path", "value"), _range_cases(0))
def test_a_value_outside_its_range_is_refused(
    model: type[BaseModel], path: tuple[Any, ...], value: Any
) -> None:
    full, _ = SAMPLES[model]
    with pytest.raises(ValidationError) as raised:
        model.model_validate(_with(full, path, value))
    # One error, about this field, and about its range (not a type or a nan).
    (error,) = raised.value.errors()
    assert error["loc"] == path
    assert error["type"] in {
        "greater_than",
        "greater_than_equal",
        "less_than",
        "less_than_equal",
    }


@pytest.mark.parametrize(("model", "path", "value"), _range_cases(1))
def test_a_value_on_its_bound_is_accepted(
    model: type[BaseModel], path: tuple[Any, ...], value: Any
) -> None:
    full, _ = SAMPLES[model]
    model.model_validate(_with(full, path, value))


@pytest.mark.parametrize("value", [-180.0, 180.0])
def test_a_turned_plates_rotation_on_its_bound_is_accepted(value: float) -> None:
    full, _ = SAMPLES[PlateResult]
    loaded = PlateResult.model_validate(
        {**_with(full, ("rotation_deg",), value), "orientation": "turned-180"}
    )
    assert loaded.rotation_deg == value


# --- a field that may be unknown must still be present ---------------------------

#: Required fields whose value may be ``None``: a producer must say it does not know.
MUST_BE_PRESENT: list[tuple[type[BaseModel], tuple[Any, ...]]] = [
    (PlateResult, ("residual_um",)),
    (PlateResult, ("scale_error",)),
    (LatticeFit, ("runner_up",)),
    (LatticeFit, ("margin",)),
    (WallImages, ("objective",)),
    (WallImages, ("folder",)),
    (CameraCalibration, ("objective",)),
    (CameraCalibration, ("return_error_um",)),
    (ScanPlanResult, ("objective",)),
    (ScanPlanResult, ("estimate_s",)),
    (PlanSelection, ("source_objective",)),
    (PlanSelection, ("shift_um",)),
    (ScanFrame, ("z_um",)),
    (ScanFrame, ("pfs_offset",)),
    (ScanResult, ("objective",)),
    (AnchorTry, ("error",)),
    (CellFocusResult, ("objective",)),
    (CellFocusResult, ("x_um",)),
    (CellFocusResult, ("pfs_offset",)),
    (CellFocusResult, ("best_file",)),
    (CellFocusResult, ("relocked",)),
    (CellsResult, ("seconds_per_frame",)),
    (DensityWell, ("per_mm2",)),
    (RoutePosition, ("z_um",)),
    (RoutePosition, ("pfs_offset",)),
    (RouteResult, ("objective",)),
    (RouteResult, ("travel_s",)),
    (TimingsResult, ("refocus_ms",)),
    (TargetMeasure, ("z_after_turn_um",)),
    (TargetMeasure, ("folder",)),
    (PlateCheck, ("plate_objective",)),
    (PlateCheck, ("objective",)),
    (PlateCheck, ("folder",)),
]

#: A field that is unknown only together with another one: the second figure of a
#: scan plan (#549) cannot be given while the first is unknown.
UNKNOWN_WITH: dict[tuple[type[BaseModel], tuple[Any, ...]], tuple[Any, ...]] = {
    (ScanPlanResult, ("estimate_s",)): ("estimate_without_autofocus_s",),
}


@pytest.mark.parametrize(
    ("model", "path"),
    MUST_BE_PRESENT,
    ids=lambda p: p.__name__ if isinstance(p, type) else ".".join(map(str, p)),
)
def test_a_field_that_may_be_unknown_must_still_be_present(
    model: type[BaseModel], path: tuple[Any, ...]
) -> None:
    full, _ = SAMPLES[model]
    assert _error_types(model, _without(full, path)) == ["missing"]
    unknown = _with(full, path, None)
    if (model, path) in UNKNOWN_WITH:
        unknown = _with(unknown, UNKNOWN_WITH[model, path], None)
    model.model_validate(unknown)


# --- the plate -------------------------------------------------------------------


@pytest.mark.parametrize("name", ["glass", "96-WELL", ""])
def test_plate_refuses_a_plate_that_useq_does_not_know(name: str) -> None:
    with pytest.raises(ValidationError) as raised:
        PlateResult.model_validate({**_PLATE, "plate": name})
    errors = raised.value.errors()
    assert [(error["type"], error["loc"]) for error in errors] == [
        ("value_error", ("plate",))
    ]


def test_a_plate_result_written_before_walls_existed_still_validates() -> None:
    # #328 added `walls` and the method `wall-images`: a run document written
    # earlier has neither key, and is read, not refused as a document of the past.
    older = {key: value for key, value in _PLATE.items() if key != "walls"}
    loaded = PlateResult.model_validate(older)
    assert loaded.walls is None
    assert PlateResult.model_validate({**older, "method": "wall-images"}).walls is None


def test_a_plate_result_by_wall_images_keeps_its_walls_through_a_dump() -> None:
    loaded = PlateResult.model_validate(
        {**_PLATE, "method": "wall-images", "fit": None}
    )
    assert loaded.method == "wall-images"
    assert loaded.walls is not None
    assert [w.side for w in loaded.walls.wells[0].walls] == ["+X", "+Y", "-X", "-Y"]
    assert PlateResult.model_validate(loaded.model_dump(mode="json")) == loaded


def test_a_plate_without_objective_loads_as_unknown() -> None:
    # #340 added `objective`: a run document written earlier has no key, and its
    # objective is unknown, never the one that happens to be in place now.
    older = {key: value for key, value in _PLATE.items() if key != "objective"}
    loaded = PlateResult.model_validate(older)
    assert loaded.objective is None
    assert PlateResult.model_validate(loaded.model_dump(mode="json")) == loaded
    assert PlateResult.model_validate(_PLATE).objective == "Nikon 10X Plan Fluor"


def test_a_scan_plan_without_the_shift_loads_as_unknown() -> None:
    older = {
        key: value
        for key, value in _SCAN_PLAN.items()
        if key not in ("plate_objective", "objective_shift_um")
    }
    loaded = ScanPlanResult.model_validate(older)
    assert (loaded.plate_objective, loaded.objective_shift_um) == (None, None)
    assert ScanPlanResult.model_validate(loaded.model_dump(mode="json")) == loaded
    full = ScanPlanResult.model_validate(_SCAN_PLAN)
    assert (full.plate_objective, full.objective_shift_um) == (
        "Nikon 10X Plan Fluor",
        (-37.5, 12.25),
    )


def test_a_scan_plan_without_a_calibration_document_loads_as_none() -> None:
    # m3 §23.4: a plan written before #383 holds neither field; the matrix is not
    # from another document, and the document says so by saying nothing.
    older = {
        key: value
        for key, value in _SCAN_PLAN.items()
        if key not in ("calibration_from", "calibration_measured")
    }
    loaded = ScanPlanResult.model_validate(older)
    assert (loaded.calibration_from, loaded.calibration_measured) == (None, None)
    assert ScanPlanResult.model_validate(loaded.model_dump(mode="json")) == loaded
    full = ScanPlanResult.model_validate(_SCAN_PLAN)
    assert (full.calibration_from, full.calibration_measured) == (
        "cal-40x.json",
        "2026-11-10T19:50:30+00:00",
    )


def test_a_plan_of_a_measured_calibration_is_written_without_calibration_reused() -> (
    None
):
    # #735: a measured calibration was never reused, and the plan is written byte for
    # byte as before the field existed, so that an older smc (``extra="forbid"``) reads it.
    measured = ScanPlanResult.model_validate(_SCAN_PLAN)

    assert measured.calibration_reused is None
    assert "calibration_reused" not in measured.model_dump(mode="json")
    assert "calibration_reused" not in measured.model_dump()
    assert measured.model_dump(mode="json") == _SCAN_PLAN


def test_a_plan_of_a_reused_calibration_keeps_the_time_of_the_reuse_through_a_round_trip() -> (
    None
):
    reused = ScanPlanResult.model_validate(
        {**_SCAN_PLAN, "calibration_reused": "2026-12-01T11:40:39+00:00"}
    )

    dumped = reused.model_dump(mode="json")

    assert dumped["calibration_reused"] == "2026-12-01T11:40:39+00:00"
    assert ScanPlanResult.model_validate(dumped) == reused


def test_a_target_of_a_measured_calibration_is_written_without_calibration_reused() -> (
    None
):
    measured = TargetMeasure.model_validate(_OFFSET_TARGET)
    reused = TargetMeasure.model_validate(
        {**_OFFSET_TARGET, "calibration_reused": "2026-12-01T11:40:39+00:00"}
    )

    assert measured.calibration_reused is None
    assert "calibration_reused" not in measured.model_dump(mode="json")
    assert reused.model_dump(mode="json")["calibration_reused"] == (
        "2026-12-01T11:40:39+00:00"
    )
    assert TargetMeasure.model_validate(reused.model_dump(mode="json")) == reused


def test_a_scan_plan_without_the_second_estimate_loads_as_unknown() -> None:
    # m3 §7.4 D6: a plan written before #549 has one figure, `estimate_s`, which
    # charged a lock at every field. It loads as it is; the second is unknown.
    older = {
        key: value
        for key, value in _SCAN_PLAN.items()
        if key != "estimate_without_autofocus_s"
    }
    loaded = ScanPlanResult.model_validate(older)
    assert loaded.estimate_without_autofocus_s is None
    assert loaded.estimate_s == 1830.5
    assert ScanPlanResult.model_validate(loaded.model_dump(mode="json")) == loaded
    assert (
        ScanPlanResult.model_validate(_SCAN_PLAN).estimate_without_autofocus_s
        == 1790.25
    )


def test_a_second_estimate_above_the_first_is_refused() -> None:
    sample = {**_SCAN_PLAN, "estimate_s": 10.0, "estimate_without_autofocus_s": 10.5}
    with pytest.raises(ValidationError) as raised:
        ScanPlanResult.model_validate(sample)
    (error,) = raised.value.errors()
    assert error["type"] == "value_error"
    assert str(error["ctx"]["error"]) == (
        "estimate_without_autofocus_s (10.5) is above estimate_s (10)"
    )
    equal = {**_SCAN_PLAN, "estimate_s": 10.0, "estimate_without_autofocus_s": 10.0}
    assert ScanPlanResult.model_validate(equal).estimate_s == 10.0


@pytest.mark.parametrize("without", [1.0, 0.0])
def test_a_second_estimate_without_a_first_is_refused(without: float) -> None:
    # A figure of 0 is a figure (FM-170): refused as 1.0 is, not read as absent.
    sample = {
        **_SCAN_PLAN,
        "estimate_s": None,
        "estimate_without_autofocus_s": without,
    }
    with pytest.raises(ValidationError) as raised:
        ScanPlanResult.model_validate(sample)
    (error,) = raised.value.errors()
    assert error["type"] == "value_error"
    assert str(error["ctx"]["error"]) == (
        "estimate_without_autofocus_s is given but estimate_s is None"
    )


def test_an_estimate_of_zero_is_accepted_with_a_second_figure_of_zero() -> None:
    # The bound of `estimate_s` (the RANGES row refuses -0.1): a plan that costs
    # nothing, with no lock to leave out, reads 0 and 0.
    sample = {**_SCAN_PLAN, "estimate_s": 0.0, "estimate_without_autofocus_s": 0.0}
    assert ScanPlanResult.model_validate(sample).estimate_s == 0.0


@pytest.mark.parametrize("side", ["left", "x", "+x", "X+", "", "+Z"])
def test_a_wall_side_is_a_stage_direction_and_nothing_else(side: str) -> None:
    # Sides are stage directions, never the image's or the plate's (§17.2): the
    # words of `WallTouch` (`left`, `top`) are the page's and mean something else.
    assert _error_types(WallFrame, {**_WALL_FRAME, "side": side}) == ["literal_error"]
    for direction in ("+X", "+Y", "-X", "-Y"):
        WallFrame.model_validate({**_WALL_FRAME, "side": direction})


def test_a_wall_frame_carries_the_z_it_was_taken_at() -> None:
    # m3 §17.9.4 (#837): the drive's readback after the snap, kept in every dump.
    frame = WallFrame.model_validate({**_WALL_FRAME, "z_um": 4215.64})
    assert frame.z_um == 4215.64
    for dump in (
        frame.model_dump(),
        frame.model_dump(mode="json"),
        json.loads(frame.model_dump_json()),
    ):
        assert dump["z_um"] == 4215.64
    assert WallFrame.model_validate(frame.model_dump(mode="json")) == frame
    # A Z of exactly zero is a Z (the demo stage reads 0.0), not a missing one.
    zero = WallFrame.model_validate({**_WALL_FRAME, "z_um": 0.0})
    assert zero.model_dump(mode="json")["z_um"] == 0.0


def test_a_wall_frame_without_z_is_written_as_before() -> None:
    # An older smc refuses a key it does not know (FM-107): a record whose Z was
    # not read must not grow one, in any dump, nested or not.
    frame = WallFrame.model_validate(_WALL_FRAME)
    assert frame.z_um is None
    assert "z_um" not in frame.model_dump()
    assert "z_um" not in frame.model_dump(mode="json")
    assert "z_um" not in json.loads(frame.model_dump_json())
    assert set(frame.model_dump(mode="json")) == set(_WALL_FRAME)
    fit = WellFit.model_validate(_WELL_FIT)
    assert all("z_um" not in wall for wall in fit.model_dump(mode="json")["walls"])
    # Nested, each frame is left out by its own value: one with a Z keeps it.
    mixed = WellFit.model_validate(
        {**_WELL_FIT, "walls": [{**_WALL_FRAME, "z_um": 3.0}, _WALL_FRAME]}
    )
    walls = mixed.model_dump(mode="json")["walls"]
    assert walls[0]["z_um"] == 3.0
    assert "z_um" not in walls[1]


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
def test_a_wall_frames_z_must_be_a_finite_number(bad: float) -> None:
    # Unknown is None, never nan (FM-32): a nan would be written as `NaN`.
    assert _error_types(WallFrame, {**_WALL_FRAME, "z_um": bad})


_TOUCH = {"well": "B3", "side": "+X", "x_um": 17967.9, "y_um": -10237.1}

_OLD_SIDE_TEXT = (
    "side {word!r} is a side on the image: a wall is named by a stage direction, "
    "-X, +X, -Y or +Y (the plate page names walls on the image and maps them "
    "with the camera calibration)"
)


@pytest.mark.parametrize("side", ["+X", "-X", "+Y", "-Y"])
def test_a_wall_touch_takes_a_stage_direction(side: str) -> None:
    touch = WallTouch.model_validate({**_TOUCH, "side": side})
    assert touch.side == side


@pytest.mark.parametrize("word", ["left", "right", "top", "bottom"])
def test_a_wall_touch_names_the_old_side_it_refuses(word: str) -> None:
    # The same word in two frames is the defect (FM-189): an image word is refused
    # with the reason, never read as a stage direction, never translated.
    with pytest.raises(ValidationError) as raised:
        WallTouch.model_validate({**_TOUCH, "side": word})
    (error,) = raised.value.errors()
    assert error["type"] == "value_error"
    assert error["msg"] == "Value error, " + _OLD_SIDE_TEXT.format(word=word)


def test_refuse_image_side_leaves_other_values_to_the_literal() -> None:
    # `mode="before"` must refuse only the four image words: another word goes on to
    # the `Literal`, whose own error stands, and a stage direction passes untouched.
    assert refuse_image_side("+X") == "+X"
    assert refuse_image_side("middle") == "middle"
    assert refuse_image_side(3) == 3
    assert IMAGE_SIDES == ("left", "right", "top", "bottom")
    for word in IMAGE_SIDES:
        with pytest.raises(ValueError, match="is a side on the image"):
            refuse_image_side(word)
    assert _error_types(WallTouch, {**_TOUCH, "side": "middle"}) == ["literal_error"]
    assert _error_types(WallTouch, {**_TOUCH, "side": "+x"}) == ["literal_error"]


def test_a_method_the_plate_slot_does_not_know_is_refused() -> None:
    assert _error_types(PlateResult, {**_PLATE, "method": "guess"}) == ["literal_error"]


def test_a_subclass_of_a_slot_model_is_refused_through_the_base() -> None:
    # §2.3: a second provider of a slot returns the slot's model itself, because
    # the dump of a subclass that adds a field is refused when read as its base.
    class Fancy(PlateResult):
        extra_field: int = 1

    dump = Fancy.model_validate(_PLATE).model_dump(mode="json")
    assert dump["extra_field"] == 1
    assert _error_types(PlateResult, dump) == ["extra_forbidden"]


def test_to_plan_carries_the_registration() -> None:
    result = PlateResult.model_validate(_PLATE)
    plan = result.to_plan(selected_wells=([1, 0], [0, 5]))
    assert plan.a1_center_xy == (1234.5, -987.6)
    assert plan.rotation == 0.25
    assert plan.plate == useq.WellPlate.from_str("96-well")
    assert [str(name) for name in plan.selected_well_names] == ["B1", "A6"]


def test_well_center_um_normalises_its_argument_and_refuses_a_well_not_on_the_plate() -> (
    None
):
    result = PlateResult.model_validate({**_PLATE, "rotation_deg": 0.0})
    # No rotation: A2 is one pitch (9 mm) to the right of A1, B1 one pitch below.
    assert result.well_center_um("a02") == pytest.approx((1234.5 + 9000.0, -987.6))
    assert result.well_center_um(" B1 ") == pytest.approx((1234.5, -987.6 - 9000.0))
    assert result.well_center_um("A1") == (1234.5, -987.6)
    with pytest.raises(ValueError, match=r"\Awell 'I13' is not on the 96-well plate\Z"):
        result.well_center_um("I13")


# --- the holder's estimate (m3 §5.5 D2) --------------------------------------------

#: Anisotropic and away from the origin (FM-73, FM-203): an exchange of X and Y, or a
#: sign, moves A1 by thousands of µm.
_HOLDER_XY_UM = (400.0, -325.0)


@pytest.mark.parametrize(
    ("orientation", "a1", "h12"),
    [
        ("not-turned", (-49_100.0, 31_175.0), (49_900.0, -31_825.0)),
        ("turned-180", (49_900.0, -31_825.0), (-49_100.0, 31_175.0)),
    ],
)
def test_holder_estimate_puts_the_grids_centre_on_the_holder(
    orientation: PlateOrientation,
    a1: tuple[float, float],
    h12: tuple[float, float],
) -> None:
    plan = holder_estimate("96-well", _HOLDER_XY_UM, orientation, mirrored=False)
    assert plan.rotation == ORIENTATION_DEG[orientation]
    assert well_geometry(plan, "A1").center_um == pytest.approx(a1, abs=0.01)
    assert well_geometry(plan, "H12").center_um == pytest.approx(h12, abs=0.01)
    centres = [
        well_geometry(plan, str(name)).center_um
        for name in np.asarray(plan.all_well_names).ravel()
    ]
    assert len(centres) == 96
    mean = (
        sum(x for x, _ in centres) / len(centres),
        sum(y for _, y in centres) / len(centres),
    )
    assert mean == pytest.approx(_HOLDER_XY_UM, abs=0.01)


def test_holder_estimate_refuses_an_unknown_plate() -> None:
    with pytest.raises(ValueError, match=r"\AUnknown plate name 'bogus'"):
        holder_estimate("bogus", _HOLDER_XY_UM, "not-turned", mirrored=False)
    # Names are exact, as useq's.
    with pytest.raises(ValueError, match=r"\AUnknown plate name '96-WELL'"):
        holder_estimate("96-WELL", _HOLDER_XY_UM, "not-turned", mirrored=False)


# --- the scan ------------------------------------------------------------------


def test_a_focus_state_the_scan_does_not_know_is_refused() -> None:
    assert _error_types(ScanFrame, {**_FRAME, "focus": "maybe"}) == ["literal_error"]
    for state in ("locked", "unlocked", "off", "none"):
        ScanFrame.model_validate({**_FRAME, "focus": state})


def test_a_frame_without_cell_focus_dumps_without_the_key() -> None:
    # m3 §21.5: a scan without the step reads in an older smc, whose ScanFrame
    # refuses a key it does not know (FM-107). Nested in a result too.
    frame = ScanFrame.model_validate(_FRAME)
    assert frame.cell_focus is None
    assert "cell_focus" not in frame.model_dump(mode="json")
    assert "cell_focus" not in frame.model_dump()
    assert set(frame.model_dump(mode="json")) == set(_FRAME)
    result = ScanResult.model_validate({**_SCAN, "frames": [_FRAME, _FRAME_FOCUSED]})
    plain, focused = result.model_dump(mode="json")["frames"]
    assert "cell_focus" not in plain
    assert focused["cell_focus"] == FieldFocus.model_validate(_FIELD_FOCUS).model_dump(
        mode="json"
    )
    assert "cell_focus" not in json.loads(frame.model_dump_json())


def test_a_scan_whose_plate_was_not_checked_dumps_without_the_key() -> None:
    # m3 §27.5 (#542): a scan that made no check, and every scan written before the
    # check existed, is written exactly as before, so an older smc still reads it:
    # its model refuses a key it does not know (FM-107).
    result = ScanResult.model_validate(_SCAN)
    assert result.plate_check is None
    assert "plate_check" not in result.model_dump(mode="json")
    assert "plate_check" not in result.model_dump()
    assert "plate_check" not in json.loads(result.model_dump_json())
    assert ScanResult.model_validate(result.model_dump(mode="json")) == result
    checked = ScanResult.model_validate({**_SCAN, "plate_check": _PLATE_CHECK})
    dumped = checked.model_dump(mode="json")
    assert dumped["plate_check"]["checked_utc"] == "2026-11-17T14:05:12Z"
    assert ScanResult.model_validate(dumped) == checked


def test_a_plate_check_refuses_a_time_without_its_zone() -> None:
    # "When the registration was last confirmed" is read on another PC, in another
    # zone: a naive time would be read as that PC's own (m3 §27.2 D5).
    with pytest.raises(ValidationError):
        PlateCheck.model_validate(
            {**_PLATE_CHECK, "checked_utc": "2026-11-17T14:05:12"}
        )


_OFFSET_KEYS = {"well_dx_um", "well_dy_um"}


def test_a_frame_without_its_place_in_the_well_dumps_without_the_keys() -> None:
    # m3 §8 (#430): a scan written before the offsets existed reads, and is
    # written back, exactly as it was: an older smc refuses a key it does not
    # know (FM-107), so a frame with no offsets must not grow two.
    frame = ScanFrame.model_validate(_FRAME)
    assert frame.well_dx_um is None
    assert frame.well_dy_um is None
    assert not _OFFSET_KEYS & set(frame.model_dump())
    assert not _OFFSET_KEYS & set(frame.model_dump(mode="json"))
    assert not _OFFSET_KEYS & set(json.loads(frame.model_dump_json()))
    assert set(frame.model_dump(mode="json")) == set(_FRAME)
    assert ScanFrame.model_validate(frame.model_dump(mode="json")) == frame
    # Nested in a result, and the result still loads from its own dump.
    result = ScanResult.model_validate({**_SCAN, "frames": [_FRAME, _FRAME]})
    dumped = result.model_dump(mode="json")
    assert all(not _OFFSET_KEYS & set(f) for f in dumped["frames"])
    assert ScanResult.model_validate(dumped) == result
    # The interplay with cell_focus: each is left out by its own rule.
    only_focus = ScanFrame.model_validate({**_FRAME, "cell_focus": _FIELD_FOCUS})
    dump = only_focus.model_dump(mode="json")
    assert "cell_focus" in dump
    assert not _OFFSET_KEYS & set(dump)
    only_offsets = ScanFrame.model_validate(
        {**_FRAME, "well_dx_um": 1.0, "well_dy_um": 2.0}
    )
    dump = only_offsets.model_dump(mode="json")
    assert "cell_focus" not in dump
    assert set(dump) >= _OFFSET_KEYS


def test_a_frame_with_its_place_in_the_well_dumps_both_keys() -> None:
    frame = ScanFrame.model_validate(_FRAME_FOCUSED)
    for dump in (
        frame.model_dump(),
        frame.model_dump(mode="json"),
        json.loads(frame.model_dump_json()),
    ):
        assert dump["well_dx_um"] == 12.5
        assert dump["well_dy_um"] == -7.25
    # An offset of exactly zero is a place (the well's centre), not a missing
    # value: it stays in the dump.
    centre = ScanFrame.model_validate({**_FRAME, "well_dx_um": 0.0, "well_dy_um": -0.0})
    assert set(centre.model_dump(mode="json")) >= _OFFSET_KEYS
    assert centre.well_dx_um == 0.0


@pytest.mark.parametrize("given", ["well_dx_um", "well_dy_um"])
def test_one_offset_without_the_other_is_refused(given: str) -> None:
    # Half a place is no place: a reader would take the missing half as zero.
    sample = {**_FRAME, given: 1.0}
    assert _error_types(ScanFrame, sample) == ["value_error"]
    with pytest.raises(ValidationError, match="go together"):
        ScanFrame.model_validate(sample)
    # ``None`` for the other is the same as leaving it out.
    both = {"well_dx_um": 1.0, "well_dy_um": 2.0}
    missing = next(key for key in both if key != given)
    assert _error_types(ScanFrame, {**_FRAME, **both, missing: None}) == ["value_error"]


@pytest.mark.parametrize("key", ["well_dx_um", "well_dy_um"])
@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
def test_an_offset_that_is_not_a_number_is_refused(key: str, bad: float) -> None:
    # FM-32, FM-104: unknown is ``None``, never ``nan``; a nan would slip into
    # every footprint the report draws from the record.
    sample = {**_FRAME, "well_dx_um": 1.0, "well_dy_um": 2.0, key: bad}
    with pytest.raises(ValidationError):
        ScanFrame.model_validate(sample)


def test_a_sweep_refuses_lists_that_do_not_hold_together() -> None:
    assert _error_types(FocusSweep, {**_SWEEP, "scores": [0.1, 0.2]}) == ["value_error"]
    short = {**_SWEEP, "z_um": [0.0, 1.0], "scores": [0.1, 0.2]}
    assert _error_types(FocusSweep, short) == ["value_error"]
    # best_z_um is set exactly when the sweep found a peak (D4).
    assert _error_types(FocusSweep, {**_SWEEP, "best_z_um": None}) == ["value_error"]
    assert _error_types(FocusSweep, {**_SWEEP, "outcome": "flat"}) == ["value_error"]
    assert _error_types(FocusSweep, {**_SWEEP, "score": "sharpness"}) == [
        "literal_error"
    ]


def test_a_focus_sweep_with_nothing_left_out_is_dumped_as_before() -> None:
    # D84, FM-107: the scan's and focus-on-cells' sweeps leave nothing out, and their
    # records are written exactly as before #1044, so an older smc still reads them.
    sweep = FocusSweep.model_validate(_SWEEP)
    assert sweep.left_out_um == ()
    for mode in ("python", "json"):
        assert "left_out_um" not in sweep.model_dump(mode=mode)
    assert "left_out_um" not in sweep.model_dump_json()
    assert sweep.model_dump(mode="json") == {**_SWEEP}
    # Nested in a scan's field focus too.
    field = FieldFocus.model_validate(_FIELD_FOCUS)
    assert "left_out_um" not in field.model_dump(mode="json")["sweep"]


def test_a_focus_sweep_keeps_its_left_out_planes() -> None:
    sweep = FocusSweep.model_validate({**_SWEEP, "left_out_um": [1502.0, 1498.0]})
    # The targets, in the sweep's order: never sorted, never readbacks.
    assert sweep.left_out_um == (1502.0, 1498.0)
    dumped = sweep.model_dump(mode="json")
    assert dumped["left_out_um"] == [1502.0, 1498.0]
    assert FocusSweep.model_validate(dumped) == sweep


def test_a_checkpoint_without_a_failed_sweep_is_dumped_as_before() -> None:
    without = {k: v for k, v in _WELL_PLANES_CHECKPOINT.items() if k != "failed_sweep"}
    checkpoint = WellPlanesCheckpoint.model_validate(without)
    assert checkpoint.failed_sweep is None
    for mode in ("python", "json"):
        assert "failed_sweep" not in checkpoint.model_dump(mode=mode)
    assert "failed_sweep" not in checkpoint.model_dump_json()
    # With one, it is written and read back whole.
    full = WellPlanesCheckpoint.model_validate(_WELL_PLANES_CHECKPOINT)
    assert full.model_dump(mode="json")["failed_sweep"] == _SWEEP_SO_FAR
    assert WellPlanesCheckpoint.model_validate(full.model_dump(mode="json")) == full


def test_a_checkpoint_with_no_refocus_replaced_or_edge_is_written_as_before() -> None:
    # An older smc refuses a key it does not know (FM-107): at their defaults the three
    # fields of #1046 are left out of every dump.
    checkpoint = WellPlanesCheckpoint.model_validate(_WELL_PLANES_CHECKPOINT)
    assert (checkpoint.refocus, checkpoint.replaced, checkpoint.edge) == (
        False,
        (),
        None,
    )
    for mode in ("python", "json"):
        dumped = checkpoint.model_dump(mode=mode)
        assert set(dumped) == set(_WELL_PLANES_CHECKPOINT)
    for key in ("refocus", "replaced", "edge"):
        assert f'"{key}"' not in checkpoint.model_dump_json()
    # Each one set is written and read back whole, on its own.
    for extra in (
        {"refocus": True, "asked": None, "sweep": None, "dz_um": None},
        {"replaced": [_WELL_PLANE_REFERENCE, _WELL_PLANE]},
        {"edge": "up", "asked": "at-edge"},
    ):
        full = WellPlanesCheckpoint.model_validate({**_WELL_PLANES_CHECKPOINT, **extra})
        dumped = full.model_dump(mode="json")
        assert set(dumped) == set(_WELL_PLANES_CHECKPOINT) | set(extra)
        assert WellPlanesCheckpoint.model_validate(dumped) == full
    assert _error_types(
        WellPlanesCheckpoint, {**_WELL_PLANES_CHECKPOINT, "edge": "left"}
    ) == ["literal_error"]


def test_a_result_with_nothing_replaced_is_written_as_before() -> None:
    result = WellPlanesResult.model_validate(_WELL_PLANES)
    assert result.replaced == ()
    for mode in ("python", "json"):
        assert "replaced" not in result.model_dump(mode=mode)
    assert '"replaced"' not in result.model_dump_json()
    with_replaced = WellPlanesResult.model_validate(
        {**_WELL_PLANES, "replaced": [_WELL_PLANE_REFERENCE, _WELL_PLANE]}
    )
    dumped = with_replaced.model_dump(mode="json")
    assert [p["well"] for p in dumped["replaced"]] == ["B2", "B3"]
    assert WellPlanesResult.model_validate(dumped) == with_replaced


def test_why_words_at_edge_name_the_side_and_keep_the_old_words_without_one() -> None:
    kw: dict[str, Any] = {"range_um": 30.0, "first": "B2"}
    assert why_words("at-edge", edge="up", **kw) == "the cells are likely higher up"
    assert why_words("at-edge", edge="down", **kw) == "the cells are likely lower down"
    assert EDGE_WORDS == {
        "up": "the cells are likely higher up",
        "down": "the cells are likely lower down",
    }
    # A checkpoint written before #1046 has no side: the old words.
    assert why_words("at-edge", **kw) == "the sharpest plane at the sweep's edge"
    # The side belongs to at-edge only: another outcome keeps its own words.
    assert why_words("flat", edge="up", **kw) == "no peak within 30 µm of B2's plane"


def test_a_sweep_so_far_refuses_readbacks_and_scores_of_different_lengths() -> None:
    assert _error_types(SweepSoFar, {**_SWEEP_SO_FAR, "scores": [0.1, 0.2]}) == [
        "value_error"
    ]
    assert _error_types(SweepSoFar, {**_SWEEP_SO_FAR, "z_um": [], "scores": [0.1]}) == [
        "value_error"
    ]
    # Zero planes landed is a curve: a drive that never lands (D82).
    empty = SweepSoFar.model_validate({**_SWEEP_SO_FAR, "z_um": [], "scores": []})
    assert empty.z_um == ()


def test_a_field_focus_has_its_sweep_exactly_when_swept() -> None:
    assert _error_types(FieldFocus, {**_FIELD_FOCUS, "sweep": None}) == ["value_error"]
    well = {**_FIELD_FOCUS, "source": "well"}
    assert _error_types(FieldFocus, well) == ["value_error"]


def test_a_map_field_focus_needs_its_map_z_and_its_anchor() -> None:
    # m3 §21.12.4: the frame's Z command is map_z_um + anchor_um, so a map focus
    # without either says nothing of where the frame was taken.
    for key in ("map_z_um", "anchor_um"):
        assert _error_types(FieldFocus, {**_FIELD_FOCUS_MAP, key: None}) == [
            "value_error"
        ]
        assert _error_types(FieldFocus, _without(_FIELD_FOCUS_MAP, (key,))) == [
            "value_error"
        ]
        # And the other side: a swept or well focus holds neither.
        assert _error_types(FieldFocus, {**_FIELD_FOCUS, key: 1.0}) == ["value_error"]
        well = {**_FIELD_FOCUS, "source": "well", "sweep": None, key: 1.0}
        assert _error_types(FieldFocus, well) == ["value_error"]
    # A map focus with or without its check sweep: both are frames at the map's Z,
    # and both come back through their dump.
    for sample in (_FIELD_FOCUS_MAP, _FIELD_FOCUS_MAP_UNCHECKED):
        focus = FieldFocus.model_validate(sample)
        assert (focus.sweep is None) == (sample["sweep"] is None)
        assert FieldFocus.model_validate(focus.model_dump(mode="json")) == focus


def test_a_swept_or_well_focus_dumps_no_map_key() -> None:
    # A scan with per-field or per-well is written as before the map existed, so
    # an older smc reads it: its model refuses a key it does not know (FM-107).
    well = {**_FIELD_FOCUS, "source": "well", "sweep": None}
    for sample in (_FIELD_FOCUS, well):
        focus = FieldFocus.model_validate(sample)
        for dump in (
            focus.model_dump(),
            focus.model_dump(mode="json"),
            json.loads(focus.model_dump_json()),
        ):
            assert set(dump) == set(sample)
    mapped = FieldFocus.model_validate(_FIELD_FOCUS_MAP).model_dump(mode="json")
    assert (mapped["map_z_um"], mapped["anchor_um"]) == (1581.5, -81.25)
    # Nested in a frame, each is left out by its own rule.
    frame = ScanFrame.model_validate(_FRAME_FOCUSED).model_dump(mode="json")
    assert set(frame["cell_focus"]) == set(_FIELD_FOCUS)


def test_a_scan_without_the_map_dumps_no_focus_map_key() -> None:
    result = ScanResult.model_validate({**_SCAN, "plate_check": _PLATE_CHECK})
    assert result.focus_map is None
    for dump in (
        result.model_dump(),
        result.model_dump(mode="json"),
        json.loads(result.model_dump_json()),
    ):
        assert "focus_map" not in dump
    mapped = ScanResult.model_validate({**_SCAN, "focus_map": _FOCUS_MAP_USE})
    dumped = mapped.model_dump(mode="json")
    assert dumped["focus_map"]["start_anchor_um"] == -81.75
    assert ScanResult.model_validate(dumped) == mapped


def test_a_frame_without_timing_is_dumped_without_the_key() -> None:
    # m3 §31.2 D5: a frame that was not timed (a document written before) is
    # written exactly as it was, so an older smc still reads it: its model
    # refuses a key it does not know (FM-107).
    frame = ScanFrame.model_validate(_FRAME)
    assert frame.timing is None
    for dump in (
        frame.model_dump(),
        frame.model_dump(mode="json"),
        json.loads(frame.model_dump_json()),
    ):
        assert set(dump) == set(_FRAME)
    # Nested in a result, and each key is left out by its own rule.
    result = ScanResult.model_validate({**_SCAN, "frames": [_FRAME, _FRAME_FOCUSED]})
    plain, timed = result.model_dump(mode="json")["frames"]
    assert "timing" not in plain
    assert timed["timing"] == _FIELD_TIMING
    only_offsets = ScanFrame.model_validate(
        {**_FRAME, "well_dx_um": 1.0, "well_dy_um": 2.0}
    )
    assert "timing" not in only_offsets.model_dump(mode="json")


def test_a_frame_with_timing_round_trips_through_its_dump() -> None:
    frame = ScanFrame.model_validate({**_FRAME, "timing": _FIELD_TIMING})
    assert frame.timing == FieldTiming.model_validate(_FIELD_TIMING)
    for dump in (
        frame.model_dump(),
        frame.model_dump(mode="json"),
        json.loads(frame.model_dump_json()),
    ):
        assert dump["timing"] == _FIELD_TIMING
    assert ScanFrame.model_validate_json(frame.model_dump_json()) == frame
    # A timing of exactly zero in every part is a measured field, not a missing
    # one: it stays in the dump (FM-203's neutral value is not "not recorded").
    zero = ScanFrame.model_validate(
        {**_FRAME, "timing": {key: 0.0 for key in _FIELD_TIMING}}
    )
    assert zero.timing is not None
    assert "timing" in zero.model_dump(mode="json")


def test_a_frame_of_a_document_written_before_timing_reads_none() -> None:
    # Not recorded is None, never zero: a report must not sum a zero it invented.
    frame = ScanFrame.model_validate(_FRAME)
    assert frame.timing is None
    assert ScanFrame.model_validate(frame.model_dump(mode="json")).timing is None


def test_a_scan_result_without_well_timing_is_dumped_without_the_key() -> None:
    result = ScanResult.model_validate(_SCAN)
    assert result.well_timing == ()
    for dump in (
        result.model_dump(),
        result.model_dump(mode="json"),
        json.loads(result.model_dump_json()),
    ):
        assert "well_timing" not in dump
    assert ScanResult.model_validate(result.model_dump(mode="json")) == result
    assert result.timing_line() is None


def test_a_scan_result_with_well_timing_dumps_it_and_reads_it_back() -> None:
    timed = ScanResult.model_validate({**_SCAN, "well_timing": [_WELL_TIMING]})
    dumped = timed.model_dump(mode="json")
    assert dumped["well_timing"] == [_WELL_TIMING]
    assert ScanResult.model_validate(dumped) == timed
    # The rule is its own: the plate check's key stays out when only this is set.
    assert "plate_check" not in dumped
    assert "focus_map" not in dumped


def test_a_field_and_a_wells_total_is_the_sum_of_its_four_parts() -> None:
    field = FieldTiming.model_validate(_FIELD_TIMING)
    assert field.total_s == pytest.approx(0.125 + 0.0625 + 0.375 + 0.1875)
    well = WellTiming.model_validate(_WELL_TIMING)
    assert well.total_s == pytest.approx(0.25 + 0.125 + 0.75 + 0.375)
    # A property is not a field: the dump holds the four parts and nothing else.
    assert "total_s" not in field.model_dump()
    assert "total_s" not in well.model_dump()


def test_an_anchor_try_holds_its_sweep_or_its_error_not_both() -> None:
    both = {**_ANCHOR_TRY, "error": "HardwareError: x"}
    assert _error_types(AnchorTry, both) == ["value_error"]
    neither = {**_ANCHOR_TRY, "sweep": None}
    assert _error_types(AnchorTry, neither) == ["value_error"]
    AnchorTry.model_validate(_ANCHOR_TRY_FAILED)
    # The readback and the map's Z go together: all set or all None.
    for key in ("x_um", "y_um", "map_z_um"):
        assert _error_types(AnchorTry, {**_ANCHOR_TRY_FAILED, key: None}) == [
            "value_error"
        ]
        assert _error_types(AnchorTry, {**_ANCHOR_TRY_UNMOVED, key: 1.0}) == [
            "value_error"
        ]


def test_a_swept_anchor_needs_a_peak_and_a_start_anchor_none() -> None:
    flat = {**_ANCHOR_TRY, "sweep": {**_SWEEP, "outcome": "flat", "best_z_um": None}}
    no_peak = {**_FOCUS_ANCHOR, "tries": [flat, _ANCHOR_TRY_FAILED]}
    assert _error_types(FocusAnchor, no_peak) == ["value_error"]
    assert _error_types(FocusAnchor, {**_FOCUS_ANCHOR, "tries": []}) == ["value_error"]
    FocusAnchor.model_validate({**no_peak, "source": "start"})
    assert _error_types(FocusAnchor, {**_FOCUS_ANCHOR, "source": "start"}) == [
        "value_error"
    ]
    # A well that is not scanned holds no peak either (D23, #688).
    assert _error_types(
        FocusAnchor, {**_FOCUS_ANCHOR, "source": "none", "anchor_um": None}
    ) == ["value_error"]


def test_an_anchor_is_none_exactly_when_its_well_is_not_scanned() -> None:
    # m3 §21.12.4 (#688): source "none" is the well no sweep anchored and the
    # operator did not focus in; it has no anchor, and the other two always do.
    none = FocusAnchor.model_validate(_FOCUS_ANCHOR_NONE)
    assert (none.source, none.anchor_um) == ("none", None)
    assert FocusAnchor.model_validate(none.model_dump(mode="json")) == none
    # "none" with a float anchor is refused, and so are "start" and "swept" with None.
    assert _error_types(FocusAnchor, {**_FOCUS_ANCHOR_NONE, "anchor_um": -81.75}) == [
        "value_error"
    ]
    for source, tries in (
        ("start", _FOCUS_ANCHOR_NONE["tries"]),
        ("swept", _FOCUS_ANCHOR["tries"]),
    ):
        refused = {
            **_FOCUS_ANCHOR_NONE,
            "source": source,
            "tries": tries,
            "anchor_um": None,
        }
        assert _error_types(FocusAnchor, refused) == ["value_error"]
    # A "none" anchor with a try that found a peak is a contradiction: it would
    # have been "swept".
    peak = {**_FOCUS_ANCHOR_NONE, "tries": _FOCUS_ANCHOR["tries"]}
    assert _error_types(FocusAnchor, peak) == ["value_error"]


def test_a_focus_map_use_without_a_start_well_is_an_older_checkpoint() -> None:
    # m3 §21.12.4 (#688): a checkpoint written before start_well existed validates,
    # and holds None: no well is the operator's, and a flat well there is not scanned.
    older = {k: v for k, v in _FOCUS_MAP_USE.items() if k != "start_well"}
    assert FocusMapUse.model_validate(older).start_well is None
    assert FocusMapUse.model_validate(_FOCUS_MAP_USE).start_well == "B4"
    assert (
        FocusMapUse.model_validate(
            FocusMapUse.model_validate(older).model_dump()
        ).model_dump(mode="json")["start_well"]
        is None
    )


def test_an_operator_anchor_holds_its_focus_and_no_peak() -> None:
    # m3 §21.12.8 D25: a well no sweep anchored, focused by the operator when the
    # scan asked. Like "start", it holds no peak and an anchor; its focus is kept.
    operator = FocusAnchor.model_validate(_FOCUS_ANCHOR_OPERATOR)
    assert operator.operator == OperatorFocus.model_validate(_OPERATOR_FOCUS)
    assert FocusAnchor.model_validate(operator.model_dump(mode="json")) == operator
    # The focus is set exactly when the source is "operator", from both sides.
    no_focus = {**_FOCUS_ANCHOR_OPERATOR, "operator": None}
    assert _error_types(FocusAnchor, no_focus) == ["value_error"]
    assert _error_types(
        FocusAnchor, _without(_FOCUS_ANCHOR_OPERATOR, ("operator",))
    ) == ["value_error"]
    for other in (
        {**_FOCUS_ANCHOR, "operator": _OPERATOR_FOCUS},
        {**_FOCUS_ANCHOR_NONE, "operator": _OPERATOR_FOCUS},
        {
            **_FOCUS_ANCHOR_NONE,
            "source": "start",
            "anchor_um": -81.75,
            "operator": _OPERATOR_FOCUS,
        },
    ):
        assert _error_types(FocusAnchor, other) == ["value_error"]
    # No peak, and an anchor: a peak would have made it "swept", no anchor "none".
    peak = {**_FOCUS_ANCHOR_OPERATOR, "tries": _FOCUS_ANCHOR["tries"]}
    assert _error_types(FocusAnchor, peak) == ["value_error"]
    assert _error_types(FocusAnchor, {**_FOCUS_ANCHOR_OPERATOR, "anchor_um": None}) == [
        "value_error"
    ]
    # The operator's numbers refuse what is not finite.
    for key in _OPERATOR_FOCUS:
        assert _error_types(OperatorFocus, {**_OPERATOR_FOCUS, key: math.nan})


def test_an_anchor_and_a_map_use_without_the_new_fields_dump_no_new_key() -> None:
    # FM-107: a scan without unanchored=ask is written byte for byte as before #804,
    # so an older smc still reads it: its model refuses a key it does not know.
    for sample in (_FOCUS_ANCHOR, _FOCUS_ANCHOR_NONE):
        anchor = FocusAnchor.model_validate(sample)
        for dump in (
            anchor.model_dump(),
            anchor.model_dump(mode="json"),
            json.loads(anchor.model_dump_json()),
        ):
            assert list(dump) == list(sample)
    use = FocusMapUse.model_validate(_FOCUS_MAP_USE)
    for dump in (
        use.model_dump(),
        use.model_dump(mode="json"),
        json.loads(use.model_dump_json()),
    ):
        assert "asked_well" not in dump
        assert all("operator" not in anchor for anchor in dump["anchors"])
    # start_well keeps its null: only the new key is left out (#804's plan).
    unset = {**_FOCUS_MAP_USE, "start_well": None}
    assert (
        FocusMapUse.model_validate(unset).model_dump(mode="json")["start_well"] is None
    )
    # The JSON text is the one written before #804: same keys, same order.
    assert list(use.model_dump(mode="json")) == [
        "run_doc",
        "scan_attempt",
        "measured",
        "start_anchor_um",
        "anchors",
        "start_well",
    ]
    # Set, each is written and read back.
    asked = FocusMapUse.model_validate(_FOCUS_MAP_USE_ASKED)
    dumped = asked.model_dump(mode="json")
    assert dumped["asked_well"] == "C3"
    assert dumped["anchors"][-1]["operator"] == _OPERATOR_FOCUS
    assert "operator" not in dumped["anchors"][0]
    assert FocusMapUse.model_validate(dumped) == asked
    # Nested in a scan result, each is left out by its own rule.
    result = ScanResult.model_validate({**_SCAN, "focus_map": _FOCUS_MAP_USE})
    assert "asked_well" not in result.model_dump(mode="json")["focus_map"]


def test_a_cell_focus_result_names_one_file_per_plane_or_none() -> None:
    two = {**_CELL_FOCUS, "files": _CELL_FOCUS["files"][:2]}
    assert _error_types(CellFocusResult, two) == ["value_error"]
    CellFocusResult.model_validate({**_CELL_FOCUS, "files": []})


def test_frame_index_maps_a_well_to_the_positions_of_its_frames() -> None:
    def frame(well: str, index: int) -> dict[str, Any]:
        return {**_FRAME, "well": well, "index": index, "name": f"{well}_{index:04d}"}

    # Frames in the order A1, B1, A1: a well's positions are not contiguous, the
    # wells come in the order of their first frame, and a well with no frame
    # (every field of C1 failed) is absent.
    result = ScanResult.model_validate(
        {**_SCAN, "frames": [frame("A1", 0), frame("B1", 0), frame("A1", 1)]}
    )
    index = result.frame_index()
    assert index == {"A1": [0, 2], "B1": [1]}
    assert list(index) == ["A1", "B1"]
    assert "C1" not in index
    assert ScanResult.model_validate({**_SCAN, "frames": []}).frame_index() == {}


# --- timings, the route, and what the foundation may import ----------------------


def test_move_ms_is_zero_for_no_distance_and_linear_beyond_it() -> None:
    timings = TimingsResult.model_validate(_TIMINGS)  # 30 ms overhead, 12.5 ms/mm
    assert timings.move_ms(0.0) == 0.0
    assert timings.move_ms(-5.0) == 0.0
    assert timings.move_ms(1000.0) == pytest.approx(42.5)
    assert timings.move_ms(2000.0) == pytest.approx(55.0)
    # A nan would slip past `<= 0` and give a nan time that every sum then carries.
    for bad in (math.nan, math.inf, -math.inf):
        with pytest.raises(
            ValueError,
            match=rf"\Adistance_um must be finite, got {re.escape(repr(bad))}\Z",
        ):
            timings.move_ms(bad)


def test_route_to_useq_keeps_the_route_order_and_an_unknown_z() -> None:
    stops = [
        {
            **_STOP,
            "order": 0,
            "name": "B1_0000",
            "x_um": 5.0,
            "y_um": 6.0,
            "z_um": None,
        },
        {**_STOP, "order": 1, "name": "A1_0002", "x_um": 1.0, "y_um": 2.0, "z_um": 3.0},
    ]
    route = RouteResult.model_validate({**_ROUTE, "positions": stops})
    positions = route.to_useq()
    assert all(isinstance(p, useq.AbsolutePosition) for p in positions)
    # The order of the route, not of the names, and a z that is unknown stays so.
    assert [(p.name, p.x, p.y, p.z) for p in positions] == [
        ("B1_0000", 5.0, 6.0, None),
        ("A1_0002", 1.0, 2.0, 3.0),
    ]
    assert RouteResult.model_validate({**_ROUTE, "positions": []}).to_useq() == ()


def test_a_stop_without_an_offset_from_focus_dumps_without_the_key() -> None:
    # m3 §26.3: a route from a scan without the focus step is written exactly as
    # before the field existed, so an older smc still reads it (its model refuses
    # a key it does not know, FM-107). Nested in a result too, and in every dump.
    stop = RoutePosition.model_validate(_STOP)
    assert stop.offset_from_focus is None
    for dump in (
        stop.model_dump(),
        stop.model_dump(mode="json"),
        json.loads(stop.model_dump_json()),
    ):
        assert set(dump) == set(_STOP)
    # An explicit None is the same stop, and the same dump.
    assert RoutePosition.model_validate({**_STOP, "offset_from_focus": None}) == stop
    route = RouteResult.model_validate({**_ROUTE, "positions": [_STOP, _STOP_DERIVED]})
    plain, derived = route.model_dump(mode="json")["positions"]
    assert set(plain) == set(_STOP)
    assert derived["offset_from_focus"] == _OFFSET_FROM_FOCUS
    assert RouteResult.model_validate(route.model_dump(mode="json")) == route
    assert set(json.loads(route.model_dump_json())["positions"][0]) == set(_STOP)


def test_an_offset_from_focus_needs_a_pfs_offset_and_a_non_zero_factor() -> None:
    # A derivation with no offset to be the cells' plane's, and a factor of zero
    # (which makes every distance worth nothing), are records nobody may write.
    with pytest.raises(ValidationError) as raised:
        RoutePosition.model_validate({**_STOP_DERIVED, "pfs_offset": None})
    (error,) = raised.value.errors()
    assert error["type"] == "value_error"
    assert "offset_from_focus" in error["msg"]
    assert "pfs_offset" in error["msg"]
    for zero in (0.0, -0.0):
        sample = {**_OFFSET_FROM_FOCUS, "offset_per_um": zero}
        assert _error_types(OffsetFromFocus, sample) == ["value_error"]
        with pytest.raises(ValidationError, match="offset_per_um"):
            RoutePosition.model_validate({**_STOP_DERIVED, "offset_from_focus": sample})
    # A negative factor is a sign, which the record keeps.
    negative = OffsetFromFocus.model_validate(
        {**_OFFSET_FROM_FOCUS, "offset_per_um": -112.6}
    )
    assert negative.offset_per_um == -112.6


class _OlderStop(SlotValue):
    """``RoutePosition`` as it was before ``offset_from_focus``: what an older smc reads a route with."""

    order: int
    well: str
    name: str
    x_um: float
    y_um: float
    z_um: float | None
    pfs_offset: float | None
    counts: dict[str, int]


def test_a_route_with_a_derived_stop_is_refused_by_a_model_without_the_field() -> None:
    # FM-107, as intended (m3 §26.3): an older smc must not load a route whose
    # offsets it cannot say were derived, and write it back without that.
    route = RouteResult.model_validate({**_ROUTE, "positions": [_STOP, _STOP_DERIVED]})
    plain, derived = route.model_dump(mode="json")["positions"]
    _OlderStop.model_validate(plain)
    with pytest.raises(ValidationError) as raised:
        _OlderStop.model_validate(derived)
    assert [(e["type"], e["loc"]) for e in raised.value.errors()] == [
        ("extra_forbidden", ("offset_from_focus",))
    ]


def test_a_stop_without_a_score_or_measures_dumps_without_the_keys() -> None:
    # Algorithms §5.6: the default selector gives neither, and its route is written
    # exactly as before they existed, so every run document already on disk reads
    # and writes unchanged (FM-107), in every dump and nested in a result.
    stop = RoutePosition.model_validate(_STOP)
    assert stop.score is None
    assert stop.measures == {}
    for dump in (
        stop.model_dump(),
        stop.model_dump(mode="json"),
        json.loads(stop.model_dump_json()),
    ):
        assert set(dump) == set(_STOP)
    # An explicit None and an empty dict are the same stop, and the same dump.
    explicit = RoutePosition.model_validate({**_STOP, "score": None, "measures": {}})
    assert explicit == stop
    assert set(explicit.model_dump(mode="json")) == set(_STOP)
    route = RouteResult.model_validate({**_ROUTE, "positions": [_STOP, _STOP_DERIVED]})
    assert all(
        {"score", "measures"}.isdisjoint(position)
        for position in route.model_dump(mode="json")["positions"]
    )
    assert "score" not in route.model_dump_json()
    assert "measures" not in route.model_dump_json()


def test_a_route_made_with_no_score_reads_in_a_model_that_does_not_know_them() -> None:
    # The pattern of the derived offset above: a route by the default selector is
    # read by an smc from before the fields, whose model refuses a key it does not
    # know, and one with a score is not (as intended: that smc would drop it).
    route = RouteResult.model_validate({**_ROUTE, "positions": [_STOP]})
    (plain,) = route.model_dump(mode="json")["positions"]
    _OlderStop.model_validate(plain)
    scored = RoutePosition.model_validate(
        {**_STOP, "score": 0.5, "measures": {"density_per_mm2": 12.0}}
    )
    with pytest.raises(ValidationError) as raised:
        _OlderStop.model_validate(scored.model_dump(mode="json"))
    assert {tuple(e["loc"]) for e in raised.value.errors()} == {
        ("score",),
        ("measures",),
    }


def test_a_score_and_measures_round_trip() -> None:
    stop = RoutePosition.model_validate(
        {
            **_STOP,
            "score": 0.5,
            "measures": {"density_per_mm2": 12.0, "nn_median_um": 0.0},
        }
    )

    dump = stop.model_dump(mode="json")

    assert dump["score"] == 0.5
    assert dump["measures"] == {"density_per_mm2": 12.0, "nn_median_um": 0.0}
    assert RoutePosition.model_validate(dump) == stop
    assert RoutePosition.model_validate_json(stop.model_dump_json()) == stop
    route = RouteResult.model_validate({**_ROUTE, "positions": [stop.model_dump()]})
    assert RouteResult.model_validate(route.model_dump(mode="json")) == route
    # A score of 0.0 is a score, and a measure of 0.0 is a measure: only None and {} are left out.
    zero = RoutePosition.model_validate({**_STOP, "score": 0.0})
    assert zero.model_dump(mode="json")["score"] == 0.0
    assert "measures" not in zero.model_dump(mode="json")
    only_measures = RoutePosition.model_validate({**_STOP, "measures": {"a": 0.0}})
    assert "score" not in only_measures.model_dump(mode="json")
    assert only_measures.model_dump(mode="json")["measures"] == {"a": 0.0}


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
def test_a_non_finite_score_or_measure_is_refused(bad: float) -> None:
    with pytest.raises(ValidationError, match="score"):
        RoutePosition.model_validate({**_STOP, "score": bad})
    with pytest.raises(ValidationError, match="measures"):
        RoutePosition.model_validate({**_STOP, "measures": {"density_per_mm2": bad}})


def _imports_of(path: Path) -> set[str]:
    """Every module a source file imports, by its dotted name.

    ``from smc import hardware`` imports ``smc.hardware`` as much as
    ``import smc.hardware`` does, so each name of a ``from`` is recorded under
    its module. A relative import is recorded with its dots, and the test below
    refuses any: the project imports absolutely, and a dotted name that starts
    with a dot would slip past a check for ``smc.hardware``.
    """
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            module = ("." * node.level) + (node.module or "")
            names.add(module)
            names.update(f"{module}.{alias.name}" for alias in node.names)
    return names


def test_the_foundation_imports_no_hardware_and_files_imports_no_plugins() -> None:
    # ADR-0003: hardware is reached only through smc.hardware, by the layers that
    # own a device. The slot models and the geometry are arithmetic on numbers.
    root = Path(smc.__file__).parent
    foundation = [root / "plugins" / "geometry.py", root / "run" / "files.py"]
    foundation += sorted((root / "plugins" / "slots").glob("*.py"))
    assert len(foundation) >= 14  # geometry, files, and the twelve slot modules
    for path in foundation:
        for name in _imports_of(path):
            assert not name.startswith("."), (path.name, name)
            assert not name.startswith(("smc.hardware", "pymmcore")), (path.name, name)
    # smc.run is below smc.plugins: plugins depend on the document, not the reverse.
    assert not [n for n in _imports_of(root / "run" / "files.py") if "smc.plugins" in n]
    assert not [
        n for n in _imports_of(root / "run" / "document.py") if "smc.plugins" in n
    ]
    # And smc.plugins never loads the foundation by accident (m3 §3: plugins import
    # what they need from it, a plugin that is merely listed does not).
    package = _imports_of(root / "plugins" / "__init__.py")
    assert not [n for n in package if n.startswith("smc.plugins.slots")]
    assert "smc.plugins.geometry" not in package


#: The names of design §3's map that ``smc.plugins.slots`` re-exports, and that eight
#: parallel issues import: a rename or a drop is a plan deviation, not a quiet edit.
SLOTS_MAP = {
    "AlgorithmUse",
    "AnchorTry",
    "CameraCalibration",
    "Cell",
    "CellFocusResult",
    "CellsFile",
    "CellsResult",
    "CheckedWell",
    "DensityResult",
    "DensityWell",
    "EdgeTexture",
    "FailedField",
    "FieldFocus",
    "FieldTiming",
    "FocusAnchor",
    "FocusMapUse",
    "FocusState",
    "FocusSweep",
    "IMAGE_SIDES",
    "ImageSide",
    "LatticeFit",
    "MeasuredOffset",
    "NisExportResult",
    "ObjectiveOffsetsResult",
    "ObjectiveShiftResult",
    "OffsetFromFocus",
    "OffsetWell",
    "OperatorFocus",
    "PlanSelection",
    "PlannedField",
    "PlateCheck",
    "PlateCheckResult",
    "PlateResult",
    "ReportResult",
    "RoutePosition",
    "RouteResult",
    "ScanFrame",
    "ScanPlanResult",
    "ScanResult",
    "ShiftEdge",
    "ShiftWell",
    "SlotValue",
    "TargetMeasure",
    "TimingsResult",
    "WallFrame",
    "WallImages",
    "WallSide",
    "WallTouch",
    "WellFit",
    "WellGeometry",
    "WellRef",
    "WellTiming",
    "holder_estimate",
    "load_cells",
    "load_frame",
    "measures_text",
    "normalise_well",
    "refuse_image_side",
    "score_text",
    "well_geometry",
    # m5 §30.13.3: the wells' planes (#926), and the words of their question, which the
    # recipe reads from here because it may import no tool.
    "AskedWhy",
    "PlaneSource",
    "WellPlane",
    "WellPlanesCheckpoint",
    "WellPlanesResult",
    "WHY_WORDS",
    "Z_MOVED_UNLOCKED",
    "signed_um",
    "why_words",
    # m5 §30.13.7: the curve a failed sweep had read, kept in the checkpoint (#1044).
    "SweepSoFar",
    # m5 §30.13.8 D96: an at-edge question's side, in the operator's words (#1046).
    "EdgeSide",
    "EDGE_WORDS",
    # timelapse §2.9: a visit's line, the checkpoint and the result (#989).
    "CorrectionRecord",
    "TimelapseCheckpoint",
    "TimelapseResult",
    "TrackStepRecord",
    "Visit",
    # timelapse §4.9: what a time-lapse with no image says, read by the recipe (#1233).
    "NOTHING_IMAGED",
    "visits_problem_head",
    # timelapse §4.4 D45: the objects found on each well's picture (#1068).
    "WellObject",
    "WellObjectsResult",
}


def test_slots_re_exports_every_name_of_the_design_map() -> None:
    assert set(slots.__all__) == SLOTS_MAP
    # What `import *` would bind: every name of `__all__` must resolve.
    assert [name for name in slots.__all__ if not hasattr(slots, name)] == []


def test_the_plugin_package_exports_plugin_run_error() -> None:
    import smc.plugins

    assert "PluginRunError" in smc.plugins.__all__
    from smc.plugins import PluginRunError

    assert PluginRunError is smc.plugins.errors.PluginRunError


@pytest.mark.parametrize(
    "where",
    [(), ("well_points_plan",), ("plate",)],
    ids=["plan", "grid", "plate"],
)
def test_a_key_useq_would_drop_is_refused_inside_the_plate_plan(
    where: tuple[str, ...],
) -> None:
    # FM-107: useq's models ignore keys they do not know, so a key written by a
    # newer smc (or useq) would load, vanish, and be written back without it.
    sample = copy.deepcopy(_SCAN_PLAN)
    node = sample["plate_plan"]
    for step in where:
        node = node[step]
    node["bogus_nested"] = 1
    with pytest.raises(ValidationError) as raised:
        ScanPlanResult.model_validate(sample)
    (error,) = raised.value.errors()
    assert error["type"] == "value_error"
    assert error["loc"] == ("plate_plan",)
    dotted = ".".join(("plate_plan", *where, "bogus_nested"))
    assert error["msg"] == (
        f"Value error, {dotted} is not a key this smc knows; it would be dropped "
        f"(a newer smc wrote it? upgrade smc)"
    )


def test_a_plate_given_by_name_is_not_a_dropped_key() -> None:
    # useq turns "96-well" into a plate: the dump has a dict where the input had a
    # string, and that is a normalisation, not a loss.
    sample = copy.deepcopy(_SCAN_PLAN)
    sample["plate_plan"]["plate"] = "96-well"
    loaded = ScanPlanResult.model_validate(sample)
    assert loaded.plate_plan.plate.name == "96-well"


# --- a plan from a selection (m3 §28.3) ---------------------------------------------


def test_a_grid_plan_dumps_no_selection_and_no_stop_key() -> None:
    # FM-107: an older smc refuses a key it does not know, so a grid plan must be
    # written exactly as before the two fields existed.
    dumped = ScanPlanResult.model_validate(_SCAN_PLAN).model_dump(mode="json")
    assert "selection" not in dumped
    assert [sorted(field) for field in dumped["fields"]] == [sorted(_PLANNED)]
    assert "stop" not in dumped["fields"][0]
    # And the JSON text is the one written before: the keys in the same order.
    assert list(dumped) == list(_SCAN_PLAN)


def test_a_plan_dump_without_selection_or_stop_loads() -> None:
    loaded = ScanPlanResult.model_validate(_SCAN_PLAN)
    assert loaded.selection is None
    assert loaded.fields[0].stop is None
    chosen = ScanPlanResult.model_validate(
        {**_SCAN_PLAN, "fields": [_PLANNED_STOP], "selection": _SELECTION}
    )
    dumped = chosen.model_dump(mode="json")
    assert dumped["selection"] == _SELECTION
    assert dumped["fields"][0]["stop"] == "A1-07"
    assert ScanPlanResult.model_validate(dumped) == chosen
