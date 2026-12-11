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
#: operator's own folder, and the plates go inside it. Case does not count: the volumes of the
#: stands fold it (NTFS, APFS), so ``Plate-2026-12-09-2``, typed by hand into the service's
#: ``--run-doc``, is the folder this module made, and the next plate goes beside it (FM-24).
PLATE_FOLDER = re.compile(r"plate-\d{4}-\d{2}-\d{2}-\d+", re.IGNORECASE)


def next_run_doc(
    current: Path, today: date, *, plates_folder: Path | None = None
) -> Path:
    """The run document of the plate after ``current``'s, in the runs folder, for the day ``today``.

    ``<runs>`` is the folder of ``current``, or that folder's parent when it is itself a plate
    folder, so that a second and a third plate stay beside the first and never nest. When the
    operator chose a folder for a plate in the tool (m5 §33 D4, #950) ``<runs>`` is that choice's
    parent, ``plates_folder``, whatever the chosen folder is called: a folder typed as
    ``D:/Data/run-A`` is not a ``plate-<date>-<n>`` folder, and today's rule would nest the next
    plate in it. The number is the smallest from 1 whose folder does not exist (a file of that
    name counts too): a folder removed by hand is reused, and a count would name one that is
    taken. The path is made absolute and never resolved (FM-24): a symbolic link in it is the
    operator's.

    Args:
        current: The run document the session holds now, as it was given.
        today: The PC's local date, an argument so that a test does not depend on the clock.
        plates_folder: The parent of the folder the operator last chose, or ``None`` for the
            rule above (an operator who changes nothing gets the folders of today).

    Returns:
        ``<runs>/plate-<today>-<n>/run.json``; nothing is made.

    Raises:
        RuntimeError: The runs folder cannot be looked into (a share that dropped, a folder the
            service's account may not search): ``Path.exists`` re-raises those on Python 3.10 to
            3.13, and the operator is told the folder and the system's reason, as for a folder
            that cannot be made (FM-98).
    """
    if plates_folder is not None:
        runs = plates_folder.absolute()
    else:
        folder = current.absolute().parent
        runs = folder.parent if PLATE_FOLDER.fullmatch(folder.name) else folder
    number = 1
    try:
        while (runs / f"plate-{today.isoformat()}-{number}").exists():
            number += 1
    except OSError as exc:
        raise RuntimeError(
            f"could not look into the folder {runs}: {exc.strerror or type(exc).__name__}"
        ) from exc
    return runs / f"plate-{today.isoformat()}-{number}" / "run.json"
