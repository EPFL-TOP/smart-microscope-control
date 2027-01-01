"""Recipes: a chain of plugin runs from one operator action to the next, as data (ADR-0012, m5 §28).

``smc.recipes.shape`` is the shape every recipe has; ``smc.recipes.plate_to_nis`` the first
recipe, ``PLATE_TO_NIS``, and ``smc.recipes.plate_to_timelapse`` the second,
``PLATE_TO_TIMELAPSE``. ``RECIPES`` lists them in the order the operator's tool offers them, the
first being the default (timelapse D34). Pure: a recipe runs through ``PlatePage.run_recipe``,
which turns each action into a run, and nothing here imports ``smc.ui``, a backend of
``smc.hardware`` or Panel.
"""

from smc.recipes.needs import (
    AUTOFOCUS_HOLDS,
    HOLDER_CENTRE,
    LACK_AUTOFOCUS_HOLDS,
    LACK_HOLDER_CENTRE,
    LACK_HOLDER_CENTRE_RESTARTS,
    LACK_MAP_OBJECTIVE,
    LACK_SCAN_OBJECTIVE,
    LACKS_HEADLINE,
    MAP_OBJECTIVE,
    PLATE_PLACE,
    SCAN_OBJECTIVE,
    Need,
    NeedKey,
    StandSide,
    lacks,
    lacks_line,
)
from smc.recipes.plate_to_nis import PLATE_TO_NIS, registration_refs
from smc.recipes.plate_to_timelapse import PLATE_TO_TIMELAPSE
from smc.recipes.register_objective import (
    ObjectiveCandidate,
    RegisterChoice,
    choose_register_objective,
)
from smc.recipes.shape import (
    Action,
    Ask,
    AskFor,
    AskTemplate,
    AskText,
    Connect,
    Engage,
    GoTo,
    ObjectiveRole,
    PlacePlate,
    Position,
    Recipe,
    RecipeEnd,
    RecipeFacts,
    Run,
    RunFailure,
    Step,
    StepTime,
    TimelineSummary,
    Turn,
    action_name,
    ask_after,
    asked_for,
    merge_pairs,
    next_position,
    no_pairs,
    parts_ask,
    parts_ask_for,
    pending_ask,
    timeline_summary,
)

#: Every recipe the tool offers, the default first (timelapse §4.2).
RECIPES: tuple[Recipe, ...] = (PLATE_TO_NIS, PLATE_TO_TIMELAPSE)


def recipe_named(name: str) -> Recipe | None:
    """The recipe called ``name`` (``Recipe.name``), or ``None``: a timeline of a recipe this smc does not know."""
    for recipe in RECIPES:
        if recipe.name == name:
            return recipe
    return None


__all__ = [
    "AUTOFOCUS_HOLDS",
    "HOLDER_CENTRE",
    "LACKS_HEADLINE",
    "LACK_AUTOFOCUS_HOLDS",
    "LACK_HOLDER_CENTRE",
    "LACK_HOLDER_CENTRE_RESTARTS",
    "LACK_MAP_OBJECTIVE",
    "LACK_SCAN_OBJECTIVE",
    "MAP_OBJECTIVE",
    "PLATE_PLACE",
    "PLATE_TO_NIS",
    "PLATE_TO_TIMELAPSE",
    "RECIPES",
    "SCAN_OBJECTIVE",
    "Action",
    "Ask",
    "AskFor",
    "AskTemplate",
    "AskText",
    "Connect",
    "Engage",
    "GoTo",
    "Need",
    "NeedKey",
    "ObjectiveCandidate",
    "ObjectiveRole",
    "PlacePlate",
    "Position",
    "Recipe",
    "RecipeEnd",
    "RecipeFacts",
    "RegisterChoice",
    "Run",
    "RunFailure",
    "StandSide",
    "Step",
    "StepTime",
    "TimelineSummary",
    "Turn",
    "action_name",
    "ask_after",
    "asked_for",
    "choose_register_objective",
    "lacks",
    "lacks_line",
    "merge_pairs",
    "next_position",
    "no_pairs",
    "parts_ask",
    "parts_ask_for",
    "pending_ask",
    "recipe_named",
    "registration_refs",
    "timeline_summary",
]
