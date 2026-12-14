"""The demo stand whose camera serves a recorded run's or survey's frames (m1 §8, "The replay stand", #741, and "A survey as a source of frames", #865).

The demo-sample stand images a synthetic plate. A **replay stand** is the demo stand
whose camera serves the frames of recorded runs, at the stage positions they were taken
at, so that the page, ``scan``, ``cells``, a selection algorithm or a future
acquisition loop runs on real frames with no microscope. A profile with a ``[replay]``
table (``profiles/replay-2026-12-01.toml``) is that stand: ``Microscope.from_core``
loads the set, labels the turret, builds the facade and calls ``install_replay``, so
``smc ui plate -p replay-<set>``, ``smc run <tool> -p ...`` and a notebook all get the
same stand, and nothing else knows which stand it is on (the run document records the
profile's name on every stage, and ``smc doctor`` says what the frames are).

This module is imported **inside** ``from_core``, for a profile that has the table,
and never by a plugin: a real stand never loads it.

What it is not: the frames are recorded, not imaged. A position between two recorded
frames is cut from them in whole pixels and refused where any pixel was not recorded
(a replay is a map of what was recorded, not a plate); Z only blurs, by the synthetic
sample's rule and labelled *assumed*; the exposure, the binning, the light, the
condenser, the autofocus and the time do not change the frames. ``replay_lines`` says
so to the operator.
"""

from __future__ import annotations

import functools
import logging
import math
import statistics
import weakref
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np
import numpy.typing as npt

from smc.data import DatasetError, load_scan
from smc.hardware.capabilities import Camera, ObjectiveTurret, XYStage, ZStage
from smc.hardware.errors import HardwareError, ProfileError
from smc.hardware.profile import Profile
from smc.plugins.geometry import Matrix2, pixel_of_stage
from smc.testing.fakes import FakeCore
from smc.testing.replay_survey import load_survey
from smc.testing.sample_stand import require_demo_camera
from smc.testing.synthetic import MAX_BLUR_PX, gaussian_blur

if TYPE_CHECKING:
    from pymmcore_plus import CMMCorePlus

    from smc.hardware.microscope import Microscope

__all__ = [
    "ReplayCamera",
    "ReplayFrame",
    "ReplayGap",
    "ReplayObjective",
    "ReplaySet",
    "ReplaySurvey",
    "compose",
    "install_replay",
    "label_turret",
    "load_replay_set",
    "replay_lines",
    "survey_matrix",
]

log = logging.getLogger("smc.testing.replay_stand")

#: The device ``label_turret`` relabels, and the library it must come from.
_TURRET_LABEL = "Objective"
_DEMO_LIBRARY = "DemoCamera"
#: Two scans of one objective are one camera when each entry of their matrices
#: differs by at most this share of the largest entry (m1 §8, "The set").
_MATRIX_AGREEMENT = 1e-3
#: A profile's pixel size for a recorded objective agrees with the recording's
#: when it is within this share of it: the turret's and the camera's must not disagree.
_PIXEL_SIZE_AGREEMENT = 1e-3
#: The blur is sigma = excess / this, in pixels: the synthetic sample's rule
#: (``blur_px = |z| / 10``), applied to the Z beyond the tolerance.
_BLUR_UM_PER_PX = 10.0


class ReplayGap(Exception):  # noqa: N818 (the name is fixed by m1 §8; it reads as a refusal)
    """A frame the recording does not cover: some of its pixels were never recorded.

    ``share`` is the part of the frame's pixels that were, in ``[0, 1)``. The
    camera raises ``HardwareError`` from it, with the same message.
    """

    def __init__(self, message: str, *, share: float) -> None:
        super().__init__(message)
        self.share = share


@dataclass(frozen=True, slots=True)
class ReplayFrame:
    """One recorded frame: where the stage was, and a way to read its pixels.

    A run's frame and a survey's are the same thing here, so that ``compose`` does
    not know which it serves. ``run`` is the source as ``[replay]`` names it (a run
    document or a survey's index), never resolved (FM-50), so that a message names
    the file the operator typed. ``x_um`` and ``y_um`` are the stage's readback;
    ``z_um`` is ``None`` when it was not recorded. ``image()`` reads and checks the
    file when asked, never before, and raises ``DatasetError`` when it cannot.
    """

    run: str
    well: str
    x_um: float
    y_um: float
    z_um: float | None
    image: Callable[[], npt.NDArray[Any]]


@dataclass(frozen=True, slots=True)
class ReplayObjective:
    """The frames recorded under one objective, which are all one camera's.

    ``image_shape_px`` is ``(height, width)``; ``matrix_um_per_px`` the camera
    matrix of ``smc.plugins.geometry`` (pixels of a frame to stage µm). ``wells``
    are in the order first recorded, ``frames`` in ``[replay] runs`` order and then
    each scan's own, then the surveys' in ``surveys`` order, each in its index's.
    """

    objective: str
    pixel_size_um: float
    matrix_um_per_px: Matrix2
    image_shape_px: tuple[int, int]
    wells: tuple[str, ...]
    frames: tuple[ReplayFrame, ...]


@dataclass(frozen=True, slots=True)
class ReplaySurvey:
    """What ``replay_lines`` says of a survey: its camera is typed in the profile, not measured from its frames.

    ``index`` is as typed (FM-50). The three numbers and ``measured`` are the
    profile's ``[[replay.surveys]]``, repeated so that the doctor can say they are
    an estimate and when it was made.
    """

    index: str
    well: str
    objective: str
    frames: int
    pixel_size_um: float
    camera_rotation_deg: float
    mirrored: bool
    measured: str


@dataclass(frozen=True, slots=True)
class ReplaySet:
    """What a replay stand serves: the recorded objectives and the numbers of ``[replay]``.

    ``runs`` names every source as typed: the run documents, then the surveys'
    indexes. ``z_origin_um`` is the section's, or the median recorded Z (0.0 when
    no frame has one): the stage Z of the recording that the demo's Z calls 0.
    ``surveys`` is last and defaults to none, so that a set of runs is built as it
    always was.
    """

    runs: tuple[str, ...]
    objectives: Mapping[str, ReplayObjective]
    match_um: float
    z_origin_um: float
    z_tolerance_um: float
    surveys: tuple[ReplaySurvey, ...] = ()


#: What one source says of its camera: the source as typed, its matrix, its frame shape.
_Camera = tuple[str, Matrix2, tuple[int, int]]


def survey_matrix(pixel_size_um: float, rotation_deg: float, mirrored: bool) -> Matrix2:
    """The camera matrix of a survey's typed numbers: ``ps * R(rotation) * diag(-1 if mirrored else 1, -1)``.

    ``camera-calibration``'s convention (m3 §3.1), written once: ``fit`` reads the
    triple back from the shifts this matrix makes, so a survey's camera is what a
    calibration on the replay finds. A frame is ``(height, width)`` and a pixel
    offset ``(d_col, d_row)`` is turned into a stage offset by it (``smc.plugins.geometry``).
    """
    angle = math.radians(rotation_deg)
    cos, sin = pixel_size_um * math.cos(angle), pixel_size_um * math.sin(angle)
    flip = -1.0 if mirrored else 1.0
    return ((flip * cos, sin), (flip * sin, -cos))


def load_replay_set(profile: Profile) -> ReplaySet:
    """The set the profile's ``[replay]`` names: every scan's and survey's frames, grouped by objective.

    The run documents are read with ``smc.data.load_scan`` as they were written
    and where they lie, never copied or converted; its refusals stand (a scan not
    ``done``, stale, a dry run, an unreadable document). Only the scans' frames
    are replayed: the frames of ``plate-walls``, ``camera-calibration`` and the
    cell-focus sweeps are not. The surveys follow the runs, each read with
    ``load_survey`` and given the camera the profile types for it (``survey_matrix``);
    a survey and a run of one objective are one camera or the set is refused. No
    frame is read here, only the records (and the first file's header of a survey).

    Raises:
        ProfileError: Every refusal, naming the run or the survey as the profile
            types it: the profile has no ``[replay]``; a run cannot be loaded; a scan
            has no objective (its frames could not be told apart from another
            objective's) or no frame, or a frame at a position that is not a finite
            number (the scan's own model refuses it); a survey cannot be loaded (its
            index or its files); two sources of one objective are two cameras (a
            different frame shape or matrix); or the profile's pixel size for a
            recorded objective is not the recording's.
    """
    replay = profile.replay
    where = f"{profile.source}: " if profile.source is not None else ""
    if replay is None:
        raise ProfileError(
            f"{where}the profile has no [replay] table to load a set from"
        )
    frames: dict[str, list[ReplayFrame]] = {}
    #: Per objective, the first source's camera: what the others must agree with.
    firsts: dict[str, tuple[_Camera, float]] = {}

    def add(objective: str, camera: _Camera, pixel_size_um: float) -> None:
        if objective in firsts:
            _require_one_camera(where, objective, firsts[objective][0], camera)
        else:
            firsts[objective] = (camera, pixel_size_um)

    for typed, path in zip(replay.runs, profile.replay_runs(), strict=True):
        try:
            scan = load_scan(path)
        except (DatasetError, OSError) as exc:
            raise ProfileError(
                f"{where}[replay] runs: '{typed}' cannot be replayed: {exc}"
            ) from exc
        objective = scan.result.objective
        if objective is None:
            raise ProfileError(
                f"{where}[replay] runs: '{typed}' records no objective for its scan, "
                "so its frames could not be told apart from another objective's; "
                "run the scan again with a turret"
            )
        if not scan.result.frames:
            raise ProfileError(
                f"{where}[replay] runs: '{typed}' holds a scan with no frame (every "
                "field failed): there is nothing to replay"
            )
        add(
            objective,
            (typed, scan.matrix_um_per_px, scan.image_shape_px),
            scan.pixel_size_um,
        )
        # A position or a Z that is not a finite number never gets here: `ScanFrame`'s
        # own model refuses it when the scan loads (a frame at infinity is nearer to nothing).
        for frame in scan.result.frames:
            frames.setdefault(objective, []).append(
                ReplayFrame(
                    typed,
                    frame.well,
                    frame.x_um,
                    frame.y_um,
                    frame.z_um,
                    functools.partial(scan.image, frame),
                )
            )
    surveys: list[ReplaySurvey] = []
    for section, path in zip(replay.surveys, profile.replay_surveys(), strict=True):
        typed = section.index
        try:
            survey = load_survey(path)
        except (DatasetError, OSError) as exc:
            raise ProfileError(
                f"{where}[replay] surveys: '{typed}' cannot be replayed: {exc}"
            ) from exc
        matrix = survey_matrix(
            section.pixel_size_um, section.camera_rotation_deg, section.mirrored
        )
        add(
            survey.objective,
            (typed, matrix, survey.image_shape_px),
            section.pixel_size_um,
        )
        for recorded in survey.frames:
            frames.setdefault(survey.objective, []).append(
                ReplayFrame(
                    typed,
                    section.well,
                    recorded.x_um,
                    recorded.y_um,
                    recorded.z_um,
                    functools.partial(survey.image, recorded),
                )
            )
        surveys.append(
            ReplaySurvey(
                index=typed,
                well=section.well,
                objective=survey.objective,
                frames=len(survey.frames),
                pixel_size_um=section.pixel_size_um,
                camera_rotation_deg=section.camera_rotation_deg,
                mirrored=section.mirrored,
                measured=section.measured,
            )
        )
    objectives: dict[str, ReplayObjective] = {}
    for name, recorded_frames in frames.items():
        (_, matrix, shape), pixel_size_um = firsts[name]
        objectives[name] = ReplayObjective(
            objective=name,
            pixel_size_um=pixel_size_um,
            matrix_um_per_px=matrix,
            image_shape_px=shape,
            wells=tuple(dict.fromkeys(r.well for r in recorded_frames)),
            frames=tuple(recorded_frames),
        )
        _require_pixel_size(where, profile, objectives[name])
    zs = [
        r.z_um
        for objective in objectives.values()
        for r in objective.frames
        if r.z_um is not None
    ]
    z_origin_um = replay.z_origin_um
    if z_origin_um is None:
        z_origin_um = statistics.median(zs) if zs else 0.0
    return ReplaySet(
        runs=(*replay.runs, *(s.index for s in replay.surveys)),
        objectives=objectives,
        match_um=replay.match_um,
        z_origin_um=z_origin_um,
        z_tolerance_um=replay.z_tolerance_um,
        surveys=tuple(surveys),
    )


def _require_one_camera(
    where: str, objective: str, first: _Camera, other: _Camera
) -> None:
    """Two sources of one objective share a frame shape and a matrix, or they are two cameras.

    A run's camera is its scan's; a survey's is the profile's typed numbers: the one
    rule compares them all, and the refusal names both sources as typed.
    """
    (first_name, a, a_shape), (other_name, b, b_shape) = first, other
    entries = [v for row in a for v in row]
    allowed = _MATRIX_AGREEMENT * max(abs(v) for v in entries)
    differs = any(
        abs(u - v) > allowed
        for ra, rb in zip(a, b, strict=True)
        for u, v in zip(ra, rb, strict=True)
    )
    if a_shape != b_shape or differs:
        raise ProfileError(
            f"{where}[replay]: '{first_name}' and '{other_name}' both hold frames "
            f"of {objective!r} with different cameras (frames of {a_shape} and "
            f"{b_shape} pixels, matrices {a} and {b}): they are two sets, replay "
            "one of them"
        )


def _require_pixel_size(
    where: str, profile: Profile, objective: ReplayObjective
) -> None:
    """The profile's pixel size for a recorded objective is the recording's, or absent.

    The turret's ``pixel_size_um(label)`` reads the profile and the replay camera's
    reads the recording: two answers to one question would put every distance a
    tool computes in doubt. An absent entry is unknown (0.0), as on any stand.
    """
    entry = profile.camera.pixel_size_um.get(objective.objective)
    if entry is None:
        return
    if (
        abs(entry - objective.pixel_size_um)
        > _PIXEL_SIZE_AGREEMENT * objective.pixel_size_um
    ):
        raise ProfileError(
            f"{where}[camera] pixel_size_um for {objective.objective!r} is {entry!r} "
            f"µm, and the recording's is {objective.pixel_size_um!r} µm (a replay "
            "serves the recording's frames, so its pixel size is the recording's): "
            "write the recorded one, or remove the entry"
        )


# -- the frame at a position ---------------------------------------------------


def compose(
    objective: ReplayObjective,
    x_um: float,
    y_um: float,
    *,
    match_um: float,
    read: Callable[[ReplayFrame], npt.NDArray[Any]],
) -> tuple[npt.NDArray[Any], ReplayFrame]:
    """The frame a camera at ``(x_um, y_um)`` would give, and the nearest recorded frame.

    Pure: ``read`` gives the pixels of a recorded frame, shaped as the objective's
    ``image_shape_px``, and nothing else is touched. The frames are taken nearest
    first by the distance from their recorded position to the request (ties: the
    earlier in ``objective.frames``).

    A frame within ``match_um`` is returned whole, as recorded, and nothing else is
    read: the default 1 µm is three times the largest distance from a readback to
    its target that was measured, and far below the pitch of a scan. Otherwise the
    frame is cut from the recorded ones. They all come from one camera with one
    matrix, so a frame at ``p`` is a frame at ``q`` translated by ``pixel_of_stage``'s
    shift of ``p`` seen from ``q``, rounded to whole pixels: no pixel is interpolated
    or invented, each comes from the nearest frame that has it, and the placement
    is wrong by half a pixel at most.

    Raises:
        ReplayGap: Some pixel of the frame was never recorded. It is refused rather
            than filled: half a recorded frame next to an invented fill would show an
            edge that is not on the plate, and a tool would read it (a wall finder
            does). The message gives the position, the objective, the share of the
            frame that was recorded and the wells the set holds at that objective.
    """
    frames = objective.frames
    height, width = objective.image_shape_px
    distances = [math.hypot(r.x_um - x_um, r.y_um - y_um) for r in frames]
    order = sorted(range(len(frames)), key=lambda i: (distances[i], i))
    if order and distances[order[0]] <= match_um:
        return read(frames[order[0]]), frames[order[0]]

    covered = np.zeros((height, width), dtype=bool)
    composed: npt.NDArray[Any] | None = None
    for i in order:
        recorded = frames[i]
        centre = pixel_of_stage(
            recorded.x_um,
            recorded.y_um,
            recorded.x_um,
            recorded.y_um,
            matrix=objective.matrix_um_per_px,
            image_shape_px=objective.image_shape_px,
        )
        there = pixel_of_stage(
            recorded.x_um,
            recorded.y_um,
            x_um,
            y_um,
            matrix=objective.matrix_um_per_px,
            image_shape_px=objective.image_shape_px,
        )
        # The request's centre in the recorded frame's pixels, less the frame's own.
        d_col, d_row = round(there[0] - centre[0]), round(there[1] - centre[1])
        if abs(d_col) >= width or abs(d_row) >= height:
            continue
        rows = slice(max(0, -d_row), min(height, height - d_row))
        cols = slice(max(0, -d_col), min(width, width - d_col))
        seen = covered[rows, cols]
        if seen.all():
            continue
        pixels = read(frames[i])
        if composed is None:
            composed = np.zeros((height, width), dtype=pixels.dtype)
        source = pixels[
            rows.start + d_row : rows.stop + d_row,
            cols.start + d_col : cols.stop + d_col,
        ]
        fresh = ~seen
        target = composed[rows, cols]
        target[fresh] = source[fresh]
        covered[rows, cols] = True
        if covered.all():
            break
    if composed is None or not covered.all():
        share = float(covered.mean())
        # Counted, not a percentage alone: a corner of a few pixels is 100.0 % of
        # the frame, and "100.0 % recorded" beside a refusal reads as a bug (the
        # replay of session 7's scan, whose fields next to a clipped corner miss
        # their diagonal neighbour by a few pixels).
        missing = int(covered.size - np.count_nonzero(covered))
        raise ReplayGap(
            f"the recording does not cover a frame at ({x_um:.1f}, {y_um:.1f}) µm under "
            f"{objective.objective!r}: {missing} of {covered.size} pixels "
            f"({100.0 * (1.0 - share):.3g} %) were never recorded, and a frame is "
            f"never filled in; the set holds {', '.join(objective.wells)} at that "
            "objective",
            share=share,
        )
    return composed, frames[order[0]]


# -- the turret ----------------------------------------------------------------


def label_turret(core: CMMCorePlus, objectives: Sequence[str]) -> None:
    """Give the demo turret the recorded objectives' labels; it sets labels and moves nothing.

    Runs in ``from_core`` before the facade resolves its roles. On the
    ``DemoCamera`` device labelled ``Objective`` every position first gets a
    temporary label (``replay-<p>``), then the position in place (the demo opens at
    1) the first objective, the next positions the next objectives in order
    (wrapping past the last position), and every position left ``Empty-<p>``. The
    temporary labels are what keeps the map whole: ``defineStateLabel`` with a label
    that another position holds corrupts it (``getStateLabels`` then raises "Cannot
    get position label at index 1", measured 2026-12-03), and a recorded objective
    may carry a label the demo already has. So the objective in place at open is the
    first one recorded, and a turn to another recorded objective serves that
    objective's frames. It moves nothing, so it runs in a dry run too.

    Raises:
        ProfileError: There is no ``DemoCamera`` device labelled ``Objective`` (the
            core is not the demo's, or is a ``FakeCore``, which has no labels to
            define), or the set holds more objectives than the turret has positions.
    """
    # A FakeCore stands in for a CMMCorePlus structurally: seen as an object, so
    # that the check is not "unreachable" to mypy.
    held: object = core
    if isinstance(held, FakeCore):
        raise ProfileError(
            "[replay] relabels the demo turret, which a FakeCore cannot do: a replay "
            'stand runs on Micro-Manager\'s demo devices (micromanager.config = "")'
        )
    if (
        _TURRET_LABEL not in core.getLoadedDevices()
        or core.getDeviceLibrary(_TURRET_LABEL) != _DEMO_LIBRARY
    ):
        raise ProfileError(
            f"[replay] gives the objectives of the recording to the demo turret, and "
            f"no {_DEMO_LIBRARY} device is labelled {_TURRET_LABEL!r} on this stand: "
            'use the demo configuration (micromanager.config = "")'
        )
    positions = int(core.getNumberOfStates(_TURRET_LABEL))
    if len(objectives) > positions:
        raise ProfileError(
            f"the recording holds {len(objectives)} objectives ({', '.join(objectives)}) "
            f"and the demo turret has {positions} positions: replay the runs of at "
            "most that many objectives"
        )
    current = int(core.getState(_TURRET_LABEL))
    for position in range(positions):
        core.defineStateLabel(_TURRET_LABEL, position, f"replay-{position}")
    names = {
        (current + k) % positions: objective for k, objective in enumerate(objectives)
    }
    for position in range(positions):
        core.defineStateLabel(
            _TURRET_LABEL, position, names.get(position, f"Empty-{position}")
        )
    log.info(
        "demo turret relabelled for the replay: %s",
        ", ".join(f"{p}: {n}" for p, n in sorted(names.items())),
    )


# -- the camera ----------------------------------------------------------------


class ReplayCamera:
    """The stand's own camera with its pixels replaced by the recording's.

    ``snap()`` calls the stand's camera first (``inner``), so the halt, the motion
    guard and the lock of the ``Executor`` apply as on any stand: a frame during a
    move is refused, and a dry run snaps. It then reads the turret's label, the
    stage's XY and Z (0.0 without a Z stage) and returns ``compose`` at that
    position, blurred when the Z says so (below). Under an objective the set does not
    hold, ``snap()`` raises and ``image_shape()`` and ``pixel_size_um()`` are
    ``inner``'s; under one it holds, they are the recording's: a frame and its shape
    never disagree (FM-73), and the pixel size is the stand's own, not the demo's. The
    exposure, the binning and the bit depth are ``inner``'s: they do not change the
    frames.

    **Z is the recording's minus ``replay.z_origin_um``**, the demo's Z reaching
    ±300 µm only. A frame is served sharp within ``replay.z_tolerance_um`` of its
    recorded Z; beyond it, it is blurred by the synthetic sample's rule on the excess
    (sigma = min(excess / 10, ``MAX_BLUR_PX``) pixels, assumed), on the nearest frame's Z for
    the whole frame, padded by ``ceil(4sigma)`` with reflection, then rounded and clipped
    to the recorded dtype. A frame with no recorded Z is never blurred: its Z is
    unknown, not guessed.

    Every refusal is a ``HardwareError``, never a ``ValueError``, because the plugins'
    loops catch ``HardwareError`` where the design says they may.

    Args:
        microscope: The stand whose stages say where the camera is looking. Held
            weakly: the facade holds this camera as its ``Camera``, and a strong
            reference back would make a cycle through the core (FM-92).
        replay: What it serves.
        inner: The stand's own camera, which this one wraps.
    """

    def __init__(
        self, microscope: Microscope, replay: ReplaySet, inner: Camera
    ) -> None:
        self._microscope = weakref.ref(microscope)
        self.replay = replay
        self._inner = inner

    def snap(self) -> npt.NDArray[Any]:
        """One frame of the recording at the stage's current position and Z.

        Raises:
            HardwareError: The stand is gone; the objective in place is not one the
                set holds; the recording does not cover the position; or a frame
                file cannot be read. A halt or a move in progress is the inner
                camera's own refusal and passes through.
        """
        microscope = self._stand()
        # The demo's own frame is thrown away: the call is for its guards.
        self._inner.snap()
        recorded = self._recorded(microscope, refuse=True)
        assert recorded is not None  # `refuse` raised instead
        position = microscope.require(XYStage).position_um()
        z_stage = microscope.get(ZStage)
        z_um = 0.0 if z_stage is None else z_stage.position_um()
        try:
            pixels, nearest = compose(
                recorded,
                position.x_um,
                position.y_um,
                match_um=self.replay.match_um,
                read=self._read,
            )
        except ReplayGap as exc:
            raise HardwareError(str(exc)) from exc
        sigma_px = self._blur_px(nearest, z_um)
        return pixels if sigma_px == 0.0 else _blurred(pixels, sigma_px)

    def _stand(self) -> Microscope:
        microscope = self._microscope()
        if microscope is None:
            raise HardwareError(
                "ReplayCamera belongs to a Microscope that no longer exists; keep "
                "the Microscope alive for as long as the camera is in use"
            )
        return microscope

    def _recorded(
        self, microscope: Microscope, *, refuse: bool
    ) -> ReplayObjective | None:
        """The recorded objective in place; ``None`` when there is no turret or the set lacks it.

        Raises:
            HardwareError: ``refuse`` and the set holds nothing under the objective in
                place (the message names the ones it holds), or the turret cannot be read.
        """
        turret = microscope.get(ObjectiveTurret)
        if turret is None:
            if refuse:
                raise HardwareError(
                    "the replay serves frames per objective and this stand has no turret to say which"
                )
            return None
        in_place = turret.current()
        found = self.replay.objectives.get(in_place)
        if found is None and refuse:
            raise HardwareError(
                f"the replay holds no frames under objective {in_place!r}; it holds "
                f"{', '.join(repr(name) for name in self.replay.objectives)}: turn to one of them"
            )
        return found

    def _read(self, frame: ReplayFrame) -> npt.NDArray[Any]:
        try:
            return frame.image()
        except DatasetError as exc:
            raise HardwareError(
                f"a recorded frame cannot be replayed (run {frame.run}): {exc}"
            ) from exc

    def _blur_px(self, nearest: ReplayFrame, z_um: float) -> float:
        """Sigma in pixels for the Z beyond the tolerance of ``nearest``'s; 0.0 inside it or with no recorded Z."""
        if nearest.z_um is None:
            return 0.0
        recorded_here = nearest.z_um - self.replay.z_origin_um
        excess = abs(z_um - recorded_here) - self.replay.z_tolerance_um
        if not excess > 0.0:
            return 0.0
        return min(excess / _BLUR_UM_PER_PX, MAX_BLUR_PX)

    def exposure_ms(self) -> float:
        """The stand camera's exposure: it does not change the recorded frames."""
        return self._inner.exposure_ms()

    def set_exposure_ms(self, value_ms: float) -> float:
        """Set the stand camera's exposure; the frames do not follow it."""
        return self._inner.set_exposure_ms(value_ms)

    def image_shape(self) -> tuple[int, int]:
        """The recording's frame shape under a recorded objective, the stand camera's otherwise."""
        recorded = self._recorded(self._stand(), refuse=False)
        return (
            self._inner.image_shape() if recorded is None else recorded.image_shape_px
        )

    def bit_depth(self) -> int:
        """The stand camera's depth."""
        return self._inner.bit_depth()

    def pixel_size_um(self) -> float:
        """The recording's pixel size under a recorded objective, the stand camera's otherwise (``0.0``: unknown)."""
        recorded = self._recorded(self._stand(), refuse=False)
        return (
            self._inner.pixel_size_um() if recorded is None else recorded.pixel_size_um
        )


def _blurred(pixels: npt.NDArray[Any], sigma_px: float) -> npt.NDArray[Any]:
    """``pixels`` blurred like the synthetic sample's, in the recorded dtype.

    The FFT blur is periodic, so it runs on the frame padded by ``ceil(4sigma)`` on every
    side with reflection, and the padding is cropped: the far edge never leaks into the
    near one. Rounded and clipped back to the dtype the frame was recorded in.
    """
    pad = math.ceil(4.0 * sigma_px)
    height, width = pixels.shape
    padded = np.pad(pixels.astype(np.float64), pad, mode="reflect")
    blurred = gaussian_blur(padded, sigma_px)[pad : pad + height, pad : pad + width]
    if np.issubdtype(pixels.dtype, np.integer):
        info = np.iinfo(pixels.dtype)
        return np.rint(np.clip(blurred, info.min, info.max)).astype(pixels.dtype)
    return blurred.astype(pixels.dtype)


def install_replay(microscope: Microscope, replay: ReplaySet) -> ReplayCamera:
    """Put the replay's camera on a demo stand, in place of the demo camera's pixels.

    The camera it wraps must be the demo's: recorded frames over a real camera would
    show as a working stand. The profile's ``config = ""`` already says so, and this
    checks what was loaded.

    Raises:
        ProfileError: No device fills the camera role, or the camera is not from the
            ``DemoCamera`` library.
    """
    require_demo_camera(microscope, "[replay]")
    camera = ReplayCamera(microscope, replay, microscope.require(Camera))
    microscope.override(Camera, camera)
    log.info(
        "%s: frames are replayed from %s, not imaged",
        microscope.profile.microscope.name,
        ", ".join(replay.runs),
    )
    return camera


# -- what the operator reads ---------------------------------------------------


def replay_lines(replay: ReplaySet) -> tuple[str, ...]:
    """What ``smc doctor`` says about the replay: what the frames are and what they are not.

    The runs and the surveys are named as typed, never resolved (FM-50), and the lines are printed
    with ``_say``, never as markup (FM-36). ASCII apart from ``µ``, which cp1252 has,
    so a redirected doctor on Windows prints them (FM-20). A frame shape is
    ``width x height``.
    """
    total = sum(len(o.frames) for o in replay.objectives.values())
    lines = [f"Replay: {total} recorded frames from {', '.join(replay.runs)}"]
    for objective in replay.objectives.values():
        height, width = objective.image_shape_px
        lines.append(
            f"  '{objective.objective}': {len(objective.frames)} frames of "
            f"{', '.join(objective.wells)}, {objective.pixel_size_um:.4f} µm per "
            f"pixel, {width} x {height}"
        )
        for survey in replay.surveys:
            if survey.objective != objective.objective:
                continue
            turn = "mirrored" if survey.mirrored else "not mirrored"
            lines.append(
                f"  survey '{survey.index}' ({survey.well}): the camera is typed in "
                "the profile, not measured from the frames: "
                f"{survey.pixel_size_um:.4f} µm per pixel, rotation "
                f"{survey.camera_rotation_deg:g} deg, {turn} ({survey.measured})"
            )
    lines.append(
        "  frames are recorded, not imaged: within "
        f"{replay.match_um:g} µm of a recorded position the frame is as recorded; "
        "elsewhere it is cut from recorded frames in whole pixels, and refused where "
        "any pixel was not recorded"
    )
    lines.append(
        f"  Z is the recording's minus {replay.z_origin_um:.2f} µm; within "
        f"{replay.z_tolerance_um:g} µm of a frame's Z it is as recorded, beyond it is "
        "blurred (assumed); exposure, binning and time do not change the frames"
    )
    return tuple(lines)
