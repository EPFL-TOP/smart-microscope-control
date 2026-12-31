"""The last finished run's times per step, kept on the stand's PC (m5 §40 D2, ADR-0012).

The operator's tool says how long is left from what the last finished run of the same recipe
took on this stand. A run folder is per plate, so the times live in the stand's store beside
the kept calibrations (``smc.plugins.kept``), outside any run folder and outside the
repository: ``<root>/<profile slug>/recipe-times@<recipe slug>.json``, replaced whole at each
finished run. The store's rules are ``kept``'s: a write is never half-done (FM-38), a read
never guesses (a file that cannot be read, decoded or validated, or that names another stand
or recipe, is a ``KeptError``), and a file is data: it is validated, never trusted (FM-125).

Nothing here imports ``smc.hardware`` or ``smc.recipes``: the caller passes the names.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError

from smc.plugins.kept import KeptError, kept_path, stand_data_root
from smc.run.files import retry_on_permission_error, write_atomically

__all__ = ["RecipeTimes", "keep_times", "read_times"]

#: The kind of the file, its prefix in the store (``kept_path``).
_KIND = "recipe-times"


class RecipeTimes(BaseModel):
    """smc's own seconds per step of one finished run of one recipe on one stand.

    ``seconds`` is by step key, every step of the recipe; ``wells`` the wells the operator
    answered with, since a scan's time goes with them. ``ended_utc`` has a zone: a naive
    time would be read as the reader's local one (FM-125). A time that is not finite or is
    below 0 is no time.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    version: Literal[1] = 1
    profile: str = Field(min_length=1)
    recipe: str = Field(min_length=1)
    recipe_version: int = Field(ge=1)
    ended_utc: AwareDatetime
    wells: int = Field(ge=0)
    seconds: dict[str, Annotated[float, Field(ge=0)]]


def keep_times(times: RecipeTimes, *, root: Path | None = None) -> Path:
    """Write ``times`` as the latest of its stand and recipe; return its file.

    The previous file is replaced whole (FM-38: the old one or the new one, never a prefix),
    retried while Windows holds it open (FM-24).

    Raises:
        AtomicWriteError: The file could not be written; the previous one is as it was. An
            ``OSError``.
        RuntimeError: The store's folder cannot be named (``stand_data_root``).
    """
    base = stand_data_root() if root is None else root
    path = kept_path(base, _KIND, times.profile, times.recipe)
    write_atomically(path, times.model_dump_json(indent=2).encode("utf-8"))
    return path


def read_times(
    *, profile: str, recipe: str, recipe_version: int, root: Path | None = None
) -> RecipeTimes | None:
    """The times kept for this stand and recipe, or ``None``: nothing kept, or another version of the recipe.

    Raises:
        KeptError: A file is there and cannot be used (it cannot be read, is not UTF-8 or
            JSON, does not validate, or names another stand or recipe); ``reason`` is one
            line.
        RuntimeError: The store's folder cannot be named (``stand_data_root``).
    """
    base = stand_data_root() if root is None else root
    path = kept_path(base, _KIND, profile, recipe)
    label = f"{_KIND}:{profile}/{recipe}"
    try:
        data = retry_on_permission_error(path.read_bytes)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise KeptError(label, exc.strerror or type(exc).__name__) from exc
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise KeptError(label, f"not UTF-8 (byte {exc.start})") from exc
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as exc:
        raise KeptError(
            label, f"not JSON ({exc.msg}, line {exc.lineno} column {exc.colno})"
        ) from exc
    except (ValueError, RecursionError) as exc:
        # A number of over 4300 digits, or nesting past Python's limit: well-formed text that
        # this process will not read (FM-125). The advice after ``;`` is for a programmer.
        raise KeptError(
            label, f"not JSON that can be read ({str(exc).partition(';')[0]})"
        ) from exc
    try:
        times = RecipeTimes.model_validate(raw)
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(part) for part in first["loc"]) or "the record"
        raise KeptError(label, f"{where}: {first['msg']}") from exc
    if (times.profile, times.recipe) != (profile, recipe):
        raise KeptError(label, f"it is of {times.profile}, {times.recipe}")
    if times.recipe_version != recipe_version:
        return None
    return times
