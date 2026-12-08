"""The run document: what plugins write and read between two invocations (m3 §1.7)."""

from smc.run.document import (
    RECIPE_TEXT_CHARS,
    RECIPE_TEXT_TAIL_CHARS,
    SCHEMA_VERSION,
    ReadRecord,
    RecipeEvent,
    RecipeTimeline,
    RunDocument,
    RunDocumentError,
    StageRecord,
    StageStatus,
    append_recipe_event,
    write_stage,
)

__all__ = [
    "RECIPE_TEXT_CHARS",
    "RECIPE_TEXT_TAIL_CHARS",
    "SCHEMA_VERSION",
    "ReadRecord",
    "RecipeEvent",
    "RecipeTimeline",
    "RunDocument",
    "RunDocumentError",
    "StageRecord",
    "StageStatus",
    "append_recipe_event",
    "write_stage",
]
