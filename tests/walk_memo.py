"""The demo walks' repeated detections, computed once a process (#1206).

A walk of the operator's tool runs ``smc.selection.dark_objects`` on the mosaic of a well,
which the walk before it, or an earlier step of the same walk, already ran it on: 288 of the
432 blurs of a tool-choice walk were of an image already blurred, 16 of its 24 s (measured,
#1206). The contrast of one image at one background sigma is a pure function, so a walk module
that opts in (``pytest.mark.usefixtures("contrast_memo")``) reads it from a memo instead. The
detector's own unit tests and the selectors' do not: what they claim is that the computation
runs.

The memo is keyed on the image's bytes, shape and dtype, on the sigma, and on the three
functions the computation reads at call time, so that a test that replaces one of them is
computed again. It holds no more than ``BUDGET_BYTES`` and lets the least recently used go
first. It is never autouse (FM-378), and a test marked ``wallclock`` gets none: what it times
is the computation.
"""

from __future__ import annotations

import hashlib
import threading
from collections import OrderedDict
from collections.abc import Callable, Hashable
from typing import Any

import numpy as np
import numpy.typing as npt
import pytest

from smc.selection import dark_objects

#: Measured with 400 MB (#1206): a little more, so that a module's walks keep their images.
BUDGET_BYTES = 512 * 2**20

_Contrast = npt.NDArray[np.float32]


class ContrastMemo:
    """Arrays by key, least recently used first out, holding no more than ``budget_bytes``.

    It stores a copy and gives a copy on a hit, so that a caller that writes into what it got
    changes nothing for the next one. A value larger than the budget is given back and not
    stored, and what ``compute`` raises stores nothing.
    """

    def __init__(self, budget_bytes: int = BUDGET_BYTES) -> None:
        self.budget_bytes = budget_bytes
        self.hits = 0
        self.misses = 0
        self.held_bytes = 0
        self._kept: OrderedDict[Hashable, _Contrast] = OrderedDict()
        # The detector runs on the page's worker thread: two inserts of one key at once
        # would count its bytes twice. The computation itself is not under the lock.
        self._lock = threading.Lock()

    def get(self, key: Hashable, compute: Callable[[], _Contrast]) -> _Contrast:
        with self._lock:
            kept = self._kept.get(key)
            if kept is not None:
                self._kept.move_to_end(key)
                self.hits += 1
                return kept.copy()
            self.misses += 1
        value = compute()
        if value.nbytes <= self.budget_bytes:
            with self._lock:
                if key not in self._kept:
                    self._kept[key] = value.copy()
                    self.held_bytes += value.nbytes
                    while self.held_bytes > self.budget_bytes:
                        _, oldest = self._kept.popitem(last=False)
                        self.held_bytes -= oldest.nbytes
        return value


def remembered(
    memo: ContrastMemo, real: Callable[..., _Contrast]
) -> Callable[..., Any]:
    """``dark_objects.relative_contrast`` that reads ``memo`` first and computes with ``real``.

    Not wrapped with ``functools.wraps``: a test tells the two apart by ``__module__``.
    """

    def relative_contrast(
        image: npt.NDArray[Any], *, background_sigma_px: float
    ) -> _Contrast:
        pixels = np.ascontiguousarray(image)
        key = (
            hashlib.blake2b(pixels, digest_size=16).digest(),
            pixels.shape,
            pixels.dtype.str,
            background_sigma_px,
            dark_objects._blur,
            dark_objects._blur_extended,
            dark_objects._gaussian,
        )
        return memo.get(
            key, lambda: real(image, background_sigma_px=background_sigma_px)
        )

    return relative_contrast


#: One for the whole process: what one module computed, the next one reads.
_MEMO = ContrastMemo()


@pytest.fixture
def contrast_memo(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> ContrastMemo | None:
    """The detector reads its contrast from the process's memo in this test; ``None`` for a ``wallclock`` test (#1206)."""
    if request.node.get_closest_marker("wallclock") is not None:
        return None
    monkeypatch.setattr(
        dark_objects,
        "relative_contrast",
        remembered(_MEMO, dark_objects.relative_contrast),
    )
    return _MEMO
