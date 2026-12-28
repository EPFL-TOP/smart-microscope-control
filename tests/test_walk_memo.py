"""The two opt-in fixtures of the walk modules: the detector's memo and the fast demo XY (#1206).

They make the demo walks cheaper without changing what the walks claim, so what is proved
here is that a repeat is answered with the same pixels, that what differs is computed again,
and that a test that does not ask (and every ``wallclock`` test) meets the real detector and
the demo's own 10 mm/s.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import numpy.typing as npt
import pytest

import walk_memo
from smc.hardware import Microscope
from smc.selection import dark_objects
from smc.selection.dark_objects import relative_contrast
from walk_memo import ContrastMemo, remembered


def _velocity(stand: Microscope) -> float:
    return float(stand.core.getProperty("XY", "Velocity"))


def test_a_repeat_is_answered_from_the_memo_with_a_copy() -> None:
    memo = ContrastMemo()
    computed: list[None] = []

    def compute() -> npt.NDArray[np.float32]:
        computed.append(None)
        return np.arange(12, dtype=np.float32).reshape(3, 4)

    def fails() -> npt.NDArray[np.float32]:
        raise RuntimeError("the blur failed")

    first = memo.get("k", compute)
    first[0, 0] = 100.0  # a caller writes into what it got: the stored value is its own
    second = memo.get("k", compute)
    assert second[0, 0] == 0.0
    second[0, 0] = 100.0  # and into the copy a hit gave
    assert memo.get("k", compute)[0, 0] == 0.0
    assert len(computed) == 1
    assert (memo.hits, memo.misses, memo.held_bytes) == (2, 1, 48)

    with pytest.raises(RuntimeError, match="the blur failed"):
        memo.get("bad", fails)
    assert memo.held_bytes == 48
    memo.get("bad", compute)
    assert len(computed) == 2


def test_another_image_or_sigma_or_blur_helper_is_computed_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[float] = []

    def real(
        image: npt.NDArray[Any], *, background_sigma_px: float
    ) -> npt.NDArray[np.float32]:
        calls.append(background_sigma_px)
        return np.zeros(image.shape, dtype=np.float32)

    detect = remembered(ContrastMemo(), real)
    image = np.arange(12, dtype=np.uint16).reshape(3, 4)
    detect(image, background_sigma_px=2.0)
    detect(image.copy(), background_sigma_px=2.0)
    detect(np.asfortranarray(image), background_sigma_px=2.0)
    assert len(calls) == 1  # the same pixels: a hit

    other = image.copy()
    other[0, 0] += 1
    detect(other, background_sigma_px=2.0)
    detect(image, background_sigma_px=3.0)
    # The same bytes in another shape, and in another dtype: not the same picture.
    detect(image.reshape(4, 3), background_sigma_px=2.0)
    detect(image.astype(np.int16), background_sigma_px=2.0)
    assert len(calls) == 5

    for name in ("_blur", "_blur_extended", "_gaussian"):
        with monkeypatch.context() as replaced:
            replaced.setattr(dark_objects, name, lambda *args, **kwargs: None)
            detect(image, background_sigma_px=2.0)
    assert len(calls) == 8
    detect(image, background_sigma_px=2.0)  # the real helpers again: the first entry
    assert len(calls) == 8


def test_the_byte_budget_forgets_the_oldest() -> None:
    value = np.zeros(25, dtype=np.float32)  # 100 bytes
    memo = ContrastMemo(budget_bytes=250)
    memo.get("a", value.copy)
    memo.get("b", value.copy)
    memo.get("a", value.copy)  # a is now the newest
    memo.get("c", value.copy)  # 300 bytes over 250: b, least recently used, goes
    assert memo.held_bytes == 200
    misses = memo.misses
    memo.get("a", value.copy)
    memo.get("c", value.copy)
    assert memo.misses == misses
    memo.get("b", value.copy)
    assert memo.misses == misses + 1

    # A value larger than the budget is given back, not stored, and nothing goes for it.
    big = np.ones(100, dtype=np.float32)  # 400 bytes
    held = memo.held_bytes
    assert memo.get("big", big.copy).sum() == 100.0
    assert memo.held_bytes == held
    misses = memo.misses
    memo.get("big", big.copy)
    assert memo.misses == misses + 1


def test_the_detector_reads_the_memo(
    monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> None:
    # FM-295: the detector reads `relative_contrast` as its module's global, so what the
    # fixture patches is what runs. A memo of its own: the process's holds this image after
    # a first run, so a repeat (`--count`) would read a hit where a miss is asked (FM-393).
    monkeypatch.setattr(walk_memo, "_MEMO", ContrastMemo())
    memo: ContrastMemo = request.getfixturevalue("contrast_memo")
    image = np.random.default_rng(1206).integers(
        900, 1100, size=(64, 64), dtype=np.uint16
    )
    params = dark_objects.DarkObjectParams()

    def contrast() -> npt.NDArray[np.float32]:
        return dark_objects.contrast_and_objects(
            image, scale_um_per_px=1.0, params=params
        )[0]

    first = contrast()
    assert (memo.hits, memo.misses) == (0, 1)
    second = contrast()
    assert (memo.hits, memo.misses) == (1, 1)
    np.testing.assert_array_equal(first, second)
    np.testing.assert_array_equal(
        second,
        relative_contrast(image, background_sigma_px=params.background_sigma_um),
    )


def test_without_the_fixture_the_detector_is_its_own_function() -> None:
    assert dark_objects.relative_contrast.__module__ == "smc.selection.dark_objects"


@pytest.mark.wallclock
@pytest.mark.demo
@pytest.mark.usefixtures("contrast_memo", "fast_demo_xy")
def test_a_wallclock_test_gets_neither_fixture(demo_microscope: Microscope) -> None:
    assert dark_objects.relative_contrast.__module__ == "smc.selection.dark_objects"
    assert _velocity(demo_microscope) == 10.0


@pytest.mark.demo
@pytest.mark.usefixtures("fast_demo_xy")
def test_fast_demo_xy_raises_the_velocity_of_a_stand_opened_after_it(
    demo_microscope: Microscope,
) -> None:
    assert _velocity(demo_microscope) == 100_000.0


@pytest.mark.demo
def test_a_stand_opened_without_fast_demo_xy_keeps_the_demos_velocity(
    demo_microscope: Microscope,
) -> None:
    assert _velocity(demo_microscope) == 10.0
