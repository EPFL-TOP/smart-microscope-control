"""Where the next plate's run document goes: a dated folder beside the last one (m5 §30 D10, #858).

A run document is one plate's. The operator's tool starts the next plate in the same process
(the service is not restarted, ``nssm set`` is not touched), so the next document needs a name
that nobody typed and that no earlier plate owns: ``<runs>/plate-<YYYY-MM-DD>-<n>/run.json``.

Pure but for the folder names it looks at (``Path.exists``): it makes nothing. The session makes
the folder, once it knows that no activity goes (a stat or a ``mkdir`` under a run is the kind of
work FM-238 keeps off the loop's critical moments).
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

__all__ = ["PLATE_FOLDER", "next_run_doc"]

#: A folder this module made (``fullmatch``): ``plate-notes`` or ``plate-2026-12-09`` is the
#: operator's own folder, and the plates go inside it.
PLATE_FOLDER = re.compile(r"plate-\d{4}-\d{2}-\d{2}-\d+")


def next_run_doc(current: Path, today: date) -> Path:
    """The run document of the plate after ``current``'s, in the runs folder, for the day ``today``.

    ``<runs>`` is the folder of ``current``, or that folder's parent when it is itself a plate
    folder, so that a second and a third plate stay beside the first and never nest. The number
    is the smallest from 1 whose folder does not exist (a file of that name counts too): a
    folder removed by hand is reused, and a count would name one that is taken. The path is
    made absolute and never resolved (FM-24): a symbolic link in it is the operator's.

    Args:
        current: The run document the session holds now, as it was given.
        today: The PC's local date, an argument so that a test does not depend on the clock.

    Returns:
        ``<runs>/plate-<today>-<n>/run.json``; nothing is made.
    """
    folder = current.absolute().parent
    runs = folder.parent if PLATE_FOLDER.fullmatch(folder.name) else folder
    number = 1
    while (runs / f"plate-{today.isoformat()}-{number}").exists():
        number += 1
    return runs / f"plate-{today.isoformat()}-{number}" / "run.json"
