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

The Zeiss has its catalogue too (``ZEISS_OBSERVER7``, ``profiles/demo-zeiss-rough.toml``,
m1 §8 "The rough demo-zeiss stand", #1069): the four things sessions 2 and 3 found that no
demo stand shows together (the rows toward +Y, an XY origin that restarts at each power-on,
a login to a stuck server that waits for ever, Z in a frame of its own until the first turn
after a power-on). It is the Zeiss-like demo stand's own devices over a ``FakeMTB`` and not
``FakeCore``'s copy, because the login and the frame of Z are the Python devices' and the
fake's: :func:`rough_mtb_session` is what ``Microscope.open`` enters in place of
``fake_mtb_session``. Two of its entries are keys of the profile (``[holder]``,
``[sample]``), which the page reads from its own profile and not the facade's, so
``[rough] off`` cannot name them (D17): :func:`isolate` is how a test switches one entry on
alone.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Iterator, Mapping
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from smc.hardware.errors import ProfileError
from smc.hardware.profile import Profile, RoughSection, SampleSection
from smc.testing.fakes import FakeCore

if TYPE_CHECKING:
    from smc.testing.fake_mtb import FakeMTB

__all__ = [
    "CATALOGUES",
    "FIRST_TURN_ORIGIN_UM",
    "LAW_INTERCEPT_UM",
    "LAW_UM_PER_UNIT",
    "LOGIN_HANGS_EVERY",
    "NIKON_TI2",
    "NIKON_TI2_PLATES",
    "PLATES",
    "XY_RESTART_SHIFT_UM",
    "ZEISS_OBSERVER7",
    "Misbehaviour",
    "Plate",
    "isolate",
    "reset_open_counts",
    "rough_core",
    "rough_lines",
    "rough_mtb_session",
    "rough_profile",
]

log = logging.getLogger(__name__)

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
    #: Switch it on, on the ``FakeMTB`` that ``rough_mtb_session`` built; the argument is the
    #: number of this open of the stand in this process (D19). ``None`` for an entry that is a
    #: ``FakeCore`` knob, or a key of the profile (D16).
    apply_mtb: Callable[[FakeMTB, int], None] | None = None
    #: The keys of the profile that are the entry, by table (``"holder"``, ``"sample"``): empty
    #: for an entry that is a knob. The page reads its own profile's tables, not the facade's,
    #: so an entry that is a key is in the file and ``[rough] off`` cannot name it (D17).
    file_keys: Mapping[str, tuple[str, ...]] = field(default_factory=dict)


def _nothing(core: FakeCore, section: RoughSection) -> None:
    """For an entry that is all in ``[sample]`` or in the file: the core has nothing to switch on."""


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
            "moved by the plate's shift, so a lock at the kept law's offset is off by "
            "that shift; the layer's probe lock reads this plate's constant, so its "
            "second lock ends about 10 µm under the focus on either plate"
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

#: How XY was moved by the Zeiss's power-on, in µm (D18): the plate lies, in the stage's frame
#: now, this far from where it lay in the frame before (the holder's centre was written then).
#: ``-(x0, y0) + (5.1, 26.8)`` with (x0, y0) = (-8683.69, 4179.27), session 2's last position,
#: and (5.1, 26.8) the first XY read of sessions 2 and 3 after a power-on (#1036 F8, #1038).
#: ASSUMED: that source. ``profiles/demo-zeiss-rough.toml``'s ``[sample] a1_center_xy_um`` is the
#: centred A1 of the mirrored 24-well plate moved by it, and a test pins the two equal.
XY_RESTART_SHIFT_UM: tuple[float, float] = (8688.8, -4152.5)

#: The login of every this-many-th open of a stand, in one process, hangs (D19). The stand's own
#: rate is 2 hangs in 70 connections (#1039): a rehearsal that opened once would never meet it,
#: and one that hung the first open would hang every command of a checklist for a minute. 2, so
#: that a page that connects, disconnects and connects meets it once and a command line, which
#: opens once, never does. ASSUMED. Read at the call, so that a test can change it.
LOGIN_HANGS_EVERY: int = 2

#: What the next process reads as the focus's measurement origin after the first objective turn
#: since a power-on, in µm (D20): the value read at the stand once its frame was absolute (#1036).
FIRST_TURN_ORIGIN_UM: float = 6251.949


def _login_hangs(fake: FakeMTB, open_number: int) -> None:
    fake.login_hangs = open_number % LOGIN_HANGS_EVERY == 0


def _z_frame_in_doubt(fake: FakeMTB, open_number: int) -> None:
    # The stand after a power-on and before its first objective turn: the attribute is what
    # `FakeMTB._objective_moved` reads, so a turn in this process then notes the first turn
    # that only the next process sees (`next_process`).
    fake.axes["MTBFocus"].origin_um = 0.0


#: The Zeiss's four behaviours that sessions 2 and 3 found and that have a fake or a key, in
#: the order the design lists them (m1 §8, "The rough demo-zeiss stand"). The texts are the
#: design's: ``smc doctor`` prints them, and a wrong issue or a lost "assumed" would read as
#: measured at the stand.
ZEISS_OBSERVER7: tuple[Misbehaviour, ...] = (
    Misbehaviour(
        name="rows-toward-plus-y",
        does=(
            "the plate's rows run toward +Y, as the stand's do: A1 is at -Y of the "
            'plate\'s centre ([holder] back = "-Y", right = "+X")'
        ),
        measured=(
            "C4's back wall, on row B's side, read the lower Y (10999.99 against "
            "25926.71 µm), and the owner confirmed column 6 at the operator's right "
            "with row A at the back: session 3 (#1036 F9, #1037)"
        ),
        assumed="",
        apply=_nothing,
        file_keys={"holder": ("back", "right", "directions_measured")},
    ),
    Misbehaviour(
        name="xy-restarts-at-power-on",
        does=(
            "XY restarted at the stand's last power-on: the plate lies (+8688.8, "
            "-4152.5) µm from where the holder's centre says ([sample] a1_center_xy_um)"
        ),
        measured=(
            "the first XY read after a power-on was (5.1, 26.8) µm twice, the stage "
            "having been left at (-8683.69, 4179.27): session 3 (#1036 F8, #1038)"
        ),
        assumed=(
            "the shift's source is session 2's last position; the holder's centre was "
            "written before the power-on; the cause is not known"
        ),
        apply=_nothing,
        file_keys={
            "holder": ("xy_restarts_at_power_on",),
            "sample": ("a1_center_xy_um",),
        },
    ),
    Misbehaviour(
        name="login-hangs",
        does=(
            "the login of every second open of a process waits for ever, as a server "
            "stuck in an earlier client's logout does: the open gives up after 60 s "
            "with MTB STUCK"
        ),
        measured=(
            "a login to a server stuck in an earlier client's logout waited more than "
            "2 min: 2 hangs in 70 connections, session 3 (#1036 F11, #1039), session 2 "
            "(#966, #967)"
        ),
        assumed="every second open, so that a page that reconnects meets it once",
        apply=_nothing,
        apply_mtb=_login_hangs,
    ),
    Misbehaviour(
        name="z-frame-in-doubt",
        does=(
            "Z is in a frame of its own: an absolute Z move is refused until smc is "
            "started again after an objective turn made with nothing on the stage"
        ),
        measured=(
            "the screen's Z is smc's Z minus GetMeasurementOrigin, which reads 0.0 "
            "until the first turn after a power-on: session 2 (#966 F6, #968), "
            "session 3 (#1036 F4)"
        ),
        assumed="the stand starts in that state at every open",
        apply=_nothing,
        apply_mtb=_z_frame_in_doubt,
    ),
)

#: The stands a ``[rough] like`` may name, each with its misbehaviours.
CATALOGUES: Mapping[str, tuple[Misbehaviour, ...]] = {
    "nikon-ti2": NIKON_TI2,
    "zeiss-observer7": ZEISS_OBSERVER7,
}

#: What ``smc doctor`` says is not here for the Zeiss, so that a rough stand is not read as the
#: Zeiss: each with the issue that holds it (D22).
_ZEISS_NOT_FAKED_YET = (
    "the first XY read of (5.1, 26.8) µm and the cause of the restart (#1038); the "
    "cause of the hang, and the logout that hangs and leaves the note of a stuck process "
    "(#967, #1039; FakeMTB.logout_hangs is its knob); the absolute frame the next "
    "process reads after the first turn (#968; FakeMTB.next_process)"
)


def _entries_off(section: RoughSection) -> frozenset[str]:
    """The names ``section`` leaves off, after refusing one that is no entry of its catalogue, or is a key of the file.

    The profile is pure data and cannot import this module, so a name that no entry
    has is found here, at the open: a misspelt name would otherwise leave an entry on
    and a person who thought it off walking a stand that misbehaves. An entry that is
    a key of the profile (the Zeiss's rows and XY restart, D17) is refused too: the
    page reads its own profile's keys, so ``off`` would switch it off for the facade
    and leave it on for the page.

    Raises:
        ProfileError: A name in ``off`` is no entry, or is an entry that is a key of
            the file; the message lists the names, or the keys to remove.
    """
    catalogue = CATALOGUES[section.like]
    names = [entry.name for entry in catalogue]
    unknown = [name for name in section.off if name not in names]
    if unknown:
        raise ProfileError(
            f"[rough] off names {', '.join(repr(n) for n in unknown)}, which "
            f"{'is' if len(unknown) == 1 else 'are'} no misbehaviour of "
            f"{section.like!r}; the names are: {', '.join(names)}"
        )
    for entry in catalogue:
        if entry.file_keys and entry.name in section.off:
            keys = ", ".join(
                f"[{table}] {key}"
                for table, table_keys in entry.file_keys.items()
                for key in table_keys
            )
            raise ProfileError(
                f"[rough] off names {entry.name!r}, which is a key of the profile and "
                f"not a knob of the fake: remove {keys} from the profile, or take the "
                f"profile rough_stand.isolate gives to walk the others"
            )
    return frozenset(section.off)


def _check_plate(section: RoughSection) -> Plate | None:
    """The plate ``section`` says is on the stage, ``None`` for a catalogue with no plates; refuses one it lacks.

    The Ti2's catalogue has plates (:func:`_plate_of`). The Zeiss's has none, and a
    ``plate`` above 1 would read as a second plate that nothing shifts.

    Raises:
        ProfileError: ``plate`` is above the catalogue's plates, or above 1 for a
            catalogue that has none.
    """
    if section.like in PLATES:
        return _plate_of(section)
    if section.plate > 1:
        raise ProfileError(
            f"[rough] plate is {section.plate}, and {section.like!r} has no plates: "
            "leave plate at 1"
        )
    return None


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
    """``FakeCore.demo_like()``, the Nikon quirk off, the pixel size on the turret and the XY's travel, then every entry not in ``section.off``.

    The quirk is off first because it is the demo's own behaviour and ``z-move-unlocks``
    is the entry that turns it on, so that naming it in ``off`` gives the kind stand's
    Z. The camera follows the turret as the real demo's does (D8): ``demo_like()`` reads
    1.0 µm per pixel at all six positions, so a frame under the 40x was the 10x's field
    at the 10x's scale. The XY takes time to travel as the demo's does, at its 10 mm/s
    (D23), so that a STOP can land in the map's scan. Those two are the demo's own
    behaviour too, not entries, and no name in ``off`` can switch them off. A new core
    each call: a Disconnect and a Connect start from the knobs' start.

    Raises:
        ProfileError: ``section.off`` names no entry of the catalogue, or
            ``section.plate`` is beyond the catalogue's (the message lists them), or
            the catalogue is the Zeiss's, which is ``FakeMTB``'s and not this core's
            (:func:`rough_mtb_session`); nothing is built.
    """
    off = _entries_off(section)
    if section.like not in PLATES:
        raise ProfileError(
            f"[rough] like = {section.like!r} is not a FakeCore stand: its devices are "
            "the Python devices over a fake MTB, which Microscope.open serves with "
            "rough_mtb_session"
        )
    _plate_of(section)
    core = FakeCore.demo_like()
    core.quirk_z_move_disables_autofocus = False
    core.make_pixel_size_follow("Objective", _DEMO_PIXEL_SIZES_UM)
    # The demo's own XY, not a misbehaviour of the Ti2-E: no entry of the catalogue, so
    # ``[rough] off`` cannot name it (D23), and ``demo_like()`` keeps moving at once.
    core.make_xy_travel("XY")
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
    _check_plate(section)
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


def _keys_not_set(entry: Misbehaviour, profile: Profile) -> list[str]:
    """The keys of ``entry`` that ``profile`` does not set, as ``"[holder] back"``; empty for an entry that is no key.

    A key is not set when its table is absent or holds the field's own default
    (``None``, ``""`` or ``False``): the file a person edited so that the stand does not do it.
    """
    missing: list[str] = []
    for table, keys in entry.file_keys.items():
        held = getattr(profile, table, None)
        for key in keys:
            value = None if held is None else getattr(held, key, None)
            if value is None or value == "" or value is False:
                missing.append(f"[{table}] {key}")
    return missing


def rough_lines(
    section: RoughSection, profile: Profile | None = None
) -> tuple[str, ...]:
    """What ``smc doctor`` says: each entry on or off with its source, what is not faked yet.

    The Ti2's stand loads no adapter, and its ``offset-constant-per-plate`` line says
    which plate is on the stage and its shift, because the entry is meaningless without
    it (D11). The Zeiss's has two entries that are keys of the profile (D17): with the
    ``profile`` given, one whose keys it does not set reads ``off`` and names them, so
    that a copy of the file with the keys removed is not said to misbehave as it does
    not. With no ``profile`` they read as on. The Ti2's lines do not depend on it.

    Raises:
        ProfileError: ``section.off`` names no entry of the catalogue (or one that is a
            key of the file), or ``section.plate`` is beyond the catalogue's.
    """
    off = _entries_off(section)
    plate = _check_plate(section)
    if plate is None:
        lines = [
            "Rough: the Zeiss-shaped demo stand (the Zeiss's Python devices over a "
            f"fake MTB, the demo camera), with {section.like}'s misbehaviours that "
            "have a fake on at once:"
        ]
    else:
        lines = [
            f"Rough: FakeCore's copy of the demo devices (no adapter is loaded), with "
            f"{section.like}'s misbehaviours that have a fake on at once:"
        ]
    for entry in CATALOGUES[section.like]:
        if entry.name in off:
            lines.append(f"  off  {entry.name}: named in [rough] off")
            continue
        missing = [] if profile is None else _keys_not_set(entry, profile)
        if missing:
            lines.append(
                f"  off  {entry.name}: its keys are not in the profile "
                f"({', '.join(missing)})"
            )
            continue
        source = f"measured: {entry.measured}"
        if entry.assumed:
            source += f"; assumed: {entry.assumed}"
        does = entry.does
        if plate is not None and entry.name == "offset-constant-per-plate":
            does += (
                f"; plate {section.plate} is on the stage: {plate.name}, "
                f"shift {plate.shift_um:+g} µm"
            )
        lines.append(f"  on   {entry.name}: {does} ({source})")
    lines.append(
        f"  not faked yet: {_NOT_FAKED_YET if plate is not None else _ZEISS_NOT_FAKED_YET}"
    )
    return tuple(lines)


#: How many times each rough stand was opened in this process, by its microscope's name (D19).
#: Module state under a lock: opens may come from the page's worker thread and the main one.
_open_counts: dict[str, int] = {}
_open_counts_lock = threading.Lock()


def reset_open_counts() -> None:
    """Forget how many times each rough stand was opened in this process (D19).

    The hang is on every second open, so a test that opened the stand once before the
    open it studies would count both: ``tests/conftest.py`` clears the count after
    every test, and a walk that opens first (the kept calibration) clears it itself.
    """
    with _open_counts_lock:
        _open_counts.clear()


@contextmanager
def rough_mtb_session(profile: Profile) -> Iterator[FakeMTB]:
    """A new ``FakeMTB`` with the entries not in ``[rough] off`` on, served by ``session.use_api_factory`` while the block runs (D16, D19, D20).

    ``Microscope.open`` enters it in place of ``fake_mtb_session`` for a profile with
    a ``[rough]`` table over a ``[fake_mtb]``, before the ``.cfg`` loads: unicore
    initialises the Python devices, and the first one logs in, while it loads. The
    fake starts where ``[fake_mtb] focus_um`` says, and the next process's frame is
    the absolute one (:data:`FIRST_TURN_ORIGIN_UM`). Each open is counted by the stand's
    name, and the number is the open's: the login hangs on every
    :data:`LOGIN_HANGS_EVERY`-th. The hang ends at the session's own bound
    (``LOGIN_TIMEOUT_S``) in a result that says ``MTB STUCK``, and the block's exit
    sets ``login_released``, so that no ``mtb-login`` thread outlives the open (FM-44)
    and the next open starts clean (FM-46). The class is looked up at the call, as
    ``fake_mtb_session`` does, so that a test's patch of it reaches this stand.

    Raises:
        ProfileError: The profile has no ``[rough]`` or no ``[fake_mtb]``, ``[rough] off``
            names no entry or one that is a key of the file (D17), or ``plate`` is above 1;
            nothing is entered, and the open is not counted.
        MTBSessionError: Another block holds the process's MTB session (the caller,
            ``Microscope.open``, turns it into a ``CoreError``); the open is not counted.
    """
    section = profile.rough
    if section is None or profile.fake_mtb is None:
        raise ProfileError(
            "rough_mtb_session needs a profile with a [rough] table and a [fake_mtb]"
        )
    off = _entries_off(section)
    _check_plate(section)
    name = profile.microscope.name
    with _open_counts_lock:
        number = _open_counts.get(name, 0) + 1
        _open_counts[name] = number
    # Inside the call, as `fake_mtb_session`'s: a Ti2 rough stand imports nothing of the MTB
    # session, and a test's patch of `FakeMTB` reaches this one.
    from smc.hardware.backends.zeiss_mtb import session as mtb_session
    from smc.testing import fake_mtb

    fake = fake_mtb.FakeMTB(
        focus_um=profile.fake_mtb.focus_um, first_turn_origin_um=FIRST_TURN_ORIGIN_UM
    )
    on: list[str] = []
    for entry in CATALOGUES[section.like]:
        if entry.name in off or _keys_not_set(entry, profile):
            continue
        on.append(entry.name)
        if entry.apply_mtb is not None:
            entry.apply_mtb(fake, number)
    session = ExitStack()
    try:
        session.enter_context(mtb_session.use_api_factory(lambda: fake))
    except BaseException:
        # Another block holds the process's MTB session: nothing was opened, and the next
        # open that gets through must not be counted a second one for it.
        with _open_counts_lock:
            _open_counts[name] = max(_open_counts.get(name, 1) - 1, 0)
        raise
    try:
        log.info(
            "%s: rough stand: Zeiss-shaped demo devices over a fake MTB, open %d; on: %s",
            name,
            number,
            ", ".join(on) or "none",
        )
        yield fake
    finally:
        # The session is left first (its exit logs the fake out), then the login that hangs
        # is released: it is a daemon thread blocked on this event, and it ends once the
        # event is set, whatever raised.
        try:
            session.close()
        finally:
            fake.login_released.set()


def isolate(profile: Profile, name: str) -> Profile:
    """``profile`` with only the entry ``name`` of its catalogue on (D17).

    The entries that ``[rough] off`` can name, but ``name``, go in ``off``; the keys of
    the profile that belong to every other entry are reset to the field's own default
    (the file as if they were never written). The same profile goes to the page, which
    reads its own ``[holder]`` and ``[sample]``, and to ``Microscope.open``: handing
    them different ones would show the page one plate and the camera another. The
    result is a copy: ``profile`` is unchanged.

    Raises:
        ProfileError: ``profile`` has no ``[rough]`` table, or ``name`` is no entry of
            its catalogue (the names are listed).
    """
    section = profile.rough
    if section is None:
        raise ProfileError("isolate needs a profile with a [rough] table")
    catalogue = CATALOGUES[section.like]
    names = [entry.name for entry in catalogue]
    if name not in names:
        raise ProfileError(
            f"{name!r} is no misbehaviour of {section.like!r}; the names are: "
            f"{', '.join(names)}"
        )
    others = [entry for entry in catalogue if entry.name != name]
    updates: dict[str, Any] = {
        "rough": section.model_copy(
            update={"off": tuple(e.name for e in others if not e.file_keys)}
        )
    }
    for entry in others:
        for table, keys in entry.file_keys.items():
            held = updates.get(table, getattr(profile, table, None))
            if held is None:
                continue
            fields = type(held).model_fields
            updates[table] = held.model_copy(
                update={
                    key: fields[key].get_default(call_default_factory=True)
                    for key in keys
                }
            )
    return profile.model_copy(update=updates)
