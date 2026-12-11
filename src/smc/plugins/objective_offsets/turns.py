"""A turn of the turret that a measurement can trust, for the tools that turn over a loaded plate (m3 §20.6, §34 D6).

``objective-offsets`` turned this way first; ``objective-shift`` turns the same way, once
per edge, so the turn and the warning that says where the turret was left are shared and
name the **stage** (the plugin whose run it is), as ``plate_walls.loop``'s functions do.
The texts are ``objective-offsets``' own, byte for byte, with its name replaced by the
stage's.
"""

from __future__ import annotations

import math

from smc.hardware.capabilities import ObjectiveTurret, ZStage
from smc.hardware.errors import SafetyRefusedError
from smc.plugins.api import RunContext
from smc.plugins.errors import PluginRunError

__all__ = ["Z_STILL_S", "Z_STILL_UM", "turn_checked", "warn_turret_left"]

#: After a turn, Z is read twice this many seconds apart and may not move more
#: than ``Z_STILL_UM``: m2 §8.11 D2's ``TURN_Z_SETTLE_S`` and ``TURN_Z_STILL_UM``,
#: copied with that reference because a plugin never imports a backend. Chosen,
#: not measured.
Z_STILL_S = 0.1
Z_STILL_UM = 0.5


def turn_checked(
    stage: str,
    turret: ObjectiveTurret,
    z_stage: ZStage | None,
    target: str,
    ctx: RunContext,
) -> float | None:
    """Turn to ``target``, check the turret says so and that Z is still; Z after the turn, ``None`` without a focus drive.

    The layer's own confirmation of the turn is given (``confirm=True``, which
    the tool has the operator's word for). Then the turret's readback must be
    the target (FM-167, FM-188: a turret whose label lags, or that did not turn,
    would give another objective's frames a target's name), and Z, which the
    Ti2-E moves on a turn by itself, must be still: two reads ``Z_STILL_S``
    apart may differ by ``Z_STILL_UM`` at most (m2 §8.11 D2). A Z read that
    raises is not caught: it is not "still".
    """
    problem = ""
    try:
        turret.select(target, confirm=True)
    except SafetyRefusedError as exc:
        problem = f"the turn to {target} was refused: {exc}"
    if problem:
        # Raised outside the handler: nothing here keeps the layer's error (FM-98).
        raise PluginRunError(stage, problem)

    now = turret.current()
    if now != target:
        raise PluginRunError(
            stage,
            f"the turret reads {now} after the turn to {target}: it did not turn, "
            "or its label lags (m2 §8.11 D3); nothing was measured with "
            f"{target}",
        )
    if z_stage is None:
        return None
    first = z_stage.position_um()
    ctx.wait_s(Z_STILL_S)
    second = z_stage.position_um()
    # A read that is not a number is refused first: a NaN compares false with
    # everything, so `abs(nan) > bound` would call it still and start the walk at
    # an unknown Z (FM-104, FM-195).
    if not (math.isfinite(first) and math.isfinite(second)):
        raise PluginRunError(
            stage,
            f"Z reads {first!r} and {second!r} µm after the turn to {target}: a Z "
            f"that is not a number is not a still Z; nothing was measured with "
            f"{target}",
        )
    if abs(second - first) > Z_STILL_UM:
        raise PluginRunError(
            stage,
            f"Z moved from {first:.2f} to {second:.2f} µm within {Z_STILL_S:g} s "
            f"after the turn to {target}: the stand was still moving it; nothing "
            f"was measured with {target}",
        )
    return second


def warn_turret_left(stage: str, ctx: RunContext, turret: ObjectiveTurret) -> None:
    """Say which objective the turret was left at, reading it in a ``try`` of its own.

    A read that fails must not hide the error already on its way: the caller
    re-raises that one, whatever happens here.
    """
    try:
        label = turret.current()
    except Exception:
        label = "unknown"
    ctx.logger.warning("%s: the turret is left at %s, not turned back", stage, label)
