"""The analysis track's modules: what works on acquired data and is not a selection algorithm.

This package is the analysis track's (ADR-0010; analysis design §1.1). It reads
a scan through the interfaces between the tracks (``smc.data``, the models of
``smc.plugins.slots``, ``smc.run``) and imports nothing of ``smc.hardware``,
``smc.testing``, ``smc.ui``, ``pymmcore_plus`` or ``pymmcore``:
``tests/analysis/test_analysis_imports.py`` holds it to that. It never writes
a stage record; a module writes only under a folder of the run folder that it
names (``review/`` for the review of fields).

Only the pure part is re-exported here, never a view: a script or a notebook
imports ``smc.analysis`` with the base install, and a view is imported by its
command, inside the command.
"""

from __future__ import annotations

from smc.analysis.review import (
    BY_HAND,
    STRATEGIES,
    FieldFilter,
    FieldImage,
    FieldsReview,
    ImageJudgement,
    ModelOutput,
    QueueRecord,
    ReviewError,
    ReviewField,
    ReviewSession,
    Verdict,
    WellCount,
)

__all__ = [
    "BY_HAND",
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
    "Verdict",
    "WellCount",
]
