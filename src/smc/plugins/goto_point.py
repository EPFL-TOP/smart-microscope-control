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
* **A Z the stand will not take is refused before anything moves**: half a move (XY there, Z
  not) would leave the operator at a plane nobody chose. A stand with no focus drive, a Z
  outside the soft limits and a frame of Z in doubt (the Zeiss before its first turn) are all
  refused before the autofocus is switched off, in the layer's words (m4 §15.4 D11). The
  layer's own gate still judges the Z move when it is sent.
* **While the frame of Z is in doubt, a Z the drive already reads is not sent**: the click
  goes in XY, the result's ``z_um`` is ``None`` and ``assumed`` says what Z read. A mark at any
  other Z is refused, never reached by a jog in its place: nothing proves that its Z was read
  in this frame (FM-361).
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

#: How near the Z asked the drive must read, while the frame of Z is in doubt, for the Z move
#: to be left out. Assumed: a drive at rest reads within it (m4 §15.4 D11).
Z_ALREADY_THERE_UM = 0.5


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
    ``None`` when Z was not moved: not asked, or already there while the frame of Z is in
    doubt, which ``assumed`` then says. ``autofocus_switched_off`` is true when an engaged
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
            SafetyRefusedError: The target is outside the soft limits, or a Z was asked
                while the frame of Z is in doubt and the drive does not read it already;
                nothing was moved. The layer's errors are not caught (FM-64).
        """
        stage = microscope.require(XYStage)
        focus = microscope.get(ZStage)
        if params.z_um is not None and focus is None:
            raise PluginRunError(
                _NAME,
                "a Z was asked and this stand has no focus drive: leave z_um out to "
                "move XY only",
            )
        z_line: str | None = None
        if params.z_um is not None:
            assert focus is not None  # refused above
            z_line = _z_already_there(microscope, focus, params.z_um)
            if z_line is None:
                # A question, before the autofocus and XY are touched; the gate in
                # ``move_to_um`` judges the move again when it is sent.
                microscope.check_z_target_um(params.z_um)
        where = f"({params.x_um:.1f}, {params.y_um:.1f}) µm"
        ctx.raise_if_stopped()
        switched_off = switch_off_before_move(microscope, ctx, where)
        landed = stage.move_to_um(params.x_um, params.y_um)
        z_landed: float | None = None
        if params.z_um is not None and z_line is None:
            assert focus is not None  # refused above
            # Between the two moves: a STOP pressed during the XY travel does not send Z.
            ctx.raise_if_stopped()
            z_landed = focus.move_to_um(params.z_um, keep_autofocus=False)

        assumed = [_SWITCHED_OFF_LINE] if switched_off else []
        if z_line is not None:
            assumed.append(z_line)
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


def _z_already_there(microscope: Microscope, focus: ZStage, z_um: float) -> str | None:
    """The ``assumed`` line of a Z that is not sent because the drive reads it already; ``None``: it is sent.

    Only while the frame of Z is in doubt, where the layer refuses every absolute Z. The two
    numbers may be of different frames (a mark kept from before a power-on): the comparison can
    only lead to not moving Z, as a point with no Z does, and the line says what was read. It
    never picks a Z to send (m4 §15.4 D11, FM-361). In an absolute frame, or with none
    declared, the Z is sent even to where it is.
    """
    frame = microscope.z_frame()
    if frame is None or frame.absolute:
        return None
    here_um = focus.position_um()
    # A read that is no number is near nothing: NaN compares false (FM-104).
    if not abs(here_um - z_um) <= Z_ALREADY_THERE_UM:
        return None
    return (
        f"Z was not moved: it already reads {here_um:.2f} µm, the {z_um:.2f} µm asked, and "
        f"the frame of Z is in doubt, so an absolute Z move is refused"
    )
