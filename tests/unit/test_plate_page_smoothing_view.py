"""The plate page's *Smoothing* select: the mean of Live's last frames, on the screen only (m5 §24.4, #679).

The Panel layer without a browser, as ``test_plate_page.py`` drives it: ``view.frame_tick()`` is what the
frame callback calls and ``image_source.data`` what the image view draws. The controller is scripted
(its frame and whether Live runs), so that no test waits for a camera, and the frames are **seeded
random and differ in content**: ``display_image`` stretches a frame between its percentiles, so a frame
plus a constant draws exactly as the frame does, and a test with frames ``base + k`` would pass for any
mean, or for none. The expected picture is worked out here from the mean's definition.
"""

from __future__ import annotations

import os
import re
import threading
import time
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, cast

import numpy as np
import numpy.typing as npt
import pytest

if os.environ.get("SMC_REQUIRE_UI"):
    import panel as pn  # CI must fail, not skip, when the extra is missing
else:
    pn = pytest.importorskip("panel")

from smc.hardware import Microscope
from smc.hardware.capabilities import Camera
from smc.ui.controller import PlatePage
from smc.ui.frames import Frame, display_image
from smc.ui.plate_page import PlatePageView

pytestmark = [
    pytest.mark.filterwarnings(
        "error::DeprecationWarning", "error::PendingDeprecationWarning"
    ),
    # A failure a handler swallowed fails the test that did not expect it (#277).
    pytest.mark.usefixtures("handler_failures"),
]

THEN = datetime(2026, 11, 30, 9, 0, tzinfo=timezone.utc)
SOURCE = Path(__file__).resolve().parents[2] / "src" / "smc"


@pytest.fixture
def page(fake_microscope: Microscope, tmp_path: Path) -> Iterator[PlatePage]:
    controller = PlatePage(fake_microscope, tmp_path / "run.json", entry_points=[])
    try:
        yield controller
    finally:
        controller.close()


class _Scripted:
    """The controller as one view reads it, with Live and the frame scripted; ``reads`` is what the view asked."""

    def __init__(self, page: PlatePage) -> None:
        self._page = page
        self.live = True
        self.frame_now: Frame | None = None
        self.reads: list[str] = []

    def __getattr__(self, name: str) -> Any:
        self.reads.append(name)
        return getattr(self._page, name)

    @property
    def is_live(self) -> bool:
        self.reads.append("is_live")
        return self.live

    def frame(self) -> Frame | None:
        self.reads.append("frame")
        return self.frame_now


def _views(page: PlatePage, count: int = 1) -> tuple[_Scripted, list[PlatePageView]]:
    """``count`` tabs over one scripted controller."""
    scripted = _Scripted(page)
    return scripted, [PlatePageView(cast("PlatePage", scripted)) for _ in range(count)]


def _images(count: int) -> list[npt.NDArray[np.uint16]]:
    """Seeded 6 x 10 frames that differ in content, not in level (the stretch would hide a level)."""
    rng = np.random.default_rng(679)
    return [rng.integers(1000, 60000, (6, 10), dtype=np.uint16) for _ in range(count)]


def _frame(number: int, image: npt.NDArray[np.uint16], series: int | None = 1) -> Frame:
    kept = np.array(image)
    kept.flags.writeable = False
    return Frame(
        number=number,
        image=kept,
        bit_depth=16,
        exposure_ms=5.0,
        pixel_size_um=0.65,
        xy_um=None,
        taken_utc=THEN,
        summary=f"frame {number}",
        series=series,
    )


def _mean_shown(images: list[npt.NDArray[np.uint16]]) -> npt.NDArray[np.uint8]:
    """What the screen shows of the mean of ``images``: the mean rounded to the dtype, then the stretch."""
    mean = np.rint(np.mean(images, axis=0)).astype(np.uint16)
    return display_image_16(mean)


def display_image_16(image: npt.NDArray[np.uint16]) -> npt.NDArray[np.uint8]:
    """What the screen shows of a 16-bit frame as it is (no stride at 6 x 10)."""
    return display_image(image, bit_depth=16)


def _drawn(view: PlatePageView) -> npt.NDArray[np.uint8]:
    return cast("npt.NDArray[np.uint8]", view.image_source.data["image"][0])


def _show(scripted: _Scripted, views: list[PlatePageView], frame: Frame) -> None:
    scripted.frame_now = frame
    for view in views:
        view.frame_tick()


def test_the_select_offers_off_and_two_four_and_eight_frames_and_starts_off(
    page: PlatePage,
) -> None:
    view = PlatePageView(page)
    select = view.smoothing_select
    assert dict(select.options) == {
        "Smoothing: off": 0,
        "Smoothing: 2 frames": 2,
        "Smoothing: 4 frames": 4,
        "Smoothing: 8 frames": 8,
    }
    assert select.value == 0
    # The options carry the name: no label above the select (the bar has no room for one).
    assert select.name == ""
    # 150 px cut `Smoothing: 4 frames` to `4 frame` under the arrow in Chromium (#679's session).
    assert select.width == 170
    # In the image's bar, after Live and before Enlarge, so it is on the enlarged bar too.
    (bar,) = [
        row
        for row in view.layout.select(pn.Row)
        if view.live_button in row.objects and select in row.objects
    ]
    assert list(bar.objects)[-3:] == [
        view.live_button,
        select,
        view.image_view.enlarge_toggle,
    ]
    # Enlarged, the bar is the same row: the select is still there and still shown, so that
    # the mean can be changed while the image covers the window (m5 §24.2 D3, §24.4).
    view.image_view.enlarge_toggle.value = True
    assert select.visible
    assert select in bar.objects
    assert view.image_view.panel().css_classes == ["smc-image-enlarged"]
    view.image_view.enlarge_toggle.value = False
    assert select.visible


def test_with_smoothing_on_the_view_shows_the_mean_of_the_last_frames_and_says_how_many(
    page: PlatePage,
) -> None:
    scripted, (view,) = _views(page)
    view.smoothing_select.value = 4
    images = _images(6)
    for number, image in enumerate(images, start=1):
        _show(scripted, [view], _frame(number, image))
        held = images[max(0, number - 4) : number]
        assert (_drawn(view) == _mean_shown(held)).all(), number
        if number == 1:
            # One frame is no mean: the summary alone.
            assert view.image_figure.title.text == "frame 1"
        else:
            expected = f"frame {number}; mean of {min(number, 4)} frames"
            assert view.image_figure.title.text == expected


def test_smoothing_off_draws_the_cameras_frame_and_a_plain_title(
    page: PlatePage,
) -> None:
    scripted, (view,) = _views(page)
    images = _images(3)
    for number, image in enumerate(images, start=1):
        _show(scripted, [view], _frame(number, image))
        assert (_drawn(view) == display_image_16(image)).all()
        assert view.image_figure.title.text == f"frame {number}"


def test_a_snap_and_a_plugins_frame_are_shown_alone_with_smoothing_on(
    page: PlatePage,
) -> None:
    scripted, (view,) = _views(page)
    scripted.live = False
    view.smoothing_select.value = 4
    images = _images(3)
    for number, image in enumerate(images, start=1):
        _show(scripted, [view], _frame(number, image, series=None))
        # Two frames in a row with no series are two snaps, never one mean.
        assert (_drawn(view) == display_image_16(image)).all()
        assert view.image_figure.title.text == f"frame {number}"


def test_a_new_series_is_shown_sharp_at_once(page: PlatePage) -> None:
    scripted, (view,) = _views(page)
    view.smoothing_select.value = 8
    images = _images(4)
    _show(scripted, [view], _frame(1, images[0], series=1))
    _show(scripted, [view], _frame(2, images[1], series=1))
    assert view.image_figure.title.text == "frame 2; mean of 2 frames"
    # A drive action between two frames: the next frame is of the next series.
    _show(scripted, [view], _frame(3, images[2], series=2))
    assert (_drawn(view) == display_image_16(images[2])).all()
    assert view.image_figure.title.text == "frame 3"
    _show(scripted, [view], _frame(4, images[3], series=2))
    assert (_drawn(view) == _mean_shown(images[2:])).all()
    assert view.image_figure.title.text == "frame 4; mean of 2 frames"


def test_choosing_a_smoothing_draws_the_held_frame_again_at_once(
    page: PlatePage,
) -> None:
    scripted, (view,) = _views(page)
    view.smoothing_select.value = 4
    images = _images(5)
    for number, image in enumerate(images[:4], start=1):
        _show(scripted, [view], _frame(number, image))
    assert view.image_figure.title.text == "frame 4; mean of 4 frames"

    # Off: the next tick, with no new frame, shows the camera's frame and a plain title.
    view.smoothing_select.value = 0
    view.frame_tick()
    assert (_drawn(view) == display_image_16(images[3])).all()
    assert view.image_figure.title.text == "frame 4"

    # 2: a mean starts at the frame held, so that the very next frame is a mean of two.
    view.smoothing_select.value = 2
    view.frame_tick()
    assert (_drawn(view) == display_image_16(images[3])).all()
    assert view.image_figure.title.text == "frame 4"
    _show(scripted, [view], _frame(5, images[4]))
    assert (_drawn(view) == _mean_shown(images[3:])).all()
    assert view.image_figure.title.text == "frame 5; mean of 2 frames"


def test_smoothing_is_each_tabs_own_and_a_tab_averages_the_frames_it_drew(
    page: PlatePage,
) -> None:
    scripted, (smooth, plain, slow) = _views(page, 3)
    smooth.smoothing_select.value = 4
    slow.smoothing_select.value = 4
    images = _images(3)
    for number, image in enumerate(images, start=1):
        scripted.frame_now = _frame(number, image)
        smooth.frame_tick()
        plain.frame_tick()
        if number != 2:  # a slow link: this tab never drew frame 2
            slow.frame_tick()
    assert (_drawn(smooth) == _mean_shown(images)).all()
    assert smooth.image_figure.title.text == "frame 3; mean of 3 frames"
    # Off in this tab, whatever the other tabs hold.
    assert (_drawn(plain) == display_image_16(images[2])).all()
    assert plain.image_figure.title.text == "frame 3"
    # The mean is of the last frames this tab drew, and its title says how many.
    assert (_drawn(slow) == _mean_shown([images[0], images[2]])).all()
    assert slow.image_figure.title.text == "frame 3; mean of 2 frames"


def test_smoothing_adds_no_controller_read_to_the_frame_tick(
    page: PlatePage,
) -> None:
    # FM-145: the frame callback reads the frame and whether Live runs, as without smoothing.
    scripted, (view,) = _views(page)
    view.smoothing_select.value = 4
    scripted.frame_now = _frame(1, _images(1)[0])
    scripted.reads.clear()
    view.frame_tick()  # a new frame: drawn
    view.frame_tick()  # the same one: nothing
    assert scripted.reads == ["frame", "is_live", "frame"]


class _SeededCamera:
    """The six methods of ``Camera``: a new seeded frame for each snap, and the copies it gave."""

    def __init__(self) -> None:
        self._rng = np.random.default_rng(1130)
        self.snapped: list[npt.NDArray[np.uint16]] = []
        self.entered = threading.Event()

    def snap(self) -> npt.NDArray[np.uint16]:
        self.entered.set()
        image = self._rng.integers(1000, 60000, (6, 10), dtype=np.uint16)
        self.snapped.append(image.copy())
        return image

    def exposure_ms(self) -> float:
        return 5.0

    def set_exposure_ms(self, value_ms: float) -> float:
        return value_ms

    def image_shape(self) -> tuple[int, int]:
        return (6, 10)

    def bit_depth(self) -> int:
        return 16

    def pixel_size_um(self) -> float:
        return 0.65


def test_what_the_controller_holds_is_the_cameras_frame_with_smoothing_on(
    page: PlatePage, fake_microscope: Microscope
) -> None:
    # The mean is the view's: what `PlatePage.frame()` returns, and so what a tool reads,
    # stays the camera's own frame (FM-281).
    camera = _SeededCamera()
    fake_microscope.override(Camera, camera)
    view = PlatePageView(page)
    view.smoothing_select.value = 4
    page.live(True)
    drawn = 0
    last = 0
    deadline = time.monotonic() + 10.0
    try:
        while drawn < 6:
            frame = page.frame()
            if frame is not None and frame.number > last:
                last = frame.number
                view.frame_tick()
                drawn += 1
            assert time.monotonic() < deadline, "six frames not drawn within 10 s"
            time.sleep(0.005)
    finally:
        page.live(False)
    assert page.join(10.0)
    # The view really was averaging while the controller's frame stayed the camera's.
    assert view.image_figure.title.text.endswith("; mean of 4 frames")
    kept = page.frame()
    assert kept is not None
    assert np.array_equal(kept.image, camera.snapped[-1])
    assert not kept.image.flags.writeable
    before = kept.image.copy()
    view.frame_tick()  # the last frame, drawn through the mean
    again = page.frame()
    assert again is kept
    assert again.image is kept.image
    assert np.array_equal(again.image, before)
    # And a mean of the frames the page kept is not what it holds.
    assert not np.array_equal(
        kept.image, np.rint(np.mean(camera.snapped[-4:], axis=0)).astype(np.uint16)
    )


def test_nothing_but_the_page_view_reads_the_pages_frame_or_builds_a_mean() -> None:
    # A display transform must not reach what a tool reads (FM-281): the controller's frame
    # is read by the page's view alone, and a mean is built there alone. A text walk of the
    # source, so that a new reader is a failure here and a conversation in review.
    readers: set[str] = set()
    builders: set[str] = set()
    for path in sorted(SOURCE.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        name = path.relative_to(SOURCE).as_posix()
        if re.search(r"\.frame\(\)", text):
            readers.add(name)
        if "FrameMean" in text:
            builders.add(name)
    # Whole sets, so that the walk proves it found what it guards: an empty walk (a moved
    # test, a renamed folder) or a pattern that matches nothing is a failure, not a pass.
    # The operator's tool (m5 §30, #782) is the second view that reads the frame, to draw it
    # as it is: it builds no mean, so it is a reader and never a builder.
    assert readers == {"ui/plate_page.py", "ui/tool_page.py"}
    assert builders == {"ui/frames.py", "ui/plate_page.py"}
