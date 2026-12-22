"""``tests/log_lines.py``: the read of a test's own loggers by name (FM-359, #1083)."""

from __future__ import annotations

import logging

import pytest

from log_lines import STRAY_LOGGER, records_of, said, stray

OWN = "smc.hardware.microscope"


def _write(name: str, level: int, text: str) -> None:
    logging.getLogger(name).log(level, text)


def test_said_ignores_every_other_logger_at_every_level(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # The handler is at 0 before the window and WARNING inside it: a stray of every level
    # is written in both, as a server of another test would.
    logging.getLogger(OWN).setLevel(logging.DEBUG)
    stray(logging.DEBUG, "a server's stats line, before the window")
    stray(logging.INFO, "a library's note, before the window")
    with caplog.at_level(logging.WARNING, logger=OWN):
        stray(logging.WARNING, "a library's warning, inside the window")
        _write(OWN, logging.WARNING, "xy_stage XY: stop failed")
        stray(logging.ERROR, "a thread's error, after the line")
    assert said(caplog, OWN) == ["xy_stage XY: stop failed"]
    # ... and the whole list is what it was, which is why a test reads by name.
    assert len(caplog.records) > 1
    assert {r.name for r in caplog.records} == {STRAY_LOGGER, OWN}


def test_said_reads_the_children_of_a_logger_and_not_a_sibling_with_the_same_prefix(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.INFO, logger="smc.hardware"):
        _write("smc.hardware", logging.INFO, "the facade")
        _write("smc.hardware.backends.mm", logging.INFO, "a child")
        _write("smc.hardwarefoo", logging.INFO, "a sibling that shares the prefix")
        _write("smc", logging.INFO, "the parent")
    assert said(caplog, "smc.hardware") == ["the facade", "a child"]
    assert said(caplog, "smc.hardware.backends") == ["a child"]


def test_said_with_several_loggers_keeps_the_order_the_lines_were_written_in(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.INFO):
        _write("smc.selection", logging.INFO, "first")
        stray(logging.INFO, "not ours")
        _write("smc.launcher", logging.INFO, "second")
        _write("smc.selection", logging.INFO, "third")
    assert said(caplog, "smc.launcher", "smc.selection") == ["first", "second", "third"]


def test_said_formats_the_arguments_of_a_record_like_caplog_messages_does(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.INFO, logger=OWN):
        logging.getLogger(OWN).info("moved %s by %.1f um", "Z", 2.5)
    assert said(caplog, OWN) == ["moved Z by 2.5 um"] == caplog.messages


def test_said_with_no_logger_is_refused(caplog: pytest.LogCaptureFixture) -> None:
    with pytest.raises(ValueError, match="name the logger"):
        said(caplog)
    with pytest.raises(ValueError, match="name the logger"):
        records_of(caplog)


def test_a_stray_is_made_whatever_the_level_of_the_root(
    caplog: pytest.LogCaptureFixture,
) -> None:
    root = logging.getLogger()
    before = root.level
    root.setLevel(logging.WARNING)  # what a process is at until a core is opened
    try:
        stray(logging.DEBUG, "made at DEBUG although the root is at WARNING")
    finally:
        root.setLevel(before)
    assert [r.getMessage() for r in caplog.records if r.name == STRAY_LOGGER] == [
        "made at DEBUG although the root is at WARNING"
    ]
