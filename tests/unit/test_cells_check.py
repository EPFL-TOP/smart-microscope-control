"""The run document's judgements of the cells a model proposed on a 40x frame (m5 §41 D6, #1075).

A check says what the model proposed on one frame and every change the user made; ``labels()``
is what the frame reads as now. A document with no check is written byte for byte as before
(FM-107), and a check of a shape it cannot have is refused rather than read.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from smc.data.scrub import scrub_document
from smc.run import (
    CellChange,
    CellLabel,
    CellsCheck,
    CheckedCell,
    Mark,
    ReadRecord,
    RunDocument,
    StageRecord,
    StageStatus,
    write_cells_check,
    write_marks,
    write_stage,
)

T0 = datetime(2026, 12, 25, 9, 0, tzinfo=timezone.utc)
CLASSES = ("single", "doublet", "debris")


def _cell(row0: float, label: str = "single", score: float = 0.9) -> CheckedCell:
    return CheckedCell(box_px=(row0, 10.0, row0 + 20.0, 30.0), label=label, score=score)


def _check(frame: str = "cells/checked/a.tif", **fields: Any) -> CellsCheck:
    values: dict[str, Any] = {
        "field": "B2_r000",
        "well": "B2",
        "proposal": ReadRecord(plugin="route", attempt="r1"),
        "taken_utc": T0,
        "stage_um": (1000.0, -2000.0),
        "pixel_size_um": 0.25,
        "image_shape_px": (512, 512),
        "channel": "DAPI",
        "frame": frame,
        "frame_sha256": "0" * 64,
        "model": "cell-classes-v2",
        "identity": "abc+def",
        "runs_on": "served",
        "device": "cpu",
        "score_threshold": 0.5,
        "max_overlap": 0.7,
        "seconds": 0.33,
        "classes": CLASSES,
        "proposed": (_cell(10.0), _cell(100.0, "doublet", 0.8)),
    }
    values.update(fields)
    return CellsCheck(**values)


def _change(cell: int, to: str | None, **fields: Any) -> CellChange:
    return CellChange(cell=cell, to=to, utc=T0, **fields)


def test_a_document_with_no_check_is_written_as_before(tmp_path: Path) -> None:
    path = tmp_path / "run.json"
    write_marks(path, [_mark("B2_1")])
    before = path.read_bytes()
    assert "cells_checks" not in json.loads(before)

    write_cells_check(path, _check())
    stored = json.loads(path.read_text(encoding="ascii"))
    assert stored["cells_checks"][0]["frame"] == "cells/checked/a.tif"
    assert stored["schema_version"] == 1

    # A document with no check keeps none of the key, whatever wrote it meanwhile.
    written = RunDocument.load(path).model_copy(update={"cells_checks": ()})
    assert "cells_checks" not in written.model_dump(mode="json")


def test_labels_after_a_round_of_changes() -> None:
    check = _check(
        changes=(
            _change(0, "doublet"),
            _change(0, "debris"),
            _change(1, None),
            _change(2, "single", at_px=(300.0, 40.0)),
        )
    )

    assert check.labels() == (
        CellLabel(
            cell=0,
            label="debris",
            by_user=True,
            box_px=(10.0, 10.0, 30.0, 30.0),
            at_px=(20.0, 20.0),
        ),
        CellLabel(
            cell=1,
            label=None,
            by_user=True,
            box_px=(100.0, 10.0, 120.0, 30.0),
            at_px=(110.0, 20.0),
        ),
        CellLabel(
            cell=2, label="single", by_user=True, box_px=None, at_px=(300.0, 40.0)
        ),
    )


def test_an_untouched_cell_is_the_model_s_and_not_the_user_s() -> None:
    labels = _check(changes=(_change(1, "debris"),)).labels()

    assert [(c.cell, c.label, c.by_user) for c in labels] == [
        (0, "single", False),
        (1, "debris", True),
    ]


def test_an_added_cell_taken_away_keeps_its_index() -> None:
    check = _check(
        changes=(
            _change(2, "single", at_px=(300.0, 40.0)),
            _change(2, None),
            _change(3, "single", at_px=(400.0, 40.0)),
        )
    )

    assert [c.cell for c in check.labels()] == [0, 1, 3]


@pytest.mark.parametrize(
    "fields",
    [
        pytest.param({"proposed": (_cell(1.0, "blob"),)}, id="a-proposed-class"),
        pytest.param({"changes": (_change(0, "blob"),)}, id="a-changed-class"),
        pytest.param(
            {"changes": (_change(3, "single", at_px=(1.0, 1.0)),)},
            id="an-index-out-of-turn",
        ),
        pytest.param(
            {"changes": (_change(0, "doublet", at_px=(1.0, 1.0)),)},
            id="a-point-on-a-change-that-adds-nothing",
        ),
        pytest.param({"changes": (_change(2, "single"),)}, id="an-add-with-no-point"),
        pytest.param(
            {"changes": (_change(2, None, at_px=(1.0, 1.0)),)},
            id="an-add-with-no-class",
        ),
        pytest.param(
            {
                "changes": (
                    _change(2, "single", at_px=(1.0, 1.0)),
                    _change(2, None),
                    _change(2, "single"),
                )
            },
            id="a-change-of-a-cell-taken-away",
        ),
        pytest.param({"pixel_size_um": -1.0}, id="a-negative-pixel"),
        pytest.param({"image_shape_px": (0, 512)}, id="an-empty-shape"),
        pytest.param({"stage_um": (float("nan"), 0.0)}, id="a-position-not-a-number"),
    ],
)
def test_a_check_of_a_shape_it_cannot_have_is_refused(fields: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        _check(**fields)


def test_writing_a_check_keeps_the_stages_the_marks_and_the_other_checks(
    tmp_path: Path,
) -> None:
    path = tmp_path / "run.json"
    write_stage(path, _record("a"))
    write_marks(path, [_mark("B2_1")])
    write_cells_check(path, _check("cells/checked/a.tif"))
    write_cells_check(path, _check("cells/checked/b.tif", field="B2_r001"))

    accepted = _check("cells/checked/a.tif", accepted_utc=T0)
    written = write_cells_check(path, accepted)

    loaded = RunDocument.load(path)
    assert loaded == written
    assert set(loaded.stages) == {"a"}
    assert [m.name for m in loaded.marks] == ["B2_1"]
    # The check of its frame is replaced in place, the other one kept.
    assert [c.frame for c in loaded.cells_checks] == [
        "cells/checked/a.tif",
        "cells/checked/b.tif",
    ]
    assert loaded.cells_checks[0].accepted_utc == T0
    # ... and another writer keeps them.
    write_marks(path, [_mark("B2_2")])
    assert RunDocument.load(path).cells_checks == loaded.cells_checks


def test_the_dataset_scrub_carries_the_checks() -> None:
    document = RunDocument(created_utc=T0, cells_checks=(_check(),))

    scrubbed, pointers = scrub_document(document)

    assert scrubbed.cells_checks == document.cells_checks
    assert pointers == ()


def _mark(name: str) -> Mark:
    well = name.rpartition("_")[0]
    return Mark(name=name, well=well, x_um=1.0, y_um=2.0, z_um=3.0, field="B2_0000")


def _record(plugin: str) -> StageRecord:
    return StageRecord(
        plugin=plugin,
        provides=plugin,
        attempt="x1",
        status=StageStatus.done,
        started_utc=T0,
        finished_utc=T0,
        profile="demo",
        dry_run=False,
        smc_version="0",
        params={},
    )
