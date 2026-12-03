"""The demo stand with offsets between its objectives, for the tests of m3 §18 (#340).

Not a test module: ``goto-well`` and ``scan-plan`` both open the demo devices on a
profile whose ``[objectives]`` is filled, so that the profile, the facade, the
turret and the plugin are all in the path (FM-124). The values are the design's
worked example: the 20X is the reference, the 10X at ``(5.0, -2.5)`` and the 40X
at ``(-32.5, 9.75)``, which makes the shift 10X -> 40X ``(-37.5, 12.25)``,
anisotropic and far above goto-well's 0.02 µm tolerance (FM-73). The demo
turret's labels are ``Nikon 40X Plan Fluor ELWD``, ``Nikon 10X S Fluor`` (in
place at open), ``Objective-2``, ``Nikon 20X Plan Fluor ELWD``, ``Objective-4``
and ``Objective-5`` (measured on ``Microscope.open(Profile.demo())``).
"""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path

from smc.hardware import Microscope
from smc.hardware.capabilities import ObjectiveTurret
from smc.hardware.profile import Profile
from smc.plugins import run_plugin
from smc.plugins.camera_calibration.plugin import (
    CameraCalibrationParams,
    CameraCalibrationPlugin,
)
from smc.plugins.slots import CameraCalibration
from smc.run import RunDocument, StageStatus, write_stage

TEN = "Nikon 10X S Fluor"
TWENTY = "Nikon 20X Plan Fluor ELWD"
FORTY = "Nikon 40X Plan Fluor ELWD"
MEASURED = "2026-11-12, session 3 (#400)"

SHIFT_TEN_TO_FORTY = (-37.5, 12.25)
#: What a run logs and keeps when the offset between two objectives is not measured.
NOT_MEASURED = (
    "the offset between {origin} and {target} is not measured (the profile's "
    "[objectives]): the positions are {origin}'s, not corrected"
)


def profile_with_offsets(*, forty: bool = True) -> Profile:
    """``Profile.demo()`` with the 20X as reference, the 10X measured and the 40X too unless ``forty`` is false."""
    offsets: dict[str, dict[str, object]] = {
        TEN: {"xy_offset_um": [5.0, -2.5], "z_offset_um": -1.25, "measured": MEASURED}
    }
    if forty:
        offsets[FORTY] = {"xy_offset_um": [-32.5, 9.75], "measured": MEASURED}
    return Profile.model_validate(
        {
            **Profile.demo().model_dump(),
            "objectives": {"reference": TWENTY, "offsets": offsets},
        }
    )


@contextmanager
def opened(profile: Profile, *, dry_run: bool = False) -> Iterator[Microscope]:
    """The demo stand on ``profile``, closed afterwards, as ``demo_microscope`` is."""
    microscope = Microscope.open(profile, dry_run=dry_run)
    try:
        yield microscope
    finally:
        microscope.close()


def reuse_of_an_older_measurement(
    profile: Profile, source: Path, folder: Path
) -> tuple[Path, str, str]:
    """``source``'s calibration reused into a document of its own, a week after it was measured: that document, the measurement's time and the copy's (#735).

    The measurement is moved back a week in a copy of ``source``, so that the two times
    differ by days and a reader that dates the reuse by its own record cannot pass by
    both being in the same second. The reuse is the tool's own (``camera-calibration``
    with ``from_run_doc``, the objective of the calibration in place), so the line that
    carries the measurement's time is the one the tool writes. Times as ``calibration_dated``
    returns them: ISO to the second.
    """
    record = RunDocument.load(source).stages["camera-calibration"]
    assert record.finished_utc is not None
    assert record.result is not None
    week = timedelta(days=7)
    older = folder / "measured-a-week-ago.json"
    shutil.copy(source, older)
    write_stage(
        older,
        record.model_copy(
            update={
                "started_utc": record.started_utc - week,
                "finished_utc": record.finished_utc - week,
            }
        ),
    )
    reused = folder / "position-3.json"
    with opened(profile) as stand:
        label = CameraCalibration.model_validate(record.result).objective
        assert label is not None
        stand.require(ObjectiveTurret).select(label, confirm=True)
        copy = run_plugin(
            CameraCalibrationPlugin(),
            stand,
            CameraCalibrationParams(from_run_doc=older),
            reused,
        )
    assert copy.status is StageStatus.done
    assert copy.finished_utc is not None
    return (
        reused,
        (record.finished_utc - week).isoformat(timespec="seconds"),
        copy.finished_utc.isoformat(timespec="seconds"),
    )
