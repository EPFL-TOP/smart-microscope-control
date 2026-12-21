"""The run document (m3 §1.7): what is written, what is refused, what is stale.

Every document lives under ``tmp_path``. The exact text of a refusal is asserted
(FM-45): a bare word would also match the path, which is named after the test.
"""

from __future__ import annotations

import codecs
import json
import os
import pickle
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from smc.run import (
    RECIPE_TEXT_CHARS,
    RECIPE_TEXT_TAIL_CHARS,
    SCHEMA_VERSION,
    AskText,
    FieldEdit,
    FieldEdits,
    Mark,
    MosaicField,
    ReadRecord,
    RecipeEvent,
    RunDocument,
    RunDocumentError,
    StageRecord,
    StageStatus,
    WellMosaicRecord,
    append_recipe_event,
    ordered_marks,
    write_field_edits,
    write_marks,
    write_mosaic,
    write_proposed_marks,
    write_stage,
)
from smc.run import files as files_mod

T0 = datetime(2026, 10, 26, 9, 0, tzinfo=timezone.utc)
DONE = StageStatus.done


def _record(
    plugin: str = "a",
    *,
    provides: str | None = None,
    minute: int = 0,
    status: StageStatus = DONE,
    attempt: str | None = None,
    profile: str = "demo",
    dry_run: bool = False,
    reads: dict[str, ReadRecord | None] | None = None,
    result: dict[str, Any] | None = None,
    preset: str | None = None,
    offline: bool = False,
) -> StageRecord:
    started = T0 + timedelta(minutes=minute)
    return StageRecord(
        plugin=plugin,
        provides=provides or plugin,
        attempt=attempt or f"{plugin}-{minute}",
        status=status,
        started_utc=started,
        finished_utc=started + timedelta(seconds=1) if status is DONE else None,
        profile=profile,
        dry_run=dry_run,
        smc_version="0.0.1",
        params={},
        result=result if result is not None else ({} if status is DONE else None),
        reads=reads or {},
        preset=preset,
        offline=offline,
    )


def _read(of: StageRecord) -> ReadRecord:
    return ReadRecord(plugin=of.plugin, attempt=of.attempt)


def _doc(*records: StageRecord) -> RunDocument:
    return RunDocument(
        created_utc=T0, stages={record.plugin: record for record in records}
    )


def _write_json(path: Path, value: object) -> bytes:
    data = json.dumps(value).encode("utf-8")
    path.write_bytes(data)
    return data


def _valid_json(**top: object) -> dict[str, Any]:
    document = {"schema_version": SCHEMA_VERSION, "created_utc": "2026-10-26T09:00:00Z"}
    document.update(top)
    return document


def _error_of(path: Path) -> RunDocumentError:
    with pytest.raises(RunDocumentError) as raised:
        RunDocument.load(path)
    return raised.value


# --- round trip and encoding -------------------------------------------------


def test_a_written_document_loads_back_equal(tmp_path: Path) -> None:
    path = tmp_path / "run.json"
    written = write_stage(path, _record("a", result={"x_um": 1.5, "n": None}))
    loaded = RunDocument.load(path)
    assert loaded == written
    assert loaded.schema_version == SCHEMA_VERSION == 1
    assert loaded.stages["a"].result == {"x_um": 1.5, "n": None}
    text = path.read_text(encoding="utf-8")
    assert text.endswith("}\n")
    assert '\n  "schema_version": 1,' in text  # indent=2


def test_a_record_without_preset_is_written_without_the_key(tmp_path: Path) -> None:
    # A run that named no preset is written exactly as before the field existed,
    # so an older smc still reads the document (m5 §10.4).
    path = tmp_path / "run.json"
    write_stage(path, _record("a"))

    stored = json.loads(path.read_text(encoding="utf-8"))
    assert "preset" not in stored["stages"]["a"]
    assert RunDocument.load(path).stages["a"].preset is None


def test_a_record_with_preset_round_trips(tmp_path: Path) -> None:
    path = tmp_path / "run.json"
    write_stage(path, _record("a", preset="weekly"))
    write_stage(path, _record("b"))

    stored = json.loads(path.read_text(encoding="utf-8"))
    assert stored["stages"]["a"]["preset"] == "weekly"
    assert "preset" not in stored["stages"]["b"]
    loaded = RunDocument.load(path)
    assert loaded.stages["a"].preset == "weekly"
    assert loaded.stages["b"].preset is None


def test_a_record_that_is_not_offline_is_written_without_the_key(
    tmp_path: Path,
) -> None:
    # A stage made on a stand is written byte for byte as before the field
    # existed, so an older smc still reads the document: its model refuses a key
    # it does not know (FM-107).
    path = tmp_path / "run.json"
    record = _record("a")
    assert "offline" not in record.model_dump(mode="json")
    write_stage(path, record)

    assert '"offline"' not in path.read_text(encoding="utf-8")
    stored = json.loads(path.read_text(encoding="utf-8"))
    assert "offline" not in stored["stages"]["a"]
    assert RunDocument.load(path).stages["a"].offline is False


def test_an_offline_record_keeps_offline_through_a_write_and_a_load(
    tmp_path: Path,
) -> None:
    path = tmp_path / "run.json"
    write_stage(path, _record("a", offline=True))
    write_stage(path, _record("b"))

    stored = json.loads(path.read_text(encoding="utf-8"))
    assert stored["stages"]["a"]["offline"] is True
    assert "offline" not in stored["stages"]["b"]
    loaded = RunDocument.load(path)
    assert loaded.stages["a"].offline is True
    assert loaded.stages["b"].offline is False


def test_a_run_document_written_before_the_field_loads_as_not_offline(
    tmp_path: Path,
) -> None:
    # The text of a document made before `offline` existed: no key at all.
    path = tmp_path / "run.json"
    record = _record("a").model_dump(mode="json")
    assert "offline" not in record
    _write_json(path, _valid_json(stages={"a": record}))

    assert RunDocument.load(path).stages["a"].offline is False


def test_a_record_with_a_preset_and_offline_keeps_both_keys(tmp_path: Path) -> None:
    # The serializer drops each key on its own: one left out must not take the
    # other with it.
    path = tmp_path / "run.json"
    write_stage(path, _record("a", preset="weekly", offline=True))

    stored = json.loads(path.read_text(encoding="utf-8"))["stages"]["a"]
    assert stored["preset"] == "weekly"
    assert stored["offline"] is True


def test_a_lone_surrogate_in_a_result_is_written_as_ascii_and_reads_back(
    tmp_path: Path,
) -> None:
    # FM-05: an adapter's string can hold a lone surrogate, and "µm" is not ASCII.
    path = tmp_path / "run.json"
    label = f"{chr(0xDC80)} µm"
    written = write_stage(path, _record("a", result={"label": label}))
    assert max(path.read_bytes()) < 0x80
    loaded = RunDocument.load(path)
    assert loaded == written
    result = loaded.stages["a"].result
    assert result is not None
    assert result["label"] == label


def test_a_byte_order_mark_is_accepted(tmp_path: Path) -> None:
    # FM-80: Notepad's "UTF-8" before Windows 10 1903 starts the file with a mark.
    path = tmp_path / "run.json"
    written = write_stage(path, _record("a"))
    path.write_bytes(codecs.BOM_UTF8 + path.read_bytes())
    assert RunDocument.load(path) == written


def test_a_missing_file_gives_a_new_document_and_creates_nothing(
    tmp_path: Path,
) -> None:
    path = tmp_path / "run.json"
    doc = RunDocument.load_or_new(path)
    assert doc.stages == {}
    assert doc.schema_version == SCHEMA_VERSION
    assert doc.created_utc.utcoffset() == timedelta(0)
    assert list(tmp_path.iterdir()) == []


def test_a_missing_file_is_refused_by_load(tmp_path: Path) -> None:
    error = _error_of(tmp_path / "run.json")
    assert error.reason == "does not exist"
    assert error.path == tmp_path / "run.json"


# --- refused documents -------------------------------------------------------


def test_a_newer_schema_version_is_refused_and_names_both_versions(
    tmp_path: Path,
) -> None:
    path = tmp_path / "run.json"
    _write_json(path, _valid_json(schema_version=2))
    assert _error_of(path).reason == (
        "written by a newer smc (schema 2); this smc reads schema 1 — upgrade smc"
    )


def test_an_unknown_field_is_refused_not_dropped(tmp_path: Path) -> None:
    # FM-107: loading and rewriting would drop a field this smc does not know.
    path = tmp_path / "run.json"
    record = json.loads(_record("a").model_dump_json())
    record["future_field"] = 1
    _write_json(path, _valid_json(stages={"a": record}))
    reason = _error_of(path).reason
    assert reason.startswith("stages.a.future_field: Extra inputs are not permitted")
    assert "upgrade smc" in reason


def test_invalid_json_is_refused_with_its_line(tmp_path: Path) -> None:
    path = tmp_path / "run.json"
    path.write_text('{\n  "schema_version": 1,\n  "stages": {,\n}\n', encoding="utf-8")
    assert _error_of(path).reason == (
        "is not valid JSON: Expecting property name enclosed in double quotes "
        "(line 3, column 14); it was left as it is, restore it from a copy"
    )


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        pytest.param(
            b"[1, 2]", "holds a JSON list, not an object", id="top-level-not-an-object"
        ),
        pytest.param(
            b'{"created_utc": "2026-10-26T09:00:00Z"}',
            "has no schema_version; smc always writes one, so this file is not a "
            "run document",
            id="no-schema-version",
        ),
        pytest.param(
            b'{"schema_version": "1"}',
            "schema_version must be an integer, got '1'",
            id="schema-version-text",
        ),
        pytest.param(
            b'{"schema_version": true}',
            "schema_version must be an integer, got True",
            id="schema-version-bool",
        ),
        pytest.param(
            b'{"schema_version": 0}',
            "schema_version must be 1 or more, got 0",
            id="schema-version-zero",
        ),
        pytest.param(
            b'{"schema_version": 1, "created_utc": NaN}',
            "contains NaN, which JSON does not allow",
            id="nan",
        ),
        pytest.param(
            b'{"schema_version": 1}',
            "created_utc: Field required",
            id="validation",
        ),
        pytest.param(
            b"\xff\xfe{\x00}\x00",
            "is not UTF-8 text (invalid start byte at byte 0)",
            id="not-utf-8",
        ),
    ],
)
def test_a_document_that_cannot_be_read_is_refused_with_its_reason(
    tmp_path: Path, content: bytes, reason: str
) -> None:
    path = tmp_path / "run.json"
    path.write_bytes(content)
    error = _error_of(path)
    assert error.reason.startswith(reason)
    assert str(error).startswith(f"{path}: ")
    assert path.read_bytes() == content


def test_a_folder_is_refused_as_a_run_document(tmp_path: Path) -> None:
    error = _error_of(tmp_path)
    assert error.reason == "is a folder, not a run document; name a file"


def test_an_unreadable_document_is_never_overwritten(tmp_path: Path) -> None:
    # The document may be the only record of an experiment (m3 §1.7).
    path = tmp_path / "run.json"
    corrupt = b'{"schema_version": 1, "stages": '
    path.write_bytes(corrupt)
    with pytest.raises(RunDocumentError) as raised:
        write_stage(path, _record("a"))
    assert raised.value.reason.startswith("is not valid JSON: ")
    assert raised.value.record == _record("a")  # the work is not lost with it
    assert path.read_bytes() == corrupt
    assert [p.name for p in tmp_path.iterdir()] == ["run.json"]
    with pytest.raises(RunDocumentError):
        RunDocument.load_or_new(path)


def test_a_run_document_error_survives_pickle() -> None:
    # Like every error of the layer: it may cross a worker process.
    record = _record("a")
    error = RunDocumentError(
        Path("run.json"), "could not be replaced", kept=Path(".tmp"), record=record
    )
    copy = pickle.loads(pickle.dumps(error))
    assert (copy.path, copy.reason, copy.kept, copy.record) == (
        Path("run.json"),
        "could not be replaced",
        Path(".tmp"),
        record,
    )
    assert str(copy) == str(error)


# --- writing -----------------------------------------------------------------


def test_write_stage_keeps_the_other_stages_written_meanwhile(tmp_path: Path) -> None:
    path = tmp_path / "run.json"
    write_stage(path, _record("a", minute=0))
    write_stage(path, _record("b", minute=1))  # another writer, in between
    written = write_stage(path, _record("a", minute=2))
    assert sorted(written.stages) == ["a", "b"]
    assert written.stages["a"].attempt == "a-2"
    assert RunDocument.load(path) == written


def test_a_failed_replace_keeps_the_document_and_names_the_kept_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # FM-38: the old file stays whole; the new text is on disk and named.
    path = tmp_path / "run.json"
    write_stage(path, _record("a", minute=0))
    before = path.read_bytes()

    def refuse(src: object, dst: object) -> None:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(files_mod.os, "replace", refuse)
    monkeypatch.setattr(files_mod.time, "sleep", lambda seconds: None)
    new = _record("b", minute=1)
    with pytest.raises(RunDocumentError) as raised:
        write_stage(path, new)
    error = raised.value
    assert path.read_bytes() == before
    assert error.kept is not None
    assert error.kept.parent == tmp_path
    assert error.kept.name.startswith(".run.json.")
    assert error.kept.name.endswith(".smc-tmp")
    assert error.reason == (
        f"could not be replaced (Permission denied); it is as it was, and the new "
        f"text is kept as {error.kept}. Close any program that holds run.json "
        f"open, then run the stage again"
    )
    assert error.record == new
    kept = json.loads(error.kept.read_text(encoding="utf-8"))
    assert sorted(kept["stages"]) == ["a", "b"]


def test_a_replace_refused_four_times_then_allowed_succeeds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # FM-24: antivirus or an indexer holds the file for a moment on Windows.
    path = tmp_path / "run.json"
    real_replace, refused, waits = os.replace, [], []

    def flaky(src: Any, dst: Any) -> None:
        if len(refused) < 4:
            refused.append(src)
            raise PermissionError(13, "Permission denied")
        real_replace(src, dst)

    monkeypatch.setattr(files_mod.os, "replace", flaky)
    monkeypatch.setattr(files_mod.time, "sleep", waits.append)
    written = write_stage(path, _record("a"))
    assert len(refused) == 4
    assert waits == [0.05] * 4
    assert RunDocument.load(path) == written
    assert [p.name for p in tmp_path.iterdir()] == ["run.json"]


def test_a_replace_that_stays_refused_is_tried_five_times_and_no_more(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "run.json"
    calls, waits = [], []

    def refuse(src: Any, dst: Any) -> None:
        calls.append(src)
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(files_mod.os, "replace", refuse)
    monkeypatch.setattr(files_mod.time, "sleep", waits.append)
    with pytest.raises(RunDocumentError):
        write_stage(path, _record("a"))
    assert (len(calls), waits) == (5, [0.05] * 4)


def test_a_read_refused_four_times_then_allowed_succeeds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # FM-24: the file was replaced a moment ago, and a sync client or antivirus
    # may hold it; every write_stage and every checkpoint begins with a read.
    path = tmp_path / "run.json"
    written = write_stage(path, _record("a", minute=0))
    real_read, refused, waits = Path.read_bytes, [], []

    def flaky(self: Path) -> bytes:
        if len(refused) < 4:
            refused.append(self)
            raise PermissionError(13, "Permission denied")
        return real_read(self)

    monkeypatch.setattr(Path, "read_bytes", flaky)
    monkeypatch.setattr(files_mod.time, "sleep", waits.append)
    assert RunDocument.load(path) == written
    assert (len(refused), waits) == (4, [0.05] * 4)
    # The read of a write goes through the same retry: the other stage survives.
    refused.clear()
    waits.clear()
    both = write_stage(path, _record("b", minute=1))
    assert sorted(both.stages) == ["a", "b"]
    assert len(refused) == 4


def test_a_read_that_stays_refused_says_what_to_do(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "run.json"
    write_stage(path, _record("a"))
    calls, waits = [], []

    def refuse(self: Path) -> bytes:
        calls.append(self)
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(Path, "read_bytes", refuse)
    monkeypatch.setattr(files_mod.time, "sleep", waits.append)
    error = _error_of(path)
    assert len(calls) == 5
    assert error.reason == (
        "could not be read (Permission denied); close any program that holds "
        "run.json open and check that you may read it, then run the stage again"
    )


def test_a_ctrl_c_while_the_document_is_written_leaves_it_as_it_was(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The operator's stop passes through, and no temporary file is left behind.
    path = tmp_path / "run.json"
    write_stage(path, _record("a", minute=0))
    before = path.read_bytes()

    def interrupt(fd: int) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(files_mod.os, "fsync", interrupt)
    with pytest.raises(KeyboardInterrupt):
        write_stage(path, _record("b", minute=1))
    assert path.read_bytes() == before
    assert [p.name for p in tmp_path.iterdir()] == ["run.json"]


def test_a_failed_write_leaves_no_temporary_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "run.json"
    write_stage(path, _record("a", minute=0))
    before = path.read_bytes()

    def full(fd: int) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(files_mod.os, "fsync", full)
    with pytest.raises(RunDocumentError) as raised:
        write_stage(path, _record("b", minute=1))
    assert raised.value.reason == (
        "could not be written (No space left on device); it is as it was"
    )
    assert raised.value.kept is None
    assert path.read_bytes() == before
    assert [p.name for p in tmp_path.iterdir()] == ["run.json"]


def test_a_folder_that_does_not_exist_is_a_run_document_error(
    tmp_path: Path,
) -> None:
    path = tmp_path / "missing" / "run.json"
    with pytest.raises(RunDocumentError) as raised:
        write_stage(path, _record("a"))
    assert raised.value.reason.startswith("could not be written (")
    assert raised.value.kept is None


def test_a_document_is_created_with_the_mode_of_a_plain_write(tmp_path: Path) -> None:
    # `mkstemp`'s 0600 would survive the rename (review of #89).
    path = tmp_path / "run.json"
    plain = tmp_path / "plain.txt"
    plain.write_text("x", encoding="utf-8")
    write_stage(path, _record("a"))
    assert path.stat().st_mode & 0o777 == plain.stat().st_mode & 0o777


# --- slots and staleness -----------------------------------------------------


def test_provider_is_the_latest_attempt_even_when_it_failed() -> None:
    older = _record("register", provides="plate", minute=0)
    failed = _record("register", provides="plate", minute=5, status=StageStatus.failed)
    doc = _doc(failed)  # one record per plugin: the re-run replaced the older one
    assert older.attempt != failed.attempt
    provider = doc.provider("plate")
    assert provider is not None
    assert (provider.attempt, provider.status) == ("register-5", StageStatus.failed)
    assert doc.provider("nothing") is None


def test_two_plugins_providing_one_slot_resolve_to_the_latest() -> None:
    registered = _record("register", provides="plate", minute=1)
    found = _record("find", provides="plate", minute=2)
    assert _doc(registered, found).provider("plate") == found
    registered_later = _record("register", provides="plate", minute=3)
    assert _doc(registered_later, found).provider("plate") == registered_later


def test_a_tie_on_the_start_time_goes_to_the_plugin_name() -> None:
    a = _record("a-plate", provides="plate", minute=1)
    b = _record("b-plate", provides="plate", minute=1)
    assert _doc(a, b).provider("plate") == b
    assert _doc(b, a).provider("plate") == b


def test_rerunning_an_upstream_makes_its_reader_stale() -> None:
    up = _record("up", minute=0)
    reader = _record("reader", minute=1, reads={"up": _read(up)})
    assert not _doc(up, reader).is_stale("reader")
    rerun = _record("up", minute=2, attempt="up-again")
    assert _doc(rerun, reader).is_stale("reader")
    assert not _doc(rerun, reader).is_stale("up")  # it read nothing


def test_a_reader_whose_upstream_vanished_is_stale() -> None:
    up = _record("up", minute=0)
    reader = _record("reader", minute=1, reads={"up": _read(up)})
    assert _doc(reader).is_stale("reader")


def test_a_provider_by_another_plugin_makes_the_reader_stale() -> None:
    registered = _record("register", provides="plate", minute=0)
    reader = _record("wells", minute=1, reads={"plate": _read(registered)})
    found = _record("find", provides="plate", minute=2)
    assert _doc(registered, found, reader).is_stale("wells")


def test_staleness_propagates_through_two_levels() -> None:
    a = _record("a", minute=0)
    b = _record("b", minute=1, reads={"a": _read(a)})
    c = _record("c", minute=2, reads={"b": _read(b)})
    assert not _doc(a, b, c).is_stale("c")
    a_again = _record("a", minute=3, attempt="a-again")
    doc = _doc(a_again, b, c)
    assert doc.is_stale("b")
    assert doc.is_stale("c")  # its own input b is current, but b is stale


def test_an_unknown_plugin_and_a_cycle_are_not_stale() -> None:
    assert not _doc().is_stale("nobody")
    # Hand-edited: a and b read each other; a visited set ends the walk.
    a = _record("a", minute=0, attempt="a1")
    b = _record("b", minute=1, attempt="b1")
    a = a.model_copy(update={"reads": {"b": _read(b)}})
    b = b.model_copy(update={"reads": {"a": _read(a)}})
    assert not _doc(a, b).is_stale("a")


def test_an_optional_read_recorded_as_none_is_stale_once_provided() -> None:
    scan = _record("scan", minute=0, reads={"timings": None})
    assert not _doc(scan).is_stale("scan")
    timing = _record("timing", provides="timings", minute=1)
    assert _doc(scan, timing).is_stale("scan")
    unfinished = _record(
        "timing", provides="timings", minute=1, status=StageStatus.failed
    )
    assert not _doc(scan, unfinished).is_stale("scan")  # still not usable


# --- usability ---------------------------------------------------------------


def _unusable(doc: RunDocument, slot: str = "plate", **kw: Any) -> str | None:
    return doc.unusable(
        slot, profile=kw.get("profile", "demo"), dry_run=kw.get("dry_run", False)
    )


def test_a_usable_slot_has_no_reason() -> None:
    assert _unusable(_doc(_record("register", provides="plate"))) is None


@pytest.mark.parametrize(
    ("make", "kw", "reason"),
    [
        pytest.param(
            lambda: _doc(),
            {},
            "the run document has no plate; smc run --list shows which plugin "
            "provides it",
            id="no-provider",
        ),
        pytest.param(
            lambda: _doc(
                _record("register", provides="plate", status=StageStatus.failed)
            ),
            {},
            "the last run of register ended failed; run it again",
            id="failed",
        ),
        pytest.param(
            lambda: _doc(
                _record("register", provides="plate", status=StageStatus.stopped)
            ),
            {},
            "the last run of register ended stopped; run it again",
            id="stopped",
        ),
        pytest.param(
            lambda: _doc(
                _record("register", provides="plate", status=StageStatus.running)
            ),
            {},
            "the last run of register is still running or was interrupted; run it "
            "again",
            id="running",
        ),
        pytest.param(
            lambda: _stale_plate_document(),
            {},
            "register read its inputs from an earlier run; run it again",
            id="stale",
        ),
        pytest.param(
            lambda: _doc(_record("register", provides="plate", profile="other")),
            {},
            "register was run on other, this is demo; run register again on this "
            "profile",
            id="other-profile",
        ),
        pytest.param(
            lambda: _doc(_record("register", provides="plate", dry_run=True)),
            {},
            "register was a dry run; run it without --dry-run",
            id="dry-run-provider",
        ),
    ],
)
def test_unusable_reasons(make: Any, kw: dict[str, Any], reason: str) -> None:
    assert _unusable(make(), **kw) == reason


def _stale_plate_document() -> RunDocument:
    origin = _record("origin", minute=0)
    register = _record(
        "register", provides="plate", minute=1, reads={"origin": _read(origin)}
    )
    return _doc(_record("origin", minute=2, attempt="origin-again"), register)


def test_the_checks_run_in_the_order_of_the_table() -> None:
    # A provider that is failed, stale, on another profile and a dry run at
    # once is reported as failed: the first row that applies wins.
    origin = _record("origin", minute=0)
    register = _record(
        "register",
        provides="plate",
        minute=1,
        status=StageStatus.failed,
        profile="other",
        dry_run=True,
        reads={"origin": _read(origin)},
    )
    doc = _doc(_record("origin", minute=2, attempt="again"), register)
    assert _unusable(doc) == "the last run of register ended failed; run it again"


def test_the_stale_row_comes_before_the_profile_row_and_that_before_the_dry_run_row() -> (
    None
):
    # Two rows are false at once: the first of the table is the reason (FM-43).
    origin = _record("origin", minute=0)
    again = _record("origin", minute=2, attempt="origin-again")
    stale_other_dry = _record(
        "register",
        provides="plate",
        minute=1,
        profile="other",
        dry_run=True,
        reads={"origin": _read(origin)},
    )
    assert _unusable(_doc(again, stale_other_dry)) == (
        "register read its inputs from an earlier run; run it again"
    )
    other_dry = _record(
        "register", provides="plate", minute=1, profile="other", dry_run=True
    )
    assert _unusable(_doc(other_dry)) == (
        "register was run on other, this is demo; run register again on this profile"
    )


def test_a_dry_run_may_read_a_real_result() -> None:
    doc = _doc(_record("register", provides="plate", dry_run=False))
    assert _unusable(doc, dry_run=True) is None
    dry = _doc(_record("register", provides="plate", dry_run=True))
    assert _unusable(dry, dry_run=True) is None
    assert _unusable(dry, dry_run=False) == (
        "register was a dry run; run it without --dry-run"
    )


# --- a stage that reads the slot it provides (m3 §24 D8) ------------------------


def _reader_unusable(doc: RunDocument, reader: str | None) -> str | None:
    return doc.unusable("plate", profile="demo", dry_run=False, reader=reader)


def test_a_stage_that_reads_its_own_slot_is_judged_on_the_other_provider() -> None:
    fit = _record("register", provides="plate", minute=0)
    turn = _record("turn", provides="plate", minute=1, reads={"plate": _read(fit)})
    doc = _doc(fit, turn)
    # Every consumer reads the turn; the turn itself reads the fit.
    assert doc.provider("plate") == turn
    assert doc.provider("plate", excluding="turn") == fit
    # Compared with itself (the latest provider) it would be stale forever.
    assert not doc.is_stale("turn")
    assert _reader_unusable(doc, "turn") is None
    # Its read is judged on the fit: a fit from another stand refuses it by name.
    elsewhere = _record("register", provides="plate", minute=0, profile="other")
    assert _reader_unusable(_doc(elsewhere, turn), "turn") == (
        "register was run on other, this is demo; run register again on this profile"
    )


def test_a_transform_after_a_fit_is_not_stale_and_its_readers_are() -> None:
    fit = _record("register", provides="plate", minute=0)
    plan = _record("plan", minute=1, reads={"plate": _read(fit)})
    turn = _record("turn", provides="plate", minute=2, reads={"plate": _read(fit)})
    doc = _doc(fit, plan, turn)
    assert not doc.is_stale("turn")
    assert doc.is_stale("plan")  # its wells were renamed
    assert _reader_unusable(doc, None) is None
    assert _reader_unusable(doc, "plan") is None
    planned_again = _record("plan", minute=3, reads={"plate": _read(turn)})
    assert not _doc(fit, planned_again, turn).is_stale("plan")


def test_a_fit_run_again_after_the_transform_is_the_provider() -> None:
    fit = _record("register", provides="plate", minute=0)
    turn = _record("turn", provides="plate", minute=1, reads={"plate": _read(fit)})
    plan = _record("plan", minute=2, reads={"plate": _read(turn)})
    fit_again = _record("register", provides="plate", minute=3, attempt="again")
    doc = _doc(fit_again, turn, plan)
    assert doc.provider("plate") == fit_again
    assert _reader_unusable(doc, None) is None
    # The turn is set aside: what it read was produced again, and it is no
    # longer the provider; its reader is stale.
    assert doc.is_stale("turn")
    assert doc.is_stale("plan")


def test_a_failed_fit_after_the_transform_leaves_the_slot_unusable() -> None:
    fit = _record("register", provides="plate", minute=0)
    turn = _record("turn", provides="plate", minute=1, reads={"plate": _read(fit)})
    failed = _record("register", provides="plate", minute=2, status=StageStatus.failed)
    doc = _doc(failed, turn)
    reason = "the last run of register ended failed; run it again"
    assert _reader_unusable(doc, None) == reason
    # The turn cannot rename it either: the fit it would read failed.
    assert _reader_unusable(doc, "turn") == reason


def test_excluding_a_plugin_that_does_not_provide_the_slot_changes_nothing() -> None:
    fit = _record("register", provides="plate", minute=0)
    plan = _record("plan", minute=1, reads={"plate": _read(fit)})
    fit_again = _record("register", provides="plate", minute=2, attempt="again")
    failed = _record("register", provides="plate", minute=2, status=StageStatus.failed)
    elsewhere = _record("register", provides="plate", minute=2, profile="other")
    for doc in (
        _doc(fit, plan),
        _doc(fit_again, plan),
        _doc(failed, plan),
        _doc(elsewhere, plan),
        _doc(plan),
    ):
        assert doc.provider("plate", excluding="plan") == doc.provider("plate")
        assert _reader_unusable(doc, "plan") == _reader_unusable(doc, None)


# --- the recipe's timeline (m5 §28.3) ----------------------------------------------------


def _event(kind: str, step: str = "stand", **fields: Any) -> RecipeEvent:
    values: dict[str, Any] = {"utc": T0, "kind": kind, "step": step}
    values.update(fields)
    return RecipeEvent(**values)


def test_a_document_without_a_recipe_is_written_without_the_key(
    tmp_path: Path,
) -> None:
    # Byte for byte what a document was before the field existed (m5 §28.2 D10): the
    # three keys in their order, and the text the dict without the field dumps to.
    path = tmp_path / "run.json"
    written = write_stage(path, _record("a"))

    text = path.read_text(encoding="ascii")
    stored = json.loads(text)
    assert list(stored) == ["schema_version", "created_utc", "stages"]
    before = {
        "schema_version": SCHEMA_VERSION,
        "created_utc": written.created_utc.isoformat().replace("+00:00", "Z"),
        "stages": {"a": _record("a").model_dump(mode="json")},
    }
    assert text == json.dumps(before, indent=2, ensure_ascii=True) + "\n"
    assert RunDocument.load(path).recipe is None


def test_a_recipe_timeline_round_trips_and_survives_write_stage(
    tmp_path: Path,
) -> None:
    path = tmp_path / "run.json"
    write_stage(path, _record("a"))
    append_recipe_event(path, recipe="plate-to-nis", version=1, event=_event("started"))
    long = "x" * (RECIPE_TEXT_CHARS + 50)
    append_recipe_event(
        path,
        recipe="plate-to-nis",
        version=1,
        event=_event(
            "ended",
            action="connect",
            how="done",
            text=f"two\nlines {long}",
            utc=T0 + timedelta(seconds=3),
        ),
    )
    # A stage written after the timeline keeps it: the document is copied, not rebuilt.
    write_stage(path, _record("b", minute=1))

    loaded = RunDocument.load(path)
    assert set(loaded.stages) == {"a", "b"}
    assert loaded.recipe is not None
    assert (loaded.recipe.recipe, loaded.recipe.version) == ("plate-to-nis", 1)
    assert [event.kind for event in loaded.recipe.events] == ["started", "ended"]
    ended = loaded.recipe.events[1]
    assert ended.action == "connect"
    assert ended.how == "done"
    # One line, cut by the writer to the bound with its mark, never refused. The text ends
    # in one long word, which has no tail worth keeping: it is cut at its end.
    assert len(ended.text) == RECIPE_TEXT_CHARS
    assert ended.text.startswith("two lines xxx")
    assert ended.text.endswith("…")
    assert ended.utc == T0 + timedelta(seconds=3)
    assert "recipe" in json.loads(path.read_text(encoding="ascii"))


def _words(count: int) -> str:
    """``count`` numbered words on one line, so that a cut text shows which of them it kept."""
    return " ".join(f"w{n:03d}" for n in range(count))


def _kept(
    tmp_path: Path, text: str, name: str = "run.json", kind: str = "ended"
) -> str:
    """What the writer keeps of an event's ``text`` (an ``ended`` one unless ``kind`` says), read back from the document ``name``."""
    path = tmp_path / name
    fields: dict[str, Any] = {"how": "failed"} if kind == "ended" else {}
    append_recipe_event(
        path,
        recipe="plate-to-nis",
        version=1,
        event=_event(kind, action="engage", text=text, **fields),
    )
    loaded = RunDocument.load(path)
    assert loaded.recipe is not None
    [event] = loaded.recipe.events
    return event.text


@pytest.mark.parametrize("kind", ["started", "ended", "asked", "answered"])
@pytest.mark.parametrize("words", [121, 140, 1000], ids=["just-over", "700", "5000"])
def test_a_long_event_text_keeps_both_ends_within_the_bound(
    tmp_path: Path, words: int, kind: str
) -> None:
    # m5 §28.11 D25 (#822): a layer text that ends with its advice cannot be put first by
    # the page, so the cut that ended it lost the advice. Both ends stay, of an event of
    # any kind: the page writes an ask's text as well as an outcome's.
    said = _words(words)
    assert len(said) > RECIPE_TEXT_CHARS

    kept = _kept(tmp_path, said, kind=kind)

    head, marker, tail = kept.partition(" … ")
    assert marker == " … "
    assert len(kept) <= RECIPE_TEXT_CHARS
    head_chars = RECIPE_TEXT_CHARS - len(" … ") - RECIPE_TEXT_TAIL_CHARS
    assert head == said[:head_chars].rstrip()
    # The tail is the text's last words, whole: at most the window, and the window's open
    # word (a word of five characters with its blank at most) left out.
    assert said.endswith(tail)
    assert RECIPE_TEXT_TAIL_CHARS - 5 <= len(tail) <= RECIPE_TEXT_TAIL_CHARS
    assert re.fullmatch(r"w\d{3}( w\d{3})*", tail)
    assert tail.endswith(f"w{words - 1:03d}")


def test_a_text_of_exactly_the_bound_is_not_cut_and_one_more_is(
    tmp_path: Path,
) -> None:
    at_the_bound = _words(150)[: RECIPE_TEXT_CHARS - 1] + "x"
    assert len(at_the_bound) == RECIPE_TEXT_CHARS
    assert _kept(tmp_path, at_the_bound) == at_the_bound

    over = _words(150)[:RECIPE_TEXT_CHARS] + "x"
    assert len(over) == RECIPE_TEXT_CHARS + 1
    kept = _kept(tmp_path, over, name="over.json")
    assert " … " in kept
    assert len(kept) <= RECIPE_TEXT_CHARS


def test_the_cut_is_taken_on_the_text_as_one_line(tmp_path: Path) -> None:
    # The bound is on the line the document keeps (m5 §28.11.3): runs of blanks and line
    # breaks count once, so a text that is long only for them is not cut, and a long one
    # keeps the head and the tail of its one-line form.
    padded = "\n".join(f"    step {n:03d}: ok" + " " * 30 for n in range(14))
    one_line = " ".join(padded.split())
    assert len(padded) > RECIPE_TEXT_CHARS >= len(one_line)
    assert _kept(tmp_path, padded) == one_line

    long_padded = "\n".join(f"    step {n:03d}: ok" + " " * 30 for n in range(100))
    one_line = " ".join(long_padded.split())
    assert len(one_line) > RECIPE_TEXT_CHARS

    kept = _kept(tmp_path, long_padded, name="long.json")

    head, marker, tail = kept.partition(" … ")
    assert marker
    head_chars = RECIPE_TEXT_CHARS - len(" … ") - RECIPE_TEXT_TAIL_CHARS
    assert head == one_line[:head_chars].rstrip()
    assert one_line.endswith(tail)
    assert len(tail) > RECIPE_TEXT_TAIL_CHARS - 20


def test_the_tail_of_a_cut_text_starts_at_a_word(tmp_path: Path) -> None:
    # The window of the last 200 characters opens inside a long word: the word's fragment
    # is left out, because a path that started in the removed middle would otherwise open
    # the tail with a piece the scrub does not find (FM-259).
    long_word = "LONGWORD" * 4
    rest = " ".join(["t"] * 95)
    said = f"{_words(100)} {long_word} {rest}"
    window = said[-RECIPE_TEXT_TAIL_CHARS:]
    assert said[-RECIPE_TEXT_TAIL_CHARS - 1] != " "
    fragment = window.split(" ")[0]
    assert fragment
    assert fragment in long_word

    kept = _kept(tmp_path, said)

    assert kept.endswith(f" … {rest}")
    assert fragment not in kept.partition(" … ")[2]


def test_a_tail_that_opens_on_a_word_is_kept_whole(tmp_path: Path) -> None:
    # The blank before the window: its first word is whole, and nothing of it is dropped.
    rest = " ".join([*["t"] * 99, "tt"])
    assert len(rest) == RECIPE_TEXT_TAIL_CHARS
    said = f"{_words(100)} {rest}"
    assert said[-RECIPE_TEXT_TAIL_CHARS - 1] == " "

    kept = _kept(tmp_path, said)

    assert kept.endswith(f" … {rest}")
    assert len(kept) <= RECIPE_TEXT_CHARS


def test_the_head_that_ends_on_a_blank_does_not_double_it_before_the_mark(
    tmp_path: Path,
) -> None:
    head_chars = RECIPE_TEXT_CHARS - len(" … ") - RECIPE_TEXT_TAIL_CHARS
    rest = " ".join(["t"] * 100)
    said = f"{'h' * (head_chars - 1)} {'m' * 100} {rest}"
    assert said[head_chars - 1] == " "

    kept = _kept(tmp_path, said)

    assert kept == f"{'h' * (head_chars - 1)} … {rest}"


def test_a_text_with_no_blank_in_its_tail_is_cut_at_its_end(tmp_path: Path) -> None:
    # One long path has no tail worth keeping, and a piece of it from its middle could
    # hide the account from the scrub: it is cut at its end, as it was before D25.
    said = f"{_words(60)} /mnt/lab/alice/{'x' * 2000}"
    assert " " not in said[-RECIPE_TEXT_TAIL_CHARS:]

    kept = _kept(tmp_path, said)

    assert kept == said[: RECIPE_TEXT_CHARS - 1] + "…"


def test_a_timeline_of_another_recipe_is_refused_and_nothing_is_written(
    tmp_path: Path,
) -> None:
    path = tmp_path / "run.json"
    append_recipe_event(path, recipe="plate-to-nis", version=1, event=_event("started"))
    before = path.read_bytes()

    for recipe, version in (("time-lapse", 1), ("plate-to-nis", 2)):
        with pytest.raises(RunDocumentError) as raised:
            append_recipe_event(
                path, recipe=recipe, version=version, event=_event("started")
            )
        assert raised.value.reason == (
            "this run document holds the timeline of plate-to-nis v1"
        )
    assert path.read_bytes() == before


def test_how_is_set_on_ended_events_only() -> None:
    assert _event("ended", how="failed").how == "failed"
    for kind in ("started", "asked", "answered"):
        assert _event(kind).how is None
        with pytest.raises(ValidationError, match="has no how"):
            _event(kind, how="done")
    with pytest.raises(ValidationError, match="says how it ended"):
        _event("ended")
    with pytest.raises(ValidationError):
        _event("ended", how="maybe")
    with pytest.raises(ValidationError):
        _event("started", step="")


#: The keys an event was written with before ``plate`` and ``wells`` existed (m5 §30.10 D33).
EVENT_KEYS = {"utc", "kind", "step", "action", "how", "text"}


def test_an_answer_carries_the_plate_and_wells_and_no_other_event_does(
    tmp_path: Path,
) -> None:
    path = tmp_path / "run.json"
    append_recipe_event(
        path,
        recipe="plate-to-nis",
        version=1,
        event=_event(
            "answered", action="ask plate-on", plate="96-well", wells=("B2", "C3")
        ),
    )

    loaded = RunDocument.load(path)
    assert loaded.recipe is not None
    [answered] = loaded.recipe.events
    assert (answered.plate, answered.wells) == ("96-well", ("B2", "C3"))
    stored = json.loads(path.read_text(encoding="ascii"))["recipe"]["events"][0]
    assert stored["plate"] == "96-well"
    assert stored["wells"] == ["B2", "C3"]
    # A copy with another text (the writer's cut) keeps the choice.
    cut = answered.model_copy(update={"text": "cut"})
    assert (cut.plate, cut.wells) == ("96-well", ("B2", "C3"))
    # A plate with no wells yet is an answer's too, and writes no "wells" key.
    plate_only = _event("answered", plate="24-well")
    assert plate_only.model_dump(mode="json").keys() == EVENT_KEYS | {"plate"}

    # No other kind of event holds a choice: a reader that takes the latest event that has
    # a plate would read a start's as the operator's.
    for kind in ("started", "asked"):
        with pytest.raises(ValidationError, match="only an answered one"):
            _event(kind, plate="96-well")
        with pytest.raises(ValidationError, match="only an answered one"):
            _event(kind, plate="96-well", wells=("B2",))
    with pytest.raises(ValidationError, match="only an answered one"):
        _event("ended", how="done", plate="96-well")
    # Wells of no plate could not be read back: the plate says what the names mean.
    with pytest.raises(ValidationError, match="wells need a plate"):
        _event("answered", wells=("B2",))


def test_an_event_with_no_choice_is_written_as_before(tmp_path: Path) -> None:
    path = tmp_path / "run.json"
    for kind, fields in (
        ("started", {}),
        ("asked", {"text": "an ask"}),
        ("ended", {"how": "done"}),
        ("answered", {"action": "ask plate-on"}),
    ):
        append_recipe_event(
            path, recipe="plate-to-nis", version=1, event=_event(kind, **fields)
        )

    text = path.read_text(encoding="ascii")
    assert '"plate"' not in text
    assert '"wells"' not in text
    events = json.loads(text)["recipe"]["events"]
    assert [set(event) for event in events] == [EVENT_KEYS] * 4


def test_a_document_written_before_the_fields_loads_and_is_rewritten_unchanged(
    tmp_path: Path,
) -> None:
    path = tmp_path / "run.json"
    # The six keys, in the order the writer dumped them before the two fields existed.
    events = [
        {
            "utc": "2026-12-04T09:00:00Z",
            "kind": "started",
            "step": "stand",
            "action": None,
            "how": None,
            "text": "",
        },
        {
            "utc": "2026-12-04T09:00:05Z",
            "kind": "asked",
            "step": "plate",
            "action": "ask plate-on",
            "how": None,
            "text": "Choose the plate",
        },
        {
            "utc": "2026-12-04T09:01:00Z",
            "kind": "answered",
            "step": "plate",
            "action": "ask plate-on",
            "how": None,
            "text": "",
        },
    ]
    old = {
        "schema_version": SCHEMA_VERSION,
        "created_utc": "2026-10-26T09:00:00Z",
        "stages": {},
        "recipe": {"recipe": "plate-to-nis", "version": 1, "events": events},
    }
    written = json.dumps(old, indent=2, ensure_ascii=True) + "\n"
    path.write_bytes(written.encode("ascii"))

    loaded = RunDocument.load(path)

    assert loaded.recipe is not None
    assert all(e.plate is None and e.wells == () for e in loaded.recipe.events)
    # What a rewrite dumps, byte for byte as the file had it (the writer's own dump).
    again = json.dumps(loaded.model_dump(mode="json"), indent=2, ensure_ascii=True)
    assert (again + "\n").encode("ascii") == written.encode("ascii")


def test_a_naive_recipe_stamp_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValidationError):
        _event("started", utc=datetime(2026, 12, 4, 9, 0))
    # And a file that holds one is refused on load, never read as local time.
    path = tmp_path / "run.json"
    _write_json(
        path,
        _valid_json(
            recipe={
                "recipe": "plate-to-nis",
                "version": 1,
                "events": [
                    {"utc": "2026-12-04T09:00:00", "kind": "started", "step": "stand"}
                ],
            }
        ),
    )
    assert _error_of(path).reason.startswith("recipe.events.0.utc: ")


# --- a question in parts (m5 §30.15 D100) ------------------------------------------------


def _ask_text(**fields: Any) -> AskText:
    values: dict[str, Any] = {
        "headline": "Focus on the cells in B3 at the 10x",
        "steps": (
            "lock the autofocus",
            "turn the focus knob until the cells are sharp",
        ),
        "why": "smc found no sharp plane of cells in B3.",
    }
    values.update(fields)
    return AskText(**values)


def test_an_ask_text_says_its_sentence_from_its_parts() -> None:
    assert _ask_text().sentence() == (
        "Focus on the cells in B3 at the 10x: lock the autofocus; "
        "turn the focus knob until the cells are sharp. "
        "smc found no sharp plane of cells in B3."
    )
    # Steps and why are each optional: the sentence closes at the headline's full stop.
    assert _ask_text(why="").sentence() == (
        "Focus on the cells in B3 at the 10x: lock the autofocus; "
        "turn the focus knob until the cells are sharp."
    )
    assert _ask_text(steps=()).sentence() == (
        "Focus on the cells in B3 at the 10x. smc found no sharp plane of cells in B3."
    )
    assert AskText(headline="Mark the objects").sentence() == "Mark the objects."


def test_an_asked_event_round_trips_its_ask(tmp_path: Path) -> None:
    path = tmp_path / "run.json"
    ask = _ask_text()
    append_recipe_event(
        path,
        recipe="plate-to-nis",
        version=10,
        event=_event("asked", action="ask well-plane B3", text=ask.sentence(), ask=ask),
    )

    loaded = RunDocument.load(path)

    assert loaded.recipe is not None
    [asked] = loaded.recipe.events
    assert asked.ask == ask
    assert asked.text == ask.sentence()
    stored = json.loads(path.read_text(encoding="ascii"))["recipe"]["events"][0]
    assert stored["ask"] == {
        "headline": ask.headline,
        "steps": list(ask.steps),
        "why": ask.why,
    }


def test_a_document_with_no_ask_is_dumped_as_before(tmp_path: Path) -> None:
    # FM-107: an event with no `ask` is written with the six keys it had before the field
    # existed, so an older smc (extra="forbid") still reads every document that has none.
    asked = _event("asked", action="ask plate-on", text="Choose the plate")
    assert asked.ask is None
    assert asked.model_dump(mode="json").keys() == EVENT_KEYS

    path = tmp_path / "run.json"
    append_recipe_event(path, recipe="plate-to-nis", version=10, event=asked)
    assert '"ask"' not in path.read_text(encoding="ascii")


def test_an_ask_on_another_event_is_refused() -> None:
    # A reader takes the last `asked` event's parts as the question on the screen: an end's
    # or an answer's would be read as a question.
    for kind, fields in (
        ("started", {}),
        ("ended", {"how": "done"}),
        ("answered", {}),
    ):
        with pytest.raises(ValidationError, match="only an asked one"):
            _event(kind, ask=_ask_text(), **fields)


def test_a_part_with_a_newline_or_an_empty_step_is_refused() -> None:
    with pytest.raises(ValidationError):
        AskText(headline="")
    with pytest.raises(ValidationError, match="one line"):
        AskText(headline="two\nlines")
    with pytest.raises(ValidationError, match="one line"):
        AskText(headline="A", steps=("fine", "two\nlines"))
    with pytest.raises(ValidationError, match="one line"):
        AskText(headline="A", why="two\r\nlines")
    with pytest.raises(ValidationError, match="empty"):
        AskText(headline="A", steps=("fine", ""))
    with pytest.raises(ValidationError, match="empty"):
        AskText(headline="A", steps=("   ",))
    with pytest.raises(ValidationError):
        AskText(headline="A", surprise="x")  # type: ignore[call-arg]


def test_append_recipe_event_cuts_each_part(tmp_path: Path) -> None:
    # The bound of `text` is the bound of every part, and each is cut as `text` is: both of
    # its ends, whole words, on one line (m5 §28.11 D25).
    path = tmp_path / "run.json"
    long = _words(150)
    assert len(long) > RECIPE_TEXT_CHARS
    ask = AskText(headline=long, steps=("short", long), why=long)

    append_recipe_event(
        path,
        recipe="plate-to-nis",
        version=10,
        event=_event("asked", action="ask plate-on", text="x", ask=ask),
    )

    loaded = RunDocument.load(path)
    assert loaded.recipe is not None
    kept = loaded.recipe.events[0].ask
    assert kept is not None
    assert kept.steps[0] == "short"
    for part in (kept.headline, kept.steps[1], kept.why):
        assert len(part) <= RECIPE_TEXT_CHARS
        assert " … " in part
        assert part.endswith("w149")


# --- the wells' mosaics (m5 §30.11 D44) --------------------------------------------------


def _mosaic(well: str = "B2", **fields: Any) -> WellMosaicRecord:
    values: dict[str, Any] = {
        "well": well,
        "objective": "2-Plan Fluor 10x",
        "file": f"scan/t1/mosaic/{well}.png",
        "x_min_um": -4000.0,
        "y_max_um": 4000.0,
        "um_per_px": 8.0,
        "width_px": 1000,
        "height_px": 1000,
        "reduction": 7,
        "matrix_um_per_px": ((1.1, 0.0), (0.0, 1.1)),
        "image_shape_px": (1412, 1412),
        "fields": (
            MosaicField(
                name=f"{well}_0000", x_um=0.0, y_um=0.0, file=f"scan/t1/{well}/f0.tif"
            ),
            MosaicField(name=f"{well}_0001", x_um=900.0, y_um=0.0, file=""),
        ),
        "missing": (f"{well}_0002",),
        "made_utc": T0,
    }
    values.update(fields)
    return WellMosaicRecord(**values)


def test_a_document_with_no_mosaic_is_dumped_without_the_field(tmp_path: Path) -> None:
    # Byte for byte what a document was before the field existed (§30.11 D44): the keys the
    # older smc knows, and a document that holds a mosaic is the one it refuses (FM-107).
    path = tmp_path / "run.json"
    write_stage(path, _record("a"))
    assert list(json.loads(path.read_text(encoding="ascii"))) == [
        "schema_version",
        "created_utc",
        "stages",
    ]
    assert RunDocument.load(path).mosaics == ()

    write_mosaic(path, _mosaic())
    stored = json.loads(path.read_text(encoding="ascii"))
    assert list(stored) == ["schema_version", "created_utc", "stages", "mosaics"]
    assert stored["schema_version"] == SCHEMA_VERSION == 1
    assert stored["mosaics"][0]["fields"][0]["file"] == "scan/t1/B2/f0.tif"


def test_write_mosaic_replaces_the_wells_record_and_keeps_the_stages_and_timeline(
    tmp_path: Path,
) -> None:
    path = tmp_path / "run.json"
    write_stage(path, _record("a"))
    append_recipe_event(path, recipe="plate-to-nis", version=1, event=_event("started"))
    write_mosaic(path, _mosaic("B2"))
    write_mosaic(path, _mosaic("B3"))
    # B2 drawn again (a resumed scan): its record is replaced in place, B3's is not moved.
    again = _mosaic("B2", missing=(), made_utc=T0 + timedelta(minutes=5))
    written = write_mosaic(path, again)

    loaded = RunDocument.load(path)
    assert loaded == written
    assert [m.well for m in loaded.mosaics] == ["B2", "B3"]
    assert loaded.mosaics[0] == again
    assert loaded.mosaics[0].made_utc == T0 + timedelta(minutes=5)
    assert set(loaded.stages) == {"a"}
    assert loaded.recipe is not None
    assert [e.kind for e in loaded.recipe.events] == ["started"]
    # A record written round-trips whole: the matrix, the shape and the fields in order.
    assert loaded.mosaics[1].matrix_um_per_px == ((1.1, 0.0), (0.0, 1.1))
    assert loaded.mosaics[1].image_shape_px == (1412, 1412)
    assert [f.name for f in loaded.mosaics[1].fields] == ["B3_0000", "B3_0001"]


def test_write_mosaic_reads_the_document_fresh(tmp_path: Path) -> None:
    # FM-38: a stage another writer added after the caller last looked survives.
    path = tmp_path / "run.json"
    write_mosaic(path, _mosaic("B2"))
    write_stage(path, _record("late"))
    write_mosaic(path, _mosaic("B3"))
    loaded = RunDocument.load(path)
    assert set(loaded.stages) == {"late"}
    assert [m.well for m in loaded.mosaics] == ["B2", "B3"]


def test_write_stage_keeps_the_mosaics(tmp_path: Path) -> None:
    path = tmp_path / "run.json"
    write_stage(path, _record("a"))
    write_mosaic(path, _mosaic("B2"))
    write_stage(path, _record("b", minute=1))
    append_recipe_event(path, recipe="plate-to-nis", version=1, event=_event("started"))

    loaded = RunDocument.load(path)
    assert set(loaded.stages) == {"a", "b"}
    assert [m.well for m in loaded.mosaics] == ["B2"]
    assert loaded.recipe is not None


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -float("inf")])
def test_a_mosaic_with_a_number_that_is_not_finite_is_refused_before_it_is_written(
    bad: float,
) -> None:
    # model_dump(mode="json") writes nan as null, which the document then refuses on
    # load: the bad number must not reach the file (FM-38's rule: never a file smc cannot read).
    with pytest.raises(ValidationError):
        _mosaic(x_min_um=bad)
    with pytest.raises(ValidationError):
        _mosaic(matrix_um_per_px=((1.1, bad), (0.0, 1.1)))
    with pytest.raises(ValidationError):
        MosaicField(name="B2_0000", x_um=bad, y_um=0.0, file="")


def test_a_mosaic_refused_by_the_document_leaves_it_as_it_was(tmp_path: Path) -> None:
    path = tmp_path / "run.json"
    path.write_bytes(b"{not json")
    before = path.read_bytes()
    with pytest.raises(RunDocumentError):
        write_mosaic(path, _mosaic())
    assert path.read_bytes() == before


# --- the marks (timelapse §3.1, D23) -----------------------------------------------------


def _mark(name: str, *, z_um: float = 12.5, field: str = "B2_0000") -> Mark:
    well = name.rpartition("_")[0]
    return Mark(name=name, well=well, x_um=100.0, y_um=-50.0, z_um=z_um, field=field)


def test_a_document_with_no_mark_is_written_byte_identical(tmp_path: Path) -> None:
    # A document no mark was placed in is the bytes it was before the fields existed: an
    # older smc refuses a key it does not know (FM-107), and SCHEMA_VERSION stays 1.
    path = tmp_path / "run.json"
    write_stage(path, _record("a"))
    write_mosaic(path, _mosaic())
    before = path.read_bytes()
    assert list(json.loads(before)) == [
        "schema_version",
        "created_utc",
        "stages",
        "mosaics",
    ]
    write_stage(path, _record("a"))
    assert path.read_bytes() == before

    # Every mark removed: the list is empty and left out, but the numbers given stay.
    write_marks(path, [_mark("B2_1")])
    write_marks(path, [])
    stored = json.loads(path.read_text(encoding="ascii"))
    assert "marks" not in stored
    assert stored["marks_given"] == {"B2": 1}
    assert stored["schema_version"] == SCHEMA_VERSION == 1


def test_marks_round_trip_and_keep_their_order(tmp_path: Path) -> None:
    path = tmp_path / "run.json"
    write_stage(path, _record("a"))
    append_recipe_event(path, recipe="plate-to-nis", version=1, event=_event("started"))
    write_mosaic(path, _mosaic("B2"))
    marks = [_mark("C3_1", z_um=-7.25, field="C3_0004"), _mark("B2_2"), _mark("B2_1")]
    written = write_marks(path, marks)

    loaded = RunDocument.load(path)
    assert loaded == written
    assert [m.name for m in loaded.marks] == ["C3_1", "B2_2", "B2_1"]
    assert loaded.marks[0] == marks[0]
    assert loaded.marks[0].z_um == -7.25
    assert loaded.marks[0].field == "C3_0004"
    assert loaded.marks_given == {"C3": 1, "B2": 2}
    # The other writers' fields travel with the marks, and the marks with theirs.
    assert set(loaded.stages) == {"a"}
    assert loaded.recipe is not None
    assert [m.well for m in loaded.mosaics] == ["B2"]
    write_stage(path, _record("b", minute=1))
    write_mosaic(path, _mosaic("B3"))
    append_recipe_event(path, recipe="plate-to-nis", version=1, event=_event("started"))
    assert RunDocument.load(path).marks == written.marks
    assert RunDocument.load(path).marks_given == {"C3": 1, "B2": 2}


def test_a_removed_marks_number_is_never_given_again(tmp_path: Path) -> None:
    path = tmp_path / "run.json"
    write_marks(path, [_mark("B2_1"), _mark("B2_2"), _mark("B2_3")])
    # B2_3, the largest, is removed: its number stays taken.
    written = write_marks(path, [_mark("B2_1"), _mark("B2_2")])
    assert written.marks_given == {"B2": 3}
    assert RunDocument.load(path).marks_given == {"B2": 3}
    # Every mark of the well removed: still taken.
    assert write_marks(path, []).marks_given == {"B2": 3}


@pytest.mark.parametrize(
    "name", ["B2", "B2_", "B2_0", "B3_1", "B2_x", "B2_-1", "B2_\N{SUPERSCRIPT TWO}"]
)
def test_a_mark_whose_name_is_not_its_well_and_a_number_is_refused(name: str) -> None:
    with pytest.raises(ValidationError, match="a mark's name is its well"):
        Mark(name=name, well="B2", x_um=0.0, y_um=0.0, z_um=0.0, field="B2_0000")


def test_a_mark_with_a_number_that_is_not_finite_is_refused() -> None:
    with pytest.raises(ValidationError):
        Mark(name="B2_1", well="B2", x_um=float("nan"), y_um=0.0, z_um=0.0, field="f")


def test_two_marks_of_one_name_are_refused_and_nothing_is_written(
    tmp_path: Path,
) -> None:
    path = tmp_path / "run.json"
    write_marks(path, [_mark("B2_1")])
    before = path.read_bytes()
    with pytest.raises(RunDocumentError, match="two marks are named B2_1"):
        write_marks(path, [_mark("B2_1"), _mark("B2_1")])
    assert path.read_bytes() == before


# --- the field edits (m5 §36.2 D2) ---------------------------------------------------------


def _edits(*done: FieldEdit, given: dict[str, int] | None = None) -> FieldEdits:
    return FieldEdits(
        proposal=ReadRecord(plugin="route", attempt="r1"),
        done=done,
        added_given=given or {},
    )


def _delete(name: str = "B2_0001") -> FieldEdit:
    return FieldEdit(kind="delete", name=name, well="B2", utc=T0, from_um=(1.0, 2.0))


def test_a_document_with_no_field_edits_is_written_as_before(tmp_path: Path) -> None:
    # An older smc refuses a key it does not know (FM-107): a document whose fields were
    # never edited, or whose edits were thrown away, has no key `field_edits`.
    path = tmp_path / "run.json"
    write_stage(path, _record("a"))
    write_marks(path, [_mark("B2_1")])
    before = path.read_bytes()
    assert "field_edits" not in json.loads(before)

    write_field_edits(path, _edits(_delete()))
    stored = json.loads(path.read_text(encoding="ascii"))
    assert stored["field_edits"]["done"][0]["kind"] == "delete"
    assert stored["schema_version"] == SCHEMA_VERSION == 1

    write_field_edits(path, None)
    assert path.read_bytes() == before


def test_write_field_edits_keeps_the_stages_the_timeline_and_the_marks_written_meanwhile(
    tmp_path: Path,
) -> None:
    path = tmp_path / "run.json"
    write_stage(path, _record("a"))
    write_field_edits(path, _edits(_delete()))
    # Other writers, after the edits: the edits survive their writes...
    write_stage(path, _record("b", minute=1))
    append_recipe_event(path, recipe="plate-to-nis", version=1, event=_event("started"))
    write_mosaic(path, _mosaic("B2"))
    write_marks(path, [_mark("B2_1")])
    loaded = RunDocument.load(path)
    assert loaded.field_edits == _edits(_delete())
    # ... and theirs survive the edits'.
    moved = FieldEdit(
        kind="move",
        name="B2_0002",
        well="B2",
        utc=T0,
        from_um=(0.0, 0.0),
        to_um=(5.0, -5.0),
    )
    written = write_field_edits(path, _edits(_delete(), moved, given={"B2": 2}))
    loaded = RunDocument.load(path)
    assert loaded == written
    assert set(loaded.stages) == {"a", "b"}
    assert loaded.recipe is not None
    assert [m.well for m in loaded.mosaics] == ["B2"]
    assert [m.name for m in loaded.marks] == ["B2_1"]
    assert loaded.field_edits is not None
    assert loaded.field_edits.done[1].to_um == (5.0, -5.0)
    assert loaded.field_edits.added_given == {"B2": 2}


@pytest.mark.parametrize(
    "shape",
    [
        {"kind": "delete"},
        {"kind": "delete", "from_um": (0.0, 0.0), "to_um": (1.0, 1.0)},
        {"kind": "delete", "from_um": (0.0, 0.0), "after": "B2_0001"},
        {"kind": "move", "from_um": (0.0, 0.0)},
        {"kind": "move", "to_um": (0.0, 0.0)},
        {"kind": "move", "from_um": (0.0, 0.0), "to_um": (1.0, 1.0), "after": "x"},
        {"kind": "add", "from_um": (0.0, 0.0), "to_um": (1.0, 1.0)},
        {"kind": "add"},
        {"kind": "add", "to_um": (float("nan"), 0.0)},
        {"kind": "copy", "to_um": (0.0, 0.0)},
    ],
)
def test_a_field_edit_of_a_shape_its_kind_does_not_have_is_refused(
    shape: dict[str, Any],
) -> None:
    with pytest.raises(ValidationError):
        FieldEdit(name="B2_0001", well="B2", utc=T0, **shape)


def test_a_field_edit_of_each_kind_in_its_shape_is_accepted() -> None:
    FieldEdit(kind="delete", name="B2_0001", well="B2", utc=T0, from_um=(0.0, 0.0))
    FieldEdit(
        kind="move",
        name="B2_0001",
        well="B2",
        utc=T0,
        from_um=(0.0, 0.0),
        to_um=(1.0, 0.0),
    )
    FieldEdit(kind="add", name="B2_a001", well="B2", utc=T0, to_um=(1.0, 0.0))
    FieldEdit(
        kind="add", name="B2_a002", well="B2", utc=T0, to_um=(1.0, 0.0), after="B2_0001"
    )


# --- the marks of version 3: ticked, proposed, ordered (timelapse §4.4 D47, D48, D51) --------


def test_a_version_2_mark_reads_ticked_and_placed(tmp_path: Path) -> None:
    # A document written before the two keys existed: its marks stay the time-lapse's
    # positions (D48), so nothing an operator placed is lost by the upgrade.
    path = tmp_path / "run.json"
    write_marks(path, [_mark("B2_1")])
    stored = json.loads(path.read_text(encoding="ascii"))
    for key in ("ticked", "proposed"):
        del stored["marks"][0][key]
    path.write_text(json.dumps(stored), encoding="ascii")
    mark = RunDocument.load(path).marks[0]
    assert mark.ticked is True
    assert mark.proposed is False


def test_marks_proposed_from_is_left_out_when_none_and_round_trips(
    tmp_path: Path,
) -> None:
    path = tmp_path / "run.json"
    written = write_marks(path, [_mark("B2_1")])
    assert written.marks_proposed_from is None
    assert "marks_proposed_from" not in json.loads(path.read_text(encoding="ascii"))

    proposed = Mark(
        name="B2_2",
        well="B2",
        x_um=1.0,
        y_um=2.0,
        z_um=3.0,
        field="B2_0001",
        ticked=False,
        proposed=True,
    )
    written = write_proposed_marks(path, [_mark("B2_1"), proposed], "well-objects@t0")
    assert written.marks_proposed_from == "well-objects@t0"
    loaded = RunDocument.load(path)
    assert loaded == written
    assert loaded.marks[1].proposed is True
    assert loaded.marks[1].ticked is False
    assert loaded.marks_given == {"B2": 2}


def test_write_marks_keeps_marks_proposed_from(tmp_path: Path) -> None:
    # An operator's tick or click rewrites the marks; the attempt that was adopted stays
    # named, or the recipe's step would ask for the proposal again after every tick.
    path = tmp_path / "run.json"
    write_proposed_marks(path, [_mark("B2_1")], "well-objects@t0")
    assert (
        write_marks(path, [_mark("B2_1"), _mark("B2_2")]).marks_proposed_from
        == "well-objects@t0"
    )
    assert RunDocument.load(path).marks_proposed_from == "well-objects@t0"


def test_ordered_marks_go_by_well_in_plate_order_then_number() -> None:
    marks = [
        _mark("A10_1"),
        _mark("A2_3"),
        _mark("B1_1"),
        _mark("A2_1"),
        _mark("AA1_1"),
        _mark("B2_10"),
        _mark("B2_9"),
        _mark("B2_2"),
    ]
    # The number is a number, not text: "B2_9" before "B2_10" (a name sort puts "B2_10" first).
    assert [m.name for m in ordered_marks(marks)] == [
        "A2_1",
        "A2_3",
        "A10_1",
        "B1_1",
        "B2_2",
        "B2_9",
        "B2_10",
        "AA1_1",
    ]
    assert ordered_marks([]) == ()
