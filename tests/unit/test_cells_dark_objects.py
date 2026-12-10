"""``detector=dark-objects`` on the cells stage: its parameters, its refusals and the worker's refusal (#931).

The parameters are the stage's door: whatever it would silently ignore (a GPU, weights, a
score threshold the detector does not read) is refused there, in words that name the key and
say what to do instead (FM-128: whatever the detector's own parameters model raises is a
refusal, never a traceback). The values the tests give differ from the defaults they are
compared with, so that a refusal or an acceptance cannot be a default read back. The stage
itself, on painted frames, is ``tests/test_cells_dark_objects_offline.py``.
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from pydantic import ValidationError

from select_fields_seed import seed_run
from smc.plugins.api import ShownFrame
from smc.plugins.cells import plugin as plugin_mod
from smc.plugins.cells.live import LiveCells
from smc.plugins.cells.plugin import CellsParams, resolve_model
from smc.plugins.errors import ParamsError, PluginRunError
from smc.plugins.params import parse_params
from smc.plugins.slots import CellsResult
from smc.selection.dark_objects import DETECTOR, OBJECT_LABEL, DarkObjectParams

DARK = "dark-objects"
#: The sentence the worker and ``resolve_model`` give: the stage finds these objects, after the scan.
AFTER_THE_SCAN = (
    "dark-objects is found by the stage on the frames of the scan, not beside the "
    "scan: cells runs it after the scan"
)


def _problem(**given: Any) -> str:
    """What ``CellsParams`` refuses ``given`` with: the text of its first error, never a traceback."""
    with pytest.raises(ValidationError) as caught:
        CellsParams(**given)
    return str(caught.value.errors()[0]["msg"])


def test_dark_objects_is_a_detector_and_the_default_stays_the_model() -> None:
    assert CellsParams().detector == "model"
    assert CellsParams().detector_params == {}
    params = CellsParams(detector=DARK)
    assert (params.detector, params.detector_params) == (DARK, {})
    # The names the stage and the page hold on to are the detector's own.
    assert (DETECTOR, OBJECT_LABEL) == (DARK, "dark-object")
    description = CellsParams.model_fields["detector"].description or ""
    assert "dark-objects" in description
    assert "not classified cells" in description
    # The two spots are as they were.
    assert CellsParams(detector="blobs").detector == "blobs"
    with pytest.raises(ValidationError):
        CellsParams(detector="dark-object")


@pytest.mark.parametrize(
    ("given", "key"),
    [
        ({"model": "cell-classes-v2"}, "model"),
        ({"model_path": Path("weights.pth")}, "model_path"),
        ({"device": "cuda"}, "device"),
        ({"device": "mps"}, "device"),
        ({"model_um_per_px": 0.8}, "model_um_per_px"),
        ({"checked_um_per_px": 0.8}, "checked_um_per_px"),
        # No exemption for the trained pair, as blobs has: nothing recorded needs it.
        ({"low_percentile": 0.5}, "low_percentile"),
        ({"high_percentile": 99.5}, "high_percentile"),
    ],
)
def test_dark_objects_refuse_weights_a_gpu_and_the_models_preprocessing(
    given: dict[str, Any], key: str
) -> None:
    text = _problem(detector=DARK, **given).removeprefix("Value error, ")
    assert "the dark-objects detector" in text
    assert "detector=model" in text
    if key == "device":
        assert text.startswith(
            f"the dark-objects detector runs on the cpu, not on {given['device']}"
        )
    else:
        assert text.startswith(f"{key} is for detector=model: ")
    # The same refusal of blobs, in its own words, which existing tests pin.
    other = {
        k: v for k, v in given.items() if k not in ("low_percentile", "high_percentile")
    }
    if other:
        assert "the blob detector" in _problem(detector="blobs", **other)


def test_dark_objects_take_the_cpu_and_auto() -> None:
    assert CellsParams(detector=DARK, device="auto").device == "auto"
    assert CellsParams(detector=DARK, device="cpu").device == "cpu"


@pytest.mark.parametrize(
    ("key", "value", "said"),
    [
        # Each value on each side of the default (0.5 and 0.7): a lower threshold is a more
        # sensitive run the detector would not give, a higher overlap a setting it never reads.
        (
            "score_threshold",
            0.3,
            "score_threshold is for detector=model: the dark-objects "
            "detector scores an object by its depth and keeps those at least min_contrast "
            "deep; set min_contrast in detector_params, or use detector=model",
        ),
        (
            "score_threshold",
            0.6,
            "score_threshold is for detector=model: the dark-objects "
            "detector scores an object by its depth and keeps those at least min_contrast "
            "deep; set min_contrast in detector_params, or use detector=model",
        ),
        (
            "max_overlap",
            0.4,
            "max_overlap is for detector=model: the objects of one frame "
            "are separate regions, so none overlaps another; remove max_overlap, or use "
            "detector=model",
        ),
        (
            "max_overlap",
            0.9,
            "max_overlap is for detector=model: the objects of one frame "
            "are separate regions, so none overlaps another; remove max_overlap, or use "
            "detector=model",
        ),
    ],
)
def test_dark_objects_refuse_a_score_threshold_and_an_overlap_it_does_not_read(
    key: str, value: float, said: str
) -> None:
    given: dict[str, Any] = {key: value}
    assert _problem(detector=DARK, **given) == f"Value error, {said}"
    # The model keeps both.
    assert getattr(CellsParams(**given), key) == value


def test_dark_objects_accept_a_score_threshold_and_an_overlap_at_their_defaults() -> (
    None
):
    """A value at its default is accepted, however it is written: a page that sends every field must read right."""
    given = CellsParams(detector=DARK, score_threshold=0.5, max_overlap=0.7)
    assert (given.score_threshold, given.max_overlap) == (0.5, 0.7)


def test_detector_params_are_validated_with_the_detectors_own_model() -> None:
    # Kept as given: the text is the record of what the operator asked for.
    params = CellsParams(detector=DARK, detector_params={"k_noise": 4.0})
    assert params.detector_params == {"k_noise": 4.0}
    assert DarkObjectParams.model_validate(params.detector_params).k_noise == 4.0
    assert _problem(detector=DARK, detector_params={"k_noise": -1}).startswith(
        "Value error, detector_params: k_noise: "
    )
    assert _problem(detector=DARK, detector_params={"bogus": 1}).startswith(
        "Value error, detector_params: bogus: "
    )
    assert _problem(detector=DARK, detector_params={"min_contrast": "x"}).startswith(
        "Value error, detector_params: min_contrast: "
    )


def test_a_detector_params_validator_that_raises_a_type_error_is_a_refusal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FM-128: a model whose validator raises what pydantic does not wrap is a ``ParamsError``, not a traceback."""

    def fall_over(raw: object) -> DarkObjectParams:
        raise TypeError("expected a str, got a list")

    monkeypatch.setattr(plugin_mod.DarkObjectParams, "model_validate", fall_over)
    with pytest.raises(ParamsError) as caught:
        parse_params(
            CellsParams, [f"detector={DARK}", 'detector_params={"k_noise": 4.0}']
        )
    assert caught.value.problems == (
        "parameters: Value error, detector_params: TypeError: expected a str, got a list",
    )


class _UnprintableError(Exception):
    """An error whose own ``__str__`` raises: a third party's, and the refusal must still be said (FM-113)."""

    def __str__(self) -> str:
        raise RuntimeError("no text")


@pytest.mark.parametrize(
    ("raised", "said"),
    [
        (RuntimeError("boom"), "detector_params: RuntimeError: boom"),
        (KeyError("k"), "detector_params: KeyError: 'k'"),
        (
            _UnprintableError(),
            "detector_params: _UnprintableError: (the message cannot be printed)",
        ),
        (
            RuntimeError("two\n   lines"),
            "detector_params: RuntimeError: two lines",
        ),
    ],
)
def test_whatever_the_detectors_parameters_model_raises_is_the_same_refusal_and_keeps_nothing(
    monkeypatch: pytest.MonkeyPatch, raised: Exception, said: str
) -> None:
    """FM-128 and FM-98: the text is built in the handler and raised outside it, so no traceback holds the model's error."""

    def fall_over(raw: object) -> DarkObjectParams:
        raise raised

    monkeypatch.setattr(plugin_mod.DarkObjectParams, "model_validate", fall_over)

    with pytest.raises(ValueError, match=r"^detector_params: ") as caught:
        plugin_mod._dark_object_params({"k_noise": 4.0})

    assert str(caught.value) == said
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None
    # And through the parameters' door, whatever the type.
    assert (
        _problem(detector=DARK, detector_params={"k_noise": 4.0})
        == f"Value error, {said}"
    )


def test_a_value_the_detectors_model_refuses_is_a_refusal_that_keeps_no_traceback() -> (
    None
):
    with pytest.raises(ValueError, match=r"^detector_params: k_noise: ") as caught:
        plugin_mod._dark_object_params({"k_noise": -1})

    assert str(caught.value).startswith("detector_params: k_noise: ")
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None


def test_a_message_longer_than_a_line_is_cut_and_one_line() -> None:
    """A third party's error may carry a whole table: the refusal keeps the first thousand characters (FM-113)."""
    long = RuntimeError("word " * 2000)

    text = plugin_mod._one_line(long)

    assert len(text) == plugin_mod._MAX_MESSAGE == 1000
    assert text.endswith("\N{HORIZONTAL ELLIPSIS}")
    assert text.startswith("word word word")
    assert "\n" not in text
    # One that fits is returned whole, whitespace folded.
    assert plugin_mod._one_line(RuntimeError("a\n  b")) == "a b"


def test_detector_params_are_refused_with_the_model_and_with_blobs() -> None:
    said = (
        "detector_params is for detector=dark-objects: remove detector_params, or "
        "use detector=dark-objects"
    )
    assert _problem(detector_params={"k_noise": 4.0}) == f"Value error, {said}"
    assert (
        _problem(detector="blobs", detector_params={"k_noise": 4.0})
        == f"Value error, {said}"
    )
    # An empty one is none: a page that sends every field sends this.
    assert CellsParams(detector_params={}).detector_params == {}
    assert CellsParams(detector="blobs", detector_params={}).detector == "blobs"


def test_resolve_model_refuses_dark_objects_in_the_stages_words() -> None:
    with pytest.raises(PluginRunError) as caught:
        resolve_model(
            CellsParams(detector=DARK), frame_shape_px=(60, 80), frame_um_per_px=1.0
        )
    assert caught.value.reason == AFTER_THE_SCAN


def test_the_worker_beside_the_scan_says_dark_objects_are_found_after_the_scan(
    tmp_path: Path,
) -> None:
    seed = seed_run(tmp_path, cells=[])
    plan = seed.plan
    said = threading.Event()

    class _Said(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            if "the model cannot be used" in record.getMessage():
                said.set()

    logger = logging.getLogger("smc.plugins.cells")
    handler = _Said(level=logging.WARNING)
    logger.addHandler(handler)
    try:
        live = LiveCells(tmp_path, plan, CellsParams(detector=DARK)).start()
        # The worker sets its state and then logs: a test that has seen the line reads
        # the state without sleeping (FM-44).
        assert said.wait(10.0)
    finally:
        logger.removeHandler(handler)
    assert live.snapshot().state == "failed"
    for position, field in enumerate(plan.fields):
        live.put(
            ShownFrame(
                plugin="scan",
                image=np.full(plan.image_shape_px, position, dtype=np.uint16),
                xy_um=(field.x_um, field.y_um),
                label=field.name,
                taken_utc=datetime(2026, 12, 10, 9, 30, tzinfo=timezone.utc),
            )
        )
    snapshot = live.finish(timeout_s=10.0)
    assert live.wait_ended(5.0)
    # No frame was detected, and the operator reads why: the stage's sentence, as it is.
    assert snapshot.detected == 0
    assert snapshot.message == AFTER_THE_SCAN
    assert {m.kind for m in snapshot.missed} == {"no-model"}
    assert len(snapshot.missed) == len(plan.fields)


def test_a_cells_result_recorded_before_dark_objects_still_loads() -> None:
    """A run document or a dataset on a share holds results with no new key: they keep loading."""
    common: dict[str, Any] = {
        "file": "cells/t1.json",
        "model_sha256": "0" * 64,
        "classes": ["single", "doublet"],
        "device": "cpu",
        "score_threshold": 0.5,
        "merge_radius_um": 5.0,
        "frames": 4,
        "counts": {"A1": {"single": 3, "doublet": 1}},
        "merged": 0,
        "seconds_per_frame": None,
    }
    model = CellsResult.model_validate({**common, "model": "m.pth"})
    blobs = CellsResult.model_validate({**common, "model": "blobs"})
    assert (model.model, model.model_identity, model.model_runs_on) == (
        "m.pth",
        None,
        None,
    )
    assert (blobs.model, blobs.classes) == ("blobs", ("single", "doublet"))
