"""The rough demo-sample stand: the Ti2-E's measured misbehaviours, on at once (m1 §8, #1066, #1070).

``demo-sample`` is kind: Z always lands, every read is fresh, a turn leaves Z and the
offset alone, a stop stops, a lock comes at once and holds Z where it is. The Ti2-E does
none of that, and the recipe went from version 5 to version 10 on the kind stand before
session 10 (#1049) found a p0 and three p1 at first contact. Each misbehaviour measured at
the Ti2-E has a knob on :class:`~smc.testing.fakes.FakeCore` or a key of ``[sample]``, one
test at a time; ``profiles/demo-sample-rough.toml`` switches every one of them on together,
under the launcher ``demo-sample`` has, so that a person, ``/ui-check`` and the recipe's
walk meet them together before a visit does.

It models nothing faithfully. #912 rejected a faithful simulated Ti2-E (2026-12-09), and
what the catalogue does not show (a turn that lands Z 47.5 µm under, wells at their own
planes, a 40x whose focus is 12 µm from the 10x's) is said by :func:`rough_lines` with the
issue that measured it. The catalogue below is the one place each misbehaviour is named,
with the session and the issue that measured it at the stand and what of its shape is
assumed: a value that seems wrong is a deviation from the design, not an edit (m1 §8, "The
rough demo-sample stand"). The 3 µm of the 40x's depth of field and the two plates are the
test's, not the stand's.

``Microscope.open`` calls :func:`rough_core` for a profile with a ``[rough]`` table, in
place of loading the demo adapters, and :func:`rough_profile` for the ``[sample]`` the
stand has; :func:`rough_lines` is what ``smc doctor`` prints. This module is imported
inside those branches only, as ``sample_stand`` is.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

from pydantic import ValidationError

from smc.hardware.errors import ProfileError
from smc.hardware.profile import Profile, RoughSection, SampleSection
from smc.testing.fakes import FakeCore

__all__ = [
    "CATALOGUES",
    "LAW_INTERCEPT_UM",
    "LAW_UM_PER_UNIT",
    "NIKON_TI2",
    "NIKON_TI2_PLATES",
    "PLATES",
    "Misbehaviour",
    "Plate",
    "rough_core",
    "rough_lines",
    "rough_profile",
]

#: The demo turret's labels, which the demo-sample profile names as the Ti2-E's pair.
_TEN = "Nikon 10X S Fluor"
_FORTY = "Nikon 40X Plan Fluor ELWD"
#: The turret's third labelled objective: the demo reads a scale for it, so the camera follows.
_TWENTY = "Nikon 20X Plan Fluor ELWD"

#: What the demo's camera reads, per turret position (measured 2026-12-21, #1070): 0.25 µm
#: per pixel at the 40x, 1.0 at the 10x, 0.5 at the 20x, 0.0 (no calibration) at the other
#: three. ``FakeCore.demo_like()`` reads 1.0 at all six, so the rough core follows the turret.
_DEMO_PIXEL_SIZES_UM = {_FORTY: 0.25, _TEN: 1.0, _TWENTY: 0.5}

#: The Ti2-E's 10x offset law (m2 §12.14: 3020.3 µm and 0.1575 µm per unit) moved into the
#: demo's Z by -4200 µm, by construction: the Ti2-E's cells lie at 4126 to 4260 µm on the
#: plates of #1047 and the demo's at 0. ``profiles/demo-sample-rough.toml`` declares the same
#: law as the *kept* one, and a test pins the two equal (D11, D13).
LAW_INTERCEPT_UM = -1179.7
LAW_UM_PER_UNIT = 0.1575

#: What ``smc doctor`` says is not here, so that a rough stand is not read as a Ti2-E.
_NOT_FAKED_YET = (
    "a turn that lands Z 47.5 um under (#988), wells at their own planes (#926), "
    "a 40x focus 12 um from the 10x's (#1049)"
)


@dataclass(frozen=True)
class Plate:
    """One plate of a catalogue: what moves the offset law's constant when it is on the stage."""

    #: The session and the well of the read that measured it: ``"2026-12-15 C3"``.
    name: str
    #: The change of the offset law's constant from the kept law's, in µm (D11).
    shift_um: float


#: The plates of #1047, the Ti2-E's four reads of one objective's constant: 2026-12-09 B2
#: +52 µm, 2026-12-10 B3 +57, 2026-12-15 B3 -57, 2026-12-15 C3 -66. The two extremes are the
#: catalogue's: plate 1 is the lowest, plate 2 the highest (the other two lie between).
NIKON_TI2_PLATES: tuple[Plate, ...] = (
    Plate("2026-12-15 C3", -66.0),
    Plate("2026-12-10 B3", 57.0),
)

#: The plates each catalogue has, by the same key as ``CATALOGUES``.
PLATES: Mapping[str, tuple[Plate, ...]] = {"nikon-ti2": NIKON_TI2_PLATES}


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
    #: Switch it on, on the core ``rough_core`` built. The section is the profile's own: the
    #: plate (D11) is read from it; the eight first entries ignore it.
    apply: Callable[[FakeCore, RoughSection], None]
    #: The ``[sample]`` keys the entry sets (D10), empty for the others. A key that is a
    #: table is merged per entry of the table, an objective at a time, and the catalogue's
    #: value wins over the file's for the same objective.
    sample: Mapping[str, object] = field(default_factory=dict)


def _nothing(core: FakeCore, section: RoughSection) -> None:
    """For an entry that is all in ``[sample]``: the core has nothing to switch on."""


def _z_move_unlocks(core: FakeCore, section: RoughSection) -> None:
    core.quirk_z_move_disables_autofocus = True


def _z_lands_off(core: FakeCore, section: RoughSection) -> None:
    core.make_landings_off("Z", 8.0, reads=2, every=8)


def _z_read_stale(core: FakeCore, section: RoughSection) -> None:
    core.make_positions_stale("Z", reads=1, every=31)


def _turn_reads_500(core: FakeCore, section: RoughSection) -> None:
    for objective in (_TEN, _FORTY):
        core.move_z_on_turn(objective, 0.0, escape_um=500.0, escape_reads=1)


def _turn_sets_offset(core: FakeCore, section: RoughSection) -> None:
    core.set_offset_on_turn(_TEN, 9370.0)
    core.set_offset_on_turn(_FORTY, 17794.0)


def _offset_whole_units(core: FakeCore, section: RoughSection) -> None:
    core.hold_whole_units("Autofocus")


def _stop_refused(core: FakeCore, section: RoughSection) -> None:
    core.stop_refused.update({"XY", "Z"})


def _property_read_stale(core: FakeCore, section: RoughSection) -> None:
    core.make_reads_stale("Camera", "Exposure", reads=1)


def _offset_constant_per_plate(core: FakeCore, section: RoughSection) -> None:
    plate = _plate_of(section)
    core.make_autofocus_follow_a_law(
        LAW_INTERCEPT_UM, LAW_UM_PER_UNIT, shift_um=plate.shift_um
    )


def _lock_refused_once(core: FakeCore, section: RoughSection) -> None:
    core.refuse_locks(1)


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
            "40x) keeps the focus there, and the synthetic plate is one plane (the "
            "step is not faked, see what is not faked yet)"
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
    Misbehaviour(
        name="forty-sharp-near-plane",
        does=(
            "a frame under the 40x is blurred by 2 px 3 µm from the well's plane, more "
            "beyond: it is sharp only within a few µm of it, and the operator focuses by "
            "eye ([sample] depth_of_field_um, which this entry sets)"
        ),
        measured=(
            "the 40x frame blurred out of the plane, the operator's focus by eye the "
            "only way in: session 10 (#1049 F11, F15), #1046"
        ),
        assumed="the 3 µm: chosen, never measured",
        apply=_nothing,
        sample={"depth_of_field_um": {_FORTY: 3.0}},
    ),
    Misbehaviour(
        name="offset-constant-per-plate",
        does=(
            "the lock drives Z by a law of the offset whose constant is the kept one "
            "moved by the plate's shift, so the first lock lands about 10 µm under the "
            "focus on a plate and 60 µm out on another"
        ),
        measured=(
            "the constant of the offset law moved by -66 to +57 µm between four plates "
            "of the same objective: #1047 (2026-12-09 B2 +52, 2026-12-10 B3 +57, "
            "2026-12-15 B3 -57, 2026-12-15 C3 -66)"
        ),
        assumed=(
            "the law moved into the demo's Z by -4200 µm by construction; the two "
            "plates are the extremes of the four reads"
        ),
        apply=_offset_constant_per_plate,
    ),
    Misbehaviour(
        name="lock-refused-once",
        does=(
            "the first switch-on of the autofocus never reads locked, as with no "
            "reference in range; the next one locks"
        ),
        measured=(
            "a lock that never read locked, the operator went on without it: "
            "session 10 (#1045 F19)"
        ),
        assumed="the first lock is the one that does not come",
        apply=_lock_refused_once,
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


def _plate_of(section: RoughSection) -> Plate:
    """The plate ``section`` says is on the stage, after refusing one the catalogue lacks.

    The profile is pure data and cannot import the catalogue, so a plate beyond it is
    found here, at the open and before anything is built: a plate that no entry shifts
    would read as applied and walk a stand that is on another plate.

    Raises:
        ProfileError: ``plate`` is above the catalogue's; the message lists the plates.
    """
    plates = PLATES[section.like]
    if section.plate > len(plates):
        listed = ", ".join(
            f"{number} ({plate.name}, {plate.shift_um:+g} µm)"
            for number, plate in enumerate(plates, start=1)
        )
        raise ProfileError(
            f"[rough] plate is {section.plate}, beyond the {len(plates)} plates of "
            f"{section.like!r}; the plates are: {listed}"
        )
    return plates[section.plate - 1]


def rough_core(section: RoughSection) -> FakeCore:
    """``FakeCore.demo_like()``, the Nikon quirk off, the pixel size on the turret, then every entry not in ``section.off``.

    The quirk is off first because it is the demo's own behaviour and ``z-move-unlocks``
    is the entry that turns it on, so that naming it in ``off`` gives the kind stand's
    Z. The camera follows the turret as the real demo's does (D8): ``demo_like()`` reads
    1.0 µm per pixel at all six positions, so a frame under the 40x was the 10x's field
    at the 10x's scale. That one is the demo's own behaviour too, not an entry, and no
    name in ``off`` can switch it off. A new core each call: a Disconnect and a Connect
    start from the knobs' start.

    Raises:
        ProfileError: ``section.off`` names no entry of the catalogue, or
            ``section.plate`` is beyond the catalogue's (the message lists them);
            nothing is built.
    """
    off = _entries_off(section)
    _plate_of(section)
    core = FakeCore.demo_like()
    core.quirk_z_move_disables_autofocus = False
    core.make_pixel_size_follow("Objective", _DEMO_PIXEL_SIZES_UM)
    for entry in CATALOGUES[section.like]:
        if entry.name not in off:
            entry.apply(core, section)
    return core


def rough_profile(profile: Profile) -> Profile:
    """The profile with the ``[sample]`` keys of every entry not in ``[rough] off`` merged in (D10).

    The camera that ``from_core`` installs reads ``[sample]``, and
    ``Microscope.profile.sample`` must say what the stand has: a depth of field that the
    camera applies and the profile does not state would read as a file that has none. A
    key that is a table (``depth_of_field_um``) is merged per entry of the table, an
    objective at a time: the catalogue's value wins over the file's for the same
    objective, because ``[rough]`` says what the stand does, and the file's other
    objectives stay. Only the keys the file set are kept as set (a ``cell_intensity``
    the table did not name keeps reading ``sample_stand.CELL_INTENSITY``), and the result
    is validated as the table is. A profile with no ``[rough]``, or no ``[sample]``, is
    returned as it is.

    Raises:
        ProfileError: ``[rough] off`` names no entry, ``plate`` is beyond the catalogue's,
            or the merged ``[sample]`` does not validate (a catalogue value the table
            refuses: the catalogue is wrong, and the message names the entry).
    """
    section = profile.rough
    if section is None or profile.sample is None:
        return profile
    off = _entries_off(section)
    _plate_of(section)
    merged: dict[str, object] = profile.sample.model_dump(exclude_unset=True)
    for entry in CATALOGUES[section.like]:
        if entry.name in off:
            continue
        for key, value in entry.sample.items():
            kept = merged.get(key)
            if isinstance(value, Mapping) and isinstance(kept, Mapping):
                merged[key] = {**kept, **value}
            elif isinstance(value, Mapping):
                merged[key] = dict(value)
            else:
                merged[key] = value
    try:
        sample = SampleSection.model_validate(merged)
    except ValidationError as exc:
        raise ProfileError(
            f"[rough] like = {section.like!r}: the catalogue's [sample] keys "
            f"do not validate on this profile's [sample]: {exc}"
        ) from exc
    return profile.model_copy(update={"sample": sample})


def rough_lines(section: RoughSection) -> tuple[str, ...]:
    """What ``smc doctor`` says: no adapter is loaded, each entry on or off with its source, what is not faked yet.

    The ``offset-constant-per-plate`` line says which plate is on the stage and its
    shift, because the entry is meaningless without it (D11).

    Raises:
        ProfileError: ``section.off`` names no entry of the catalogue, or
            ``section.plate`` is beyond the catalogue's.
    """
    off = _entries_off(section)
    plate = _plate_of(section)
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
        does = entry.does
        if entry.name == "offset-constant-per-plate":
            does += (
                f"; plate {section.plate} is on the stage: {plate.name}, "
                f"shift {plate.shift_um:+g} µm"
            )
        lines.append(f"  on   {entry.name}: {does} ({source})")
    lines.append(f"  not faked yet: {_NOT_FAKED_YET}")
    return tuple(lines)
