"""``goto-point`` drives the stage to a stage point, and to its Z when one is given (timelapse §3.2, D25).

The operator's tool sends it when Drive is armed and a mark is clicked (D3): a mark is a
stage point and the Z the map read with its field, so the tool needs no plate, no well and no
objective frame to reach it. It keeps goto-well's rules for a move (m3 §5):

* **One absolute XY move, the layer's guards the guards.** An absolute move is not
  jog-guarded (crossing a plate is legitimate travel) but a target outside the soft limits is
  refused by the layer and cannot be forced. Nothing is caught here, so a refusal, a halt and a
  device fault reach the runner, which records the stage ``failed`` and raises again (FM-64).
* **An engaged autofocus is switched off and read back before the move** (FM-223, m3 §5.6 D1):
  a lock carried across a well's wall drives Z to the plane its offset names in the next well,
  unguarded; goto-well's own ``switch_off_before_move`` does it. The Z move then goes with
  ``keep_autofocus=False``: the mark's Z is the plane to reach, not one for a lock to re-find.
* **The result is where the stage says it is**, read once after arrival (FM-85), with the
  target beside it, so a stage that stopped short shows. In a dry run nothing moved and the
  result says so, as goto-well's does.
* **A Z with no focus drive is refused before anything moves**: half a move (XY there, Z not)
  would leave the operator at a plane nobody chose, and the record would not say so.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import Field

from smc.hardware.capabilities import XYStage, ZStage
from smc.plugins.api import PluginParams, PluginResult, RunContext
from smc.plugins.errors import PluginRunError
from smc.plugins.goto_well import switch_off_before_move

if TYPE_CHECKING:
    from smc.hardware.microscope import Microscope

__all__ = ["GotoPointParams", "GotoPointPlugin", "GotoPointResult"]

_NAME = "goto-point"

#: The last ``assumed`` line of a dry run: goto-well's words.
_DRY_LINE = "dry run: the stage did not move; x_um and y_um are the target"

#: The first ``assumed`` line of a run that switched the autofocus off, so that the page's
#: strip shows it (goto-well's rule, m3 §5.6 D1).
_SWITCHED_OFF_LINE = (
    "the autofocus was switched off before the move, so that no lock crossed a "
    "well's wall: engage it again at the point"
)


class GotoPointParams(PluginParams):
    """The stage point to go to, in µm, and its focus when one is given."""

    x_um: float = Field(description="The stage's X to go to, in µm.")
    y_um: float = Field(description="The stage's Y to go to, in µm.")
    z_um: float | None = Field(
        None,
        description=(
            "The focus drive's Z to go to, in µm, after the XY move; left out, Z is "
            "not moved."
        ),
    )


class GotoPointResult(PluginResult):
    """Where the stage was sent and where it arrived, in µm.

    ``target_um`` is ``(x, y, z)`` as asked, ``z`` ``None`` when Z was not asked. ``x_um``,
    ``y_um`` and ``z_um`` are the readbacks after arrival, each read once (FM-85); ``z_um`` is
    ``None`` when Z was not moved. ``autofocus_switched_off`` is true when an engaged
    autofocus was switched off before the move.
    """

    target_um: tuple[float, float, float | None]
    x_um: float
    y_um: float
    z_um: float | None
    autofocus_switched_off: bool = False


class GotoPointPlugin:
    """Moves the XY stage to a point, then the focus drive to its Z when one is given."""

    name = _NAME
    summary = (
        "Drive the stage to a stage point in µm, and the focus to its Z when one is "
        "given: what the operator's tool sends for a mark."
    )
    Params = GotoPointParams
    Result = GotoPointResult
    requires: tuple[type, ...] = (XYStage,)
    provides = "goto-point"
    reads: tuple[str, ...] = ()
    reads_optional: tuple[str, ...] = ()

    def run(
        self,
        microscope: Microscope,
        params: GotoPointParams,
        ctx: RunContext,
    ) -> GotoPointResult:
        """Send one absolute XY move, then the Z move when ``z_um`` is given, and report the readbacks.

        Raises:
            PluginRunError: A Z was asked of a stand with no focus drive, or an engaged
                autofocus could not be switched off; nothing was moved.
            StopRequested: The operator stopped it before the move was sent.
            SafetyRefusedError: The target is outside the soft limits; the stage did not
                move. The layer's errors are not caught (FM-64).
        """
        stage = microscope.require(XYStage)
        focus = microscope.get(ZStage)
        if params.z_um is not None and focus is None:
            raise PluginRunError(
                _NAME,
                "a Z was asked and this stand has no focus drive: leave z_um out to "
                "move XY only",
            )
        where = f"({params.x_um:.1f}, {params.y_um:.1f}) µm"
        ctx.raise_if_stopped()
        switched_off = switch_off_before_move(microscope, ctx, where)
        landed = stage.move_to_um(params.x_um, params.y_um)
        z_landed: float | None = None
        if params.z_um is not None:
            assert focus is not None  # refused above
            # Between the two moves: a STOP pressed during the XY travel does not send Z.
            ctx.raise_if_stopped()
            z_landed = focus.move_to_um(params.z_um, keep_autofocus=False)

        assumed = [_SWITCHED_OFF_LINE] if switched_off else []
        if ctx.dry_run:
            # D25's words, goto-well's: a skipped Z move returns its target too.
            assumed.append(_DRY_LINE)
        return GotoPointResult(
            target_um=(params.x_um, params.y_um, params.z_um),
            x_um=landed.x_um,
            y_um=landed.y_um,
            z_um=z_landed,
            autofocus_switched_off=switched_off,
            assumed=tuple(assumed),
        )
