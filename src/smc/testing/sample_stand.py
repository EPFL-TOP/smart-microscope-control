"""The demo stand whose camera images a synthetic plate (m1 §8, "The demo-sample stand", #260).

The synthetic sample of ``smc.testing.synthetic`` is reached only through a
fixture, so the plate tools could not be seen working on images outside
``pytest``. A profile with a ``[sample]`` table (``profiles/demo-sample.toml``) is
the demo stand whose camera renders that sample at the stage's position:
``Microscope.from_core`` calls ``install_sample`` for it, so ``smc run <tool> -p
demo-sample``, ``smc ui plate -p demo-sample`` and a notebook all get the same
stand, and nothing else knows which stand it is on.

This module is imported **inside** ``from_core``, for a profile that has the
table, and never by a plugin: a real stand never loads it, and a test proves that
nothing in ``smc.plugins`` imports ``smc.testing``.

What it is not: the frames are rendered where the stage is, not imaged. The
sample is one flat plane at z = 0 (Z only blurs), there is no optics, and its
texture aliases above ``TEXTURE_TILE_UM`` per pixel. ``sample_lines`` says so to
the operator, and the run document records the profile's name on every stage.

Two keys of ``[sample]`` make it less flat, both off as shipped (m5 §30.13 D66, D67):
``well_plane_um`` puts a well's cells at a Z of their own, and ``lock_follows_offset``
makes the demo's autofocus hold Z at its offset's plane, as PFS holds the plate's bottom
(``SampleLock``). Together they are the stand on which a tool that finds each well's
plane can be seen working.

A third, ``depth_of_field_um`` (m1 §8 D7, #1070), gives an objective a depth of field of
its own: a frame under it is blurred by ``SHARP_BLUR_PX`` px at that distance from the
well's plane, and by one more pixel for each half of it beyond, where an objective with no
entry blurs one pixel per ``DEFAULT_UM_PER_BLUR_PX`` µm as every frame always has. The
Ti2-E's 40x is sharp over a few µm, so that its frames are blurred where the 10x's are not,
and the operator focuses it by eye (#1049): ``demo-sample-rough``'s catalogue sets it.
``StandSampleCamera`` reads the turret to know which depth applies, once per frame and only
when this table or the objectives' shifts name an objective.
"""

from __future__ import annotations

import logging
import math
import threading
import time
import weakref
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING

import numpy as np
import numpy.typing as npt
import useq

from smc.hardware.backends.mm import ZInterlock
from smc.hardware.capabilities import (
    Autofocus,
    Camera,
    FocusReference,
    FocusStabilized,
    FocusStep,
    ObjectiveTurret,
    XYStage,
    ZStage,
)
from smc.hardware.errors import HardwareError, ProfileError
from smc.hardware.profile import SampleSection
from smc.hardware.roles import Role
from smc.plugins.plate_registration.algorithm import suggested_refs
from smc.plugins.slots import WellRef, normalise_well, well_geometry
from smc.plugins.slots.plate import plate_definition
from smc.testing.synthetic import (
    DEFAULT_UM_PER_BLUR_PX,
    TEXTURE_TILE_UM,
    Blob,
    PlateSample,
)

if TYPE_CHECKING:
    from smc.hardware.microscope import Microscope

__all__ = [
    "CELL_INTENSITY",
    "CELL_REACH",
    "DOUBLET_OFFSET",
    "EMBRYO_DRAWS",
    "EMBRYO_REACH",
    "SHARP_BLUR_PX",
    "SampleLock",
    "StandSampleCamera",
    "centred_a1_um",
    "install_sample",
    "require_demo_camera",
    "sample_lines",
    "sample_of",
    "sample_refs",
    "scatter_cells",
    "scatter_embryos",
]

log = logging.getLogger("smc.testing.sample_stand")

#: Counts a cell adds above the well around it, at ``REFERENCE_EXPOSURE_MS``: what a
#: ``[sample]`` that names no ``cell_intensity`` draws (a test may set it; the profile's
#: own default is a literal this one's test pins).
CELL_INTENSITY = 3000.0
#: A cell's centre lies within this fraction of the well's half-size, so that the
#: cell and a doublet's two spots stay inside the well.
CELL_REACH = 0.85
#: A doublet's two spots lie this many radii either side of its centre.
DOUBLET_OFFSET = 0.8
#: An embryo's centre lies within this fraction of the well's half-size (timelapse §4.4 D50):
#: well inside the wall, where a 350 um disc does not touch it.
EMBRYO_REACH = 0.6
#: The draws one embryo gets to find a place apart from the well's other embryos.
EMBRYO_DRAWS = 100
#: How many pixels a frame is blurred by at an objective's depth of field (m1 §8 D9): the
#: ``[sample] depth_of_field_um`` of an objective is the Z distance from the well's plane at
#: which the blur is this, and it grows in proportion beyond. Chosen: a stand-in for defocus,
#: never a measurement of an objective's optics.
SHARP_BLUR_PX = 2.0
#: The only library whose camera this module replaces the pixels of.
_DEMO_CAMERA_LIBRARY = "DemoCamera"


def centred_a1_um(plate: str, *, mirrored: bool = False) -> tuple[float, float]:
    """Where A1's centre lies when the plate is centred on the stage origin, in µm.

    The demo stage starts at (0, 0), so a plate centred there puts a frame at
    the origin over plastic and the first move onto a well in reach. 96 wells
    give (-49 500, 31 500) and 384 wells (-51 750, 33 750), as measured; on a
    mirrored layout, whose rows run toward +Y, A1 is at -Y of the centre instead
    (m3 §35 D10). ``useq`` keeps the pitch in mm, hence the factor.
    """
    wells = plate_definition(plate, mirrored=mirrored)
    pitch_x_um, pitch_y_um = (v * 1000.0 for v in wells.well_spacing)
    # The pitch is signed: negative on Y for a mirrored layout.
    return (
        -(wells.columns - 1) / 2.0 * pitch_x_um,
        (wells.rows - 1) / 2.0 * pitch_y_um,
    )


def _a1_of(section: SampleSection, mirrored: bool) -> tuple[float, float]:
    if section.a1_center_xy_um is not None:
        return section.a1_center_xy_um
    return centred_a1_um(section.plate, mirrored=mirrored)


def _plan_of(section: SampleSection, mirrored: bool) -> useq.WellPlatePlan:
    """The plan the sample draws its plate in: the one source of the cells, the pixels and the references."""
    return useq.WellPlatePlan(
        plate=plate_definition(section.plate, mirrored=mirrored),
        a1_center_xy=_a1_of(section, mirrored),
        rotation=section.rotation_deg,
    )


def scatter_cells(
    section: SampleSection, *, mirrored: bool = False
) -> tuple[Blob, ...]:
    """The cells of the sample as bright round spots, one or two per cell, inside their wells.

    Deterministic in ``section.seed`` (``numpy.random.default_rng``). Wells are
    visited row by row (A1, A2, ..., B1, ...). A well in column ``c`` of ``C``
    holds ``round(cells_per_well * (0.5 + c / (C - 1)))`` cells (``cells_per_well``
    when there is one column): from half the mean in the first column to one and
    a half times it in the last, so density and route have something to tell
    apart while the mean over the columns stays ``cells_per_well``.

    A cell's centre is uniform over the disc of radius ``CELL_REACH`` times the
    well's radius (a circular well) or over the square of half-sides ``CELL_REACH``
    times the well's half-size (a square one), in the plate's own axes, turned
    with the plate. It is a doublet with probability ``doublet_fraction``: two
    spots ``DOUBLET_OFFSET * cell_radius_um`` either side of the centre along a
    uniform angle, else one spot.

    The numbers are drawn in a fixed order per cell (the radius, the angle, the
    doublet draw, then the doublet's angle when it is one), so the same seed
    gives the same cells; the tests check properties, not positions, which a
    numpy release that changed the stream would move. ``mirrored`` lays the rows
    toward +Y, as the stand's ``[holder]`` says (m3 §35 D10).
    """
    rng = np.random.default_rng(section.seed)
    plan = _plan_of(section, mirrored)
    wells = plan.plate
    # `well_size` is in mm, as the plate's pitch.
    half_x_um, half_y_um = (v * 500.0 for v in wells.well_size)
    angle = math.radians(section.rotation_deg)
    cos, sin = math.cos(angle), math.sin(angle)
    radius_um = section.cell_radius_um
    # The table's own value when it names one, else the module's constant, read here and not
    # at import so that a test that sets it still does (m5 §34 D14).
    intensity = (
        section.cell_intensity
        if "cell_intensity" in section.model_fields_set
        else CELL_INTENSITY
    )
    offset_um = DOUBLET_OFFSET * radius_um
    blobs: list[Blob] = []
    for well in plan.all_well_positions:
        column = well.plate_col or 0
        # One column has no first and last to spread between: it takes the mean.
        share = 0.5 + column / (wells.columns - 1) if wells.columns > 1 else 1.0
        for _ in range(round(section.cells_per_well * share)):
            first, second = rng.random(), rng.random()
            if wells.circular_wells:
                reach = CELL_REACH * half_x_um * math.sqrt(first)
                around = 2.0 * math.pi * second
                local_x, local_y = reach * math.cos(around), reach * math.sin(around)
            else:
                local_x = (2.0 * first - 1.0) * CELL_REACH * half_x_um
                local_y = (2.0 * second - 1.0) * CELL_REACH * half_y_um
            x_um = (well.x or 0.0) + cos * local_x - sin * local_y
            y_um = (well.y or 0.0) + sin * local_x + cos * local_y
            spots: tuple[tuple[float, float], ...] = ((x_um, y_um),)
            if rng.random() < section.doublet_fraction:
                pair = 2.0 * math.pi * rng.random()
                dx, dy = offset_um * math.cos(pair), offset_um * math.sin(pair)
                spots = ((x_um - dx, y_um - dy), (x_um + dx, y_um + dy))
            blobs += [Blob(x, y, radius_um, intensity) for x, y in spots]
    return tuple(blobs)


def scatter_embryos(
    section: SampleSection, *, mirrored: bool = False
) -> tuple[Blob, ...]:
    """The embryos of the sample as large dark round spots, ``embryos_per_well`` in each well.

    The plate the operator's map shows holds objects of an embryo's size, so that the
    proposal of ``well-objects`` and the visit to a proposed object can be seen working on
    the demo (timelapse §4.4 D50); ``demo-zeiss`` is the profile that asks for them. Drawn
    from ``default_rng(section.seed + 1)``: the cells' stream, ``scatter_cells``'s, is not
    touched, so adding embryos moves no cell and no test that reads cells.

    Wells are visited row by row. An embryo's centre is uniform over the disc of radius
    ``EMBRYO_REACH`` times the well's radius (a circular well) or over the square of
    half-sides ``EMBRYO_REACH`` times the well's half-size (a square one), in the plate's
    own axes, turned with the plate and laid out as ``mirrored`` says, as a cell's is. A
    centre closer than ``3 * embryo_radius_um`` to an embryo already drawn in the well is
    drawn again, up to ``EMBRYO_DRAWS`` times for one embryo, and then the well holds
    fewer: two Gaussians that close would be one object to the eye and to the detector.
    """
    if section.embryos_per_well == 0:
        return ()
    rng = np.random.default_rng(section.seed + 1)
    plan = _plan_of(section, mirrored)
    wells = plan.plate
    half_x_um, half_y_um = (v * 500.0 for v in wells.well_size)
    angle = math.radians(section.rotation_deg)
    cos, sin = math.cos(angle), math.sin(angle)
    apart_um = 3.0 * section.embryo_radius_um
    blobs: list[Blob] = []
    for well in plan.all_well_positions:
        local: list[tuple[float, float]] = []
        for _ in range(section.embryos_per_well):
            for _ in range(EMBRYO_DRAWS):
                first, second = rng.random(), rng.random()
                if wells.circular_wells:
                    reach = EMBRYO_REACH * half_x_um * math.sqrt(first)
                    around = 2.0 * math.pi * second
                    candidate = (reach * math.cos(around), reach * math.sin(around))
                else:
                    candidate = (
                        (2.0 * first - 1.0) * EMBRYO_REACH * half_x_um,
                        (2.0 * second - 1.0) * EMBRYO_REACH * half_y_um,
                    )
                if all(
                    math.hypot(candidate[0] - other[0], candidate[1] - other[1])
                    >= apart_um
                    for other in local
                ):
                    local.append(candidate)
                    break
        for local_x, local_y in local:
            blobs.append(
                Blob(
                    (well.x or 0.0) + cos * local_x - sin * local_y,
                    (well.y or 0.0) + sin * local_x + cos * local_y,
                    section.embryo_radius_um,
                    section.embryo_intensity,
                )
            )
    return tuple(blobs)


def sample_of(section: SampleSection, *, mirrored: bool = False) -> PlateSample:
    """The ``PlateSample`` a ``[sample]`` table describes, its cells and embryos scattered.

    ``mirrored`` is the stand's layout: a demo stand cannot say one layout to the
    tools and draw another (m3 §35 D10).
    """
    return PlateSample(
        plate_definition(section.plate, mirrored=mirrored),
        _a1_of(section, mirrored),
        section.rotation_deg,
        blobs=(
            *scatter_cells(section, mirrored=mirrored),
            *scatter_embryos(section, mirrored=mirrored),
        ),
        seed=section.seed,
    )


def sample_refs(
    section: SampleSection, *, mirrored: bool = False
) -> tuple[WellRef, ...]:
    """The centres of the wells plate registration asks for, where this sample puts them.

    These are the wells of ``suggested_refs`` (A1 and the two far corners), in
    its order, each centre read from the ``WellPlatePlan`` that ``scatter_cells``
    draws the cells in: the references and the pixels share one source of
    truth, so ``calibrate`` fits A1 and the rotation of the sample back exactly
    (m5 §8.2). The plate page registers the plate from them in one click on a
    stand whose profile has a ``[sample]``; they are *known*, not measured, and
    the page says so. ``mirrored`` is the stand's layout, as ``sample_of``'s.
    """
    plan = _plan_of(section, mirrored)
    refs: list[WellRef] = []
    for well in suggested_refs(section.plate):
        x_um, y_um = well_geometry(plan, well).center_um
        refs.append(WellRef(well=well, x_um=x_um, y_um=y_um))
    return tuple(refs)


def sample_lines(section: SampleSection, *, mirrored: bool = False) -> tuple[str, ...]:
    """What ``smc doctor`` says about the sample: what it is and what it is not.

    Three lines, and more when the table says what makes the sample less flat or
    the objectives differ (``[sample] objective_shift_um``, ``well_plane_um``,
    ``depth_of_field_um``...), printed with ``_say`` and never as markup (FM-36).
    ASCII apart from ``µ`` and ``°``, which cp1252 has: a redirected doctor on
    Windows prints them (FM-20). ``mirrored`` is the stand's layout, which places
    A1 when the table does not (m3 §35 D10).
    """
    x_um, y_um = _a1_of(section, mirrored)
    # m1 §9's one flat plane holds for a profile that names no well's plane (m5 §30.13 D66).
    planes = (
        "one flat plane at z = 0"
        if not section.well_plane_um
        else "each well's cells at the Z of well_plane_um, every other well at z = 0"
    )
    lines = (
        f"Sample: a synthetic {section.plate} plate, A1 at ({x_um:.1f}, {y_um:.1f}) µm, "
        f"turned {section.rotation_deg:g}°; {section.cells_per_well} cells per well on "
        f"average, {section.doublet_fraction * 100:g} % of them doublets "
        f"(seed {section.seed})",
        f"  frames are rendered where the stage is, not imaged: {planes} (Z only "
        "blurs), no optics",
        f"  pixel sizes up to {TEXTURE_TILE_UM:g} µm (the texture aliases above); the "
        "cells are bright round spots: run cells with detector=blobs",
    )
    extra: list[str] = []
    if section.objective_shift_um:
        shifts = ", ".join(
            f"'{label}' ({sx:+.2f}, {sy:+.2f}) µm"
            for label, (sx, sy) in section.objective_shift_um.items()
        )
        extra.append(f"  the objectives are offset: {shifts}")
    if section.embryos_per_well > 0:
        extra.append(
            f"  {section.embryos_per_well} dark embryos of radius "
            f"{section.embryo_radius_um:g} µm in each well (timelapse §4.4 D50): "
            "well-objects proposes them"
        )
    if section.well_plane_um:
        named = ", ".join(
            f"{well} {plane:+.1f} µm" for well, plane in section.well_plane_um.items()
        )
        extra.append(f"  the wells' planes: {named}")
    if section.depth_of_field_um:
        depths = ", ".join(
            f"'{label}' {depth:g} µm"
            for label, depth in section.depth_of_field_um.items()
        )
        extra.append(
            f"  the depth of field of an objective is stated for {depths}: its frame is "
            f"blurred by {SHARP_BLUR_PX:g} px that far from the well's plane and more "
            "beyond; every other objective blurs 1 px per 10 µm"
        )
    if section.lock_follows_offset:
        extra.append(
            "  the autofocus's lock holds Z at its offset divided by the objective's "
            "[autofocus] offset_per_um, as PFS holds the plate's bottom (a simulation, "
            "not PFS's search)"
        )
    if any(section.drift_um_per_s):
        vx, vy = section.drift_um_per_s
        extra.append(
            f"  the sample drifts at ({vx:+.2f}, {vy:+.2f}) µm/s since the camera was "
            "built (timelapse §2.5 D10)"
        )
    return (*lines, *extra)


class StandSampleCamera:
    """The stand's own camera with its pixels replaced by a rendering of the sample.

    ``snap()`` calls the stand's camera first (``inner``), so the halt, the
    motion guard and the lock of the ``Executor`` apply as on any stand: a frame
    during a move is refused, and a dry run snaps. It then reads that camera's
    pixel size and exposure, the stage's XY and Z (0.0 without a Z stage), and
    renders the sample at the shape of the frame it got, so the objective, the
    binning and the exposure the stand has are the ones the frame shows. Every
    other method is the stand camera's.

    The render runs under a lock of its own, because the sample's random
    generator is not thread-safe; that lock is never held across ``inner.snap()``.
    A move by another thread between the snap and the position read is rendered
    at the new position: the page and ``smc run`` run one tool at a time, and
    that is the limit of an overlay over a demo device.

    Every refusal is a ``HardwareError``, never a ``ValueError``, because the
    plugins' loops catch ``HardwareError`` where the design says they may.

    Args:
        microscope: The stand whose stages say where the camera is looking.
            Held weakly: the facade holds this camera as its ``Camera``, and a
            strong reference back would make a cycle through the core, freed
            only by the cyclic collector (FM-92).
        sample: What it looks at.
        inner: The stand's own camera, which this one wraps.
        camera_rotation_deg: Rotation of the camera about the optical axis.
        mirrored: Whether the image is flipped left-right.
        objective_shift_um: Turret label -> ``(x, y)`` µm. Under that objective
            the sample is rendered as if the stage stood at its position minus
            the shift, so a feature is centred at its position plus the shift
            (the offsets of m2 §13.2). A label with no entry has none. Empty
            or ``None``: the turret is never read and nothing is shifted.
        well_plane_um: Well -> the Z of its cells (m5 §30.13 D66): a frame whose
            centre lies in that well is rendered at the stage's Z minus it, so the
            cells are sharp at that Z. A well with no entry, and the plastic, are at 0.
        drift_um_per_s: The sample's drift, ``(vx, vy)`` µm per second (timelapse
            §2.5 D10): at each snap the sample has moved by ``v * clock()``, and the
            render takes the stage at its position minus that, after the
            objective's shift, so an object of the plate is imaged at its position
            plus the drift. ``(0, 0)`` changes no frame.
        depth_of_field_um: Turret label -> the Z distance from the well's plane at which a
            frame under that objective is blurred by ``SHARP_BLUR_PX`` pixels (m1 §8 D9);
            beyond it the blur grows in proportion, as ``PlateSample.render``'s
            ``um_per_blur_px`` is ``depth / SHARP_BLUR_PX`` there. A label with no entry
            keeps the 10 µm per pixel every frame had. Empty or ``None``: the turret is
            never read for it and every frame is blurred as it was.

    Attributes:
        clock: The drift's clock, seconds; by default the seconds since the camera
            was built (``time.monotonic``). A test sets its own, so that a drift is
            measured against a time it controls, not the machine's.
    """

    def __init__(
        self,
        microscope: Microscope,
        sample: PlateSample,
        inner: Camera,
        *,
        camera_rotation_deg: float = 0.0,
        mirrored: bool = False,
        objective_shift_um: Mapping[str, tuple[float, float]] | None = None,
        well_plane_um: Mapping[str, float] | None = None,
        drift_um_per_s: tuple[float, float] = (0.0, 0.0),
        depth_of_field_um: Mapping[str, float] | None = None,
    ) -> None:
        self._microscope = weakref.ref(microscope)
        self._sample = sample
        self._inner = inner
        self._rotation_deg = camera_rotation_deg
        self._mirrored = mirrored
        # A copy: a profile's table is not edited through the camera.
        self._shift_um = dict(objective_shift_um) if objective_shift_um else {}
        self._depth_um = dict(depth_of_field_um) if depth_of_field_um else {}
        # Normalised as the profile normalises them; a camera built by hand may name `b3`.
        self._planes_um = {
            normalise_well(well): float(plane)
            for well, plane in (well_plane_um or {}).items()
        }
        self._render_lock = threading.Lock()
        self._warned_about_the_texture = False
        self._drift_um_per_s = (float(drift_um_per_s[0]), float(drift_um_per_s[1]))
        started = time.monotonic()
        self.clock: Callable[[], float] = lambda: time.monotonic() - started

    def snap(self) -> npt.NDArray[np.uint16]:
        """One frame of the sample at the stage's current position.

        Raises:
            HardwareError: The stand is gone; the frame is not 2-D; the camera's
                pixel size is not a finite, positive number; or the sample
                cannot be rendered (its message is kept). A halt or a move in
                progress is the inner camera's own refusal and passes through.
        """
        microscope = self._microscope()
        if microscope is None:
            raise HardwareError(
                "StandSampleCamera belongs to a Microscope that no longer exists; "
                "keep the Microscope alive for as long as the camera is in use"
            )
        frame = self._inner.snap()
        shape = np.shape(frame)
        if len(shape) != 2:
            raise HardwareError(
                f"the stand's camera returned a frame of shape {shape}, not a 2-D "
                "one: the synthetic plate is rendered at a 2-D frame's shape"
            )
        pixel_size_um = self._inner.pixel_size_um()
        # MMCore passes an invalid magnification through (FM-104): infinity is
        # above 0, so the value is checked here, not taken as it comes.
        if not (math.isfinite(pixel_size_um) and pixel_size_um > 0.0):
            raise HardwareError(
                f"the stand's camera reports a pixel size of {pixel_size_um!r} µm "
                f"for objective {_objective_name(microscope)!r}, and the synthetic "
                "plate is never rendered at a guessed scale: set [camera] "
                "pixel_size_um for this objective in the profile, or select one "
                "that has it"
            )
        position = microscope.require(XYStage).position_um()
        at_x_um, at_y_um = position.x_um, position.y_um
        # The turret is read once for the shift and the depth of field together, and not at
        # all when neither table has an entry: a read it does not need is one more way for a
        # snap to fail.
        objective_read: list[str] = []

        def objective_in_place() -> str:
            if not objective_read:
                objective_read.append(_objective_in_place(microscope))
            return objective_read[0]

        if self._shift_um:
            shift_x_um, shift_y_um = self._shift_um.get(
                objective_in_place(), (0.0, 0.0)
            )
            at_x_um -= shift_x_um
            at_y_um -= shift_y_um
        vx, vy = self._drift_um_per_s
        if vx or vy:
            # After the objective's shift (D10): the sample moved by ``v * t``, so the
            # stage sees it as if it stood that far back. The clock is not read for a
            # still sample, so a test's clock changes no frame of one.
            elapsed_s = self.clock()
            at_x_um -= vx * elapsed_s
            at_y_um -= vy * elapsed_s
        z_stage = microscope.get(ZStage)
        z_um = 0.0 if z_stage is None else z_stage.position_um()
        exposure_ms = self._inner.exposure_ms()
        um_per_blur_px = DEFAULT_UM_PER_BLUR_PX
        if self._depth_um:
            depth_um = self._depth_um.get(objective_in_place())
            if depth_um is not None:
                um_per_blur_px = depth_um / SHARP_BLUR_PX
        self._warn_if_the_texture_aliases(pixel_size_um)
        with self._render_lock:
            try:
                if self._planes_um:
                    # The well the frame's centre lies in, as the plate under this
                    # objective puts it; the plastic and a well not named are at 0.
                    well = self._sample.well_at(at_x_um, at_y_um)
                    z_um -= self._planes_um.get(well or "", 0.0)
                return self._sample.render(
                    at_x_um,
                    at_y_um,
                    z_um,
                    shape=(int(shape[0]), int(shape[1])),
                    pixel_size_um=pixel_size_um,
                    camera_rotation_deg=self._rotation_deg,
                    mirrored=self._mirrored,
                    exposure_ms=exposure_ms,
                    um_per_blur_px=um_per_blur_px,
                )
            except ValueError as exc:
                raise HardwareError(
                    f"the synthetic plate cannot be rendered for this frame: {exc}"
                ) from exc

    def _warn_if_the_texture_aliases(self, pixel_size_um: float) -> None:
        # Once per camera: a scan snaps thousands of frames.
        if pixel_size_um > TEXTURE_TILE_UM and not self._warned_about_the_texture:
            self._warned_about_the_texture = True
            log.warning(
                "the pixel size %g µm is above the %g µm of the sample's texture: "
                "the texture is aliased noise, and only whole-pixel shifts correlate",
                pixel_size_um,
                TEXTURE_TILE_UM,
            )

    def exposure_ms(self) -> float:
        """The stand camera's exposure."""
        return self._inner.exposure_ms()

    def set_exposure_ms(self, value_ms: float) -> float:
        """Set the stand camera's exposure; the frames scale with it."""
        return self._inner.set_exposure_ms(value_ms)

    def image_shape(self) -> tuple[int, int]:
        """The stand camera's frame shape, which is the shape of every frame."""
        return self._inner.image_shape()

    def bit_depth(self) -> int:
        """The stand camera's depth."""
        return self._inner.bit_depth()

    def pixel_size_um(self) -> float:
        """The stand camera's pixel size, for the objective in place: ``0.0`` is unknown."""
        return self._inner.pixel_size_um()


def _objective_in_place(microscope: Microscope) -> str:
    """The turret's label, read for the sample's shift; ``""`` on a stand with no turret.

    A read that fails is not turned into "no shift": the frame would then show
    the sample where the objective does not put it, and look like a measurement.
    The ``HardwareError`` is the snap's own refusal.
    """
    turret = microscope.get(ObjectiveTurret)
    return "" if turret is None else turret.current()


def _objective_name(microscope: Microscope) -> str:
    """The current objective's name for a message, or ``""`` when it cannot be read."""
    turret = microscope.get(ObjectiveTurret)
    if turret is None:
        return ""
    try:
        return turret.current()
    except HardwareError:
        return ""


def require_demo_camera(microscope: Microscope, table: str) -> str:
    """The label of the camera ``table`` replaces the pixels of, or a ``ProfileError`` naming the table.

    Shared by the two stands that put another source of pixels over the demo
    camera (``[sample]`` here, ``[replay]`` in ``smc.testing.replay_stand``): a
    camera from another library would show synthetic or recorded frames as a
    working stand. ``table`` is the profile table as it is written, with its
    brackets.

    Raises:
        ProfileError: No device fills the camera role, or the camera is not from
            the ``DemoCamera`` library.
    """
    where = f"{microscope.profile.source}: " if microscope.profile.source else ""
    label = microscope.roles.get(Role.camera)
    if label is None:
        raise ProfileError(
            f"{where}{table} needs a camera to replace the pixels of, and no "
            "device fills the camera role on this stand"
        )
    library = next((d.library for d in microscope.devices if d.label == label), "")
    if library != _DEMO_CAMERA_LIBRARY:
        raise ProfileError(
            f"{where}{table} replaces the pixels of the demo camera, and camera "
            f"{label!r} comes from the library {library!r}, not "
            f"{_DEMO_CAMERA_LIBRARY!r}: use the demo configuration "
            f'(micromanager.config = ""), or remove {table}'
        )
    return label


class SampleLock:
    """The demo's autofocus, made to hold Z at the plane its offset names (m5 §30.13 D67).

    The demo's ``DAutoFocus`` locks at once and leaves Z where it is, so under one lock
    every well is imaged at one Z: nothing on the demo shows what PFS does at the Ti2-E,
    where a lock drives Z to the plane its offset names over the plate's bottom (FM-118).
    This wrapper delegates every call to the stand's own autofocus, so that the layer's
    guards, the ``_seen`` gate and the halt run as they do, and after each call that ends
    locked (``engage()`` true, the interlock's ``relock``, a locked ``focus_by_um``, an
    offset set while locked) it sets the focus drive to ``offset / offset_per_um[<objective>]``
    through the core: every well's bottom at Z 0, as PFS follows the bottom. A locked
    ``focus_by_um`` returns the Z read after that.

    It is a ``ZInterlock`` too, so that the facade's Z moves still suspend it and engage it
    again (``Microscope._interlock``), and the drive is reached through the core, never
    through ``ZStage.move_to_um``: under the lock the interlock would suspend and relock,
    which would enter this lock again. No factor for the objective in place: Z is left
    where it is, with a WARNING. A dry run follows nothing.

    It is the demo's simulation of the lock, not a model of PFS's search, its range or its
    delay. An explicit class, not a ``__getattr__`` proxy: mypy and the Protocols must see
    every method.
    """

    def __init__(
        self,
        microscope: Microscope,
        inner: Autofocus,
        offset_per_um: Mapping[str, float],
    ) -> None:
        if not isinstance(inner, ZInterlock):
            raise ProfileError(
                "[sample] lock_follows_offset wraps the stand's autofocus, and that one "
                f"({type(inner).__name__}) is no Z interlock: remove lock_follows_offset"
            )
        # Weakly, as the camera: the facade holds this lock as its Autofocus (FM-92).
        self._microscope = weakref.ref(microscope)
        self._inner = inner
        self._interlock: ZInterlock = inner
        self._factors = dict(offset_per_um)
        self._warned: set[str] = set()

    def __str__(self) -> str:
        return str(self._inner)

    # --- the lock that follows ------------------------------------------------------

    def _follow(self) -> float | None:
        """Put Z at the offset's plane; the Z read after it, or ``None`` when nothing was sent.

        Nothing in a dry run, with the stand gone, or with no factor for the objective in
        place (a WARNING, once per objective: the lock then holds Z where it is, as the
        demo's own does).
        """
        microscope = self._microscope()
        if microscope is None or microscope.dry_run:
            return None
        turret = microscope.get(ObjectiveTurret)
        objective = "" if turret is None else turret.current()
        factor = self._factors.get(objective)
        if factor is None or factor == 0.0:
            if objective not in self._warned:
                self._warned.add(objective)
                log.warning(
                    "the demo's lock follows no offset at %r: [autofocus] offset_per_um "
                    "has no factor for it, so Z is left where it is",
                    objective,
                )
            return None
        core = microscope.core
        label = core.getFocusDevice()
        core.setPosition(label, self._inner.offset_native() / factor)
        core.waitForDevice(label)
        return float(core.getPosition(label))

    def _locked(self) -> bool:
        try:
            return bool(self._inner.is_locked())
        except HardwareError:
            # A lock that cannot be read is not locked (FM-19): nothing is followed.
            return False

    # --- Autofocus ------------------------------------------------------------------

    def can_engage(self) -> bool:
        """The stand's autofocus's answer."""
        return self._inner.can_engage()

    def is_engaged(self) -> bool:
        """The stand's autofocus's answer."""
        return self._inner.is_engaged()

    def is_locked(self) -> bool:
        """The stand's autofocus's answer."""
        return self._inner.is_locked()

    def is_in_range(self) -> bool | None:
        """The stand's autofocus's answer."""
        return self._inner.is_in_range()

    def engage(
        self, timeout_s: float | None = None, *, first_lock: bool = True
    ) -> bool:
        """The stand's engage; a lock then puts Z at the offset's plane.

        ``first_lock`` goes to the stand's own (m2 §12.15 D27): the stand's
        autofocus is the one that knows which offsets were seen locked.
        """
        locked = self._inner.engage(timeout_s, first_lock=first_lock)
        if locked:
            self._follow()
        return locked

    def disengage(self) -> None:
        """The stand's switch-off; Z stays where it is."""
        self._inner.disengage()

    def offset_native(self) -> float:
        """The stand's offset."""
        return self._inner.offset_native()

    def set_offset_native(self, value: float) -> float:
        """The stand's offset move; locked, Z follows it."""
        moved = self._inner.set_offset_native(value)
        if self._locked():
            self._follow()
        return moved

    def offset_by_native(self, delta: float, *, force: bool = False) -> float:
        """The stand's relative offset move; locked, Z follows it."""
        moved = self._inner.offset_by_native(delta, force=force)
        if self._locked():
            self._follow()
        return moved

    def offset_unit(self) -> str:
        """The stand's unit."""
        return self._inner.offset_unit()

    def offset_limits_native(self) -> tuple[float, float] | None:
        """The stand's limits."""
        return self._inner.offset_limits_native()

    def focus_by_um(self, dz_um: float, *, force: bool = False) -> FocusStep:
        """The stand's change of focus; through the offset, Z follows it and is the Z returned.

        The stand's own ``FocusStep`` reads Z before the follow (the demo's lock moves
        nothing): the step returned holds the Z read after it.
        """
        step = self._inner.focus_by_um(dz_um, force=force)
        if step.via != "offset":
            return step
        followed = self._follow()
        return FocusStep(
            step.via, step.z_um if followed is None else followed, step.offset_native
        )

    def learn_reference(self) -> FocusReference:
        """The stand's answer (refused on the demo's continuous autofocus)."""
        return self._inner.learn_reference()

    def stabilize_now(self, reference: FocusReference | None = None) -> FocusStabilized:
        """The stand's answer (refused on the demo's continuous autofocus)."""
        return self._inner.stabilize_now(reference)

    # --- ZInterlock -----------------------------------------------------------------

    def suspend(self, reason: str) -> bool:
        """The stand's suspend, for a Z move under the lock."""
        return self._interlock.suspend(reason)

    def relock(self, reason: str, *, z_um: float | None) -> None:
        """The stand's relock after a Z move; the lock then puts Z back at the offset's plane."""
        self._interlock.relock(reason, z_um=z_um)
        self._follow()


def install_sample(microscope: Microscope, section: SampleSection) -> StandSampleCamera:
    """Put the sample's camera on a demo stand, in place of the demo camera's pixels.

    The camera it wraps must be the demo's: ``[sample]`` over a real camera
    would show synthetic frames as a working stand. The profile's ``config = ""``
    already says so, and this checks what was loaded. With ``lock_follows_offset``
    the stand's autofocus is wrapped in ``SampleLock`` (m5 §30.13 D67).

    Raises:
        ProfileError: No device fills the camera role, or the camera is not from
            the ``DemoCamera`` library; or ``lock_follows_offset`` on a stand with no
            autofocus.
    """
    require_demo_camera(microscope, "[sample]")
    camera = StandSampleCamera(
        microscope,
        # The plate laid as the stand's [holder] says its rows run (m3 §35 D10).
        sample_of(section, mirrored=microscope.profile.holder.stage_mirrored is True),
        microscope.require(Camera),
        camera_rotation_deg=section.camera_rotation_deg,
        mirrored=section.mirrored,
        objective_shift_um=dict(section.objective_shift_um),
        well_plane_um=dict(section.well_plane_um),
        drift_um_per_s=section.drift_um_per_s,
        depth_of_field_um=dict(section.depth_of_field_um),
    )
    microscope.override(Camera, camera)
    if section.lock_follows_offset:
        autofocus = microscope.get(Autofocus)
        if autofocus is None:
            raise ProfileError(
                "[sample] lock_follows_offset wraps the stand's autofocus, and no device "
                "fills the autofocus role: remove lock_follows_offset"
            )
        microscope.override(
            Autofocus,
            SampleLock(
                microscope, autofocus, microscope.profile.autofocus.offset_per_um
            ),
        )
    log.info(
        "%s: frames are rendered from a synthetic %s plate, not imaged",
        microscope.profile.microscope.name,
        section.plate,
    )
    return camera
