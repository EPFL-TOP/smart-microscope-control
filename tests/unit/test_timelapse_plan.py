"""The time-lapse's parameters, plan and schedule: pure, on a fake clock (timelapse §2.2 D5, D6; FM-197)."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from smc.inference.tracker import RoiPx
from smc.plugins.timelapse.plan import (
    NO_CHANNEL,
    TimelapseParams,
    plan_of,
    plane_offsets_um,
    start_of,
    wait_before,
)


def _position(name: str = "p1", **more: Any) -> dict[str, Any]:
    return {"name": name, "x_um": 100.0, "y_um": -50.0, "z_um": 12.0, **more}


def _params(**values: Any) -> TimelapseParams:
    values.setdefault("positions", [_position()])
    return TimelapseParams.model_validate(values)


def _refusal(**values: Any) -> str:
    with pytest.raises(ValidationError) as info:
        _params(**values)
    return str(info.value)


def test_two_positions_with_one_name_are_refused() -> None:
    assert "two positions are named 'b4_1'" in _refusal(
        positions=[_position("B4_1"), _position("b4_1")]
    )


@pytest.mark.parametrize(
    "name", ["", "../up", "a b", "con.tif", "é1", "-lead", "x" * 65, "a/b", "a\\b"]
)
def test_a_position_name_that_is_no_folder_name_is_refused(name: str) -> None:
    assert "positions.0.name" in _refusal(positions=[_position(name)])


@pytest.mark.parametrize("name", ["CON", "nul", "Com1", "LPT9"])
def test_a_windows_device_name_is_no_position_name(name: str) -> None:
    assert "a device name Windows keeps" in _refusal(positions=[_position(name)])


@pytest.mark.parametrize("name", ["B4_1", "p-2", "A", "x" * 64])
def test_a_folder_name_is_a_position_name(name: str) -> None:
    assert _params(positions=[_position(name)]).positions[0].name == name


def test_a_tracking_channel_without_a_tracker_is_refused() -> None:
    assert "tracking_channel is read only with a tracker" in _refusal(
        channels=["DAPI", "FITC"], tracking_channel="FITC"
    )


def test_a_tracking_channel_that_is_no_channel_is_refused() -> None:
    assert "'Cy5' is not one of channels" in _refusal(
        channels=["DAPI", "FITC"], tracker="synthetic", tracking_channel="Cy5"
    )


@pytest.mark.parametrize(
    ("channels", "words"),
    [
        (["DAPI", "dapi"], "channels names 'dapi' twice"),
        (["current"], "'current' names the files of a run with no channel"),
        (["DAPI 2"], "cannot be part of a file name"),
    ],
)
def test_channel_names_are_file_names_and_distinct(
    channels: list[str], words: str
) -> None:
    assert words in _refusal(channels=channels)


def test_an_roi_with_no_inside_is_refused() -> None:
    roi = {"col0_px": 10.0, "row0_px": 5.0, "col1_px": 10.0, "row1_px": 9.0}
    assert "col0_px < col1_px" in _refusal(positions=[_position(rois=[roi])])


def test_an_roi_is_kept_as_given() -> None:
    roi = {"col0_px": 1.0, "row0_px": 2.0, "col1_px": 30.0, "row1_px": 40.0}
    params = _params(positions=[_position(rois=[roi])])
    assert params.positions[0].rois == (RoiPx(1.0, 2.0, 30.0, 40.0),)


def test_no_channel_plans_one_channel_named_current() -> None:
    plan = plan_of(_params())
    assert plan.channels == (NO_CHANNEL,) == ("current",)
    assert plan.tracking_channel is None


def test_the_tracking_channel_is_the_first_unless_named() -> None:
    assert plan_of(
        _params(channels=["DAPI", "FITC"], tracker="synthetic")
    ).tracking_channel == ("DAPI")
    assert (
        plan_of(
            _params(
                channels=["DAPI", "FITC"], tracker="synthetic", tracking_channel="FITC"
            )
        ).tracking_channel
        == "FITC"
    )
    assert plan_of(_params(tracker="synthetic")).tracking_channel == NO_CHANNEL


def test_plane_offsets_are_useqs_ascending_around_zero() -> None:
    plan = plan_of(_params(z_planes=5, z_step_um=2.0))
    assert plane_offsets_um(plan) == (-4.0, -2.0, 0.0, 2.0, 4.0)
    one = plane_offsets_um(plan_of(_params(z_planes=1, z_step_um=3.0)))
    assert one == (0.0,)
    # useq gives -0.0 for one plane; the offset is +0.0, so a file never says -0.
    assert str(one[0]) == "0.0"


def test_the_start_of_each_time_point_is_useqs() -> None:
    plan = plan_of(_params(time_points=4, interval_s=90.0))
    assert [start_of(plan, t) for t in range(4)] == [float(s) for s in plan.time_plan]
    assert [start_of(plan, t) for t in range(4)] == [0.0, 90.0, 180.0, 270.0]
    with pytest.raises(IndexError):
        start_of(plan, 4)


def test_a_time_point_before_its_start_waits_and_is_on_time() -> None:
    plan = plan_of(_params(time_points=3, interval_s=60.0))
    assert wait_before(plan, 1, origin_s=1000.0, now_s=1042.5) == (17.5, 0.0)
    assert wait_before(plan, 0, origin_s=1000.0, now_s=1000.0) == (0.0, 0.0)


def test_a_late_time_point_starts_at_once_and_is_an_overrun() -> None:
    plan = plan_of(_params(time_points=3, interval_s=60.0))
    # Time point 1 was due at 1060 s; it is 1072.5 s.
    assert wait_before(plan, 1, origin_s=1000.0, now_s=1072.5) == (0.0, 12.5)
    # The first time point is never late: it starts the run.
    assert wait_before(plan, 0, origin_s=1000.0, now_s=1030.0) == (0.0, 0.0)


def test_no_time_point_is_skipped_after_a_long_overrun() -> None:
    # A fake clock: each time point takes 250 s, its interval is 60 s. Every time point
    # is visited, each starts at once, and each is late by its own nominal start.
    plan = plan_of(_params(time_points=4, interval_s=60.0))
    now = 0.0
    visited: list[tuple[int, float, float]] = []
    for t in range(4):
        wait_s, late_s = wait_before(plan, t, origin_s=0.0, now_s=now)
        now += wait_s
        visited.append((t, wait_s, late_s))
        now += 250.0
    assert visited == [
        (0, 0.0, 0.0),
        (1, 0.0, 190.0),
        (2, 0.0, 380.0),
        (3, 0.0, 570.0),
    ]
