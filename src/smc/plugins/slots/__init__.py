"""The slot models of the plate-scan workflow (m3 §3).

Every stage of the workflow fills a slot of the run document with a result,
and the models of those results live here, in one package written first
(m3 §2.3): plugins built in parallel import their ``Result`` from here instead
of from modules that do not exist yet. ``smc.plugins`` does not import this
package, so importing a plugin never loads it by accident.
"""

from __future__ import annotations

from smc.plugins.slots.base import SlotValue
from smc.plugins.slots.camera_calibration import CameraCalibration
from smc.plugins.slots.cell_focus import (
    AnchorTry,
    CellFocusResult,
    FieldFocus,
    FocusAnchor,
    FocusMapUse,
    FocusSweep,
    OperatorFocus,
)
from smc.plugins.slots.cells import Cell, CellsFile, CellsResult, load_cells
from smc.plugins.slots.density import DensityResult, DensityWell
from smc.plugins.slots.nis_export import NisExportResult
from smc.plugins.slots.objective_offsets import (
    MeasuredOffset,
    ObjectiveOffsetsResult,
    OffsetWell,
    TargetMeasure,
)
from smc.plugins.slots.objective_shift import (
    EdgeTexture,
    ObjectiveShiftResult,
    ShiftEdge,
    ShiftWell,
)
from smc.plugins.slots.plate import (
    IMAGE_SIDES,
    ImageSide,
    LatticeFit,
    PlateResult,
    WallFrame,
    WallImages,
    WallSide,
    WallTouch,
    WellFit,
    WellGeometry,
    WellRef,
    holder_estimate,
    normalise_well,
    refuse_image_side,
    well_geometry,
)
from smc.plugins.slots.plate_check import CheckedWell, PlateCheck, PlateCheckResult
from smc.plugins.slots.report import ReportResult
from smc.plugins.slots.route import (
    AlgorithmUse,
    OffsetFromFocus,
    RoutePosition,
    RouteResult,
    measures_text,
    score_text,
)
from smc.plugins.slots.scan import (
    FailedField,
    FieldTiming,
    FocusState,
    ScanFrame,
    ScanResult,
    WellTiming,
    load_frame,
)
from smc.plugins.slots.scan_plan import PlannedField, PlanSelection, ScanPlanResult
from smc.plugins.slots.timelapse import (
    NOTHING_IMAGED,
    CorrectionRecord,
    TimelapseCheckpoint,
    TimelapseResult,
    TrackStepRecord,
    Visit,
    visits_problem_head,
)
from smc.plugins.slots.timings import TimingsResult
from smc.plugins.slots.well_objects import WellObject, WellObjectsResult
from smc.plugins.slots.well_planes import (
    EDGE_WORDS,
    WHY_WORDS,
    Z_MOVED_UNLOCKED,
    AskedWhy,
    EdgeSide,
    PlaneSource,
    SweepSoFar,
    WellPlane,
    WellPlanesCheckpoint,
    WellPlanesResult,
    signed_um,
    why_words,
)

__all__ = [
    "EDGE_WORDS",
    "IMAGE_SIDES",
    "NOTHING_IMAGED",
    "WHY_WORDS",
    "Z_MOVED_UNLOCKED",
    "AlgorithmUse",
    "AnchorTry",
    "AskedWhy",
    "CameraCalibration",
    "Cell",
    "CellFocusResult",
    "CellsFile",
    "CellsResult",
    "CheckedWell",
    "CorrectionRecord",
    "DensityResult",
    "DensityWell",
    "EdgeSide",
    "EdgeTexture",
    "FailedField",
    "FieldFocus",
    "FieldTiming",
    "FocusAnchor",
    "FocusMapUse",
    "FocusState",
    "FocusSweep",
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
    "PlaneSource",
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
    "SweepSoFar",
    "TargetMeasure",
    "TimelapseCheckpoint",
    "TimelapseResult",
    "TimingsResult",
    "TrackStepRecord",
    "Visit",
    "WallFrame",
    "WallImages",
    "WallSide",
    "WallTouch",
    "WellFit",
    "WellGeometry",
    "WellObject",
    "WellObjectsResult",
    "WellPlane",
    "WellPlanesCheckpoint",
    "WellPlanesResult",
    "WellRef",
    "WellTiming",
    "holder_estimate",
    "load_cells",
    "load_frame",
    "measures_text",
    "normalise_well",
    "refuse_image_side",
    "score_text",
    "signed_um",
    "visits_problem_head",
    "well_geometry",
    "why_words",
]
