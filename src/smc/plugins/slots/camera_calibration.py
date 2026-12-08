"""The camera-calibration slot: how the camera's pixels map to the stage (m3 §3.3).

Camera calibration measures the matrix of ``smc.plugins.geometry`` once per
objective and camera setting; the scan plan and the cells stage read it when it
exists and fall back to an assumed upright camera when it does not.
"""

from __future__ import annotations

from typing import Any

from pydantic import (
    Field,
    SerializationInfo,
    SerializerFunctionWrapHandler,
    model_serializer,
    model_validator,
)

from smc.plugins.api import PluginResult
from smc.plugins.geometry import Matrix2
from smc.plugins.slots.base import SlotValue

__all__ = ["CameraCalibration", "FieldTried"]


class FieldTried(SlotValue):
    """One field a search tried, where the stage read it was, and why it was passed over (m3 §32.4).

    ``x_um``, ``y_um`` are the stage's readback on arriving, not the target. ``why``
    is one word of the search's own (``dark or flat``, ``saturated``, ``left the
    sample``, ``no usable shift``, and for a measurement that went through and was
    read weakly ``sparse field``, ``scales differ``, ``no return check``, m3
    §32.10) and ``None`` on the field the calibration was made on, which is the
    last one tried.
    """

    x_um: float
    y_um: float
    why: str | None = None


class CameraCalibration(PluginResult):
    """The measured camera matrix, with how well it was measured.

    ``image_shape_px`` is ``(height, width)`` at the time of the measurement: a
    binning change makes the calibration inapplicable (§7). ``pixel_size_um``
    is ``sqrt(|det M|)``; ``rotation_deg`` and ``mirrored`` follow the
    convention of ``smc.plugins.geometry``. ``residual_um`` and ``response``
    are the correlation's (§4); ``return_error_um`` is the distance, in µm,
    between the start and the content after the return, and ``None`` when
    the measurement was reused (``reused_from`` names the run it came from)
    or when the frame after the return did not correlate: unknown, not zero.

    ``well`` and ``fields_tried`` say a search chose the field (m3 §32.4): the
    well it looked in and every field it tried, in order, the last one being where
    the calibration was made. Both are unset, and left out of the dump, for a
    calibration measured where the operator put the stage; a reuse keeps those of
    the measurement it copies.
    """

    objective: str | None
    image_shape_px: tuple[int, int]
    matrix_um_per_px: Matrix2
    pixel_size_um: float = Field(gt=0.0)
    rotation_deg: float = Field(ge=-180.0, le=180.0)
    mirrored: bool
    residual_um: float = Field(ge=0.0)
    response: float = Field(ge=0.0, le=1.0)
    return_error_um: float | None = Field(ge=0.0)
    step_um: float = Field(gt=0.0)
    reused_from: str | None = None
    well: str | None = None
    fields_tried: tuple[FieldTried, ...] = ()

    @model_validator(mode="after")
    def _the_last_field_is_where_it_calibrated(self) -> CameraCalibration:
        if (self.well is None) != (not self.fields_tried):
            raise ValueError(
                "well and fields_tried go together: a search names the well it "
                "looked in and the fields it tried, or neither"
            )
        if not self.fields_tried:
            return self
        *passed_over, last = self.fields_tried
        if last.why is not None:
            raise ValueError(
                "the last of fields_tried is the field the calibration was made "
                "on and has no why"
            )
        if any(field.why is None for field in passed_over):
            raise ValueError(
                "every field of fields_tried before the last was passed over and "
                "has a why"
            )
        return self

    @model_serializer(mode="wrap")
    def _leave_out_a_search_not_made(
        self, handler: SerializerFunctionWrapHandler, info: SerializationInfo
    ) -> dict[str, Any]:
        # A calibration with no search is written exactly as before the two fields
        # existed, so an older smc still reads it: its model refuses a key it does
        # not know (FM-107), and SCHEMA_VERSION stays 1. One with a search is
        # refused by an older smc, as intended. The validator keeps the two together.
        data: dict[str, Any] = handler(self)
        if self.well is None:
            data.pop("well", None)
            data.pop("fields_tried", None)
        return data
