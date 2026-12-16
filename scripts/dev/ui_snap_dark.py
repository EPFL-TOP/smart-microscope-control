"""The demo-sample stand with the cells the 10x sees as dark things, for ``ui_snap``'s choice states (m5 §34 D13, #947).

The operator's tool stops at the choice of the fields only when ``dark-objects`` finds objects and
``low-mag-survey`` keeps a field among them. On the demo's own sample it does neither: the cells
are bright, and the glass (texture 40 over noise 20) reads rough on every tile of a 10x frame, so
the survey bans every field (measured for #947: ``chose no field in any well (21 dark-object cells
found)``). ``tests/test_recipe_ten_x_end_demo.py`` adjusts the sample, never the algorithm's
defaults: the cells dark (the profile's ``[sample] cell_intensity``) and the glass smoother
(``texture_std`` 20 over ``noise_std`` 55, which the profile cannot say). The server and the seed
of the camera calibrations that ``ui_snap`` runs for its scan states are started through this
file so that the glass is the same in both, and in the calibrations the recipe checks.

    python scripts/dev/ui_snap_dark.py serve <smc.cli arguments>
    python scripts/dev/ui_snap_dark.py seed <profile> <scratch.json>

``serve`` is ``python -m smc.cli <arguments>`` over that glass. ``seed`` keeps a camera
calibration at the map objective and at the scan objective of the profile (the stand keeps them in
``SMC_STAND_DATA``), as ``/ui-check``'s other servers' seed does for the 10x alone: version 7 of the
recipe checks the scan objective's kept calibration before it measures the plate's shift.

Nothing here moves anything but the simulator: the profile is the repository's ``demo-sample``
with a copy of its ``[sample]`` keys, and ``ui_snap`` has refused any other stand before it gets
here.
"""

from __future__ import annotations

import functools
import sys
from pathlib import Path

#: The glass the survey reads as smooth (``tests/test_recipe_ten_x_end_demo.py``'s ``TEXTURE_STD``
#: and ``NOISE_STD``: a texture of 20 over a noise of 60 reads 0.25 against the 0.32 limit; the
#: walks draw 55 since #1044, which their docstring explains).
TEXTURE_STD = 20.0
NOISE_STD = 55.0
USAGE = (
    "usage: ui_snap_dark.py serve <smc.cli arguments> | seed <profile> <scratch.json>"
)


def smooth_glass() -> None:
    """Draw the demo's glass with the texture and the noise the survey reads as smooth: in this process only."""
    from smc.testing import sample_stand

    sample_stand.PlateSample = functools.partial(  # type: ignore[misc]
        sample_stand.PlateSample, texture_std=TEXTURE_STD, noise_std=NOISE_STD
    )


def serve(arguments: list[str]) -> int:
    """``smc <arguments>`` over the smoother glass; the exit code ``smc`` gives."""
    smooth_glass()
    from smc.cli import main as smc_main

    sys.argv = ["smc", *arguments]
    smc_main()
    return 0


def seed(profile: Path, scratch: Path) -> int:
    """Keep a camera calibration at the profile's map objective and at its scan objective; ``0`` when both were kept, ``1`` with the reason on stderr when one was not."""
    smooth_glass()
    from smc.hardware import Microscope
    from smc.hardware.capabilities import ObjectiveTurret
    from smc.hardware.profile import Profile
    from smc.plugins import load, parse_params, run_plugin
    from smc.run import StageStatus

    loaded = Profile.load(profile)
    labels = [loaded.recipe.scan_objective, loaded.recipe.map_label]
    if any(label is None for label in labels):
        print("the profile names no map and scan objectives", file=sys.stderr)
        return 1
    entry = load("camera-calibration")
    stand = Microscope.open(loaded)
    try:
        # The demo moves at 10 mm/s, and a registration from the walls would take minutes.
        stand.core.setProperty("XY", "Velocity", "100000")
        turret = stand.require(ObjectiveTurret)
        for label in labels:
            turret.select(str(label), confirm=True)
            record = run_plugin(
                entry.plugin,
                stand,
                parse_params(entry.plugin.Params, []),
                scratch,
                plugin_version=entry.version,
            )
            if record.status is not StageStatus.done:
                print(
                    f"camera-calibration at {label} ended {record.status.value}: "
                    f"{record.error}",
                    file=sys.stderr,
                )
                return 1
    finally:
        stand.close()
    return 0


def main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[0] == "serve":
        return serve(argv[1:])
    if len(argv) == 3 and argv[0] == "seed":
        return seed(Path(argv[1]), Path(argv[2]))
    print(USAGE, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
