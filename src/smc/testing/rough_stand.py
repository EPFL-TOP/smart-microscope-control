"""The rough demo-sample stand: the Ti2-E's measured misbehaviours, on at once (m1 §8, #1066).

``demo-sample`` is kind: Z always lands, every read is fresh, a turn leaves Z and the
offset alone, a stop stops. The Ti2-E does none of that, and the recipe went from
version 5 to version 10 on the kind stand before session 10 (#1049) found a p0 and
three p1 at first contact. Each misbehaviour measured at the Ti2-E already has a knob
on :class:`~smc.testing.fakes.FakeCore`, one test at a time; ``profiles/demo-sample-rough.toml``
switches every one of them on together, under the launcher ``demo-sample`` has, so
that a person, ``/ui-check`` and the recipe's walk meet them together before a visit
does.

It models nothing new. #912 rejected a faithful simulated Ti2-E (2026-12-09), and what
no knob shows yet (a lock that does not come, an offset constant per plate, a 40x sharp
only near the plane) is #1070's. The catalogue below is the one place each misbehaviour
is named, with the session and the issue that measured it at the stand: a value that
seems wrong is a deviation from the design, not an edit (m1 §8, "The rough
demo-sample stand").

``Microscope.open`` calls :func:`rough_core` for a profile with a ``[rough]`` table, in
place of loading the demo adapters, and :func:`rough_lines` is what ``smc doctor``
prints. This module is imported inside those branches only, as ``sample_stand`` is.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass

from smc.hardware.errors import ProfileError
from smc.hardware.profile import RoughSection
from smc.testing.fakes import FakeCore

__all__ = [
    "CATALOGUES",
    "NIKON_TI2",
    "Misbehaviour",
    "rough_core",
    "rough_lines",
]

#: The demo turret's labels, which the demo-sample profile names as the Ti2-E's pair.
_TEN = "Nikon 10X S Fluor"
_FORTY = "Nikon 40X Plan Fluor ELWD"

#: What ``smc doctor`` says is not here, so that a rough stand is not read as a Ti2-E (#1070).
_NOT_FAKED_YET = (
    "a lock that does not come, an offset constant per plate, a 40x sharp only "
    "near the plane (#1070)"
)


@dataclass(frozen=True)
class Misbehaviour:
    """One thing the stand does wrong, with where it was measured and how to switch it on."""

    #: Kebab-case; what ``[rough] off`` names.
    name: str
    #: What the stand does, one line.
    does: str
    #: Where, at the stand: the session and the issue. Holds a ``#<issue>``.
    measured: str
    #: What of the knob's shape is the test's and not a measurement; ``""`` when nothing.
    assumed: str
    #: Switch it on, on the core ``rough_core`` built.
    apply: Callable[[FakeCore], None]


def _z_move_unlocks(core: FakeCore) -> None:
    core.quirk_z_move_disables_autofocus = True


def _z_lands_off(core: FakeCore) -> None:
    core.make_landings_off("Z", 8.0, reads=2, every=8)


def _z_read_stale(core: FakeCore) -> None:
    core.make_positions_stale("Z", reads=1, every=31)


def _turn_reads_500(core: FakeCore) -> None:
    for objective in (_TEN, _FORTY):
        core.move_z_on_turn(objective, 0.0, escape_um=500.0, escape_reads=1)


def _turn_sets_offset(core: FakeCore) -> None:
    core.set_offset_on_turn(_TEN, 9370.0)
    core.set_offset_on_turn(_FORTY, 17794.0)


def _offset_whole_units(core: FakeCore) -> None:
    core.hold_whole_units("Autofocus")


def _stop_refused(core: FakeCore) -> None:
    core.stop_refused.update({"XY", "Z"})


def _property_read_stale(core: FakeCore) -> None:
    core.make_reads_stale("Camera", "Exposure", reads=1)


#: The Ti2-E's misbehaviours that have a fake, in the order the design lists them.
NIKON_TI2: tuple[Misbehaviour, ...] = (
    Misbehaviour(
        name="z-move-unlocks",
        does="a Z move switches the autofocus (PFS) off",
        measured="a Z move switches PFS off: FM-12, session 2 (#330)",
        assumed="",
        apply=_z_move_unlocks,
    ),
    Misbehaviour(
        name="z-lands-off",
        does="one Z move in 8 ends with two reads 8.0 µm off its target, then the target",
        measured=(
            "end reads 7.28-8.06 µm off on 19 moves of 163, some 40-60 s late: "
            "session 8 (#838 F5, F6, F21); one sweep move of 32: session 10 (#1044)"
        ),
        assumed="one Z move in 8, two reads",
        apply=_z_lands_off,
    ),
    Misbehaviour(
        name="z-read-stale",
        does="one Z move in 31 first reads the plane before it",
        measured="one read in 504 moves gave the plane before: session 6 (#622 F17)",
        assumed="one move in 31, so that a walk of 32 Z moves meets it once",
        apply=_z_read_stale,
    ),
    Misbehaviour(
        name="turn-reads-500",
        does="a turn to the 10x or the 40x returns with Z reading 500.0 µm once, then the Z it had",
        measured=(
            "a turn's return read 500 µm, the next read the start: session 2 "
            "(#330), session 3 (#401), FM-188"
        ),
        assumed=(
            "Z itself does not move: the stand's parfocal step (-47.5 µm to the "
            "40x) keeps the focus there, and the synthetic plate is one plane (#1070)"
        ),
        apply=_turn_reads_500,
    ),
    Misbehaviour(
        name="turn-sets-offset",
        does="a turn to the 10x sets the autofocus offset to 9370, a turn to the 40x to 17794",
        measured="a turn set the offset, PFS off and nothing written: session 3 (#405 F3, #407)",
        assumed="",
        apply=_turn_sets_offset,
    ),
    Misbehaviour(
        name="offset-whole-units",
        does="the autofocus offset holds whole units: 7927.5 reads back 7927",
        measured="7927.5 read back 7927: session 1 (#207), FM-119",
        assumed="",
        apply=_offset_whole_units,
    ),
    Misbehaviour(
        name="stop-refused",
        does="a stop of the XY stage and of Z is refused: Unsupported device command (11)",
        measured='"Unsupported device command (11)": session 1 (#208), m2 §11.8',
        assumed="",
        apply=_stop_refused,
    ),
    Misbehaviour(
        name="property-read-stale",
        does="the first read of the camera's Exposure after a write gives the value before it",
        measured=(
            "DiaLamp Intensity read 210 9 ms after a set of 501: session 2 "
            "(#330), FM-188"
        ),
        assumed=(
            "the demo has no lamp intensity: the camera's exposure, which the "
            "tool writes, stands in"
        ),
        apply=_property_read_stale,
    ),
)

#: The stands a ``[rough] like`` may name, each with its misbehaviours.
CATALOGUES: Mapping[str, tuple[Misbehaviour, ...]] = {"nikon-ti2": NIKON_TI2}


def _entries_off(section: RoughSection) -> frozenset[str]:
    """The names ``section`` leaves off, after refusing one that is no entry of its catalogue.

    The profile is pure data and cannot import this module, so a name that no entry
    has is found here, at the open: a misspelt name would otherwise leave an entry on
    and a person who thought it off walking a stand that misbehaves.

    Raises:
        ProfileError: A name in ``off`` is no entry; the message lists them all.
    """
    names = [entry.name for entry in CATALOGUES[section.like]]
    unknown = [name for name in section.off if name not in names]
    if unknown:
        raise ProfileError(
            f"[rough] off names {', '.join(repr(n) for n in unknown)}, which "
            f"{'is' if len(unknown) == 1 else 'are'} no misbehaviour of "
            f"{section.like!r}; the names are: {', '.join(names)}"
        )
    return frozenset(section.off)


def rough_core(section: RoughSection) -> FakeCore:
    """``FakeCore.demo_like()``, the Nikon quirk off, then every entry not in ``section.off``.

    The quirk is off first because it is the demo's own behaviour and ``z-move-unlocks``
    is the entry that turns it on, so that naming it in ``off`` gives the kind stand's
    Z. A new core each call: a Disconnect and a Connect start from the knobs' start.

    Raises:
        ProfileError: ``section.off`` names no entry of the catalogue (the message
            lists them); nothing is built.
    """
    off = _entries_off(section)
    core = FakeCore.demo_like()
    core.quirk_z_move_disables_autofocus = False
    for entry in CATALOGUES[section.like]:
        if entry.name not in off:
            entry.apply(core)
    return core


def rough_lines(section: RoughSection) -> tuple[str, ...]:
    """What ``smc doctor`` says: no adapter is loaded, each entry on or off with its source, what is not faked yet.

    Raises:
        ProfileError: ``section.off`` names no entry of the catalogue.
    """
    off = _entries_off(section)
    lines = [
        f"Rough: FakeCore's copy of the demo devices (no adapter is loaded), with "
        f"{section.like}'s misbehaviours that have a fake on at once:"
    ]
    for entry in CATALOGUES[section.like]:
        if entry.name in off:
            lines.append(f"  off  {entry.name}: named in [rough] off")
            continue
        source = f"measured: {entry.measured}"
        if entry.assumed:
            source += f"; assumed: {entry.assumed}"
        lines.append(f"  on   {entry.name}: {entry.does} ({source})")
    lines.append(f"  not faked yet: {_NOT_FAKED_YET}")
    return tuple(lines)
