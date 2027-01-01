"""What the run's end says beyond its time: ``done_notes`` and ``wells_left_out`` (m5 §30.12 D57).

Pure: the plan, the scan and the cells come from ``select_fields_seed`` (as the selectors' tests
take them), and the route and the export are written by hand. Nothing runs.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from select_fields_seed import UPRIGHT, cell_at, record, seed_run
from smc.plugins.slots import NisExportResult, RoutePosition, RouteResult
from smc.recipes.plate_to_nis import (
    NO_FIELD,
    NO_FRAME,
    NO_OBJECT,
    NO_Z,
    NOT_LOCKED,
    OFFSET_NOT_MEASURED,
    SELECTOR,
    UNLOCKED_SHARE,
    UNLOCKED_SHARE_ONE,
    done_notes,
    wells_left_out,
)
from smc.run import RunDocument, StageRecord, StageStatus, write_stage

TEN = "Nikon 10X S Fluor"
FORTY = "Nikon 40X Plan Fluor"
NAMES = {"map_objective": TEN, "scan_objective": FORTY}


def _stop(well: str, order: int = 0) -> RoutePosition:
    return RoutePosition(
        order=order,
        well=well,
        name=f"{well}-{order}",
        x_um=0.0,
        y_um=0.0,
        z_um=None,
        pfs_offset=None,
        counts={"single": 1},
    )


def _route(*wells: str) -> RouteResult:
    return RouteResult(
        objective=FORTY,
        matrix_um_per_px=UPRIGHT,
        image_shape_px=(60, 80),
        fov_um=(400.0, 300.0),
        labels=("single",),
        positions=tuple(_stop(well, k) for k, well in enumerate(wells)),
        uncovered={},
        distance_um=0.0,
        travel_s=None,
    )


def _export(
    *, offset_um: tuple[float, float] | None = (80.0, -90.0), z_mode: str = "none"
) -> NisExportResult:
    return NisExportResult(
        file="nis-export/t.xml",
        positions=1,
        z_mode=z_mode,  # type: ignore[arg-type]
        offset_um=offset_um,
    )


def _seeded(
    tmp_path: Path,
    *,
    wells: tuple[str, ...] = ("A1", "A2", "B1", "B2"),
    cells: tuple[tuple[str, int], ...] = (("A1", 2), ("B2", 3)),
    unlocked: tuple[str, ...] = (),
    partly_unlocked: tuple[str, ...] = (),
    unlocked_count: int = 3,
    autofocus_not_on: dict[str, str] | None = None,
    stops: tuple[str, ...] = ("A1",),
    export: NisExportResult | None = None,
) -> RunDocument:
    """The four records a version 7 run leaves after its map, ``cells`` per well, and a route.

    ``partly_unlocked``: the first ``unlocked_count`` frames of the well unlocked, the rest locked.
    ``autofocus_not_on``: a well and the state (``off`` or ``none``) of all its frames.
    """
    tmp_path.mkdir(parents=True, exist_ok=True)
    placed = [cell_at(well, 10.0 * k, 0.0) for well, n in cells for k in range(n)]
    focus_of = {(well, index): "unlocked" for well in unlocked for index in range(4)}
    focus_of |= {
        (well, index): "unlocked"
        for well in partly_unlocked
        for index in range(unlocked_count)
    }
    for well, state in (autofocus_not_on or {}).items():
        focus_of |= {(well, index): state for index in range(4)}
    seed = seed_run(
        tmp_path,
        cells=placed,
        wells=wells,
        focus_of=focus_of,  # type: ignore[arg-type]
        write_frames=False,
        classes=("single",),
    )
    record(seed.path, "route", "route", _route(*stops))
    if export is not None:
        record(seed.path, "nis-export", "nis-export", export)
    return RunDocument.load(seed.path)


def test_the_texts_are_d57s_word_for_word() -> None:
    # FM-98: the operator reads them at the stand; m5 §30.12.2 fixes each, and §30.14 D75 the
    # two that say what the frames were.
    assert NO_FRAME == (
        "{well}: the map took no {map} frame in it, so it is not in the list; scan it again "
        "on a new plate"
    )
    assert UNLOCKED_SHARE == (
        "{k} of its {n} {map} frames were not read: the autofocus was not locked on them"
    )
    # m5 §30.14 D114: one frame reads in the singular.
    assert UNLOCKED_SHARE_ONE == (
        "1 of its {n} {map} frames was not read: the autofocus was not locked on it"
    )
    assert NOT_LOCKED == (
        "{well}: the autofocus was not locked on its {map} frames, so its objects were not "
        "read and it is not in the list; scan it again on a new plate"
    )
    assert NO_OBJECT == (
        "{well}: no object was found on its {map} frames, so it is not in the list; check "
        "on the bench that the well holds cells and that the map is in focus"
    )
    assert NO_FIELD == (
        "{well}: {n} objects were found on its {map} frames, but {selector} kept no {scan} "
        "field there, so it is not in the list"
    )
    assert OFFSET_NOT_MEASURED == (
        "The list is not corrected for the shift between {map} and {scan}, which was not "
        "measured on this plate: in NIS-Elements the cells may lie off the centre of their "
        "fields."
    )
    assert NO_Z == (
        "The list carries no Z and no autofocus offset: in NIS-Elements, focus at {scan} "
        "and switch the Perfect Focus on before you start the acquisition."
    )


def test_a_well_whose_frames_are_all_unlocked_is_not_locked(tmp_path: Path) -> None:
    # B1 has no object either: the lock is the first cause (FM-154), since the cells stage
    # did not read its frames at all.
    document = _seeded(tmp_path, wells=("A1", "B1"), unlocked=("B1",))
    assert wells_left_out(document, **NAMES) == (NOT_LOCKED.format(well="B1", map=TEN),)
    # Unlocked with objects too: still the lock.
    document = _seeded(
        tmp_path / "with-objects",
        wells=("A1", "B2"),
        unlocked=("B2",),
    )
    assert wells_left_out(document, **NAMES) == (NOT_LOCKED.format(well="B2", map=TEN),)


def test_a_well_with_no_object(tmp_path: Path) -> None:
    document = _seeded(tmp_path, wells=("A1", "A2"))
    assert wells_left_out(document, **NAMES) == (NO_OBJECT.format(well="A2", map=TEN),)


def test_a_well_with_objects_and_no_field_counts_them(tmp_path: Path) -> None:
    document = _seeded(tmp_path, wells=("A1", "B2"))
    (note,) = wells_left_out(document, **NAMES)
    assert note == NO_FIELD.format(
        well="B2", n=3, map=TEN, selector=SELECTOR, scan=FORTY
    )
    assert note.startswith("B2: 3 objects were found on its Nikon 10X S Fluor frames")


def test_a_well_with_a_stop_says_nothing(tmp_path: Path) -> None:
    document = _seeded(tmp_path, wells=("A1", "B2"), stops=("A1", "B2"))
    assert wells_left_out(document, **NAMES) == ()
    # A stop says nothing even in a well whose frames were not locked: the route is the list.
    document = _seeded(
        tmp_path / "unlocked", wells=("A1", "B2"), stops=("A1", "B2"), unlocked=("B2",)
    )
    assert wells_left_out(document, **NAMES) == ()


def test_the_wells_follow_the_plans_order(tmp_path: Path) -> None:
    document = _seeded(
        tmp_path, wells=("B2", "A2", "A1", "B1"), unlocked=("B1",), stops=()
    )
    assert [note.split(":")[0] for note in wells_left_out(document, **NAMES)] == [
        "B2",
        "A2",
        "A1",
        "B1",
    ]


def test_the_offset_line_when_the_export_applied_none(tmp_path: Path) -> None:
    document = _seeded(tmp_path, export=_export(offset_um=None, z_mode="z"))
    assert done_notes(document, **NAMES)[-1] == OFFSET_NOT_MEASURED.format(
        map=TEN, scan=FORTY
    )


def test_no_offset_line_when_the_export_applied_one(tmp_path: Path) -> None:
    document = _seeded(tmp_path, export=_export(z_mode="z"))
    notes = done_notes(document, **NAMES)
    assert notes == wells_left_out(document, **NAMES)
    assert not any("shift" in note for note in notes)


def test_the_z_line_when_the_list_carries_no_z(tmp_path: Path) -> None:
    document = _seeded(tmp_path, stops=("A1", "A2", "B1", "B2"), export=_export())
    assert done_notes(document, **NAMES) == (NO_Z.format(map=TEN, scan=FORTY),)
    # Both lines, the offset's first, after the wells'.
    both = _seeded(tmp_path / "both", export=_export(offset_um=None))
    notes = done_notes(both, **NAMES)
    assert notes[-2:] == (
        OFFSET_NOT_MEASURED.format(map=TEN, scan=FORTY),
        NO_Z.format(map=TEN, scan=FORTY),
    )
    assert notes[:-2] == wells_left_out(both, **NAMES)
    assert notes[:-2]


def test_a_record_that_does_not_validate_adds_nothing(tmp_path: Path) -> None:
    # FM-125: records are data. A route that does not validate says no well; an export that
    # does not validate adds neither line; neither raises.
    document = _seeded(tmp_path, export=_export(offset_um=None))
    path = tmp_path / "run.json"
    for plugin in ("route", "nis-export"):
        then = document.stages[plugin].started_utc
        write_stage(
            path,
            StageRecord(
                plugin=plugin,
                provides=plugin,
                attempt="a9",
                status=StageStatus.done,
                started_utc=then.replace(day=then.day + 1),
                finished_utc=then.replace(day=then.day + 1),
                profile="demo",
                dry_run=False,
                smc_version="0",
                params={},
                result={"positions": "not a list"},
            ),
        )
    broken = RunDocument.load(path)
    assert done_notes(broken, **NAMES) == ()
    # A run with no route yet (every refresh of the tool before its end) says nothing.
    assert done_notes(RunDocument.new(), **NAMES) == ()
    # A failed route is no route.
    assert wells_left_out(_failed_route(tmp_path / "failed"), **NAMES) == ()


def _failed_route(tmp_path: Path) -> RunDocument:
    document = _seeded(tmp_path)
    then = document.stages["route"].started_utc
    write_stage(
        tmp_path / "run.json",
        StageRecord(
            plugin="route",
            provides="route",
            attempt="a9",
            status=StageStatus.failed,
            started_utc=then.replace(day=then.day + 1),
            finished_utc=then.replace(day=then.day + 1),
            profile="demo",
            dry_run=False,
            smc_version="0",
            params={},
            result=None,
        ),
    )
    return RunDocument.load(tmp_path / "run.json")


def _replaced(
    document: RunDocument,
    path: Path,
    slot: str,
    *,
    status: StageStatus,
    result: dict[str, object] | None,
) -> RunDocument:
    """``document`` with a newer record of ``slot``'s provider: ``status`` and ``result``."""
    old = document.provider(slot)
    assert old is not None
    then = old.started_utc
    write_stage(
        path,
        old.model_copy(
            update={
                "attempt": "a9",
                "status": status,
                "started_utc": then.replace(day=then.day + 1),
                "finished_utc": then.replace(day=then.day + 1),
                "result": result,
            }
        ),
    )
    return RunDocument.load(path)


@pytest.mark.parametrize("slot", ["scan-plan", "scan", "cells"])
@pytest.mark.parametrize(
    ("case", "status", "result"),
    [
        ("invalid", StageStatus.done, {"wells": "not a list", "frames": 3}),
        ("failed", StageStatus.failed, None),
        ("stopped", StageStatus.stopped, None),
    ],
)
def test_a_route_beside_an_unusable_upstream_record_says_nothing(
    tmp_path: Path,
    slot: str,
    case: str,
    status: StageStatus,
    result: dict[str, object] | None,
) -> None:
    # FM-125: a done route beside a scan-plan, scan or cells record that is not usable (a
    # bench re-run after the end, a file edited by hand) is read as no answer, never as an
    # error: the tool's every refresh and the session's done line read it.
    document = _seeded(tmp_path, wells=("A1", "A2"))
    broken = _replaced(
        document, tmp_path / "run.json", slot, status=status, result=result
    )
    assert wells_left_out(broken, **NAMES) == ()
    assert done_notes(broken, **NAMES) == ()


@pytest.mark.parametrize("slot", ["scan-plan", "scan", "cells"])
def test_a_route_with_an_upstream_record_missing_says_nothing(
    tmp_path: Path, slot: str
) -> None:
    document = _seeded(tmp_path, wells=("A1", "A2"))
    record = document.provider(slot)
    assert record is not None
    stages = {
        name: kept for name, kept in document.stages.items() if kept is not record
    }
    missing = document.model_copy(update={"stages": stages})
    assert missing.provider(slot) is None
    assert wells_left_out(missing, **NAMES) == ()


def test_a_failed_route_that_still_carries_a_result_is_no_route(tmp_path: Path) -> None:
    # Only a done route is the list: a failed one is not read even when its result validates.
    document = _seeded(tmp_path, wells=("A1", "A2"))
    route = document.provider("route")
    assert route is not None
    failed = _replaced(
        document,
        tmp_path / "run.json",
        "route",
        status=StageStatus.failed,
        result=route.result,
    )
    assert wells_left_out(failed, **NAMES) == ()


def _frames_of(document: RunDocument, well: str) -> int:
    record = document.provider("scan")
    assert record is not None
    assert record.result is not None
    return sum(1 for frame in record.result["frames"] if frame["well"] == well)


def _without_the_frames_of(document: RunDocument, path: Path, well: str) -> RunDocument:
    """``document`` with a newer ``scan`` record that holds none of ``well``'s frames."""
    record = document.provider("scan")
    assert record is not None
    assert record.result is not None
    kept = [frame for frame in record.result["frames"] if frame["well"] != well]
    return _replaced(
        document,
        path,
        "scan",
        status=StageStatus.done,
        result={**record.result, "frames": kept},
    )


def test_a_well_with_no_frame_says_so_first(tmp_path: Path) -> None:
    # m5 §30.14 D75, first cause: the scan record holds no frame of the well (a well the plan
    # lists that the map did not reach), so neither the lock nor the objects can be said.
    document = _seeded(tmp_path, wells=("A1", "A2"))
    bare = _without_the_frames_of(document, tmp_path / "run.json", "A2")

    assert wells_left_out(bare, **NAMES) == (NO_FRAME.format(well="A2", map=TEN),)
    # Said before the lock: the well has objects in the cells record too, and it is still
    # the missing frame that is told.
    with_objects = _seeded(tmp_path / "o", wells=("A1", "B2"))
    bare = _without_the_frames_of(with_objects, tmp_path / "o" / "run.json", "B2")
    assert wells_left_out(bare, **NAMES) == (NO_FRAME.format(well="B2", map=TEN),)


def test_a_well_whose_frames_were_not_locked_names_no_share(tmp_path: Path) -> None:
    # Every frame unlocked is `NOT_LOCKED` alone: the share is for a well that was read in part.
    document = _seeded(tmp_path, wells=("A1", "A2"), unlocked=("A2",))
    (note,) = wells_left_out(document, **NAMES)
    assert note == NOT_LOCKED.format(well="A2", map=TEN)
    assert "frames were not read" not in note


def test_frames_off_or_none_are_read(tmp_path: Path) -> None:
    # The cells stage skips an `unlocked` frame and no other (FM-154): a well whose frames were
    # taken with the autofocus `off` or `none` was read, found no object, and says so.
    for state in ("off", "none"):
        document = _seeded(
            tmp_path / state,
            wells=("A1", "A2"),
            autofocus_not_on={"A2": state},
        )
        assert wells_left_out(document, **NAMES) == (
            NO_OBJECT.format(well="A2", map=TEN),
        ), state


def test_a_well_partly_unlocked_names_the_share(tmp_path: Path) -> None:
    # m5 §30.14 D75: three of the well's frames were not read, so what was found (or not) is
    # of the others, and the line says how many.
    document = _seeded(tmp_path, wells=("A1", "A2"), partly_unlocked=("A2",))
    n = _frames_of(document, "A2")
    assert n > 3
    (note,) = wells_left_out(document, **NAMES)
    assert note == (
        NO_OBJECT.format(well="A2", map=TEN)
        + "; "
        + UNLOCKED_SHARE.format(k=3, n=n, map=TEN)
    )
    assert note.endswith("were not read: the autofocus was not locked on them")

    # With objects in the well: `NO_FIELD` and the same share.
    with_objects = _seeded(
        tmp_path / "objects", wells=("A1", "B2"), partly_unlocked=("B2",)
    )
    n = _frames_of(with_objects, "B2")
    (note,) = wells_left_out(with_objects, **NAMES)
    assert note == (
        NO_FIELD.format(well="B2", n=3, map=TEN, selector=SELECTOR, scan=FORTY)
        + "; "
        + UNLOCKED_SHARE.format(k=3, n=n, map=TEN)
    )


@pytest.mark.parametrize("which", ["one", "all but one"])
def test_the_share_names_one_frame_and_all_but_one(tmp_path: Path, which: str) -> None:
    # One lost lock among many is the likeliest real case (FM-154): the share is named from the
    # first unlocked frame to the one before the last, not only for a few.
    probe = _seeded(tmp_path / "probe", wells=("A1", "A2"))
    n = _frames_of(probe, "A2")
    k = 1 if which == "one" else n - 1
    document = _seeded(
        tmp_path / "seeded",
        wells=("A1", "A2"),
        partly_unlocked=("A2",),
        unlocked_count=k,
    )
    (note,) = wells_left_out(document, **NAMES)
    share = UNLOCKED_SHARE_ONE if k == 1 else UNLOCKED_SHARE
    assert note == (
        NO_OBJECT.format(well="A2", map=TEN) + "; " + share.format(k=k, n=n, map=TEN)
    )


def test_no_share_when_every_frame_was_read(tmp_path: Path) -> None:
    document = _seeded(tmp_path, wells=("A1", "A2", "B2"))
    notes = wells_left_out(document, **NAMES)
    assert len(notes) == 2
    assert not any("were not read" in note for note in notes)


def test_the_objectives_unknown_are_said_in_words(tmp_path: Path) -> None:
    document = _seeded(tmp_path, wells=("A1", "A2"), export=_export(offset_um=None))
    notes = done_notes(document, map_objective=None, scan_objective=None)
    assert notes[0] == NO_OBJECT.format(well="A2", map="the map objective")
    assert "the scan objective" in notes[1]
