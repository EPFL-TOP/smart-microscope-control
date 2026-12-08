"""The stand's measurements, kept on its PC per stand and objective (m3 §30.2, ADR-0012).

A camera calibration lives in the run document that measured it, and a run folder
is per plate: the next morning's run would have to name yesterday's document to
reuse it, and the operator's tool cannot ask that. ADR-0012 keeps the latest
measurement of each kind **on the stand's PC**, outside any run folder and outside
the repository, so that a run reuses it by default with the date of its
measurement, and an expert redoes it when it is refused.

* **Where** is ``$SMC_STAND_DATA``, else ``~/.smc/stand-data``, read at each call.
  The bench's service and the expert's console may run under two accounts, and two
  homes are two stores: a stand's PC sets the variable for both
  (``docs/hardware/microscope-pc-setup.md``).
* **One file per kind, stand and objective**, the latest measurement only:
  ``<root>/<profile slug>/<kind>@<objective slug>.json``. The record names its real
  profile and objective, and a record that is not the one asked (two labels with
  one slug, a file copied by hand) is refused, never used for another stand.
* **A write is never half-done** (``write_atomically``, FM-38, FM-24) and **a read
  never guesses**: a file that cannot be read, decoded or validated is a
  ``KeptError`` with one line of reason, and the caller refuses the reuse with it.
* **The run document names a label, never a path** (``kept_label``, FM-50): the
  document leaves the PC, and an absolute path names a user's folder.

Nothing here imports ``smc.hardware``: the plugin passes the profile's name.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError

from smc.run.files import retry_on_permission_error, write_atomically

__all__ = [
    "STAND_DATA_ENV",
    "KeptError",
    "KeptRecord",
    "keep",
    "kept_label",
    "kept_path",
    "read_kept",
    "stand_data_root",
]

#: The environment variable that names the store's folder on a stand's PC.
STAND_DATA_ENV = "SMC_STAND_DATA"

#: What a slug keeps of a name; every other character becomes ``_``.
_NOT_IN_A_SLUG = re.compile(r"[^A-Za-z0-9._-]")
#: The objective part of a file name when the stand has no turret.
_NO_OBJECTIVE_SLUG = "no-objective"


class KeptRecord(BaseModel):
    """One kept measurement: what it is, of which stand and objective, when, and its result.

    ``result`` is the plugin's result as JSON; the caller validates it with its own
    model (``CameraCalibration.model_validate``), never trusts it. ``run_doc`` is the
    run document that measured it, as the PC spelt it: the record stays on the PC.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    version: Literal[1] = 1
    kind: Literal["camera-calibration"]
    profile: str = Field(min_length=1)
    objective: str | None
    measured_utc: AwareDatetime
    run_doc: str | None
    result: dict[str, Any]


class KeptError(Exception):
    """A kept record that is there and cannot be used: ``label`` names it, ``reason`` says why in one line."""

    def __init__(self, label: str, reason: str) -> None:
        super().__init__(f"{label}: {reason}")
        self.label = label
        self.reason = reason

    def __reduce__(self) -> tuple[Any, ...]:
        # Rebuilt from its two arguments, not from Exception's ``args`` (one text).
        return (type(self), (self.label, self.reason))


def stand_data_root() -> Path:
    """The store's folder: ``$SMC_STAND_DATA`` when it is set and not blank, else ``~/.smc/stand-data``.

    Read at the call, never at import, so that a test or a service that sets the
    variable later is heard. A blank value is no setting (FM-78): ``" "`` would be a
    folder named by a space in the working directory.

    Raises:
        RuntimeError: The home folder is asked for (``~``, or no variable) and the
            OS cannot name it (``Path.home()``).
    """
    value = os.environ.get(STAND_DATA_ENV, "").strip()
    if value:
        # NSSM's AppEnvironmentExtra and `setx` do not expand `~`: unexpanded, it
        # would be a folder named `~` in the working directory, a second store.
        return Path(value).expanduser()
    return Path.home() / ".smc" / "stand-data"


def kept_label(kind: str, profile: str, objective: str | None) -> str:
    """What a reuse names: ``kept:<profile>/<objective>``, a key and not a path (FM-50).

    ``kind`` is not in it: the slot a reuse fills already says what it is.
    """
    del kind
    return f"kept:{profile}/{objective if objective is not None else 'no objective'}"


def kept_path(root: Path, kind: str, profile: str, objective: str | None) -> Path:
    """The record's file: ``<root>/<profile slug>/<kind>@<objective slug>.json``.

    The ``<kind>@`` prefix keeps a file name off Windows' reserved names (``CON``,
    ``NUL``), and a slug keeps ``[A-Za-z0-9._-]``, so ``40x/0.95 Ph`` is one file in
    the profile's folder, never a folder of its own.
    """
    objective_slug = _NO_OBJECTIVE_SLUG if objective is None else _slug(objective)
    return root / _slug(profile) / f"{kind}@{objective_slug}.json"


def keep(record: KeptRecord, *, root: Path | None = None) -> Path:
    """Write ``record`` as the latest of its kind, stand and objective; return its file.

    The store keeps the latest measurement only (m3 §30.9): the previous record of the
    same kind, profile and objective is replaced, atomically (FM-38: the old record or
    the whole new one, never a prefix), retried while Windows holds it open (FM-24).

    Raises:
        AtomicWriteError: The record could not be written; the previous one is as it
            was. An ``OSError``.
    """
    base = stand_data_root() if root is None else root
    path = kept_path(base, record.kind, record.profile, record.objective)
    write_atomically(path, record.model_dump_json(indent=2).encode("utf-8"))
    return path


def read_kept(
    kind: str, *, profile: str, objective: str | None, root: Path | None = None
) -> KeptRecord | None:
    """The kept record of ``kind`` for this stand and objective, ``None`` when nothing is kept.

    A record that is there is either the one asked or a ``KeptError``: a file that
    cannot be read, is not UTF-8 or JSON, does not validate (a naive ``measured_utc``
    included, FM-125: its age would be a guess), or names another profile, kind or
    objective (two labels with one slug, a file copied by hand) is never used.

    Raises:
        KeptError: The record is there and cannot be used; ``reason`` is one line.
    """
    base = stand_data_root() if root is None else root
    path = kept_path(base, kind, profile, objective)
    label = kept_label(kind, profile, objective)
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
    try:
        record = KeptRecord.model_validate(raw)
    except ValidationError as exc:
        raise KeptError(label, _first_problem(exc)) from exc
    if (record.kind, record.profile, record.objective) != (kind, profile, objective):
        was = record.objective if record.objective is not None else "no objective"
        raise KeptError(label, f"it is of {record.profile}, {was}")
    return record


def _slug(name: str) -> str:
    """``name`` with every character outside ``[A-Za-z0-9._-]`` turned into ``_``.

    A name of dots only (``..``) would leave the store's folder, so its dots become
    ``_`` too, and an empty name is ``_``.
    """
    slug = _NOT_IN_A_SLUG.sub("_", name)
    if not slug.strip("."):
        slug = "_" * max(len(slug), 1)
    return slug


def _first_problem(error: ValidationError) -> str:
    """A ``ValidationError``'s first problem, on one line: ``measured_utc: Input should have timezone info``."""
    first = error.errors()[0]
    where = ".".join(str(part) for part in first["loc"]) or "the record"
    return f"{where}: {first['msg']}"
