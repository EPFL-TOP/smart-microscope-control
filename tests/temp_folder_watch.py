"""What a run needed of the disk its temporary folder is on, said at the end of every run (#1211).

A Windows runner of the CI ran out of disk twice in the suite (2026-12-30: 729 MB free for a
scan of 1,039 MB, and the runner itself could not write its own log; 2026-12-31: ``No space left
on device`` in a scan's frame). Nothing in either log said how much was free when the tests
began, nor what the suite had written: pytest keeps every ``tmp_path`` until the end of the run
unless told otherwise, and one full run wrote 25 GB. ``tmp_path_retention_policy = "failed"``
(``pyproject.toml``) deletes the folder of a test that passed; this plugin says what is left.

The process that reports the tests (the controller of ``pytest -n``, or the only process) reads
the free space at every test's report and writes one line in the summary: free when the tests
began, the lowest seen, and the size of the temporary folder at the end, before pytest deletes
it. The free space is the whole disk's: on a machine that does something else, what else it
writes is in the two first numbers, never in the third.
"""

from __future__ import annotations

import contextlib
import os
import shutil
from pathlib import Path

import pytest

#: Bound when the plugin is loaded, and once more by each watch when its run begins: a test
#: that replaces ``shutil.disk_usage`` (``a_disk_with_1_tb_free``), or this name, is still
#: running when its report is made in a run without workers, and its number is not the
#: machine's.
_disk_usage = shutil.disk_usage


def folder_bytes(folder: Path) -> int:
    """The bytes of the files under ``folder``; what cannot be read counts for nothing.

    A link is not followed: pytest leaves one beside every folder it numbers.
    """
    total = 0
    pending = [str(folder)]
    while pending:
        with contextlib.suppress(OSError), os.scandir(pending.pop()) as entries:
            for entry in entries:
                # Each entry on its own: a file that a thread renamed between the listing
                # and here must not take the rest of its folder out of the count.
                with contextlib.suppress(OSError):
                    if entry.is_dir(follow_symlinks=False):
                        pending.append(entry.path)
                    else:
                        total += entry.stat(follow_symlinks=False).st_size
    return total


class TempFolderWatch:
    """The free space of the temporary folder's disk over a run, and what the run left in it."""

    def __init__(self, config: pytest.Config) -> None:
        self._config = config
        self._usage = _disk_usage
        self._base: Path | None = None
        self.first_free: int | None = None
        self.lowest_free: int | None = None
        self.left: int | None = None

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        # The ``call`` report is made before the test's teardown, while its folder is there.
        if self._base is None:
            self._base = self._config._tmp_path_factory.getbasetemp()  # type: ignore[attr-defined]
        try:
            free = self._usage(self._base).free
        except OSError:
            return
        if self.first_free is None or self.lowest_free is None:
            self.first_free = self.lowest_free = free
        self.lowest_free = min(self.lowest_free, free)

    @pytest.hookimpl(tryfirst=True)  # before pytest's own, which deletes the folder
    def pytest_sessionfinish(self) -> None:
        if self._base is not None:
            self.left = folder_bytes(self._base)

    def pytest_terminal_summary(
        self, terminalreporter: pytest.TerminalReporter
    ) -> None:
        if self.first_free is None or self.lowest_free is None or self.left is None:
            return
        terminalreporter.write_line(
            f"temporary folder: {self.first_free / 1e9:.1f} GB free on its disk when the "
            f"tests began, {self.lowest_free / 1e9:.1f} GB at the lowest; "
            f"{self.left / 1e9:.2f} GB left in it at the end"
        )


def pytest_configure(config: pytest.Config) -> None:
    # A worker of ``pytest -n`` reports to the controller, which sees every test and holds
    # every worker's folder: a watch of its own would walk it a second time and say nothing.
    if not hasattr(config, "workerinput"):
        config.pluginmanager.register(TempFolderWatch(config), "temp-folder-watch")
