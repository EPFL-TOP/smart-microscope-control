"""What a recipe needs of a stand, and what a stand lacks of it (m5 §35, #868).

A recipe met what a stand lacks where it read it: ``plate-to-nis`` on a stand whose autofocus
focuses one shot at a time ended at its seventh step with ``AutofocusUnsupportedError``, and a
profile with no ``[recipe]`` ended its first step ``failed`` with a *Try again* that fails the
same way. The owner's rule is the same tools on every stand, and a tool that cannot run on a
stand says so before it starts, in the stand's words. A recipe therefore **declares** what it
needs (``Recipe.needs``, of the ``Need`` constants here), and ``lacks`` judges the
declaration against ``StandSide``: the facts the needs read, which the worker, the tool
and ``smc recipes check`` each build from their own source and judge with this one function.

A need is judged on the stand's **capability**, never on a class, a device label or a vendor
(ADR-0003): the autofocus is read through ``Autofocus.can_engage()``. A need that is the
stand's (``on_the_stand``) is judged only on a stand that is held: what a closed stand's
autofocus can do is not known, and unknown is not lacking. The words of each need name what is
missing and where it is set (FM-98); they are ASCII (FM-20).

Pure: the standard library only (a test reads its imports).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, Literal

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
    "SCAN_OBJECTIVE",
    "Need",
    "NeedKey",
    "StandSide",
    "lacks",
    "lacks_line",
]

NeedKey = Literal[
    "map-objective", "scan-objective", "holder-centre", "plate-place", "autofocus-holds"
]

#: The words of each lack: what is missing and where it is set (m5 §35 D1). One constant each, so
#: that the tool's card, the worker's outcome and the command's lines are the same text.
LACK_MAP_OBJECTIVE: Final = (
    "no map objective: an expert names it in the profile, [recipe] map_objective"
)
LACK_SCAN_OBJECTIVE: Final = (
    "no scan objective: an expert names it in the profile, [recipe] scan_objective"
)
LACK_HOLDER_CENTRE: Final = (
    "no position of the plate holder: an expert measures it and writes it in the "
    "profile, [holder] plate_centre_xy_um"
)
#: ``holder-centre``'s words where XY restarts at each power-on (timelapse §4.5 D61): the key the
#: other words name would not be used there, so nobody is told to write it.
LACK_HOLDER_CENTRE_RESTARTS: Final = (
    "no position of the plate holder: this stand's XY restarts at each power-on, and this "
    "recipe does not ask where the plate is"
)
LACK_AUTOFOCUS_HOLDS: Final = (
    "no autofocus that holds focus: this recipe keeps the autofocus locked while it maps "
    "the wells, and this stand's autofocus focuses one shot at a time or is missing (the "
    "stand's autofocus device)"
)

#: The refusal's sentence is this, a colon, and the lacks joined by ``"; "`` (``lacks_line``).
LACKS_HEADLINE: Final = "{title} cannot run on this stand"


@dataclass(frozen=True, slots=True)
class Need:
    """One thing a recipe needs of a stand: its key, where it is judged and what is said when it is lacking."""

    key: NeedKey
    #: Judged only on a held stand: the profile cannot say it (the autofocus's capability).
    on_the_stand: bool
    #: What is missing and where it is set (m5 §35 D1).
    lacking: str


@dataclass(frozen=True, slots=True)
class StandSide:
    """The facts the needs read, from the profile and the stand (m5 §35 D3).

    ``autofocus_can_engage`` is ``Autofocus.can_engage()``, a constant of the autofocus that
    reads no device; ``False`` without an autofocus, and meaningless while ``connected`` is
    false (an ``on_the_stand`` need is then not judged). ``holder_centre_um`` is the place
    found on this connection, else the centre the profile fixes; ``xy_restarts`` is
    ``[holder] xy_restarts_at_power_on`` (timelapse §4.5 D61).
    """

    connected: bool
    map_objective: str | None
    scan_objective: str | None
    holder_centre_um: tuple[float, float] | None
    autofocus_can_engage: bool
    xy_restarts: bool = False


MAP_OBJECTIVE: Final = Need("map-objective", False, LACK_MAP_OBJECTIVE)
SCAN_OBJECTIVE: Final = Need("scan-objective", False, LACK_SCAN_OBJECTIVE)
HOLDER_CENTRE: Final = Need("holder-centre", False, LACK_HOLDER_CENTRE)
#: The plate's place, for a recipe that asks for it where the profile cannot say it (D61): met by
#: a centre, or by a stand whose XY restarts, where the operator shows one well.
PLATE_PLACE: Final = Need("plate-place", False, LACK_HOLDER_CENTRE)
AUTOFOCUS_HOLDS: Final = Need("autofocus-holds", True, LACK_AUTOFOCUS_HOLDS)


def _has(need: Need, stand: StandSide) -> bool:
    """Whether ``stand`` meets ``need``; a new ``NeedKey`` is a new line here, with its test."""
    if need.key == "map-objective":
        return stand.map_objective is not None
    if need.key == "scan-objective":
        return stand.scan_objective is not None
    if need.key == "holder-centre":
        return stand.holder_centre_um is not None
    if need.key == "plate-place":
        return stand.holder_centre_um is not None or stand.xy_restarts
    if need.key == "autofocus-holds":
        return stand.autofocus_can_engage
    # A key with no line above would otherwise read as the autofocus and never refuse (a
    # stand with a holding autofocus would meet a need nobody judged).
    raise ValueError(f"no rule judges the need {need.key!r}")


def _words(need: Need, stand: StandSide) -> str:
    """The words of a need that is lacking, on this stand (D61)."""
    if need.key == "holder-centre" and stand.xy_restarts:
        return LACK_HOLDER_CENTRE_RESTARTS
    return need.lacking


def lacks(needs: Sequence[Need], stand: StandSide) -> tuple[str, ...]:
    """The words of every need ``stand`` does not meet, in the order the recipe declares them (m5 §35 D3).

    A need that is the stand's is skipped while the stand is not connected: unknown is not
    lacking, so that a profile that lacks something is refused before the stand is opened and
    a closed stand is never refused for what only its devices can say.
    """
    return tuple(
        _words(need, stand)
        for need in needs
        if not (need.on_the_stand and not stand.connected) and not _has(need, stand)
    )


def lacks_line(title: str, lacks: Sequence[str]) -> str:
    """The refusal as one sentence: the headline, a colon and the lacks joined by ``"; "`` (m5 §35 D4)."""
    return f"{LACKS_HEADLINE.format(title=title)}: {'; '.join(lacks)}"
