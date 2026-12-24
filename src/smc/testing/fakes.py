"""``FakeCore``: an in-memory stand-in for ``CMMCorePlus`` (design §8).

The demo devices are the regression bed, but they never misbehave. This
fake covers what the simulator cannot show: a device that stays busy, a
device that fails, a vendor quirk. It implements the calls the layer makes
(design §6, ``roles._InventoryCore``, the facade's ``setTimeoutMs``,
``getStateLabel`` and ``unloadAllDevices``) with MMCore's names, argument
order and error messages, so a test written against it also reads like the
real thing. It does not subclass ``CMMCorePlus``: nothing here loads a
device adapter, so the default suite stays away from vendor DLLs (FM-40).

Behaviour copied from the demo, measured 2026-10-01 (pymmcore-plus 0.18.1,
pymmcore 12.5.0.75.0), unless labelled *assumed*:

* **A set on a read-only property is ignored**, without an error. Only the
  backend's own check refuses it, so a contract that expects the refusal
  fails if that check is removed (FM-43).
* **One store.** The camera's ``Exposure`` and a ``State`` device's
  ``State`` and ``Label`` are properties; the dedicated calls
  (``setExposure``, ``setState``, ``getStateLabel``) read and write those
  same properties, so ``Properties`` and the capabilities never disagree.
* **Motion is instant**, but for an XY stage a test asked to travel
  (``make_xy_travel``; the demo's XY crosses at 10 mm/s, m1 §8 D23). A device
  reads busy while its label is in ``busy_devices`` or, for such a stage, until
  it arrives. ``stop()`` does not take a label out of ``busy_devices``: a stuck
  device stays stuck (FM-17).
* **The Nikon quirk** (FM-12): with ``quirk_z_move_disables_autofocus``, a
  ``setPosition`` on the focus device switches continuous focus off, as
  moving the Z drive does with PFS on the Nikon stands. The demo keeps it on.
* **Continuous focus acts on the AutoFocus slot** (FM-87; measured on the
  demo 2026-10-16). ``enableContinuousFocus``, ``isContinuousFocus*`` and
  ``get``/``setAutoFocusOffset`` take no label: they act on the device the
  slot names, each such device keeping its own state and one offset
  (``0.0`` at construction; a set moves nothing). With the slot empty,
  ``enableContinuousFocus(True)`` raises ``Auto-focus focus device not
  defined.``, ``enableContinuousFocus(False)`` does nothing, both
  ``isContinuousFocus*`` read ``False``, and both offset calls raise
  ``Error (code 43)``. Enabled reads locked at once, as on the demo
  (assumed: a real lock takes time), unless ``autofocus_lockable`` is
  ``False``.
* **A device can hold whole units** (``hold_whole_units``; the Ti2-E's
  ``PFSOffset``, session 1, #207): a position or offset it is sent reads back
  truncated towards zero. The demo's hold floats, so only a device a test
  asks for does (FM-119).
* **A read right after a write can return the previous value**
  (``make_reads_stale``; the Ti2-E's ``DiaLamp`` ``Intensity`` read 210 nine
  milliseconds after a set of 501, session 2, #330, FM-188). Assumed shape:
  seen once, so the number of stale reads is the test's, not a measurement.
  The demo never does it. A shutter's open state is not a property here, so
  it is not covered; it was not measured to lag.
* **A Z read can lie off its target after a move** (``make_landings_off``; the
  Ti2-E's end reads of Z moves lay about 8 µm from their targets, and some
  arrived late, 40 to 60 s, session 8, #838, F5, F6, F21). Assumed shape: an
  offset of the test's choosing for the next reads after each set, or after
  the next few sets only (``sets``; one move of a sweep's 32, session 10,
  #1044), then the target; the demo reads its target exactly. Both this and
  the stale position (``make_positions_stale``) take ``every``: only every
  ``every``-th set owes the misbehaviour, as at the stand (one Z move in 8 and
  one in 504); owed after **every** set, the two together made the recipe's
  ``well-planes`` lose all 31 planes of its sweep, a shape no session saw (m1
  §8, D4, measured 2026-12-18).
* **A turn can move Z by itself** (``move_z_on_turn``; the Ti2-E's nosepiece
  turn moved Z by +8.7 µm and the call returned while Z read 500.0 µm, 0.02 s
  before it read the new value, session 2, #330). Assumed shape: seen once.
  The demo's turret returns at once and does not move Z.
* **A turn can change the autofocus offset by itself**
  (``set_offset_on_turn``; the Ti2-E's turn to the 10x read ``PFSOffset`` 9370
  where it had read 0, and the turn to the 40x 17794, session 3, #405 F3, #407).
  Assumed shape: an offset per objective, put back on a turn, none for the 4x;
  when it lands against the call's return was not read. Set on the store and
  not logged, as the stand's own doing.
* **The pixel size follows the turret** (``make_pixel_size_follow``; the demo's
  camera reads 0.25 µm at the 40x, 1.0 at the 10x, 0.5 at the 20x and 0.0 at
  the three other positions, measured 2026-12-21, #1070): a core given a table
  reads the size of the position its turret is at, and ``demo_like()`` alone
  keeps reading one number, 1.0, at every position.
* **A locked autofocus can drive Z by a law of its offset**
  (``make_autofocus_follow_a_law``; the Ti2-E's PFS, whose law is linear in the
  offset per objective and whose constant moved by -66 to +57 µm between four
  plates, session 8 #836 and #1047). The demo's autofocus holds Z where it is.
* **A lock can fail to come** (``refuse_locks``; session 10, #1045 F19): the
  first switch-on from off reads enabled and never locked until switched off,
  the next locks as the demo's does. Assumed shape: that the first one is it.
* **Config groups** (measured on the demo 2026-10-19, m2 §8.1). Groups and
  presets list sorted. ``defineConfig`` *merges*: it changes or adds one
  setting and keeps the others, creates a missing group, and accepts a
  device that is not loaded without a word. ``deleteConfig`` of a missing
  preset names the group, not the preset, and a group stays once its last
  preset is gone. ``setConfig`` applies each setting in order through the
  property store, a ``Core,Shutter`` setting through the shutter slot; a
  device that is not loaded raises there. ``getCurrentConfig`` is not
  implemented: it compares strings (``10`` against ``10.0000``), and the
  layer never calls it.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field

import numpy as np
from pymmcore_plus import DeviceType

__all__ = ["FakeCore", "FakeDevice", "FakeProperty"]

#: MMCore's own pseudo-device, listed last by ``getLoadedDevices``.
_CORE_LABEL = "Core"

#: The core slots: constructor keyword, MMCore's Core property, the device type.
_SLOTS: dict[str, tuple[str, DeviceType]] = {
    "camera": ("Camera", DeviceType.Camera),
    "xy_stage": ("XYStage", DeviceType.XYStage),
    "focus": ("Focus", DeviceType.Stage),
    "autofocus": ("AutoFocus", DeviceType.AutoFocus),
    "shutter": ("Shutter", DeviceType.Shutter),
}

#: What MMCore says when the current camera slot is empty (measured).
_NO_CAMERA = "Camera not loaded or initialized."
#: What MMCore says to ``enableContinuousFocus(True)`` with the AutoFocus slot
#: empty, and to either offset call (measured on the demo, 2026-10-16).
_NO_AUTOFOCUS = "Auto-focus focus device not defined."
_NO_AUTOFOCUS_OFFSET = "Error (code 43)"

#: One preset's settings: ``(device, property, value)``, in the order applied.
Settings = list[tuple[str, str, str]]

#: The demo XY stage's speed property (mm/s), which an XY that travels gains.
_VELOCITY = "Velocity"
#: The least speed the demo holds, in mm/s: a set of 0, -1 or a text that is no
#: number read back ``0.1000`` (measured 2026-12-24).
_MIN_VELOCITY_MM_S = 0.1


@dataclass(slots=True)
class _Travel:
    """The move of one XY stage that travels (``make_xy_travel``): from where, since when, for how long."""

    clock: Callable[[], float]
    start: tuple[float, float] = (0.0, 0.0)
    began: float = 0.0
    takes: float = 0.0  # seconds; 0 is a stage that reads its target


@dataclass(slots=True)
class FakeProperty:
    """One device property: its value as MMCore reports it, and its constraints.

    ``lower``/``upper`` are the property limits (both or neither), and
    ``allowed`` the values a set may take; empty means anything.
    """

    value: str
    read_only: bool = False
    allowed: tuple[str, ...] = ()
    lower: float | None = None
    upper: float | None = None


@dataclass(slots=True)
class FakeDevice:
    """One loaded device, as the inventory calls describe it.

    ``state_labels`` gives a ``State`` device one label per position; its
    ``State`` and ``Label`` properties are added when missing, as a camera's
    ``Exposure`` is, because MMCore's dedicated calls read them.
    """

    label: str
    type: DeviceType
    library: str = "FakeCore"
    name: str = ""
    description: str = ""
    properties: dict[str, FakeProperty] = field(default_factory=dict)
    state_labels: tuple[str, ...] = ()


class FakeCore:
    """The MMCore calls the layer makes, in memory, with a log of every mutation.

    Knobs a test sets directly:

    * ``log``: every mutating call as it is made, ``"setXYPosition('XY',
      20.0, -10.0)"``, including one that then raises. Reads are not logged.
      Building a facade logs ``setTimeoutMs(...)``, so tests clear the log
      after building it.
    * ``frame_source``: called as ``(x_um, y_um, z_um)`` at each snap, with
      the positions of the XY and focus slot devices (0.0 for an empty slot);
      ``None`` gives a frame of zeros of ``image_shape``.
    * ``busy_devices``: labels that read busy until removed.
    * ``stop_refused``: labels whose ``stop()`` is logged, then raises the
      Ti2-E's ``Error in device "<label>": Unsupported device command (11)``
      (m2 §11.8), a fresh error each time. ``busy_devices`` is left alone, so
      a busy device stays busy: the move goes on.
    * ``failing``: label -> exception raised by every call whose first
      argument is that label; for the camera slot's device, by the
      current-camera calls too, and for the AutoFocus slot's device, by the
      continuous-focus and autofocus-offset calls.
    * ``pixel_size_um``, ``image_shape`` (height, width), ``bit_depth``: what
      the camera calls report.
    * ``magnification``: label -> what that ``Magnifier`` device reads (a
      label with no entry reads 1.0); ``getMagnificationFactor()`` is the
      product over the loaded ``Magnifier`` devices (m2 §8.10). The fake does
      not divide ``pixel_size_um`` by it: a test sets the calibrated value it
      wants MMCore to report.
    * ``quirk_z_move_disables_autofocus``: the Nikon quirk (FM-12).
    * ``autofocus_lockable``: ``False`` and the autofocus never reads
      locked, even enabled, as with no reference in range.
    * ``autofocus_target_um``: where the autofocus drives the focus slot's
      device once locked, as PFS drives Z to its offset's plane on the Ti2-E
      (m2 §12.7; a test's closure may read the offset device). ``None``: it
      moves nothing. The move is set on the store directly, at every locked
      read once ``autofocus_drive_after_reads`` have passed, so that it never
      trips the Nikon quirk (FM-12).
    * ``autofocus_drive_after_reads``: how many ``True`` reads of
      ``isContinuousFocusLocked()`` come before that move, counted from each
      switch-on from off (run 1: locked read True, then Z jumped).
    * ``config_groups``: group -> preset -> its settings, which the
      config-group calls read and write; a test may fill it directly.
    * ``python_devices``: labels that read as Python devices
      (``isPyDevice``), as the Zeiss stand's Colibri and TL shutter do on a
      ``UniMMCore`` (m4 §13.1). Empty, which is the default, the fake reads
      no device as a Python one and behaves as it always did. ``setConfig``
      applies a preset's settings of the other devices first, as
      ``UniMMCore`` does; a ``Core,Shutter`` that names one of them is
      refused as it refuses it (fact 2), after the call is logged, and the
      settings of the Python devices are then never applied.

    Knobs a test sets through a method, because it validates the label:

    * ``hold_whole_units(label)``: a ``Stage`` or ``AutoFocus`` device that
      reads back what it is sent truncated to a whole number (FM-119).
    * ``make_reads_stale(device, prop, *, reads)``: the next ``reads`` reads of
      that property after each write of a different value return the value it
      held before the write; assumed shape: seen once on the Ti2-E (#330).
    * ``make_positions_stale(label, *, reads, every=None)``: the same for a
      ``Stage``'s position: after each ``setPosition`` that changes it, the next
      ``reads`` reads (``getPosition``, named or, for the focus slot's device,
      not) return the position held before the set; ``every`` makes only every
      ``every``-th set since the call owe them (``None``: every set); assumed
      shape: one Z read in 504 returned the plane before, at the Ti2-E (session
      6, F17, #622).
    * ``make_landings_off(label, offset_um, *, reads, sets=None, every=None)``:
      after each ``setPosition`` of that ``Stage``, the next ``reads`` position
      reads return the stored position plus ``offset_um`` (``reads=None``: every
      read until the next set), then the stored position; ``sets`` bounds how
      many next sets owe them (``None``: every set), ``every`` makes only every
      ``every``-th set since the call owe them (not both); assumed shape: Ti2-E
      session 8 read 7.28-8.06 µm off at the end of 19 moves of 163, and some
      reads arrived late (#838); session 10 missed one move of 32 (#1044).
      Served after a turn's escape and a stale read.
    * ``move_z_on_turn(label, delta_um, *, escape_um=None, escape_reads=0)``: a
      turn of any ``State`` device to the position ``label`` adds ``delta_um``
      to the focus device's Z, and the next ``escape_reads`` reads of its
      position return ``escape_um`` first (#330).
    * ``set_offset_on_turn(label, offset, *, device=None)``: a turn of any
      ``State`` device to the position ``label`` sets the autofocus offset to
      ``offset``: a ``Stage`` device's position, or with ``device=None`` the
      AutoFocus slot's own offset; nothing is logged (#407).
    * ``make_pixel_size_follow(device, sizes)``: ``getPixelSizeUm()`` reads the
      size of the position the ``device`` turret is at, 0.0 for one not listed,
      as the demo's camera does (0.25 µm at the 40x, 1.0 at the 10x, 0.5 at the
      20x, measured 2026-12-21, #1070) where ``demo_like()`` reads one number at
      all six positions; a core given no table still reads ``pixel_size_um``.
    * ``make_autofocus_follow_a_law(intercept_um, um_per_unit, *, shift_um=0.0)``:
      a locked autofocus drives Z to ``intercept + shift + um_per_unit * offset``
      with the offset read live, as the Ti2-E's PFS does by a law that is linear
      in the offset, per objective, with a constant that moved by -66 to +57 µm
      between four plates of the same objective (#1047, #1070); ``shift_um`` is
      the plate's. It sets ``autofocus_target_um``.
    * ``refuse_locks(times)``: the next ``times`` switch-ons of the autofocus
      from off never read locked, as with no reference in range, until the layer
      or a Z move switches it off; the one after locks as ever (session 10, a
      lock that never read locked, #1045 F19, #1070). Assumed shape: that the
      first switch-on is the one refused.
    * ``make_xy_travel(label, *, velocity_mm_s=10.0, clock=time.monotonic)``: an
      XY stage takes time to travel, as the demo's does (m1 §8 D23). It gains the
      demo's writable ``Velocity`` (mm/s, read at each move, held at least 0.1);
      a set goes in a straight line from where the stage reads, position reads
      and snaps see the point on the line, ``deviceBusy`` is true until it
      arrives, a new set starts from where it reads, and ``stop()`` holds it
      there; a label in ``stop_refused`` raises and goes on to its target.
      ``_xy[label]`` stays the target. Off until asked: ``demo_like()`` moves at
      once.
    """

    def __init__(
        self,
        devices: Iterable[FakeDevice] = (),
        *,
        camera: str = "",
        xy_stage: str = "",
        focus: str = "",
        autofocus: str = "",
        shutter: str = "",
    ) -> None:
        """Load ``devices`` in order and fill the five core slots.

        Raises:
            ValueError: A label is used twice or is ``"Core"``, or a slot names
                no device of its type: a test that misspells a label would
                otherwise build a stand that silently lacks a role.
        """
        self.log: list[str] = []
        self.frame_source: Callable[[float, float, float], np.ndarray] | None = None
        self.busy_devices: set[str] = set()
        self.stop_refused: set[str] = set()
        self.failing: dict[str, BaseException] = {}
        self.pixel_size_um = 1.0
        self.magnification: dict[str, float] = {}
        self.image_shape: tuple[int, int] = (512, 512)
        self.bit_depth = 16
        self.quirk_z_move_disables_autofocus = True
        self.autofocus_lockable = True
        self.autofocus_target_um: Callable[[], float] | None = None
        self.autofocus_drive_after_reads = 0
        #: Locked reads since the last switch-on from off.
        self._locked_reads = 0
        self.config_groups: dict[str, dict[str, Settings]] = {}
        self.python_devices: set[str] = set()
        self._channel_group = ""
        #: Labels of the devices that hold whole units (``hold_whole_units``).
        self._whole_units: set[str] = set()
        #: ``(device, property)`` -> how many reads stay stale after a write
        #: (``make_reads_stale``), and, per property written since: the value it
        #: held before that write and the stale reads still owed.
        self._stale_reads: dict[tuple[str, str], int] = {}
        self._held_back: dict[tuple[str, str], tuple[str, int]] = {}
        #: ``Stage`` label -> how many position reads stay stale after a set
        #: (``make_positions_stale``), and, per stage set since: the position it
        #: held before that set and the stale reads still owed.
        self._stale_positions: dict[str, int] = {}
        self._held_position: dict[str, tuple[float, int]] = {}
        #: ``Stage`` label -> ``[every, sets seen]`` for each of the two knobs
        #: that take ``every``: only every ``every``-th set since the call owes
        #: its misbehaviour; a label absent here owes it at every set.
        self._stale_every: dict[str, list[int]] = {}
        self._landings_every: dict[str, list[int]] = {}
        #: ``Stage`` label -> ``(offset_um, reads, sets)`` (``make_landings_off``;
        #: ``sets`` the sets still to owe them, ``None`` every set), and, per
        #: stage set since, the offset and the reads still owed at it: a label
        #: present with ``None`` reads is owed every read until the next set.
        self._landings_off: dict[str, tuple[float, int | None, int | None]] = {}
        self._off_owed: dict[str, tuple[float, int | None]] = {}
        #: Position label -> ``(delta_um, escape_um, escape_reads)``
        #: (``move_z_on_turn``); the escape the last such turn left, and the
        #: reads of the focus device's position it is still served for.
        self._turn_z: dict[str, tuple[float, float | None, int]] = {}
        self._escape_um: float | None = None
        self._escape_left = 0
        #: Position label -> ``(offset, device)`` (``set_offset_on_turn``):
        #: ``device`` is the label of the ``Stage`` that holds the offset, or
        #: ``None`` for the AutoFocus slot's own.
        self._turn_offset: dict[str, tuple[float, str | None]] = {}
        #: ``(device, {state label: µm per pixel})`` (``make_pixel_size_follow``):
        #: ``None`` reads the single ``pixel_size_um``.
        self._pixel_size_by_state: tuple[str, dict[str, float]] | None = None
        #: Switch-ons from off still to refuse (``refuse_locks``), and the
        #: AutoFocus devices whose current switch-on is one of them: such a
        #: device reads enabled and never locked until it is switched off.
        self._locks_to_refuse = 0
        self._refused_on: set[str] = set()

        self._devices: dict[str, FakeDevice] = {}
        for device in devices:
            if device.label == _CORE_LABEL or device.label in self._devices:
                raise ValueError(
                    f"device label {device.label!r} is reserved or used twice"
                )
            self._devices[device.label] = device
            _complete(device)
        self._core_device = FakeDevice(_CORE_LABEL, DeviceType.Core, library="")
        self._xy: dict[str, tuple[float, float]] = {
            d.label: (0.0, 0.0)
            for d in self._devices.values()
            if d.type == DeviceType.XYStage
        }
        #: XY stage label -> its move under way, for the stages that travel
        #: (``make_xy_travel``); ``_xy`` keeps holding the target.
        self._travel: dict[str, _Travel] = {}
        self._z: dict[str, float] = {
            d.label: 0.0 for d in self._devices.values() if d.type == DeviceType.Stage
        }
        self._open: dict[str, bool] = {
            d.label: False
            for d in self._devices.values()
            if d.type == DeviceType.Shutter
        }
        self._auto_shutter = True
        autofocus_devices = [
            d.label for d in self._devices.values() if d.type == DeviceType.AutoFocus
        ]
        #: Per AutoFocus device: whether continuous focus is on, and its offset.
        self._continuous: dict[str, bool] = dict.fromkeys(autofocus_devices, False)
        self._af_offset: dict[str, float] = dict.fromkeys(autofocus_devices, 0.0)
        self._timeout_ms = 5000
        self._image: np.ndarray | None = None
        self._slots: dict[str, str] = {}
        given = {
            "camera": camera,
            "xy_stage": xy_stage,
            "focus": focus,
            "autofocus": autofocus,
            "shutter": shutter,
        }
        for slot, label in given.items():
            if label and not self._fits(slot, label):
                raise ValueError(
                    f"{slot}={label!r} names no loaded device of type "
                    f"{_SLOTS[slot][1].name}"
                )
            self._slots[slot] = label

    @classmethod
    def demo_like(cls, extra_devices: Iterable[FakeDevice] = ()) -> FakeCore:
        """The demo configuration's devices, slots, State labels and camera.

        Copied from the demo as measured on 2026-10-01; a demo test keeps
        them equal (``tests/test_fake_core_demo.py``), and where the two
        disagree the fake is wrong. One difference is deliberate: the demo's
        White Light Shutter starts open on some opens (FM-47), and the fake's
        always starts closed.

        ``extra_devices`` are loaded after the demo's own, so a test can add
        what the demo lacks (a ``Magnifier``, m2 §8.10) without changing the
        copy; the inventory test keeps comparing the default.
        """
        devices = [
            FakeDevice("DHub", DeviceType.Hub, "DemoCamera", "DHub", "DHub"),
            _demo(
                "Camera",
                DeviceType.Camera,
                "DCam",
                "Demo camera",
                "Demo Camera Device Adapter",
                extra={
                    "Binning": FakeProperty("1", allowed=("1", "2", "4", "8")),
                    "Exposure": FakeProperty("10.0000", lower=0.0, upper=10000.0),
                    "PixelType": FakeProperty("16bit"),
                    "CameraName": FakeProperty("DemoCamera-MultiMode", read_only=True),
                    "CameraID": FakeProperty("V1.0", read_only=True),
                },
            ),
            _demo_wheel(
                "Dichroic",
                ("400DCLP", "Q505LP", "Q585LP", "89402bs", *_numbered(4, 10)),
            ),
            _demo_wheel(
                "Emission",
                (
                    "Chroma-HQ620",
                    "Chroma-D460",
                    "Chroma-HQ535",
                    "Chroma-HQ700",
                    "89402m",
                    *_numbered(5, 10),
                ),
            ),
            _demo_wheel(
                "Excitation",
                (
                    "Chroma-D360",
                    "Chroma-HQ480",
                    "Chroma-HQ570",
                    "Chroma-HQ620",
                    *_numbered(4, 9),
                    "Empty",
                ),
            ),
            _demo(
                "Objective",
                DeviceType.State,
                "DObjective",
                "Demo objective turret",
                "Demo objective turret driver",
                labels=(
                    "Nikon 40X Plan Fluor ELWD",
                    "Nikon 10X S Fluor",
                    "Objective-2",
                    "Nikon 20X Plan Fluor ELWD",
                    "Objective-4",
                    "Objective-5",
                ),
                position=1,
            ),
            _demo("Z", DeviceType.Stage, "DStage", "Demo stage", "Demo stage driver"),
            _demo(
                "Path",
                DeviceType.State,
                "DLightPath",
                "Demo light path",
                "Demo light-path driver",
                labels=_numbered(0, 3),
            ),
            _demo(
                "XY",
                DeviceType.XYStage,
                "DXYStage",
                "Demo XY stage",
                "Demo XY stage driver",
            ),
            _demo(
                "White Light Shutter",
                DeviceType.Shutter,
                "DShutter",
                "Demo shutter",
                "Demo shutter driver",
            ),
            _demo(
                "Autofocus",
                DeviceType.AutoFocus,
                "DAutoFocus",
                "Demo auto focus",
                "Demo auto-focus adapter",
            ),
            _demo(
                "LED",
                DeviceType.State,
                "DStateDevice",
                "Demo State Device",
                "Demo state device driver",
                labels=(
                    "Closed",
                    "385nm",
                    "470nm",
                    "550nm",
                    "635nm",
                    *_numbered(5, 10),
                ),
            ),
            _demo(
                "LED Shutter",
                DeviceType.Shutter,
                "State Device Shutter",
                "State device used as a shutter",
                "State device that is used as a shutter",
                library="Utilities",
            ),
        ]
        core = cls(
            [*devices, *extra_devices],
            camera="Camera",
            xy_stage="XY",
            focus="Z",
            autofocus="Autofocus",
            shutter="White Light Shutter",
        )
        core.config_groups = _demo_config_groups()
        core._channel_group = "Channel"
        return core

    def load_state_device(self, device: FakeDevice) -> None:
        """Load one more ``State`` device after construction, as a device loaded after a configuration is.

        The demo condenser (``smc.testing.demo_condenser``, m2 §14.7) is loaded
        into the core before the facade resolves its roles; on a ``FakeCore``
        this is how it gets there, so a demo-sample profile over a fake has the
        same roles as over the demo. Nothing is logged: loading a device is not
        a command a test asserts on.

        Raises:
            ValueError: ``device`` is not a ``State`` device, or its label is
                ``"Core"`` or already loaded.
        """
        if device.type != DeviceType.State:
            raise ValueError(f"{device.label!r} is not a State device")
        if device.label == _CORE_LABEL or device.label in self._devices:
            raise ValueError(f"device label {device.label!r} is reserved or used twice")
        self._devices[device.label] = device
        _complete(device)

    def hold_whole_units(self, label: str) -> None:
        """Make ``label`` hold whole units, as the Ti2-E's ``PFSOffset`` does.

        Session 1 read 7927.5 back as 7927 and saw 7925.75 land on 7925
        (#207): a contract that moved the offset by halves failed on the stand
        although the layer behaved, and the demo's float offset could not show
        it. A ``setPosition(label, v)`` or, for the AutoFocus slot's device, a
        ``setAutoFocusOffset(v)`` now stores ``v`` truncated towards zero. That
        is measured above zero only, and whether the device truncates or
        rounds is unsettled (7927.5 fits both), so there is one mode. ``log``
        keeps ``v`` as sent, and a value that is not finite is stored as given.

        Raises:
            ValueError: ``label`` names no loaded ``Stage`` or ``AutoFocus``
                device. A misspelled label would otherwise change nothing and
                build a stand that holds fractions, with every test passing
                (FM-119).
        """
        device = self._devices.get(label)
        if device is None or device.type not in (
            DeviceType.Stage,
            DeviceType.AutoFocus,
        ):
            raise ValueError(f"{label!r} names no loaded Stage or AutoFocus device")
        self._whole_units.add(label)

    def make_reads_stale(self, device: str, prop: str, *, reads: int) -> None:
        """Make ``prop`` of ``device`` read its previous value for ``reads`` reads after a write.

        The Ti2-E's ``DiaLamp`` read ``210`` nine milliseconds after a set of
        ``501``, and ``501`` 0.3 s after one (session 2, #330, FM-188): a layer
        that returns its one readback as what the device holds reports the old
        value, and the demo, which never reads stale, cannot show it. After
        each write of a **different** value, the next ``reads`` reads return
        the value held before that write; a write of the value already held
        leaves nothing stale; each write restarts the count. The reads covered
        are ``getProperty`` and the dedicated calls over the same store
        (``getStateLabel`` for ``Label``, ``getState`` for ``State``,
        ``getExposure`` for ``Exposure``); every path that writes the property
        restarts it (``setProperty``, ``setConfig``, ``setState``,
        ``setStateLabel``, ``setExposure``). A device in ``failing`` raises on
        a read as always, and that read costs no stale read. A shutter's open
        state is not a property here and is not covered.

        Raises:
            ValueError: ``reads`` is below 1, ``device`` is not loaded,
                ``prop`` is not one of its properties, or it is read-only (a
                write never changes it): a misspelt label would otherwise
                build a stand that reads fresh and a test that passes
                whatever the layer does (FM-119).
        """
        if reads < 1:
            raise ValueError(f"make_reads_stale: reads must be at least 1, got {reads}")
        found = self._devices.get(device)
        if found is None:
            raise ValueError(f"make_reads_stale: no device {device!r} is loaded")
        held = found.properties.get(prop)
        if held is None:
            raise ValueError(
                f"make_reads_stale: device {device!r} has no property {prop!r}"
            )
        if held.read_only:
            raise ValueError(
                f"make_reads_stale: {device!r} {prop!r} is read-only, so a write "
                f"never changes it and it is never stale"
            )
        self._stale_reads[(device, prop)] = reads

    def make_positions_stale(
        self, label: str, *, reads: int, every: int | None = None
    ) -> None:
        """Make a ``Stage`` read its previous position for ``reads`` reads after a set.

        The Ti2-E's Z drive read 4198.30 µm after a move to 4199.30 µm, the
        plane before, once in 504 moves of session 6 (F17, #622): a sweep that
        trusts its one readback fails the field, and the demo, which reads the
        position it was set to, cannot show it. After each ``setPosition(label,
        ...)`` that **changes** the stored position (after ``hold_whole_units``),
        the next ``reads`` reads of that device's position (``getPosition(label)``
        and, when ``label`` is the focus slot's device, ``getPosition()``) return
        the position held before the set; each such set restarts the count; a set
        to the position already held leaves nothing stale. A turn's escape
        (``move_z_on_turn``) is served first, as always, and costs no stale read.
        ``reads=1`` is F17 once, a read again then finds the plane; ``reads=2``
        is F17 twice. How long the stand's stale read lasts was not measured, so
        the number is the test's.

        ``every``, when given, is how often: only the ``every``-th,
        ``2 * every``-th, ... ``setPosition(label, ...)`` counted from this call
        owes the stale reads, and a set that does not owe them still ends what
        the one before it owed (each set restarts the count, as without
        ``every``). Measured at the Ti2-E: one Z read in 504 moves was stale
        (#622, F17); a stale read owed after **every** move, with a late one
        (``make_landings_off``) as often, made ``well-planes`` lose all 31
        planes of its sweep, a shape no session ever saw (m1 §8, D4; measured
        2026-12-18). A set that changes nothing is counted too. A new call
        counts from itself, and one without ``every`` owes every set again.
        ``None`` keeps every call as it was.

        Raises:
            ValueError: ``reads`` is below 1, ``every`` is below 1 (a bool is
                refused), or ``label`` names no loaded ``Stage`` device (an XY
                stage included): a misspelt label would otherwise build a stand
                that reads fresh and a test that passes whatever the code does
                (FM-119).
        """
        if reads < 1:
            raise ValueError(
                f"make_positions_stale: reads must be at least 1, got {reads}"
            )
        _check_every("make_positions_stale", every)
        found = self._devices.get(label)
        if found is None or found.type != DeviceType.Stage:
            raise ValueError(
                f"make_positions_stale: {label!r} names no loaded Stage device"
            )
        self._stale_positions[label] = reads
        if every is None:
            self._stale_every.pop(label, None)
        else:
            self._stale_every[label] = [every, 0]

    def make_landings_off(
        self,
        label: str,
        offset_um: float,
        *,
        reads: int | None,
        sets: int | None = None,
        every: int | None = None,
    ) -> None:
        """Make a ``Stage`` read ``offset_um`` from its position for ``reads`` reads after a set.

        The Ti2-E's Z read 4107.28 µm at the end of a move to 4100.00 µm, three
        times from different starts, and read 4092.02 µm a moment after a read
        of 4100.00 µm with no command between (session 8, #838, F5, F6, F21):
        smc's own end read of 19 moves of 163 lay 7.28-8.06 µm from its target
        and some reached it 40-60 s later. The demo, which reads the position it
        was set to, cannot show it. After each ``setPosition(label, ...)``, the
        next ``reads`` reads of that device's position (``getPosition(label)``
        and, when ``label`` is the focus slot's device, ``getPosition()``) return
        the stored position plus ``offset_um``, and the ones after it the stored
        position, which is the target; ``reads=None``: every read until the next
        set, a drive that never lands. Each set restarts the count, a set to the
        position already held included. Served after a turn's escape
        (``move_z_on_turn``) and a stale read (``make_positions_stale``), each of
        which counts as a read of its own and costs none of these. Assumed shape:
        the offset and the number of reads are the test's.

        ``sets``, when given, is how many next sets owe the off reads: once that
        many sets have owed them, the device reads its targets again, a read
        still owed by the last of them included once another set comes. Seen at
        the Ti2-E: one move of a sweep's 32 read 8 µm off and the others landed
        (session 10, #1044), so a test names the move that misses by the sets
        before it. ``None``: every set owes them, as before.

        ``every``, when given, is how often instead: only the ``every``-th,
        ``2 * every``-th, ... set counted from this call owes them, and a set that
        does not owe them still ends what the one before it owed (each set
        restarts the count). Measured at the Ti2-E: 19 moves of 163 (about one
        in 8, #838), and with this and a stale read (``make_positions_stale``)
        owed after **every** move ``well-planes`` lost all 31 planes of its
        sweep, a shape no session ever saw (m1 §8, D4; measured 2026-12-18).
        ``every`` and ``sets`` are two ways to bound the same sets: both given
        is refused. A new call counts from itself, and one without ``every``
        owes every set again. ``None``: as before.

        Raises:
            ValueError: ``reads``, ``sets`` or ``every`` is below 1 (a bool is
                refused), ``every`` is given with ``sets``, ``offset_um`` is not
                a finite number, or ``label`` names no loaded ``Stage`` device
                (an XY stage included): a misspelt label would otherwise build a
                stand that reads on target and a test that passes whatever the
                code does (FM-119).
        """
        if reads is not None and (isinstance(reads, bool) or reads < 1):
            raise ValueError(
                f"make_landings_off: reads must be at least 1 or None, got {reads!r}"
            )
        if sets is not None and (isinstance(sets, bool) or sets < 1):
            raise ValueError(
                f"make_landings_off: sets must be at least 1 or None, got {sets!r}"
            )
        _check_every("make_landings_off", every)
        if every is not None and sets is not None:
            raise ValueError(
                "make_landings_off: every and sets both bound which sets owe the "
                "off reads; give one of them"
            )
        if isinstance(offset_um, bool) or not math.isfinite(offset_um):
            raise ValueError(
                f"make_landings_off: offset_um must be a finite number, got "
                f"{offset_um!r}"
            )
        found = self._devices.get(label)
        if found is None or found.type != DeviceType.Stage:
            raise ValueError(
                f"make_landings_off: {label!r} names no loaded Stage device"
            )
        self._landings_off[label] = (float(offset_um), reads, sets)
        if every is None:
            self._landings_every.pop(label, None)
        else:
            self._landings_every[label] = [every, 0]

    def move_z_on_turn(
        self,
        label: str,
        delta_um: float,
        *,
        escape_um: float | None = None,
        escape_reads: int = 0,
    ) -> None:
        """Make a turn to the position ``label`` move the focus device's Z by ``delta_um``.

        The Ti2-E's nosepiece turn moved Z from 561.5 µm to 570.22 µm (+8.7 µm
        with the 4x), and the call returned while Z read 500.0 µm: it read
        570.26 µm 0.02 s later (session 2, #330, FM-12). A turn of **any**
        ``State`` device to the position named ``label`` adds ``delta_um`` to
        the Z of the device in the Focus slot, **on the store**, not through
        ``setPosition``: the Nikon quirk (FM-12) must not fire, as the stand's
        own move is not a call of the layer. The next ``escape_reads`` reads of
        that device's position (``getPosition``, named or not) return
        ``escape_um`` before they return the stored Z. A turn to the position
        a device is already at changes nothing and serves no escape. Several
        labels may be registered; the escape of the latest turn is the one
        served.

        Raises:
            ValueError: No device is in the Focus slot, ``label`` is the label
                of no position of a loaded ``State`` device, ``escape_reads``
                is negative, or ``escape_um`` is given without
                ``escape_reads`` (or the reverse): a misspelt label would
                otherwise build a stand that never moves Z (FM-119).
        """
        if not self._slots["focus"]:
            raise ValueError("move_z_on_turn: no focus device is in the Focus slot")
        if not any(
            d.type == DeviceType.State and label in d.state_labels
            for d in self._devices.values()
        ):
            raise ValueError(
                f"move_z_on_turn: {label!r} is no position label of a loaded State "
                f"device"
            )
        if escape_reads < 0:
            raise ValueError(
                f"move_z_on_turn: escape_reads must not be negative, got {escape_reads}"
            )
        if escape_um is not None and escape_reads == 0:
            raise ValueError(
                "move_z_on_turn: escape_um is given with escape_reads 0, which serves "
                "none of it"
            )
        if escape_um is None and escape_reads >= 1:
            raise ValueError(
                f"move_z_on_turn: escape_reads is {escape_reads} but escape_um is "
                f"missing"
            )
        self._turn_z[label] = (float(delta_um), escape_um, escape_reads)

    def set_offset_on_turn(
        self, label: str, offset: float, *, device: str | None = None
    ) -> None:
        """Make a turn to the position ``label`` set the autofocus offset to ``offset``.

        Session 3 read ``PFSOffset`` 9370 after the turn to the 10x and 17794
        after the turn to the 40x, where it had read 0, with PFS off and smc
        writing nothing across the turn; the turn to the 4x left 0 (#405 F3,
        #407). A turn of **any** ``State`` device to the position named
        ``label`` that moves it (a turn to the position it is at changes
        nothing) sets the offset, held as the device holds it
        (``hold_whole_units`` applies), **on the store** and not logged: the
        stand's own doing is no call of the layer, and ``log`` stays what the
        layer sent. ``device`` is the label of the loaded ``Stage`` that is the
        offset device (the Ti2-E's ``PFSOffset``); ``None`` is the AutoFocus
        slot's own offset (the demo's). It acts whether or not the Focus slot
        is filled. Several labels may be registered, each with its offset;
        registering a label again replaces the first registration whole.

        Raises:
            ValueError: ``label`` is the label of no position of a loaded
                ``State`` device, ``device`` is no loaded ``Stage``, or
                ``device`` is ``None`` with no device in the AutoFocus slot: a
                misspelt label would otherwise build a stand that never
                restores an offset, and a test that passes (FM-119).
        """
        if not any(
            d.type == DeviceType.State and label in d.state_labels
            for d in self._devices.values()
        ):
            raise ValueError(
                f"set_offset_on_turn: {label!r} is no position label of a loaded "
                f"State device"
            )
        if device is not None:
            found = self._devices.get(device)
            if found is None or found.type != DeviceType.Stage:
                raise ValueError(
                    f"set_offset_on_turn: {device!r} is no loaded Stage device"
                )
        elif not self._slots["autofocus"]:
            raise ValueError("set_offset_on_turn: no device is in the AutoFocus slot")
        self._turn_offset[label] = (float(offset), device)

    def make_pixel_size_follow(self, device: str, sizes: Mapping[str, float]) -> None:
        """Make ``getPixelSizeUm`` read the size of the position the ``device`` turret is at.

        The demo's camera reads 0.25 µm per pixel at the 40x, 1.0 at the 10x, 0.5
        at the 20x and 0.0 (no calibration) at the three other positions of its
        turret (measured 2026-12-21, #1070), while ``demo_like()`` reads one
        number, 1.0, at all six: a 40x frame rendered over the fake was the 10x's
        field at the 10x's scale, and a blur that depends on the scale did the
        same to both. After this call ``getPixelSizeUm()`` reads
        ``sizes[<the state label of device>]``, and 0.0 for a label that is not
        listed, as MMCore does with no pixel-size configuration for the position:
        the layer then falls back on the profile's ``[camera] pixel_size_um``, or
        reports it unknown, never guesses. The single ``pixel_size_um`` stays for
        a core that was not given a table (every test that reads its 1.0) and is
        not read by one that was. The label is read from the store without
        spending a stale read (``make_reads_stale``): MMCore reads its own cache
        of the resolution, not the turret. A second call replaces the table.

        Raises:
            ValueError: ``device`` is no loaded ``State`` device, a label of
                ``sizes`` is no position of it, or a size is not a finite number
                of at least 0 (a boolean included): a misspelt label would
                otherwise build a stand that reads 0.0 where the test thinks it
                reads a scale (FM-119).
        """
        found = self._devices.get(device)
        if found is None or found.type != DeviceType.State:
            raise ValueError(
                f"make_pixel_size_follow: {device!r} is no loaded State device"
            )
        table: dict[str, float] = {}
        for label, size in sizes.items():
            if label not in found.state_labels:
                raise ValueError(
                    f"make_pixel_size_follow: {label!r} is no position label of "
                    f"{device!r}"
                )
            if (
                isinstance(size, bool)
                or not isinstance(size, (int, float))
                or not math.isfinite(size)
                or size < 0.0
            ):
                raise ValueError(
                    f"make_pixel_size_follow: the size for {label!r} must be a finite "
                    f"number of at least 0, got {size!r}"
                )
            table[label] = float(size)
        self._pixel_size_by_state = (device, table)

    def make_autofocus_follow_a_law(
        self, intercept_um: float, um_per_unit: float, *, shift_um: float = 0.0
    ) -> None:
        """Make a locked autofocus drive Z to ``intercept + shift + um_per_unit * offset``.

        The Ti2-E's PFS drives Z to the plane its offset names, by a law that is
        linear in the offset per objective, and whose constant moved by -66 to +57
        µm between four plates of the same objective (#1047): the layer keeps one
        constant per objective, so it is right for the plate it was learned on and
        about 60 µm out on another. The demo's autofocus holds Z where it is, so
        nothing could show that. This sets ``autofocus_target_um`` to read the
        AutoFocus slot's offset **live**, at each locked read, so that an offset
        the layer sets moves where the lock drives Z, as the stand's does;
        ``shift_um`` is the plate's. Everything else about the drive is
        ``autofocus_target_um``'s: it is set on the store, never trips the Nikon
        quirk, and starts after ``autofocus_drive_after_reads`` locked reads.
        The closure holds this core, a reference cycle by construction that the
        fake lives with (FM-92 is about the facade). A second call replaces the
        first; a test that set ``autofocus_target_um`` itself is replaced too.

        Raises:
            ValueError: A number is not finite (a boolean is refused), the slope
                is 0 (a law that ignores the offset is no law), or no device is
                in the AutoFocus slot: nothing would read it (FM-119).
        """
        for name, value in (
            ("intercept_um", intercept_um),
            ("um_per_unit", um_per_unit),
            ("shift_um", shift_um),
        ):
            if isinstance(value, bool) or not math.isfinite(value):
                raise ValueError(
                    f"make_autofocus_follow_a_law: {name} must be a finite number, "
                    f"got {value!r}"
                )
        if um_per_unit == 0.0:
            raise ValueError(
                "make_autofocus_follow_a_law: um_per_unit must not be 0, or the "
                "lock would ignore the offset"
            )
        label = self._slots["autofocus"]
        if not label:
            raise ValueError(
                "make_autofocus_follow_a_law: no device is in the AutoFocus slot"
            )
        constant_um = float(intercept_um) + float(shift_um)
        slope = float(um_per_unit)
        self.autofocus_target_um = lambda: (
            constant_um + slope * self._af_offset.get(label, 0.0)
        )

    def refuse_locks(self, times: int) -> None:
        """Make the next ``times`` switch-ons of the autofocus from off never read locked.

        Session 10 meets a lock that never came, with no reference in range, and
        the operator went on without it (#1045, F19): the layer's engage ended
        False, or a tool took an autofocus that was not holding for one that was.
        The demo locks at once, and ``autofocus_lockable`` refuses every switch-on,
        which a walk that locks again after the refusal cannot do. Here the count
        is of switch-ons **from off**, not of calls: a switch-on that is refused
        reads enabled and not locked until it is switched off (by the layer, by
        a Z move with the Nikon quirk, or unloaded), and the next switch-on
        locks as ever once the count is spent. A call that finds the autofocus on
        counts nothing, and neither does a switch-off. It acts on the device the
        slot names at each switch-on. A new call replaces what is left of the
        count; 0 is the default and spends nothing.

        Raises:
            ValueError: ``times`` is not a whole number of at least 0 (a boolean
                is refused: ``True`` would read as 1).
        """
        if isinstance(times, bool) or not isinstance(times, int) or times < 0:
            raise ValueError(
                f"refuse_locks: times must be a whole number of at least 0, got "
                f"{times!r}"
            )
        self._locks_to_refuse = times

    def make_xy_travel(
        self,
        label: str,
        *,
        velocity_mm_s: float = 10.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Make the XY stage ``label`` take time to travel, at a ``Velocity`` as the demo's has (m1 §8 D23).

        ``demo_like()``'s XY has arrived when the call returns, so no scan over it
        is ever caught in a move: a STOP in a rehearsal, or in ``/ui-check``'s
        walk of the rough stand, lands after the scan has ended. The demo's XY
        crosses at 10 mm/s and reads the point it is at (measured 2026-12-24:
        a 30 000 µm move read 10 051 µm at 1.01 s, and ``stop()`` held it
        there). This gives the stage the same property, mm/s, writable, read at
        each set and held at least 0.1, so a caller that hurries the demo's stage
        hurries this one the same way. A second call starts over: the stage reads
        its target.

        Args:
            label: A loaded XY stage.
            velocity_mm_s: The speed until ``Velocity`` is set; the demo's 10 mm/s.
            clock: Seconds, monotonic; a test's own.

        Raises:
            RuntimeError: ``label`` names no loaded XY stage (MMCore's messages).
            ValueError: ``velocity_mm_s`` is not a finite number above 0 (a
                boolean is refused).
        """
        device = self._typed(label, DeviceType.XYStage)
        if (
            isinstance(velocity_mm_s, bool)
            or not math.isfinite(velocity_mm_s)
            or velocity_mm_s <= 0
        ):
            raise ValueError(
                f"make_xy_travel: velocity_mm_s must be a finite number above 0, got "
                f"{velocity_mm_s!r}"
            )
        speed = max(_MIN_VELOCITY_MM_S, float(velocity_mm_s))
        device.properties[_VELOCITY] = FakeProperty(f"{speed:.4f}")
        self._travel[label] = _Travel(clock)

    # --- helpers -------------------------------------------------------------

    def _xy_now(self, label: str) -> tuple[float, float]:
        """Where XY stage ``label`` reads: its target, or the point a travel is at."""
        target = self._xy[label]
        travel = self._travel.get(label)
        if travel is None:
            return target
        elapsed = travel.clock() - travel.began
        if travel.takes <= 0.0 or elapsed >= travel.takes:
            return target
        done = max(elapsed, 0.0) / travel.takes
        (x0, y0), (x1, y1) = travel.start, target
        return (x0 + (x1 - x0) * done, y0 + (y1 - y0) * done)

    def _travelling(self, label: str) -> bool:
        travel = self._travel.get(label)
        return travel is not None and travel.clock() - travel.began < travel.takes

    def _record(self, name: str, *args: object) -> None:
        self.log.append(f"{name}({', '.join(map(repr, args))})")

    def _read(self, label: str, name: str) -> str:
        """The text of a property: the one held back while ``make_reads_stale`` owes reads.

        Called by every read of the store (``getProperty`` and the dedicated
        calls). ``_device`` raises a ``failing`` entry first, so a read that
        fails is no read of the device and costs no stale read.
        """
        value = self._device(label).properties[name].value
        key = (label, name)
        held = self._held_back.get(key)
        if held is None:
            return value
        before, left = held
        if left > 1:
            self._held_back[key] = (before, left - 1)
        else:
            del self._held_back[key]
        return before

    def _store(self, device: FakeDevice, name: str, text: str) -> None:
        """Write a property of the store; every write goes through here (``_wrote``)."""
        prop = device.properties[name]
        before, prop.value = prop.value, text
        self._wrote(device.label, name, before)

    def _wrote(self, label: str, name: str, before: str) -> None:
        """A property was written: restart its stale count if it changed, end it if not."""
        key = (label, name)
        reads = self._stale_reads.get(key)
        if reads is None:
            return
        if self._devices[label].properties[name].value == before:
            self._held_back.pop(key, None)
        else:
            self._held_back[key] = (before, reads)

    def _turned(self, position_label: str) -> None:
        """A State device changed position: what ``move_z_on_turn`` and ``set_offset_on_turn`` registered for the label.

        The two are independent: the offset is set whether or not a focus device
        is in its slot, and Z moves whether or not an offset is registered.
        """
        turn = self._turn_z.get(position_label)
        focus = self._slots["focus"]
        if turn is not None and focus in self._z:
            delta_um, escape_um, escape_reads = turn
            self._z[focus] += delta_um
            self._escape_um, self._escape_left = escape_um, escape_reads
        stands = self._turn_offset.get(position_label)
        if stands is None:
            return
        offset, device = stands
        if device is not None:
            self._z[device] = self._held(device, offset)
            return
        autofocus = self._slots["autofocus"]
        if autofocus in self._af_offset:
            self._af_offset[autofocus] = self._held(autofocus, offset)

    def _held(self, label: str, value: float) -> float:
        """What device ``label`` stores of ``value``: whole units if it holds them."""
        if label in self._whole_units and math.isfinite(value):
            return float(math.trunc(value))
        return value

    def _device(self, label: str) -> FakeDevice:
        """The device ``label`` names, after raising its ``failing`` entry, if any."""
        if label in self.failing:
            raise self.failing[label]
        if label == _CORE_LABEL:
            return self._core_device
        try:
            return self._devices[label]
        except KeyError:
            raise RuntimeError(f'No device with label "{label}"') from None

    def _typed(self, label: str, kind: DeviceType) -> FakeDevice:
        device = self._device(label)
        if device.type != kind:
            raise RuntimeError(
                f'Device "{label}" is of the wrong type for the requested operation'
            )
        return device

    def _property(self, label: str, name: str) -> FakeProperty:
        """A property for the calls whose unknown-property error is the device's (measured)."""
        found = self._device(label).properties.get(name)
        if found is None:
            raise RuntimeError(
                f'Error in device "{label}": Invalid property name encountered: '
                f"{name} (2)"
            )
        return found

    def _camera(self) -> FakeDevice | None:
        """The current camera, after raising its ``failing`` entry; ``None`` if the slot is empty."""
        label = self._slots["camera"]
        return self._device(label) if label else None

    def _fits(self, slot: str, label: str) -> bool:
        device = self._devices.get(label)
        return device is not None and device.type == _SLOTS[slot][1]

    def _set_slot(self, slot: str, label: str) -> None:
        if label and not self._fits(slot, label):
            # pymmcore-plus's message for a label of the wrong type or none.
            raise ValueError(
                f'Cannot set Core property {_SLOTS[slot][0]} to invalid value "{label}"'
            )
        self._slots[slot] = label

    def _slot_label(self, slot: str, label: str | None) -> str:
        return self._slots[slot] if label is None else label

    # --- inventory -----------------------------------------------------------

    def getLoadedDevices(self) -> tuple[str, ...]:
        return (*self._devices, _CORE_LABEL)

    def getDeviceType(self, label: str) -> DeviceType:
        return self._device(label).type

    def getDeviceLibrary(self, label: str) -> str:
        return self._device(label).library

    def getDeviceName(self, label: str) -> str:
        return self._device(label).name

    def getDeviceDescription(self, label: str) -> str:
        return self._device(label).description

    # --- the core slots ------------------------------------------------------

    def getCameraDevice(self) -> str:
        return self._slots["camera"]

    def setCameraDevice(self, label: str) -> None:
        self._record("setCameraDevice", label)
        self._set_slot("camera", label)

    def getXYStageDevice(self) -> str:
        return self._slots["xy_stage"]

    def setXYStageDevice(self, label: str) -> None:
        self._record("setXYStageDevice", label)
        self._set_slot("xy_stage", label)

    def getFocusDevice(self) -> str:
        return self._slots["focus"]

    def setFocusDevice(self, label: str) -> None:
        self._record("setFocusDevice", label)
        self._set_slot("focus", label)

    def getAutoFocusDevice(self) -> str:
        return self._slots["autofocus"]

    def setAutoFocusDevice(self, label: str) -> None:
        self._record("setAutoFocusDevice", label)
        self._set_slot("autofocus", label)

    def getShutterDevice(self) -> str:
        return self._slots["shutter"]

    def setShutterDevice(self, label: str) -> None:
        self._record("setShutterDevice", label)
        self._set_slot("shutter", label)

    def getTimeoutMs(self) -> int:
        return self._timeout_ms

    def setTimeoutMs(self, timeout_ms: int) -> None:
        self._record("setTimeoutMs", timeout_ms)
        self._timeout_ms = int(timeout_ms)

    # --- stages --------------------------------------------------------------

    def getXPosition(self, label: str | None = None) -> float:
        return self.getXYPosition(label)[0]

    def getYPosition(self, label: str | None = None) -> float:
        return self.getXYPosition(label)[1]

    def getXYPosition(self, label: str | None = None) -> list[float]:
        """``[x, y]`` of ``label``, or of the XY slot's device when omitted, as MMCore."""
        label = self._slot_label("xy_stage", label)
        self._typed(label, DeviceType.XYStage)
        return list(self._xy_now(label))

    def setXYPosition(self, label: str, x_um: float, y_um: float) -> None:
        self._record("setXYPosition", label, x_um, y_um)
        self._typed(label, DeviceType.XYStage)
        target = (float(x_um), float(y_um))
        travel = self._travel.get(label)
        if travel is not None:
            # From where it reads now, so read before the target is replaced; the
            # speed is the one the property holds at this set.
            travel.start = self._xy_now(label)
            travel.began = travel.clock()
            held = self._devices[label].properties[_VELOCITY].value
            takes = math.dist(travel.start, target) / (_held_velocity(held) * 1000.0)
            travel.takes = takes if math.isfinite(takes) else 0.0
        self._xy[label] = target

    def getPosition(self, label: str | None = None) -> float:
        """The position of ``label``, or of the focus slot's device when omitted."""
        label = self._slot_label("focus", label)
        self._typed(label, DeviceType.Stage)
        escape = self._escape_um
        if (
            label == self._slots["focus"]
            and self._escape_left > 0
            and escape is not None
        ):
            self._escape_left -= 1
            return escape
        held = self._held_position.get(label)
        if held is not None:
            before, left = held
            if left > 1:
                self._held_position[label] = (before, left - 1)
            else:
                del self._held_position[label]
            return before
        if label in self._off_owed:
            offset_um, owed = self._off_owed[label]
            if owed is not None:
                if owed > 1:
                    self._off_owed[label] = (offset_um, owed - 1)
                else:
                    del self._off_owed[label]
            return self._z[label] + offset_um
        return self._z[label]

    def setPosition(self, label: str, z_um: float) -> None:
        """Move a stage at once; on the focus device, the Nikon quirk may apply (FM-12)."""
        self._record("setPosition", label, z_um)
        self._typed(label, DeviceType.Stage)
        before = self._z[label]
        self._z[label] = self._held(label, float(z_um))
        reads = self._stale_positions.get(label)
        if reads is not None:
            # Counted at every set, one that changes nothing included.
            owes = _owes(self._stale_every, label)
            if owes and self._z[label] != before:
                self._held_position[label] = (before, reads)
            else:
                self._held_position.pop(label, None)
        # Each set restarts the count: what an earlier set still owed is gone.
        self._off_owed.pop(label, None)
        landing = self._landings_off.get(label)
        if landing is not None and _owes(self._landings_every, label):
            offset_um, owed_reads, sets_left = landing
            self._off_owed[label] = (offset_um, owed_reads)
            if sets_left is not None:
                if sets_left > 1:
                    self._landings_off[label] = (offset_um, owed_reads, sets_left - 1)
                else:
                    del self._landings_off[label]
        autofocus = self._slots["autofocus"]
        if (
            self.quirk_z_move_disables_autofocus
            and label == self._slots["focus"]
            and autofocus
        ):
            self._continuous[autofocus] = False
            self._refused_on.discard(autofocus)

    def deviceBusy(self, label: str) -> bool:
        """Busy while the label is in ``busy_devices``, or an XY that travels has not arrived."""
        self._device(label)
        return label in self.busy_devices or self._travelling(label)

    def stop(self, label: str) -> None:
        """Accepted for a stage; ``busy_devices`` is left alone, so a stuck device stays stuck.

        An XY that travels (``make_xy_travel``) holds where it reads. A label in
        ``stop_refused`` raises the Ti2-E's refusal instead, measured in session
        1 for its XY stage, Z drive and PFS offset (#208), and the move goes on.
        """
        self._record("stop", label)
        device = self._device(label)
        if label in self.stop_refused:
            raise RuntimeError(
                f'Error in device "{label}": Unsupported device command (11)'
            )
        if device.type not in (DeviceType.Stage, DeviceType.XYStage):
            raise RuntimeError(f'Cannot stop "{label}": not a stage')
        travel = self._travel.get(label)
        if travel is not None:
            self._xy[label] = self._xy_now(label)
            travel.takes = 0.0

    # --- camera --------------------------------------------------------------

    def snapImage(self) -> None:
        """Take a frame from ``frame_source`` at the slot devices' positions, or zeros."""
        self._record("snapImage")
        if self._camera() is None:
            raise RuntimeError(_NO_CAMERA)
        if self.frame_source is None:
            self._image = np.zeros(self.image_shape, dtype=_dtype(self.bit_depth))
            return
        xy_label, z_label = self._slots["xy_stage"], self._slots["focus"]
        x_um, y_um = self._xy_now(xy_label) if xy_label else (0.0, 0.0)
        z_um = self._z[z_label] if z_label else 0.0
        self._image = self.frame_source(x_um, y_um, z_um)

    def getImage(self) -> np.ndarray:
        """The last snapped frame; before any snap, MMCore's error (measured)."""
        self._camera()
        if self._image is None:
            raise RuntimeError("Issue snapImage before getImage.")
        return self._image

    def getExposure(self) -> float:
        """The camera's ``Exposure`` property; 0.0 with no camera (measured)."""
        camera = self._camera()
        if camera is None:
            return 0.0
        return float(self._read(camera.label, "Exposure"))

    def setExposure(self, exposure_ms: float) -> None:
        """Write the camera's ``Exposure`` property as the demo formats it.

        With no camera it raises like ``snapImage`` (assumed).
        """
        self._record("setExposure", exposure_ms)
        camera = self._camera()
        if camera is None:
            raise RuntimeError(_NO_CAMERA)
        self._store(camera, "Exposure", f"{float(exposure_ms):.4f}")

    def getImageHeight(self) -> int:
        return self.image_shape[0] if self._camera() is not None else 0

    def getImageWidth(self) -> int:
        return self.image_shape[1] if self._camera() is not None else 0

    def getImageBitDepth(self) -> int:
        return self.bit_depth if self._camera() is not None else 0

    def getPixelSizeUm(self) -> float:
        """``pixel_size_um`` as set, or the turret's own size once ``make_pixel_size_follow`` is called.

        0.0 is MMCore's "no calibration", which the follower reads for a turret
        position it was given no size for.
        """
        self._camera()
        following = self._pixel_size_by_state
        if following is None:
            return self.pixel_size_um
        device, sizes = following
        found = self._devices.get(device)
        if found is None:
            return 0.0
        return sizes.get(found.properties["Label"].value, 0.0)

    def getMagnificationFactor(self) -> float:
        """The product of ``magnification`` over the ``Magnifier`` devices; 1.0 with none.

        MMCore multiplies every ``Magnifier`` device (two optovars at 1.6x
        read 2.56, measured 2026-10-20). A device that fails raises its
        ``failing`` entry, as a real one would when asked.
        """
        factor = 1.0
        for device in self._devices.values():
            if device.type == DeviceType.Magnifier:
                self._device(device.label)
                factor *= self.magnification.get(device.label, 1.0)
        return factor

    # --- shutters ------------------------------------------------------------

    def getShutterOpen(self, label: str | None = None) -> bool:
        """Whether ``label``, or the shutter slot's device when omitted, is open."""
        label = self._slot_label("shutter", label)
        self._typed(label, DeviceType.Shutter)
        return self._open[label]

    def setShutterOpen(self, label: str, open_: bool) -> None:
        self._record("setShutterOpen", label, open_)
        self._typed(label, DeviceType.Shutter)
        self._open[label] = bool(open_)

    def isPyDevice(self, label: str) -> bool:
        """Whether ``label`` is in ``python_devices``; ``UniMMCore`` only has this call (m4 §13.1 fact 3)."""
        return label in self.python_devices

    def getAutoShutter(self) -> bool:
        return self._auto_shutter

    def setAutoShutter(self, on: bool) -> None:
        self._record("setAutoShutter", on)
        self._auto_shutter = bool(on)

    # --- properties ----------------------------------------------------------

    def getDevicePropertyNames(self, label: str) -> tuple[str, ...]:
        """Sorted, as MMCore keeps them."""
        return tuple(sorted(self._device(label).properties))

    def hasProperty(self, label: str, name: str) -> bool:
        return name in self._device(label).properties

    def getProperty(self, label: str, name: str) -> str:
        found = self._device(label).properties.get(name)
        if found is None:
            raise RuntimeError(f'Cannot get value of property "{name}"')
        return self._read(label, name)

    def setProperty(self, label: str, name: str, value: str | float | int) -> None:
        """Set a property as MMCore does: read-only is ignored, a bad value raises.

        A value outside ``allowed`` or outside the limits raises MMCore's
        message (measured). A set on a read-only property raises nothing and
        changes nothing (measured): only the backend refuses it.
        """
        self._record("setProperty", label, name, value)
        self._set_property(label, name, value)

    def _set_property(self, label: str, name: str, value: str | float | int) -> None:
        """``setProperty`` without the log line: ``setConfig`` applies its settings so."""
        device = self._device(label)
        prop = self._property(label, name)
        if prop.read_only:
            return
        text = str(value)
        # Raised where it is built, never held in a local: the exception's
        # traceback reaches this frame, a cycle through the core (#148, FM-92).
        if (prop.allowed and text not in prop.allowed) or _outside(prop, text):
            raise _refused(name, text)
        try:
            if device.type == DeviceType.State and name == "State":
                self._set_position(device, int(float(text)))
            elif device.type == DeviceType.State and name == "Label":
                self._set_position(device, device.state_labels.index(text))
            elif device.type == DeviceType.Camera and name == "Exposure":
                self._store(device, name, f"{float(text):.4f}")
            elif name == _VELOCITY and device.label in self._travel:
                self._store(device, name, f"{_held_velocity(text):.4f}")
            else:
                self._store(device, name, text)
        except ValueError:
            # Not a number, or not one of the device's labels.
            raise _refused(name, text) from None

    def isPropertyReadOnly(self, label: str, name: str) -> bool:
        return self._property(label, name).read_only

    def hasPropertyLimits(self, label: str, name: str) -> bool:
        prop = self._property(label, name)
        return prop.lower is not None and prop.upper is not None

    def getPropertyLowerLimit(self, label: str, name: str) -> float:
        """The lower limit; 0.0 for a property without limits (measured)."""
        lower = self._property(label, name).lower
        return 0.0 if lower is None else lower

    def getPropertyUpperLimit(self, label: str, name: str) -> float:
        """The upper limit; 0.0 for a property without limits (assumed, as the lower)."""
        upper = self._property(label, name).upper
        return 0.0 if upper is None else upper

    def getAllowedPropertyValues(self, label: str, name: str) -> tuple[str, ...]:
        """The allowed values; ``()`` for an unknown property, which does not raise (measured)."""
        found = self._device(label).properties.get(name)
        return () if found is None else found.allowed

    # --- State devices -------------------------------------------------------

    def getState(self, label: str) -> int:
        self._typed(label, DeviceType.State)
        return int(self._read(label, "State"))

    def setState(self, label: str, position: int) -> None:
        self._record("setState", label, position)
        self._set_position(self._typed(label, DeviceType.State), int(position))

    def getStateLabel(self, label: str) -> str:
        self._typed(label, DeviceType.State)
        return self._read(label, "Label")

    def getStateLabels(self, label: str) -> tuple[str, ...]:
        return self._typed(label, DeviceType.State).state_labels

    def setStateLabel(self, label: str, text: str) -> None:
        """Move a State device to the position named ``text``; an unknown one raises (measured)."""
        self._record("setStateLabel", label, text)
        device = self._typed(label, DeviceType.State)
        if text not in device.state_labels:
            raise RuntimeError(
                f'Error in device "{label}": Label not defined (10).  Available '
                f"Labels: {device.state_labels!r}"
            )
        self._set_position(device, device.state_labels.index(text))

    def _set_position(self, device: FakeDevice, position: int) -> None:
        """Move a State device: ``State`` and ``Label`` change together (one store)."""
        if not 0 <= position < len(device.state_labels):
            # The demo's message for a position out of range (measured).
            raise RuntimeError(
                f'Error in device "{device.label}": (Error message unavailable) (103)'
            )
        moved = device.properties["State"].value != str(position)
        self._store(device, "State", str(position))
        self._store(device, "Label", device.state_labels[position])
        if moved:
            self._turned(device.state_labels[position])

    # --- continuous focus ----------------------------------------------------

    def _autofocus(self) -> str:
        """The AutoFocus slot's device, after raising its ``failing`` entry; ``""`` if empty."""
        label = self._slots["autofocus"]
        if label:
            self._device(label)
        return label

    def enableContinuousFocus(self, enable: bool) -> None:
        """Switch the slot's autofocus; with the slot empty, only switching on raises (measured)."""
        self._record("enableContinuousFocus", enable)
        label = self._autofocus()
        if not label:
            if enable:
                raise RuntimeError(_NO_AUTOFOCUS)
            return
        if enable and not self._continuous[label]:
            self._locked_reads = 0
            if self._locks_to_refuse > 0:
                # A switch-on from off, and the one the test said does not come.
                self._locks_to_refuse -= 1
                self._refused_on.add(label)
        self._continuous[label] = bool(enable)
        if not enable:
            self._refused_on.discard(label)

    def isContinuousFocusEnabled(self) -> bool:
        """The slot's device; ``False`` with the slot empty (measured)."""
        label = self._autofocus()
        return bool(label) and self._continuous[label]

    def isContinuousFocusLocked(self) -> bool:
        """Locked whenever enabled, unless ``autofocus_lockable`` is ``False``.

        As on the demo, a lock comes at once; a real one takes time (assumed).
        With ``autofocus_target_um``, a locked read past the first
        ``autofocus_drive_after_reads`` drives the focus device to the target.
        A switch-on that ``refuse_locks`` refused reads enabled and never locked
        until the autofocus is switched off, and drives nothing.
        """
        locked = (
            self.isContinuousFocusEnabled()
            and self.autofocus_lockable
            and self._slots["autofocus"] not in self._refused_on
        )
        if locked:
            self._locked_reads += 1
            target = self.autofocus_target_um
            focus = self._slots["focus"]
            if (
                target is not None
                and focus
                and self._locked_reads > self.autofocus_drive_after_reads
            ):
                # The store, not setPosition: the quirk would switch it off.
                self._z[focus] = float(target())
        return locked

    def getAutoFocusOffset(self) -> float:
        """The slot's device's offset; with the slot empty, MMCore's error (measured)."""
        label = self._autofocus()
        if not label:
            raise RuntimeError(_NO_AUTOFOCUS_OFFSET)
        return self._af_offset[label]

    def setAutoFocusOffset(self, offset: float) -> None:
        """Store the slot's device's offset; it moves nothing, as on the demo (measured)."""
        self._record("setAutoFocusOffset", offset)
        label = self._autofocus()
        if not label:
            raise RuntimeError(_NO_AUTOFOCUS_OFFSET)
        self._af_offset[label] = self._held(label, float(offset))

    # --- config groups -------------------------------------------------------

    def getAvailableConfigGroups(self) -> tuple[str, ...]:
        return tuple(sorted(self.config_groups))

    def getAvailableConfigs(self, group: str) -> tuple[str, ...]:
        """The group's presets, sorted; ``()`` for a group that does not exist (measured)."""
        return tuple(sorted(self.config_groups.get(group, {})))

    def getConfigData(self, group: str, name: str) -> tuple[tuple[str, str, str], ...]:
        """The preset's ``(device, property, value)`` settings, in the order applied."""
        settings = self.config_groups.get(group, {}).get(name)
        if settings is None:
            raise ValueError(
                f'Configuration group "{group}" or its preset "{name}" does not exist'
            )
        return tuple(settings)

    def defineConfig(
        self,
        group: str,
        name: str | None = None,
        device: str | None = None,
        prop: str | None = None,
        value: str | float | None = None,
    ) -> None:
        """Merge one setting into a preset, creating the group and the preset (measured).

        A setting of the same device and property is changed where it is, any
        other is appended, and nothing checks that the device is loaded.
        """
        self._record("defineConfig", group, name, device, prop, value)
        presets = self.config_groups.setdefault(group, {})
        if name is None:
            return
        settings = presets.setdefault(name, [])
        if device is None or prop is None:
            return
        text = "" if value is None else str(value)
        for index, (dev, name_, _) in enumerate(settings):
            if (dev, name_) == (device, prop):
                settings[index] = (device, prop, text)
                return
        settings.append((device, prop, text))

    def deleteConfig(self, group: str, name: str) -> None:
        """Remove one preset; the group stays even once it is empty (measured).

        A missing preset raises the message of a missing group, which does
        not name the preset (measured).
        """
        self._record("deleteConfig", group, name)
        presets = self.config_groups.get(group)
        if presets is None or name not in presets:
            raise ValueError(f'Configuration group "{group}" does not exist')
        del presets[name]

    def setConfig(self, group: str, name: str) -> None:
        """Apply a preset's settings in order; a device that is not loaded raises there."""
        self._record("setConfig", group, name)
        settings = self.config_groups.get(group, {}).get(name)
        if settings is None:
            raise ValueError(
                f'Preset "{name}" of configuration group "{group}" does not exist'
            )
        # UniMMCore applies the C++ part of a preset first and the Python
        # devices' part after it (m4 §13.1 fact 2); with no Python device
        # that is the preset's own order.
        cpp = [s for s in settings if s[0] not in self.python_devices]
        python = [s for s in settings if s[0] in self.python_devices]
        for device, prop, value in [*cpp, *python]:
            if device == _CORE_LABEL:
                if prop == "Shutter" and value in self.python_devices:
                    # The refusal also keeps the Python part from being applied.
                    raise ValueError(
                        f'Cannot set Core property Shutter to invalid value "{value}"'
                    )
                self._set_core_property(prop, value)
            else:
                self._set_property(device, prop, value)

    def _set_core_property(self, prop: str, value: str) -> None:
        """A ``Core,<prop>`` setting: a slot, the auto-shutter or the channel group."""
        slots = {core_name: slot for slot, (core_name, _) in _SLOTS.items()}
        if prop in slots:
            self._set_slot(slots[prop], value)
        elif prop == "AutoShutter":
            self._auto_shutter = value not in ("0", "")
        elif prop == "ChannelGroup":
            self._set_channel_group(value)
        else:
            raise RuntimeError(
                f'Error in device "{_CORE_LABEL}": Invalid property name '
                f"encountered: {prop} (2)"
            )

    def getChannelGroup(self) -> str:
        return self._channel_group

    def setChannelGroup(self, group: str) -> None:
        self._record("setChannelGroup", group)
        self._set_channel_group(group)

    def _set_channel_group(self, group: str) -> None:
        if group and group not in self.config_groups:
            raise ValueError(
                f'Cannot set Core property ChannelGroup to invalid value "{group}"'
            )
        self._channel_group = group

    # --- unloading -----------------------------------------------------------

    def unloadDevice(self, label: str) -> None:
        """Remove one device and clear the slots that named it (measured on the demo)."""
        self._record("unloadDevice", label)
        self._device(label)
        self._forget(label)

    def unloadAllDevices(self) -> None:
        """Remove every device; calling it twice is harmless (measured)."""
        self._record("unloadAllDevices")
        for label in list(self._devices):
            self._forget(label)

    def _forget(self, label: str) -> None:
        self._devices.pop(label, None)
        self._xy.pop(label, None)
        self._travel.pop(label, None)
        self._z.pop(label, None)
        self._open.pop(label, None)
        self._continuous.pop(label, None)
        self._refused_on.discard(label)
        self._af_offset.pop(label, None)
        self._whole_units.discard(label)
        self._stale_positions.pop(label, None)
        self._held_position.pop(label, None)
        self._landings_off.pop(label, None)
        self._off_owed.pop(label, None)
        self._stale_every.pop(label, None)
        self._landings_every.pop(label, None)
        for key in [k for k in self._stale_reads if k[0] == label]:
            del self._stale_reads[key]
            self._held_back.pop(key, None)
        for slot, named in self._slots.items():
            if named == label:
                self._slots[slot] = ""


def _held_velocity(text: str) -> float:
    """What the demo holds of a ``Velocity`` it is sent: at least 0.1 mm/s, and 0.1 for a text that is no number."""
    try:
        number = float(text)
    except ValueError:
        return _MIN_VELOCITY_MM_S
    return max(_MIN_VELOCITY_MM_S, number)


def _check_every(knob: str, every: int | None) -> None:
    """Refuse an ``every`` that is below 1 or a bool: ``True`` would read as 1."""
    if every is not None and (isinstance(every, bool) or every < 1):
        raise ValueError(f"{knob}: every must be at least 1 or None, got {every!r}")


def _owes(counts: dict[str, list[int]], label: str) -> bool:
    """Count one set of ``label`` and say whether it owes its misbehaviour.

    ``counts`` holds ``[every, sets seen]`` for the labels registered with
    ``every``; a label absent from it owes every set, as a knob without
    ``every`` always did. The count starts at the call that registered it, so
    the ``every``-th set after the call is the first to owe.
    """
    entry = counts.get(label)
    if entry is None:
        return True
    entry[1] += 1
    return entry[1] % entry[0] == 0


def _complete(device: FakeDevice) -> None:
    """Add the properties MMCore's dedicated calls read, when a device lacks them."""
    props = device.properties
    if device.type == DeviceType.Camera:
        props.setdefault("Exposure", FakeProperty("10.0000"))
    if device.type == DeviceType.State:
        labels = device.state_labels
        props.setdefault("State", FakeProperty("0"))
        props.setdefault(
            "Label", FakeProperty(labels[0] if labels else "", allowed=labels)
        )


def _dtype(bit_depth: int) -> type[np.unsignedinteger]:
    """The narrowest unsigned type that holds ``bit_depth`` bits, as MMCore returns."""
    if bit_depth <= 8:
        return np.uint8
    if bit_depth <= 16:
        return np.uint16
    return np.uint32


def _refused(name: str, text: str) -> RuntimeError:
    """MMCore's error for a value a property does not take (measured)."""
    return RuntimeError(f'Cannot set property "{name}" to "{text}"')


def _outside(prop: FakeProperty, text: str) -> bool:
    """Whether a numeric ``text`` lies outside the property's limits."""
    if prop.lower is None or prop.upper is None:
        return False
    try:
        number = float(text)
    except ValueError:
        return False
    return not prop.lower <= number <= prop.upper


def _numbered(start: int, stop: int) -> tuple[str, ...]:
    """The demo's placeholder labels ``State-<n>`` for positions without a name."""
    return tuple(f"State-{n}" for n in range(start, stop))


def _demo(
    label: str,
    kind: DeviceType,
    name: str,
    description: str,
    driver: str,
    *,
    library: str = "DemoCamera",
    extra: dict[str, FakeProperty] | None = None,
    labels: tuple[str, ...] = (),
    position: int = 0,
) -> FakeDevice:
    """A demo device: its read-only ``Name`` and ``Description``, then ``extra``.

    ``driver`` is the ``Description`` property, which the demo words
    differently from the device description.
    """
    properties = {
        "Name": FakeProperty(name, read_only=True),
        "Description": FakeProperty(driver, read_only=True),
        **(extra or {}),
    }
    if kind == DeviceType.State:
        properties["State"] = FakeProperty(str(position))
        properties["Label"] = FakeProperty(labels[position], allowed=labels)
    return FakeDevice(label, kind, library, name, description, properties, labels)


def _demo_config_groups() -> dict[str, dict[str, Settings]]:
    """The demo configuration's six groups, as ``getConfigData`` read them (2026-10-19)."""

    def channel(dichroic: str, emission: str, excitation: str) -> Settings:
        return [
            ("Dichroic", "Label", dichroic),
            ("Emission", "Label", emission),
            ("Excitation", "Label", excitation),
            (_CORE_LABEL, "Shutter", "White Light Shutter"),
        ]

    def multiband(led: str) -> Settings:
        return [
            ("Dichroic", "Label", "89402bs"),
            ("Emission", "Label", "89402m"),
            ("Excitation", "Label", "Empty"),
            ("LED", "Label", led),
            (_CORE_LABEL, "Shutter", "LED Shutter"),
        ]

    def camera(binning: str, bit_depth: str) -> Settings:
        return [("Camera", "Binning", binning), ("Camera", "BitDepth", bit_depth)]

    return {
        "Camera": {
            "HighRes": camera("1", "12"),
            "LowRes": camera("4", "8"),
            "MedRes": camera("2", "10"),
        },
        "Channel": {
            "Cy5": channel("400DCLP", "Chroma-HQ700", "Chroma-HQ570"),
            "DAPI": channel("400DCLP", "Chroma-HQ620", "Chroma-D360"),
            "FITC": channel("Q505LP", "Chroma-HQ535", "Chroma-HQ480"),
            "Rhodamine": channel("Q585LP", "Chroma-HQ700", "Chroma-HQ570"),
        },
        "Channel-Multiband": {
            "Cy5": multiband("635nm"),
            "DAPI": multiband("385nm"),
            "FITC": multiband("470nm"),
            "Rhodamine": multiband("550nm"),
        },
        "LightPath": {
            "Camera-left": [("Path", "State", "1")],
            "Camera-right": [("Path", "State", "2")],
            "Eyepiece": [("Path", "State", "0")],
        },
        "Objective": {
            "10X": [("Objective", "State", "1")],
            "20X": [("Objective", "State", "3")],
            "40X": [("Objective", "State", "0")],
        },
        "System": {
            "Startup": [
                ("Camera", "BitDepth", "16"),
                ("Camera", "ScanMode", "1"),
                ("Objective", "Label", "Nikon 10X S Fluor"),
                ("Camera", "Binning", "1"),
                ("LED Shutter", "State Device", "LED"),
                (_CORE_LABEL, "ChannelGroup", "Channel"),
            ]
        },
    }


def _demo_wheel(label: str, labels: tuple[str, ...]) -> FakeDevice:
    return _demo(
        label,
        DeviceType.State,
        "DWheel",
        "Demo filter wheel",
        "Demo filter wheel driver",
        labels=labels,
    )
