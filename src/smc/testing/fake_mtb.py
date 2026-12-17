"""``FakeMTB``: the Axio Observer 7's MTB components in Python (m4 §9.1).

It implements ``smc.hardware.backends.zeiss_mtb.api.MTBApi``, so the unicore
devices and the session run against it on every OS, without pythonnet or
Zeiss software (FM-40). ``fake_stand_config`` writes the profile's own
``.cfg`` without the PVCAM camera, so a stand of these devices needs no
Micro-Manager adapter either.

The stand, as m4 §1.1 describes it: the four axes with their ranges, the five
changers with the stand's element names where they are known, six LEDs, and
Definite Focus 2 acting on the focus drive (``FakeFocusStabilizer``). The
steps and deviations of the axes are **chosen for the fake**, from the
predecessor's measurements where it had one (X/Y step 0.25 µm; a piezo
error of 0.082 µm); they are not MTB's declared values:

========  ======  =========  =========
axis      step    typical    max dev.
========  ======  =========  =========
X, Y      0.25    1.0        2.0
focus     0.01    0.02       0.1
piezo     0.01    0.055      0.2
========  ======  =========  =========

A synchronous move sleeps ``move_s`` and moves in a straight line, so a read
from another thread during it sees a position between the start and the
target. Knobs on each component make it fail as a test needs:
``refuse_next`` (returns ``False``, does not move), ``false_next`` (moves,
then returns ``False``, as MTB does for a zero-distance move or a dithering
piezo), ``fail_next`` (raises ``MTBError``), ``deviation_um`` (the offset of
where a move lands), ``absent`` on ``FakeMTB`` (ids it refuses), and on an LED
``fail_off`` and ``fail_on``. Every call is recorded in order in ``calls``.

Three knobs on ``FakeMTB`` reproduce what the stand did on 2026-12-10 (#967):
``fail_next_login`` (one login refused: the stand is off), ``unreachable``
(every login refused as MTB's server accepts no client, with the text .NET
gave: ``UNREACHABLE_TEXT``), and ``logout_hangs`` (``logout`` blocks until
``logout_released`` is set, as MTB's did in ``DisconnectFromRtSystem``). A test
that sets ``logout_hangs`` sets ``logout_released`` in a ``finally``, so that
no thread outlives it.

A fourth knob, ``login_hangs`` with ``login_released``, is the next command's
side of the same hang (#1039): ``login`` records its call, then blocks until
the event is set, and goes on as it does otherwise (a released login succeeds
and counts one). A test that sets ``login_hangs`` sets ``login_released`` in a
``finally``, for the same reason.

The frame of the focus's Z (#968, m4 §15): an axis's ``origin_um`` is what its
``measurement_origin_um`` reads (``origin_fails`` makes it raise), and
``FakeMTB(focus_origin_um=0.0, first_turn_origin_um=...)`` with
``next_process()`` reproduces the stand's first objective turn after a
power-on, which only the next process sees.

A profile with a ``[fake_mtb]`` table (``profiles/demo-zeiss.toml``, m1 §8) is
the stand of these devices over the demo camera: ``Microscope.open`` enters
``fake_mtb_session`` for it and ``smc doctor`` prints ``fake_mtb_lines``.
"""

from __future__ import annotations

import math
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from smc.hardware.backends.zeiss_mtb import session as mtb_session
from smc.hardware.backends.zeiss_mtb.api import (
    STABILIZER_OPERATION_MODES,
    AxisInfo,
    ChangerElement,
    MTBError,
    MTBSessionError,
)
from smc.hardware.profile import FakeMtbSection

__all__ = [
    "UNREACHABLE_TEXT",
    "FakeAxis",
    "FakeChanger",
    "FakeFocusStabilizer",
    "FakeLED",
    "FakeLEDController",
    "FakeMTB",
    "fake_mtb_lines",
    "fake_mtb_session",
    "fake_stand_config",
]

#: The Colibri's six LEDs, in MTB's order (m4 §1.1).
COLIBRI_NM = (385, 430, 475, 511, 567, 630)

#: What a login says when MTB's server accepts no client, in .NET's ``ToString()``
#: layout (the start of the text of Zeiss session 2, F8, #967: one such text per
#: device, about 1100 lines in all). ``\r\n`` is .NET's, which ``splitlines`` reads.
UNREACHABLE_TEXT = (
    "MTB: MTBConnection() failed: MTBException: Not possible to connect to MTB "
    "server (which is possibly not running).\r\n"
    " ---> zrpc.Exceptions.ZrpcException: Connection(0) cannot connect messenger "
    "as client within 500ms timeout.\r\n"
    "   at zrpc.Link.Connection.Connect()\r\n"
    "   --- End of inner exception stack trace ---\r\n"
    "   at ZEISS.MTB.Api.MTBConnection..ctor()"
)


@dataclass
class _Calls:
    """The calls of one fake stand, in order, shared by its components."""

    items: list[tuple[object, ...]] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def add(self, *call: object) -> None:
        with self.lock:
            self.items.append(call)


class FakeAxis:
    """One MTB axis: a straight-line synchronous move, and the failure knobs."""

    def __init__(
        self,
        mtb_id: str,
        info: AxisInfo,
        position_um: float,
        calls: _Calls,
        *,
        move_s: float = 0.0,
    ) -> None:
        self.mtb_id = mtb_id
        self._info = info
        self._calls = calls
        self._lock = threading.Lock()
        self._position_um = position_um
        self._start_um = position_um
        self._end_um = position_um
        self._started_at: float | None = None
        self._duration_s = 0.0
        self.move_s = move_s
        self.refuse_next = False
        self.false_next = False
        self.fail_next = False
        self.deviation_um = 0.0
        #: What ``measurement_origin_um`` returns: MTB's ``GetMeasurementOrigin``.
        self.origin_um = 0.0
        #: While set, ``measurement_origin_um`` raises an ``MTBError``.
        self.origin_fails = False

    @property
    def moves(self) -> list[float]:
        """The targets sent, in order."""
        return [
            float(c[2])  # type: ignore[arg-type]
            for c in self._calls.items
            if c[0] == self.mtb_id and c[1] == "move_um"
        ]

    def info(self) -> AxisInfo:
        self._calls.add(self.mtb_id, "info")
        return self._info

    def _here(self) -> float:
        """Where the axis is now, on the straight line of a move under way; under the lock."""
        if self._started_at is None or self._duration_s <= 0:
            return self._position_um
        done = min(1.0, (time.monotonic() - self._started_at) / self._duration_s)
        return self._start_um + (self._end_um - self._start_um) * done

    def position_um(self) -> float:
        with self._lock:
            return self._here()

    def set_position_um(self, position_um: float) -> None:
        """Put the axis somewhere, as a hand on the stand's knob would."""
        with self._lock:
            self._position_um = position_um

    def glide(
        self, target_um: float, move_s: float, stop: threading.Event | None = None
    ) -> bool:
        """A straight line to ``target_um`` over ``move_s``; ``False`` when ``stop`` ended it.

        A stopped glide ends where the line had got to. The position is kept
        under the axis's own lock, so a read from another thread (the device
        of this axis) sees a point of the line while another component (the
        fake DF2) drives it.
        """
        with self._lock:
            self._start_um = self._here()
            self._end_um = target_um
            self._duration_s = move_s
            self._started_at = time.monotonic()
        stopped = False
        if move_s > 0:
            if stop is None:
                time.sleep(move_s)
            else:
                stopped = stop.wait(move_s)
        with self._lock:
            self._position_um = self._here() if stopped else self._end_um
            self._started_at = None
        return not stopped

    def move_um(self, target_um: float, timeout_ms: int) -> bool:
        self._calls.add(self.mtb_id, "move_um", target_um, timeout_ms)
        if self.fail_next:
            self.fail_next = False
            raise MTBError(f"{self.mtb_id}: SetPosition({target_um}) raised (fake)")
        if self.refuse_next:
            self.refuse_next = False
            return False
        if not self._info.min_um <= target_um <= self._info.max_um:
            raise MTBError(f"{self.mtb_id}: {target_um} is outside the range (fake)")
        answer = not self.false_next
        self.false_next = False
        self.glide(target_um + self.deviation_um, self.move_s)
        return answer

    def measurement_origin_um(self) -> float:
        self._calls.add(self.mtb_id, "measurement_origin_um")
        if self.origin_fails:
            raise MTBError(f"{self.mtb_id}: GetMeasurementOrigin raised (fake)")
        return self.origin_um


class FakeChanger:
    """One MTB changer: 1-based positions, a synchronous move, the failure knobs."""

    def __init__(
        self,
        mtb_id: str,
        elements: tuple[ChangerElement, ...],
        position: int,
        calls: _Calls,
        *,
        move_s: float = 0.0,
    ) -> None:
        self.mtb_id = mtb_id
        self._elements = elements
        self._calls = calls
        self._position = position
        self.move_s = move_s
        self.refuse_next = False
        self.fail_next = False
        #: Where a move lands instead of its target, for the readback check.
        self.lands_at: int | None = None
        #: Called with the position before and after each move that landed.
        self.on_moved: Callable[[int, int], None] | None = None

    def elements(self) -> tuple[ChangerElement, ...]:
        self._calls.add(self.mtb_id, "elements")
        return self._elements

    def position(self) -> int:
        return self._position

    def set_position(self, position: int) -> None:
        """Put the changer somewhere, as a hand on the stand would."""
        self._position = position

    def move(self, position: int, timeout_ms: int) -> bool:
        self._calls.add(self.mtb_id, "move", position, timeout_ms)
        if self.fail_next:
            self.fail_next = False
            raise MTBError(f"{self.mtb_id}: SetPosition({position}) raised (fake)")
        if self.refuse_next:
            self.refuse_next = False
            return False
        positions = [e.position for e in self._elements]
        if position not in positions:
            raise MTBError(f"{self.mtb_id}: no position {position} (fake)")
        if self.move_s > 0:
            time.sleep(self.move_s)
        before = self._position
        self._position = self.lands_at if self.lands_at is not None else position
        if self.on_moved is not None:
            self.on_moved(before, self._position)
        return True


class FakeLED:
    """One Colibri LED: on/off and an intensity in %."""

    def __init__(self, wavelength_nm: int, calls: _Calls) -> None:
        self.wavelength_nm = wavelength_nm
        self._calls = calls
        self.on = False
        self.intensity = 0.0
        self.fail_off = False
        self.fail_on = False

    @property
    def name(self) -> str:
        return f"LED{self.wavelength_nm}"

    def is_on(self) -> bool:
        return self.on

    def set_on(self, on: bool, timeout_ms: int) -> None:
        self._calls.add(self.name, "set_on", on)
        if on and self.fail_on:
            raise MTBError(f"LED {self.wavelength_nm}nm: SetOnOff(On) failed (fake)")
        if not on and self.fail_off:
            raise MTBError(f"LED {self.wavelength_nm}nm: SetOnOff(Off) failed (fake)")
        self.on = bool(on)

    def intensity_pct(self) -> float:
        return self.intensity

    def set_intensity_pct(self, pct: float, timeout_ms: int) -> None:
        self._calls.add(self.name, "set_intensity_pct", pct)
        self.intensity = float(pct)


class FakeLEDController:
    """The Colibri: six LEDs and the manual mode."""

    def __init__(
        self, calls: _Calls, wavelengths: tuple[int, ...] = COLIBRI_NM
    ) -> None:
        self.mtb_id = "MTBFLLEDController"
        self._calls = calls
        self.led_list = tuple(FakeLED(nm, calls) for nm in wavelengths)
        self.manual = False

    def leds(self) -> tuple[FakeLED, ...]:
        return self.led_list

    def set_manual_mode(self, timeout_ms: int) -> None:
        self._calls.add(self.mtb_id, "set_manual_mode")
        self.manual = True

    def lit(self) -> list[int]:
        """The wavelengths of the LEDs that are on."""
        return [led.wavelength_nm for led in self.led_list if led.on]


class FakeFocusStabilizer:
    """Definite Focus 2 (m4 §11.3): learns the focus drive's plane, restores it, stabilizes once.

    It acts on the focus axis it is given, as DF2 corrects through the focus
    drive on the Observer 7 (m4 §11.1). ``learn`` takes ``move_s``, as DF2
    measures for a moment, returns a new 9-byte blob at each call (bytes
    above 0x7F included) and records the focus position as its plane, which
    it then holds; ``restore`` makes a blob it learned the held one, and answers
    ``False`` to any other; ``stabilize_now`` moves the focus axis to the held
    plane as ``FakeAxis`` moves (a straight line over ``move_s``) and answers
    ``False`` with none held, or when ``stop`` ended it where the axis was.

    Knobs: ``refuse_next`` (answers ``False``, moves nothing; a refused learn
    gives no blob, an ``MTBError``), ``fail_next`` (raises ``MTBError``),
    ``piezo_focus_usage_on``, ``periodic_on``, ``stop_ignored`` (a ``stop``
    that ends nothing). Every call is in the stand's ``calls``.
    """

    def __init__(self, focus: FakeAxis, calls: _Calls, *, move_s: float = 0.0) -> None:
        self.mtb_id = "MTBFocusStabilizer2"
        self._focus = focus
        self._calls = calls
        self._lock = threading.Lock()
        #: Every blob learned, and the focus position it was learned at.
        self.planes: dict[bytes, float] = {}
        self.held: bytes | None = None
        self._stop: threading.Event | None = None
        self.move_s = move_s
        self.mode = "Balanced"
        self.refuse_next = False
        self.fail_next = False
        #: Named apart from ``piezo_focus_usage()``, the seam's read of it.
        self.piezo_focus_usage_on = False
        self.periodic_on = False
        self.stop_ignored = False

    def _fail_if_asked(self, call: str) -> None:
        if self.fail_next:
            self.fail_next = False
            raise MTBError(f"{self.mtb_id}: {call} raised (fake)")

    def _refused(self) -> bool:
        refused, self.refuse_next = self.refuse_next, False
        return refused

    def learn(self, timeout_ms: int) -> bytes:
        self._calls.add(self.mtb_id, "learn", timeout_ms)
        self._fail_if_asked("InitOnCurrentFocusPosition")
        if self._refused():
            raise MTBError(
                f"{self.mtb_id}: InitOnCurrentFocusPosition answered False and gave "
                "no reference (fake)"
            )
        if self.move_s > 0:
            # DF2 measures for a moment: 0.4 s at the stand (m4 §11.1).
            time.sleep(self.move_s)
        with self._lock:
            blob = bytes((0xDF, 0x02, 0xF0)) + len(self.planes).to_bytes(6, "big")
            self.planes[blob] = self._focus.position_um()
            self.held = blob
        return blob

    def restore(self, reference: bytes, timeout_ms: int) -> bool:
        self._calls.add(self.mtb_id, "restore", bytes(reference), timeout_ms)
        self._fail_if_asked("InitWithStabilizingData")
        with self._lock:
            if self._refused() or bytes(reference) not in self.planes:
                # What DF2 holds after a refusal is unknown: here, nothing.
                self.held = None
                return False
            self.held = bytes(reference)
        return True

    def stabilize_now(self, timeout_ms: int) -> bool:
        self._calls.add(self.mtb_id, "stabilize_now", timeout_ms)
        self._fail_if_asked("StabilizeNow")
        if self._refused():
            return False
        with self._lock:
            if self.held is None:
                return False
            plane = self.planes[self.held]
            stop = self._stop = threading.Event()
        return self._focus.glide(plane, self.move_s, stop)

    def stop(self, timeout_ms: int) -> None:
        self._calls.add(self.mtb_id, "stop", timeout_ms)
        self._fail_if_asked("Stop")
        if self.stop_ignored:
            return
        with self._lock:
            stop = self._stop
        if stop is not None:
            stop.set()

    def operation_mode(self) -> str:
        return self.mode

    def set_operation_mode(self, mode: str) -> None:
        self._calls.add(self.mtb_id, "set_operation_mode", mode)
        if mode not in STABILIZER_OPERATION_MODES:
            raise MTBError(
                f"{self.mtb_id}: no operation mode {mode!r}; one of "
                f"{', '.join(STABILIZER_OPERATION_MODES)} (fake)"
            )
        self.mode = mode

    def piezo_focus_usage(self) -> bool:
        return self.piezo_focus_usage_on

    def periodic(self) -> bool:
        return self.periodic_on

    def stop_periodic(self, timeout_ms: int) -> None:
        self._calls.add(self.mtb_id, "stop_periodic", timeout_ms)
        self._fail_if_asked("StabilizePeriodically(Off)")
        self.periodic_on = False


def _elements(*names: str, empty: tuple[int, ...] = ()) -> tuple[ChangerElement, ...]:
    return tuple(
        ChangerElement(
            position=i, name=name, element_type="None" if i in empty else "Element"
        )
        for i, name in enumerate(names, start=1)
    )


class FakeMTB:
    """The stand's MTB, in Python; implements ``api.MTBApi``.

    ``focus_um`` is where the focus axis starts, and DF2's axis with it (they
    are one object): 1000 µm, as the stand was read (m4 §1.1), unless a
    ``[fake_mtb]`` table of a demo profile puts it on its sample's plane (m4
    §9.3).

    ``focus_origin_um`` is what the focus axis's ``measurement_origin_um``
    reads: by default 6251.949, the value read at the stand once its frame
    was absolute (#1036), so that every fake flow keeps an absolute frame
    and keeps moving; 0.0 is the stand after a power-on, before its first
    objective turn (m4 §15.1). ``first_turn_origin_um``, when given, is the
    origin that ``next_process`` finds after an objective turn made while
    the origin read 0.0.

    Raises:
        ValueError: ``focus_um`` is not a finite number within the focus
            axis's travel, ``focus_origin_um`` or ``first_turn_origin_um`` is
            not finite, or ``first_turn_origin_um`` is 0.0.
    """

    def __init__(
        self,
        *,
        move_s: float = 0.0,
        focus_um: float = 1000.0,
        focus_origin_um: float = 6251.949,
        first_turn_origin_um: float | None = None,
    ) -> None:
        focus_range = AxisInfo(-14_000.0, 14_000.0, 0.01, 0.02, 0.1)
        if not (
            math.isfinite(focus_um)
            and focus_range.min_um <= focus_um <= focus_range.max_um
        ):
            raise ValueError(
                f"focus_um must be a finite number of µm within the focus axis's "
                f"travel [{focus_range.min_um:g}, {focus_range.max_um:g}], got "
                f"{focus_um}"
            )
        if not math.isfinite(focus_origin_um):
            raise ValueError(
                f"focus_origin_um must be a finite number of µm, got {focus_origin_um}"
            )
        if first_turn_origin_um is not None and not (
            math.isfinite(first_turn_origin_um) and first_turn_origin_um != 0.0
        ):
            raise ValueError(
                "first_turn_origin_um must be a finite number of µm other than 0.0 "
                f"(0.0 is the frame in doubt), got {first_turn_origin_um}"
            )
        self._move_s = move_s
        self._first_turn_origin_um = first_turn_origin_um
        #: Whether the objective changer moved to another position while the
        #: focus origin read 0.0: the stand's first turn after its power-on.
        self._turned_in_doubt = False
        self._calls = _Calls()
        self.logins = 0
        self.logouts = 0
        self.absent: set[str] = set()
        self.fail_next_login = False
        #: While set, every ``login`` raises ``UNREACHABLE_TEXT``: not one-shot,
        #: since every device of a load tries the login (#967).
        self.unreachable = False
        #: While set, ``logout`` blocks until ``logout_released`` is set.
        self.logout_hangs = False
        self.logout_released = threading.Event()
        #: While set, ``login`` blocks until ``login_released`` is set: the next
        #: command of a stand whose server is stuck in an earlier client's logout
        #: (#1039). A released login goes on as it would have, so it succeeds.
        self.login_hangs = False
        self.login_released = threading.Event()
        self._logged_out = False
        xy = AxisInfo(-350_000.0, 350_000.0, 0.25, 1.0, 2.0)
        self.axes: dict[str, FakeAxis] = {
            "MTBStageAxisX": FakeAxis(
                "MTBStageAxisX", xy, 0.0, self._calls, move_s=move_s
            ),
            "MTBStageAxisY": FakeAxis(
                "MTBStageAxisY", xy, 0.0, self._calls, move_s=move_s
            ),
            "MTBFocus": FakeAxis(
                "MTBFocus", focus_range, focus_um, self._calls, move_s=move_s
            ),
            "MTBPiezoFocusCan": FakeAxis(
                "MTBPiezoFocusCan",
                AxisInfo(0.0, 500.0, 0.01, 0.055, 0.2),
                250.0,
                self._calls,
                move_s=move_s,
            ),
        }
        # Objectives and sideport as the stand reports them (m4 §1.1); the
        # reflector's and the condenser's names are chosen for the fake, with
        # the "none" the stand shows on more than one position of each.
        changers = {
            "MTBObjectiveChanger": (
                _elements(
                    "",
                    "Fluar 10x/0.50",
                    "",
                    "Plan-Apochromat 40x/0.95",
                    "",
                    "",
                    empty=(1, 3, 5, 6),
                ),
                2,
            ),
            "MTBReflectorChanger": (
                _elements(
                    "none", "38 HE eGFP", "43 HE DsRed", "none", "49 DAPI", "none"
                ),
                1,
            ),
            "MTBSideportChanger": (
                _elements("VIS 100%", "Sideport 100% Left", "Sideport 100% Right"),
                2,
            ),
            "MTBCondenserContrastChanger": (
                _elements("none", "PH1", "PH2", "PH3", "DIC", "none"),
                1,
            ),
            "MTBTLShutter": (_elements("Open", "Closed"), 2),
        }
        self.changers: dict[str, FakeChanger] = {
            mtb_id: FakeChanger(mtb_id, elements, position, self._calls, move_s=move_s)
            for mtb_id, (elements, position) in changers.items()
        }
        self.colibri = FakeLEDController(self._calls)
        self.stabilizer = FakeFocusStabilizer(
            self.axes["MTBFocus"], self._calls, move_s=move_s
        )
        self.axes["MTBFocus"].origin_um = focus_origin_um
        self.changers["MTBObjectiveChanger"].on_moved = self._objective_moved

    def _objective_moved(self, before: int, after: int) -> None:
        """Note the first turn: the stand changes its frame then, read by the next process only."""
        if after != before and self.axes["MTBFocus"].origin_um == 0.0:
            self._turned_in_doubt = True

    def next_process(self) -> FakeMTB:
        """The stand as the next process finds it (m4 §15.2 D8).

        A new fake with the same ``move_s``, focus position, focus origin,
        objective position and ``first_turn_origin_um``; nothing else is
        carried. After a first turn made in doubt with ``first_turn_origin_um``
        set, the new fake reads the absolute frame: its origin is
        ``first_turn_origin_um`` and its focus position the old one plus that
        origin, since the stand's display reads ``Z - origin`` in both
        processes (m4 §15.1 fact 1). A second turn changes nothing: the origin
        no longer reads 0.0.
        """
        focus = self.axes["MTBFocus"]
        position_um = focus.position_um()
        origin_um = focus.origin_um
        if self._turned_in_doubt and self._first_turn_origin_um is not None:
            origin_um = self._first_turn_origin_um
            position_um += self._first_turn_origin_um
        nxt = FakeMTB(
            move_s=self._move_s,
            focus_um=position_um,
            focus_origin_um=origin_um,
            first_turn_origin_um=self._first_turn_origin_um,
        )
        nxt.changers["MTBObjectiveChanger"].set_position(
            self.changers["MTBObjectiveChanger"].position()
        )
        return nxt

    @property
    def calls(self) -> list[tuple[object, ...]]:
        """Every call made, in order: ``(component, method, *arguments)``."""
        with self._calls.lock:
            return list(self._calls.items)

    def login(self) -> None:
        self._calls.add("FakeMTB", "login")
        if self.login_hangs:
            # No timeout: MTB's own waited for more than 2 min (#1039). The test
            # releases it.
            self.login_released.wait()
        if self.unreachable:
            raise MTBError(UNREACHABLE_TEXT)
        if self._logged_out:
            raise MTBSessionError(
                "MTB could not be initialized (fake: logged out before)"
            )
        if self.fail_next_login:
            self.fail_next_login = False
            raise MTBError(
                "Error while finishing initialization (fake: the stand is off)"
            )
        self.logins += 1

    def logout(self) -> None:
        self._calls.add("FakeMTB", "logout")
        self._logged_out = True
        if self.logout_hangs:
            # No timeout: MTB's own never returned (#967). The test releases it.
            self.logout_released.wait()
        self.logouts += 1

    def _present(self, mtb_id: str) -> None:
        if mtb_id in self.absent:
            raise MTBError(f"MTB component {mtb_id!r} is absent")

    def axis(self, mtb_id: str) -> FakeAxis:
        self._present(mtb_id)
        if mtb_id not in self.axes:
            raise MTBError(f"MTB component {mtb_id!r} is absent")
        return self.axes[mtb_id]

    def changer(self, mtb_id: str) -> FakeChanger:
        self._present(mtb_id)
        if mtb_id not in self.changers:
            raise MTBError(f"MTB component {mtb_id!r} is absent")
        return self.changers[mtb_id]

    def led_controller(self, mtb_id: str) -> FakeLEDController:
        self._present(mtb_id)
        if mtb_id != self.colibri.mtb_id:
            raise MTBError(f"MTB component {mtb_id!r} is absent")
        return self.colibri

    def focus_stabilizer(self, mtb_id: str) -> FakeFocusStabilizer:
        self._present(mtb_id)
        if mtb_id != self.stabilizer.mtb_id:
            raise MTBError(f"MTB component {mtb_id!r} is absent")
        return self.stabilizer


@contextmanager
def fake_mtb_session(section: FakeMtbSection) -> Iterator[FakeMTB]:
    """A new ``FakeMTB(focus_um=section.focus_um)``, served by ``session.use_api_factory`` while the block runs.

    ``Microscope.open`` enters it for a profile with a ``[fake_mtb]`` table,
    before the ``.cfg`` loads (unicore initialises the Python devices, and the
    first one logs in, while it loads), and leaves it when the facade is
    closed: the exit logs the fake out and forgets the session, so that the
    next stand of the process starts clean (FM-46). Each call builds a new fake,
    as a Disconnect and a Connect on the page start from the fake's start. A
    second block while one is open raises ``MTBSessionError`` on entry, before
    anything is loaded, and the first stand is untouched; ``Microscope.open``
    turns it into a ``CoreError`` that names the stand holding the session
    (m1 §8 rule 3, #902).

    The block holds the fake and the session's factory, and nothing that refers
    to a facade or a core: it is no holder of either once the stand is closed.
    That is all it promises. It does not promise that closing the facade frees
    its core without the cyclic collector: no stand with Python devices does,
    this one or the real Zeiss's, since the tracebacks of ``UniMMCore.loadDevice``'s
    fallback keep the core and the facade until the collector runs (FM-325;
    measured with pymmcore-plus 0.18.1 and 0.19.0).
    """
    fake = FakeMTB(focus_um=section.focus_um)
    with mtb_session.use_api_factory(lambda: fake):
        yield fake


def fake_mtb_lines(section: FakeMtbSection) -> tuple[str, ...]:
    """What ``smc doctor`` says of the fake: no Zeiss stand is reached, and where the focus starts.

    Printed with ``_say`` and never as markup (FM-36). ASCII apart from ``µ``,
    which cp1252 has: a redirected doctor on Windows prints it (FM-20).
    """
    return (
        "MTB: a fake in Python (smc.testing.fake_mtb), not the Zeiss stand's: no "
        "Zeiss software is reached",
        f"  the focus axis starts at {section.focus_um:g} µm; the autofocus is "
        "Definite Focus 2 as a fake, one shot at a time, and the light source is a "
        "Colibri of six LEDs chosen by wavelength",
    )


def fake_stand_config(profile_cfg: Path, out_dir: Path) -> Path:
    """The profile's ``.cfg`` with only its ``#py`` lines and ``Property,Core,Initialize``.

    The contract stand runs **the profile's own device lines**, without the
    PVCAM camera, so it needs no Micro-Manager adapter and runs on every CI
    job (m4 §9.1). The profile's ``.cfg`` is ASCII (m4 §10); the copy is
    written as UTF-8.

    The ``#py ConfigGroup,`` lines (the stand's ``Channel`` presets, m4 §13.4)
    are dropped as the camera is: their labels are the stand's own, read at
    session 2, and ``FakeMTB`` has its own. Kept, ``zeiss-fake`` would gain a
    ``Channels`` capability whose presets name labels it lacks, and three
    ``Channels`` contracts and the facade's teardown contract fail on it. The
    presets are checked as text (``tests/unit/test_zeiss_profile.py``), and
    the lit-frame sequence runs on ``demo-zeiss`` with presets built from
    ``FakeMTB``'s labels.
    """
    kept = [
        line
        for line in profile_cfg.read_text(encoding="utf-8").splitlines()
        if (
            line.lstrip(" \t").startswith("#py ")
            and not line.lstrip(" \t").startswith("#py ConfigGroup,")
        )
        or line.strip().startswith("Property,Core,Initialize,")
    ]
    out = out_dir / f"{profile_cfg.stem}-fake.cfg"
    out.write_text("\n".join(kept) + "\n", encoding="utf-8")
    return out
