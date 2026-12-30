"""The demo-sample stand with the cells the 10x sees as dark things, for ``ui_snap``'s choice states (m5 §34 D13, #947).

The operator's tool stops at the choice of the fields only when ``dark-objects`` finds objects and
``low-mag-survey`` keeps a field among them. On the demo's own sample it does neither: the cells
are bright, and the glass (texture 40 over noise 20) reads rough on every tile of a 10x frame, so
the survey bans every field (measured for #947: ``chose no field in any well (21 dark-object cells
found)``). The sample is adjusted, never the algorithm's defaults: the cells dark (the profile's
``[sample] cell_intensity``) and the glass smoother (``texture_std`` 20 over ``noise_std`` 55,
which the profile cannot say) on the 10x's frames, the only ones the survey reads; the 40x's
frames keep the demo's own glass, over which the recipe's check of the scan objective's kept
calibration reads the field with room (#1025). The server and the seed of the camera calibrations
that ``ui_snap`` runs for its scan states are started through this file, so that the glass is the
same in both and in the calibrations the recipe checks; the pytest walks of the tool
(``tests/test_recipe_ten_x_end_demo.py`` and those that share its sample) call ``smooth_glass``,
so that they draw the same glass (#1119).

    python scripts/dev/ui_snap_dark.py serve <smc.cli arguments>
    python scripts/dev/ui_snap_dark.py seed <profile> <scratch.json> [--no-times]

``serve`` is ``python -m smc.cli <arguments>`` over that glass, with a fake model server in the
same process (m5 §41 D11): the cell model's classes over the editor's 40x frame come from the dark
cells the frame shows, through the real client, thread and page, with no torch. ``seed`` keeps a camera
calibration at the map objective and at the scan objective of the profile (the stand keeps them in
``SMC_STAND_DATA``), as ``/ui-check``'s other servers' seed does for the 10x alone: version 7 of the
recipe checks the scan objective's kept calibration before it measures the plate's shift. It also
keeps times of a finished run of the recipe **made up for the picture** (60 s a step, two wells: no
run took them), so that the rail of ``tool-going-scan`` draws a time (m5 §40.4). ``--no-times``
keeps the calibrations alone: a person who walks the stand (``walk_stand.py``) must see no time
left, as on a first run at a stand (#1215).

Nothing here moves anything but the simulator: the profile is the repository's ``demo-sample``
(or ``demo-sample-rough``, the same over a ``FakeCore`` that misbehaves, #1066) with a copy of its
``[sample]`` keys, and ``ui_snap`` has refused any other stand before it gets here.
"""

from __future__ import annotations

import functools
import os
import sys
from pathlib import Path
from typing import Any

#: The glass the survey reads as smooth, on the 10x's frames, the only ones it reads: a texture of
#: 20 over a noise of 60 reads 0.25 against the 0.32 limit (measured for #946). 55 and not 60
#: since #1044, when a well swept with one snap fewer failed the camera calibration at 60: every
#: snap draws the next noise of one generator, and no verdict may rest on one draw.
TEXTURE_STD = 20.0
NOISE_STD = 55.0
#: The glass of a frame the survey never reads: a pixel under ``FINE_PIXEL_UM`` is the scan
#: objective's (the demo's 40x draws 0.25 um, its 10x 1.0 um), and the demo's own glass is drawn
#: there. The 40x's check of the kept calibration correlates a frame with itself moved by 128 px;
#: over the survey's glass at B2's centre its peaks stood 1.3 to 2.0 times the next for 1.5 asked
#: (measured for #1025: 8 draws of 120 under the bound, and the turn it read reached 0.5 degrees),
#: which cost a run in several the states after it. Over this glass they stand 3.3 to 7 times the
#: next, turned within 0.2 degrees, up to 10 um out of focus.
FINE_PIXEL_UM = 0.5
FINE_TEXTURE_STD = 40.0
FINE_NOISE_STD = 20.0
USAGE = (
    "usage: ui_snap_dark.py serve <smc.cli arguments> | "
    "seed <profile> <scratch.json> [--no-times]"
)


def smooth_glass() -> None:
    """Draw the demo's glass the survey reads as smooth on the 10x's frames and its own on the 40x's: in this process only.

    The glass is the sample's ``texture_std`` and ``noise_std``, which a profile cannot say, so
    ``sample_stand.PlateSample`` is replaced by a subclass whose ``render`` takes the fine glass
    for the one call of a frame with a pixel under ``FINE_PIXEL_UM``. The texture is the same
    tiles of the same seed either way: only its amplitude and the noise differ, so a feature
    stays where it is and the plate's walls and cells are as they were. The subclass is of the
    sample's own class and not of what ``sample_stand.PlateSample`` is bound to now, so that a
    second call replaces the first and never subclasses its ``functools.partial``.
    """
    from smc.testing import sample_stand, synthetic

    class Glass(synthetic.PlateSample):
        def render(self, *args: Any, pixel_size_um: float, **kwargs: Any) -> Any:
            if pixel_size_um >= FINE_PIXEL_UM:
                return super().render(*args, pixel_size_um=pixel_size_um, **kwargs)
            coarse = self.texture_std, self.noise_std
            self.texture_std, self.noise_std = FINE_TEXTURE_STD, FINE_NOISE_STD
            try:
                return super().render(*args, pixel_size_um=pixel_size_um, **kwargs)
            finally:
                self.texture_std, self.noise_std = coarse

    sample_stand.PlateSample = functools.partial(  # type: ignore[attr-defined,assignment]
        Glass, texture_std=TEXTURE_STD, noise_std=NOISE_STD
    )


def fake_cell_models() -> None:
    """Answer the cell model's calls from a fake server in this process (m5 §41 D11): no torch, no network.

    Behind the real model's card, the detector finds the dark discs the 40x draws and labels each
    (``DarkCellsDetector``), so that the real client, thread and page are what the walk looks at.
    The plugins ask the address in ``SMC_MODEL_SERVER``, set here to the fake's own, and reach it
    through ``served.open_wire``, replaced here: ``FakeModelServer.install`` does the same for a
    test, with a ``monkeypatch`` to put it back, which a server that ends with its process does
    not need.
    """
    from smc.inference import served
    from smc.inference.cards import model_card
    from smc.testing import DarkCellsDetector, FakeModelServer, stub_model

    card = model_card("cell-classes-v2")
    server = FakeModelServer(
        {
            card.name: stub_model(
                DarkCellsDetector(),
                name=card.name,
                weights_sha256=card.weights_sha256,
                preprocessing=card.preprocessing,
            )
        }
    )
    os.environ[served.SERVER_ENV] = server.address
    served.open_wire = lambda address: server


def serve(arguments: list[str]) -> int:
    """``smc <arguments>`` over the smoother glass and the fake model server; the exit code ``smc`` gives."""
    smooth_glass()
    fake_cell_models()
    from smc.cli import main as smc_main

    sys.argv = ["smc", *arguments]
    smc_main()
    return 0


def made_up_times(profile: str) -> None:
    """Keep, in the stand's store, times of a finished run of ``plate-to-nis`` that no run took: 60 s a step and two wells, for the picture of the rail (m5 §40.4)."""
    from datetime import datetime, timezone

    from smc.plugins.kept_times import RecipeTimes, keep_times
    from smc.recipes.plate_to_nis import PLATE_TO_NIS

    keep_times(
        RecipeTimes(
            profile=profile,
            recipe=PLATE_TO_NIS.name,
            recipe_version=PLATE_TO_NIS.version,
            ended_utc=datetime.now(timezone.utc),
            wells=2,
            seconds={step.key: 60.0 for step in PLATE_TO_NIS.steps},
        )
    )


def seed(profile: Path, scratch: Path, *, times: bool = True) -> int:
    """Keep a camera calibration at the profile's map objective and at its scan objective, and then, when ``times``, the times made up for the picture; ``0`` when all were kept, ``1`` with the reason on stderr when a calibration was not."""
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
        # The rough Ti2-E's XY travels as the demo's does (m1 §8 D23), so it is hurried too;
        # only an XY that has the property is written.
        if stand.core.hasProperty("XY", "Velocity"):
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
    if times:
        made_up_times(loaded.microscope.name)
    return 0


def main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[0] == "serve":
        return serve(argv[1:])
    if len(argv) == 3 and argv[0] == "seed":
        return seed(Path(argv[1]), Path(argv[2]))
    if len(argv) == 4 and argv[0] == "seed" and argv[3] == "--no-times":
        return seed(Path(argv[1]), Path(argv[2]), times=False)
    print(USAGE, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
