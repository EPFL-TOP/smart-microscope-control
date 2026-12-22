"""What a test's own loggers said, read by name (FM-359, #1083).

``caplog.records`` holds the records of **every** logger of the phase being run, and the
root is left at DEBUG once a core was opened in the process (pymmcore-plus): the DEBUG
lines a Bokeh server writes every 15 s, a page session's periodic callback, a library's
warning from a thread of another test all fall into it. A test that compares the whole
list, or reads its first or its last line, measures the process and not the code: it
failed once on a Windows nightly (#1053) and once on CI (#1083) with the code right.

A test that makes an exact or a positional claim reads the lines of the logger it
claims about (``said(caplog, "smc.hardware.microscope")``); ``tests/unit/
test_caplog_reads_by_name.py`` keeps it so. A test that writes ``stray`` on purpose, at DEBUG
before its window and at WARNING inside it, fails every time if it reads the whole list.
"""

from __future__ import annotations

import logging

import pytest

#: The logger of the record a test writes on purpose, as a library or a server of another
#: test would (``stray``).
STRAY_LOGGER = "stray.library"


def records_of(
    caplog: pytest.LogCaptureFixture, *loggers: str
) -> list[logging.LogRecord]:
    """The records of the named loggers and of their children, and no other logger's.

    A name matches a logger of that name or a child of it (``smc.hardware`` reads
    ``smc.hardware.backends.mm``), never a sibling that shares the prefix of the text
    (``smc.hardwarefoo``). At least one name is required: a claim about "whatever was
    logged" is the read this function exists to refuse.
    """
    if not loggers:
        raise ValueError(
            "name the logger(s) whose lines the test claims about: a read of every "
            "record measures the process, not the code (FM-359)"
        )
    return [
        record
        for record in caplog.records
        if any(
            record.name == name or record.name.startswith(f"{name}.")
            for name in loggers
        )
    ]


def said(caplog: pytest.LogCaptureFixture, *loggers: str) -> list[str]:
    """The lines (``getMessage()``) of the named loggers, in the order they were written.

    The level is the test's: each test sets its logger's level (``caplog.at_level(level,
    logger=name)``) to the lowest line it means to see.
    """
    return [record.getMessage() for record in records_of(caplog, *loggers)]


def stray(level: int, text: str) -> None:
    """Write one record of another logger: what a library, or a server of another test, writes in the window of the running one.

    The stray logger's own level is set to DEBUG here, so that the record is made
    whatever the root's level is (it is DEBUG only after a core was opened in the
    process): a test that writes it before its window at DEBUG and inside it at WARNING
    fails on every run if it reads every record, and not once in many.
    """
    logger = logging.getLogger(STRAY_LOGGER)
    logger.setLevel(logging.DEBUG)
    logger.log(level, text)
