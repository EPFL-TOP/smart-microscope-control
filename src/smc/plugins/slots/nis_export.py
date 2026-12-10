"""The NIS-Elements export slot: the route as a file for the Nikon software (m3 §3.5)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field, SerializerFunctionWrapHandler, model_serializer

from smc.plugins.api import PluginResult

__all__ = ["NisExportResult"]


class NisExportResult(PluginResult):
    """The export that was written: its file, its positions and how Z was carried.

    ``file`` is relative to the run folder, POSIX, for the default
    ``nis-export/<token>.xml``, and the absolute POSIX path of an ``out`` the
    operator named, wherever it is (a folder NIS-Elements reads; it may name the
    person's account, FM-50, and that is accepted here). ``z_mode`` says what the
    export holds for Z: the stage's ``z``, the autofocus's ``pfs-offset``, or
    ``none``.

    ``offset_um`` is the plate's shift between the objective the positions were found
    with and the one they are imaged with, added to every position of the list (m3 §34
    D10); ``None`` when none was applied, and then left out of the written result, so
    that an older smc reads it (FM-107). ``assumed`` says why, on its second line.
    """

    file: str
    positions: int = Field(ge=0)
    z_mode: Literal["z", "pfs-offset", "none"]
    offset_um: tuple[float, float] | None = None

    @model_serializer(mode="wrap")
    def _leave_out_an_offset_not_applied(
        self, handler: SerializerFunctionWrapHandler
    ) -> dict[str, Any]:
        # An export with no shift is written exactly as before the field existed (FM-107).
        data: dict[str, Any] = handler(self)
        if self.offset_um is None:
            data.pop("offset_um", None)
        return data
