"""Recipes: a chain of plugin runs from one operator action to the next, as data (ADR-0012, m5 §28).

``smc.recipes.shape`` is the shape every recipe has; ``smc.recipes.plate_to_nis`` the first
recipe, ``PLATE_TO_NIS``. Pure: a recipe runs through ``PlatePage.run_recipe``, which turns
each action into a run, and nothing here imports ``smc.ui``, a backend of ``smc.hardware``
or Panel.
"""

from smc.recipes.plate_to_nis import PLATE_TO_NIS, registration_refs
from smc.recipes.register_objective import (
    ObjectiveCandidate,
    RegisterChoice,
    choose_register_objective,
)
from smc.recipes.shape import (
    Action,
    Ask,
    AskFor,
    Connect,
    Engage,
    GoTo,
    ObjectiveRole,
    Position,
    Recipe,
    RecipeEnd,
    RecipeFacts,
    Run,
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
    pending_ask,
    timeline_summary,
)

__all__ = [
    "PLATE_TO_NIS",
    "Action",
    "Ask",
    "AskFor",
    "Connect",
    "Engage",
    "GoTo",
    "ObjectiveCandidate",
    "ObjectiveRole",
    "Position",
    "Recipe",
    "RecipeEnd",
    "RecipeFacts",
    "RegisterChoice",
    "Run",
    "Step",
    "StepTime",
    "TimelineSummary",
    "Turn",
    "action_name",
    "ask_after",
    "asked_for",
    "choose_register_objective",
    "merge_pairs",
    "next_position",
    "no_pairs",
    "pending_ask",
    "registration_refs",
    "timeline_summary",
]
