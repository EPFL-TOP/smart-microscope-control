"""``well-objects`` proposes the objects of each scanned well, to be visited and ticked (timelapse §4.4 D45, D46).

The recipe ``plate-to-timelapse`` scans each well at a low magnification, and an embryo is
large enough to be seen on that picture. No detector of embryos exists (#864 is the analysis
track's and is not waited for): this runs the existing ``dark-objects`` detection by its
name on the well's stitched picture, so that the proposal is a stage record that names its
detector and parameters, follows its scan (FM-300) and runs offline on a recorded scan. The
pure half, the picture and the objects on it, is ``find.py`` (ADR-0004). What this decides:

* **The detection is on the stitched picture, not per frame.** A larva is cut by a frame's
  edges and a background wide enough for it takes seconds a frame (§4.4.1).
* **A frame that cannot be read is a note, not the end.** Its pixels stay unimaged and its
  problem is in ``notes`` in words, the run folder scrubbed from them (FM-50); a well with no
  frame read is in ``wells`` with no object and a note that says so, never a silent zero
  (FM-166).
* **Nothing moves and nothing is written.** A stop ends it between two wells and a re-run
  starts over: the work is a read of frames already on disk. A dry run reads no frame and
  says so.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, ClassVar, Final, Literal

from pydantic import Field, JsonValue, ValidationError, field_validator, model_validator

from smc.plugins.api import PluginParams, RunContext
from smc.plugins.errors import PluginRunError
from smc.plugins.slots import AlgorithmUse, WellObject, WellObjectsResult

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    import numpy as np
    import numpy.typing as npt

    from smc.data import Scan
    from smc.hardware.microscope import Microscope

__all__ = ["EMBRYO_DETECTION", "WellObjectsParams", "WellObjectsPlugin"]

_NAME = "well-objects"
#: The detection that measured 6 of 6 larvae on Zeiss session 2's well at the 5x with no false
#: object (timelapse §4.4.1); the other three parameters of ``DarkObjectParams`` stay at their
#: defaults.
EMBRYO_DETECTION: Final[dict[str, JsonValue]] = {
    "background_sigma_um": 500.0,
    "smooth_sigma_um": 20.0,
    "min_area_um2": 20000.0,
    "min_contrast": 0.15,
}
#: What a dry run's result says: nothing was looked at.
DRY_RUN_NOTE: Final = "dry run: no frame to look at"
#: What the result rests on that was taken as given, in words.
_ASSUMED: Final = (
    "the objects are the dark parts that the dark-objects detection finds on the well's "
    "stitched picture, kept when their width at half depth is in the band, far enough from "
    "the wall and not within merge_um of a deeper one",
    "the detection's parameters were measured on one well of hatched larvae (timelapse "
    "section 4.4.1): not on embryos in their chorion, debris or bubbles; the operator ticks "
    "the ones to image",
    "a well's shape and place are the plate registration's and the plate's nominal sizes: the "
    "wall was not measured",
)


class WellObjectsParams(PluginParams):
    """The detection, the band of sizes an object may have, and how many are kept in a well."""

    detector: Literal["dark-objects"] = Field(
        "dark-objects",
        description=(
            "The detection that finds the objects, by its registered name. Only "
            "dark-objects exists; a detector of embryos (#864) will be a second name."
        ),
    )
    detector_params: dict[str, JsonValue] = Field(
        default_factory=lambda: dict(EMBRYO_DETECTION),
        description=(
            "The detector's own parameters, as JSON "
            '(detector_params={"min_contrast": 0.2}), validated against its model. '
            "Replaces the whole table: a key left out takes the detector's default, not "
            "the embryo values of this table's default."
        ),
    )
    min_diameter_um: float = Field(
        150.0,
        gt=0.0,
        description="The smallest object kept: its diameter at half depth, in um.",
    )
    max_diameter_um: float = Field(
        1000.0,
        gt=0.0,
        description="The largest object kept: its diameter at half depth, in um.",
    )
    merge_um: float = Field(
        700.0,
        ge=0.0,
        description=(
            "Of two objects closer than this, the deeper is kept: an eye and a yolk of "
            "one larva are two sightings of one object; 0 keeps every sighting."
        ),
    )
    wall_margin_um: float = Field(
        300.0,
        ge=0.0,
        description=(
            "An object whose centre is this close to the wall, or past it, is left out: "
            "the meniscus and the glass past the wall are dark."
        ),
    )
    max_per_well: int = Field(
        24,
        ge=1,
        le=48,
        description="The most objects kept in a well, the deepest first.",
    )

    @field_validator("detector_params")
    @classmethod
    def _the_detectors_parameters_are_its_own(
        cls, value: dict[str, JsonValue]
    ) -> dict[str, JsonValue]:
        """Validate the table against ``DarkObjectParams``, whose problem is named after the key.

        A ``true`` would be read by pydantic as 1.0, so a boolean is refused here (FM-128).
        """
        from smc.selection.dark_objects import DarkObjectParams

        problem = ""
        for key, item in value.items():
            if isinstance(item, bool):
                problem = f"detector_params: {key} must be a number, not a boolean"
                break
        if not problem:
            try:
                DarkObjectParams.model_validate(value)
            except ValidationError as exc:
                first = exc.errors()[0]
                where = (
                    ".".join(str(part) for part in first["loc"]) or "detector_params"
                )
                problem = f"detector_params: {where}: {first['msg']}"
        if problem:
            # Raised outside the handler: nothing here keeps the model's error (FM-98).
            raise ValueError(problem)
        return value

    @model_validator(mode="after")
    def _the_band_has_a_width(self) -> WellObjectsParams:
        if not self.max_diameter_um > self.min_diameter_um:
            raise ValueError(
                f"max_diameter_um ({self.max_diameter_um:g}) must exceed min_diameter_um "
                f"({self.min_diameter_um:g}): no object fits the band"
            )
        return self


class _WellFrames:
    """One well's frames, read one at a time, with what could not be read said in words.

    ``well_picture`` takes an iterable so that a well's hundreds of frames are held only as
    its canvas. A frame that cannot be read (a file missing, cut short, of another shape,
    FM-73) leaves its pixels unimaged and its problem in ``notes``, the run folder scrubbed
    from it (FM-50); ``read`` counts the frames that were, so that a well with none is told
    from a well with no object.
    """

    def __init__(self, scan: Scan, well: str, run_dir: Path, notes: list[str]) -> None:
        self._scan = scan
        self._well = well
        self._run_dir = run_dir
        self._notes = notes
        self.read = 0

    def __iter__(self) -> Iterator[tuple[npt.NDArray[np.generic], float, float]]:
        from smc.data import DatasetError
        from smc.data.draw import scrub_run_folder

        for frame in self._scan.frames(self._well):
            pixels = None
            problem = ""
            try:
                pixels = self._scan.image(frame)
            except DatasetError as exc:
                problem = scrub_run_folder(str(exc), self._run_dir)
            if pixels is None:
                self._notes.append(problem)
                continue
            self.read += 1
            yield pixels, frame.x_um, frame.y_um


class WellObjectsPlugin:
    """Proposes the objects of each scanned well from its stitched picture."""

    name = _NAME
    summary = "Propose the objects (embryos) of each scanned well: dark parts of its stitched picture."
    Params = WellObjectsParams
    Result = WellObjectsResult
    requires: tuple[type, ...] = ()
    provides = "well-objects"
    reads: tuple[str, ...] = ("scan",)
    reads_optional: tuple[str, ...] = ()
    #: Never drives the stand, so ``smc run well-objects --offline`` runs it on a recorded scan.
    offline: ClassVar[bool] = True

    def run(
        self,
        microscope: Microscope,
        params: WellObjectsParams,
        ctx: RunContext,
    ) -> WellObjectsResult:
        """The objects of every well the scan holds, in the scan's order, deepest first in a well.

        Raises:
            PluginRunError: The document does not hold a usable scan, or its camera's
                matrix cannot place a frame.
            StopRequested: The operator stopped it, between two wells.
        """
        from smc.data import DatasetError, load_scan
        from smc.plugins.well_objects.find import find_objects, well_picture
        from smc.selection.dark_objects import DarkObjectParams

        detection = DarkObjectParams.model_validate(params.detector_params)
        used = AlgorithmUse(
            name=params.detector, params=detection.model_dump(mode="json")
        )
        if ctx.dry_run:
            return self.Result(
                detector=used,
                objective=None,
                wells=(),
                objects=(),
                notes=(DRY_RUN_NOTE,),
                assumed=_ASSUMED,
            )

        problem = ""
        try:
            scan = load_scan(ctx.run_doc)
        except DatasetError as exc:
            problem = str(exc)
        if problem:
            # Raised outside the handler: nothing here keeps the loader's error (FM-98).
            raise PluginRunError(_NAME, problem)

        notes: list[str] = []
        objects: list[WellObject] = []
        for done, well in enumerate(scan.wells):
            ctx.raise_if_stopped()
            geometry = scan.geometry[well]
            frames = _WellFrames(scan, well, ctx.run_dir, notes)
            problem = ""
            try:
                picture = well_picture(
                    frames, well=geometry, matrix_um_per_px=scan.matrix_um_per_px
                )
            except ValueError as exc:
                problem = f"well {well}: {exc}"
            if problem:
                # Raised outside the handler: nothing here keeps the geometry's error (FM-98).
                raise PluginRunError(_NAME, problem)
            if frames.read == 0:
                notes.append(f"{well}: no frame read: nothing proposed")
            else:
                objects.extend(find_objects(picture, well=geometry, params=params))
            ctx.progress(done + 1, len(scan.wells), well)

        return self.Result(
            detector=used,
            objective=scan.result.objective,
            wells=scan.wells,
            objects=tuple(objects),
            notes=tuple(notes),
            assumed=_ASSUMED,
        )
