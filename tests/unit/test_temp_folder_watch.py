"""The suite's temporary folder: a passed test's is deleted, and every run says what was free and what is left (#1211).

The runs here are inner pytest runs on a folder of their own, with ``temp_folder_watch`` loaded by
their conftest as ``tests/conftest.py`` loads it, and a disk whose free space the test gives: no
verdict rests on what the machine has free (FM-388).
"""

from __future__ import annotations

import contextlib
import os
import re
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import temp_folder_watch

TESTS = Path(__file__).resolve().parents[1]
PYPROJECT = TESTS.parent / "pyproject.toml"

#: Every number of the line: free when the tests began, at the lowest, left at the end.
LINE = re.compile(
    r"^temporary folder: (?P<first>[\d.]+) GB free on its disk when the tests began, "
    r"(?P<lowest>[\d.]+) GB at the lowest; (?P<left>[\d.]+) GB left in it at the end$",
    re.MULTILINE,
)

#: A worker of an inner ``pytest -n`` starts without ``tests/`` on its path.
INNER_CONFTEST = f"""
import sys

sys.path.insert(0, {str(TESTS)!r})
pytest_plugins = ["temp_folder_watch"]
"""

Disk = Callable[..., None]


@pytest.fixture
def disk(monkeypatch: pytest.MonkeyPatch) -> Disk:
    """``disk(12, 7, 9)``: the free GB each look finds, the last one for every later look."""

    def answers(*free_gb: float) -> None:
        def looks() -> Iterator[float]:
            yield from free_gb
            while True:
                yield free_gb[-1]

        look = looks()

        def usage(path: Path) -> SimpleNamespace:
            assert Path(path).is_dir()  # as the real one, which raises (FM-260)
            return SimpleNamespace(free=int(next(look) * 1e9))

        monkeypatch.setattr(temp_folder_watch, "_disk_usage", usage)

    return answers


def _said(result: pytest.RunResult) -> list[tuple[float, float, float]]:
    return [
        (float(m["first"]), float(m["lowest"]), float(m["left"]))
        for m in LINE.finditer(result.stdout.str())
    ]


def test_a_passed_tests_folder_is_deleted_at_its_end_and_a_failed_ones_is_kept(
    pytester: pytest.Pytester,
) -> None:
    # Under this repository's own pyproject.toml: the setting is what keeps a run from
    # filling a runner's disk, and a failed test's files are what a developer reads.
    pytester.makepyfile(
        test_inner="""
        def test_passes(tmp_path):
            (tmp_path / "frame.tif").write_bytes(b"0" * 1000)

        def test_fails(tmp_path):
            (tmp_path / "frame.tif").write_bytes(b"0" * 1000)
            assert False
        """
    )
    base = pytester.path / "base"

    result = pytester.runpytest_inprocess(
        "-c",
        str(PYPROJECT),
        f"--rootdir={pytester.path}",
        f"--basetemp={base}",
        "-p",
        "no:cacheprovider",
        str(pytester.path / "test_inner.py"),
    )

    result.assert_outcomes(passed=1, failed=1)
    assert (base / "test_fails0" / "frame.tif").is_file()
    assert not (base / "test_passes0").exists()


def test_the_run_says_what_was_free_the_lowest_and_what_is_left(
    pytester: pytest.Pytester, disk: Disk
) -> None:
    pytester.makeconftest(INNER_CONFTEST)
    pytester.makepyfile(
        test_inner="""
        def test_writes(tmp_path):
            (tmp_path / "frame.tif").write_bytes(b"0" * 30_000_000)

        def test_writes_nothing():
            pass
        """
    )
    disk(12.0, 7.5, 9.0)

    result = pytester.runpytest_inprocess("-o", "tmp_path_retention_policy=all")

    result.assert_outcomes(passed=2)
    assert _said(result) == [(12.0, 7.5, 0.03)]


def test_what_is_left_is_read_before_pytest_deletes_the_folder_of_a_green_run(
    pytester: pytest.Pytester, disk: Disk
) -> None:
    # With the policy "failed" a run that passed deletes its whole folder at the end: the
    # folders of the module fixtures, which it kept until then, are what the line is about.
    pytester.makeconftest(INNER_CONFTEST)
    pytester.makepyfile(
        test_inner="""
        import pytest

        @pytest.fixture(scope="module")
        def scanned(tmp_path_factory):
            folder = tmp_path_factory.mktemp("scanned")
            (folder / "frame.tif").write_bytes(b"0" * 40_000_000)
            return folder

        def test_reads(scanned, tmp_path):
            (tmp_path / "frame.tif").write_bytes(b"0" * 20_000_000)
        """
    )
    disk(5.0)

    result = pytester.runpytest_inprocess("-o", "tmp_path_retention_policy=failed")

    result.assert_outcomes(passed=1)
    assert _said(result) == [(5.0, 5.0, 0.04)]


def test_a_test_that_replaces_disk_usage_does_not_change_the_line(
    pytester: pytest.Pytester, disk: Disk
) -> None:
    # In a run without workers the test's own stand-in is still there when its report is made.
    pytester.makeconftest(INNER_CONFTEST)
    pytester.makepyfile(
        test_inner="""
        import shutil
        from types import SimpleNamespace

        import temp_folder_watch

        def test_a_full_disk(monkeypatch):
            full = lambda _: SimpleNamespace(free=1)
            monkeypatch.setattr(shutil, "disk_usage", full)
            # As this module's own tests do, whose run has a watch of its own.
            monkeypatch.setattr(temp_folder_watch, "_disk_usage", full)
        """
    )
    disk(5.0)

    result = pytester.runpytest_inprocess()

    result.assert_outcomes(passed=1)
    assert _said(result) == [(5.0, 5.0, 0.0)]


def test_with_workers_one_line_counts_what_each_of_them_left(
    pytester: pytest.Pytester, disk: Disk
) -> None:
    pytester.makeconftest(INNER_CONFTEST)
    pytester.makepyfile(
        test_inner="""
        import pytest

        @pytest.mark.parametrize("n", range(4))
        def test_writes(tmp_path, n, pytestconfig):
            # The worker's own watch would walk its folder a second time, for no one.
            assert not pytestconfig.pluginmanager.has_plugin("temp-folder-watch")
            (tmp_path / "frame.tif").write_bytes(b"0" * 10_000_000)
        """
    )
    disk(8.0, 6.0)

    result = pytester.runpytest_inprocess(
        "-n", "2", "-o", "tmp_path_retention_policy=all"
    )

    result.assert_outcomes(passed=4)
    assert _said(result) == [(8.0, 6.0, 0.04)]


def test_the_suite_itself_loads_the_watch(pytestconfig: pytest.Config) -> None:
    # The other tests load it in runs of their own: without this one, the suite could stop
    # saying its line and nothing would be red. True in a worker too, which has the module
    # and no watch.
    assert pytestconfig.pluginmanager.has_plugin("temp_folder_watch")


def test_what_cannot_be_read_leaves_the_rest_in_the_count(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Gone:
        """A file that was renamed after its folder was listed."""

        path = str(tmp_path / "gone.tif")

        def is_dir(self, *, follow_symlinks: bool) -> bool:
            return False

        def stat(self, *, follow_symlinks: bool) -> os.stat_result:
            raise FileNotFoundError(2, "No such file or directory", self.path)

    locked = tmp_path / "locked"
    locked.mkdir()
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "a.tif").write_bytes(b"0" * 300)
    (tmp_path / "b.tif").write_bytes(b"0" * 50)
    real = os.scandir

    @contextlib.contextmanager
    def scandir(path: str) -> Iterator[list[Any]]:
        if Path(path) == locked:
            raise PermissionError(13, "Permission denied", path)
        with real(path) as entries:
            found = list(entries)
        yield [Gone(), *found] if Path(path) == tmp_path else found

    monkeypatch.setattr(temp_folder_watch, "os", SimpleNamespace(scandir=scandir))

    assert temp_folder_watch.folder_bytes(tmp_path) == 350


def test_a_disk_that_cannot_be_read_leaves_the_run_as_it_is(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuses(path: Path) -> SimpleNamespace:
        raise PermissionError(13, "Permission denied", str(path))

    monkeypatch.setattr(temp_folder_watch, "_disk_usage", refuses)
    pytester.makeconftest(INNER_CONFTEST)
    pytester.makepyfile(test_inner="def test_passes(tmp_path): pass")

    result = pytester.runpytest_inprocess()

    result.assert_outcomes(passed=1)
    assert result.ret == pytest.ExitCode.OK
    assert _said(result) == []
