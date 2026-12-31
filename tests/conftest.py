"""Loads the fixtures every test here may use (design §8).

The fixtures live in the pytest plugin ``smc.testing.fixtures``, so that a
plugin's own repository can load them the same way. It adds ``--profile``
and provides ``mm_available``, ``demo_core``, ``demo_microscope``,
``demo_microscope_dry``, ``demo_microscope_with_sample``, ``fake_core``,
``fake_microscope`` and ``hardware_microscope``.

Two kinds of test exist here (ADR-0005):

* **simulator tests** run against Micro-Manager's demo devices. They are the
  regression bed and run everywhere, including CI. When the adapters are not
  installed they *skip* locally, but *fail* when ``SMC_REQUIRE_MM=1`` (CI),
  so a broken install cannot hide behind a green run.
* **hardware tests** carry ``@pytest.mark.hardware`` and are deselected by
  default. They run only at a microscope: ``pytest -m hardware --profile X``.

``pytest_plugins`` is only allowed in this top-level conftest; ``pytester``
runs the plugin's own tests (``test_testing_fixtures.py``). ``page_leaks``
(``tests/page_leaks.py``) is the guard that no Panel server or page session
outlives its test (#1083, FM-359); it is a module of ``tests/`` that a test of its own
loads into an inner pytest run (``test_page_leaks.py``). ``walk_memo``
(``tests/walk_memo.py``) remembers the detector's contrast for the walk modules that
ask for it, and ``fast_demo_xy`` here raises the demo stage's velocity for the modules
that ask for it (#1206): neither is autouse. ``temp_folder_watch``
(``tests/temp_folder_watch.py``) ends every run with a line that says what the disk of the
temporary folder had free and what the run left in it (#1211).
"""

from __future__ import annotations

import gc
import html
import logging
import math
import os
import shutil
import sys
import threading
from collections.abc import Callable, Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

import pytest

if TYPE_CHECKING:
    from smc.plugins.geometry import Matrix2
    from smc.plugins.slots import CameraCalibration

pytest_plugins = [
    "smc.testing.fixtures",
    "pytester",
    "page_leaks",
    "walk_memo",
    "temp_folder_watch",
]

#: The Ti2-E at 10x, a camera at 180 degrees that is not mirrored (m3 §17.1, §19.1):
#: the image's left is the stage's +X and its bottom the stage's +Y.
TI2E_MATRIX: Matrix2 = ((-1.1, 0.0), (0.0, 1.1))


@pytest.fixture
def no_cyclic_gc() -> Iterator[None]:
    """Only reference counting frees objects: what a CLI command's end looks like (#142).

    The cyclic collector runs at an arbitrary moment, and at exit during
    interpreter finalization. A facade that is freed only by it destroys its
    core there, where a thread that is still inside MMCore aborts the process.
    A test that drops an object under this fixture and finds it alive has
    found a reference cycle.
    """
    gc.collect()
    gc.disable()
    try:
        yield
    finally:
        gc.enable()


@pytest.fixture(autouse=True)
def no_model_server_in_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """``SMC_MODEL_SERVER`` and ``SMC_MODEL_TIMEOUT_S`` are unset in every test (inference.md §8.9).

    A developer's PC that has them set, as the acquisition PC does, must not send a
    local test of ``cells`` over the network or wait on a timeout that is not the
    test's (FM-40). A test of the served path sets them itself, or has
    ``FakeModelServer.install`` do it.
    """
    monkeypatch.delenv("SMC_MODEL_SERVER", raising=False)
    monkeypatch.delenv("SMC_MODEL_TIMEOUT_S", raising=False)


@pytest.fixture(autouse=True)
def no_mtb_api_dll_outlives_its_test() -> Iterator[None]:
    """The ``MTBApi.dll`` and the .NET runtime config a test set (``Microscope.open`` on a Zeiss profile) are forgotten after it (#873, #878), and so is a refused login's diagnosis (#967).

    ``use_api_factory`` forgets them at the end of its block, but a Zeiss
    profile opened outside one (an open that fails at the ``.cfg``) sets them
    too, and a login a test refused outside a block leaves the state that the
    next failed load would read. The module is only read if a test imported
    it: a Nikon test imports nothing of zeiss_mtb.
    """
    yield
    module = sys.modules.get("smc.hardware.backends.zeiss_mtb.session")
    if module is not None:
        module._api_dll = None
        module._runtime_config = None
        module._dll_loaded = False
        module._last_login_unreachable = False
        # A login that did not return is final for a process (#1039): a test that
        # made one outside a ``use_api_factory`` block must not fail the next
        # test's login, nor have it say a note that was read already.
        module._login_stuck = None
        module._stuck_note_said = False
    # What a test's fake pythonnet "loaded": the file coreclr was set up from
    # (dotnet.connect remembers it for the process, #878).
    dotnet = sys.modules.get("smc.hardware.backends.zeiss_mtb.dotnet")
    if dotnet is not None:
        dotnet._coreclr_config = None
        dotnet._coreclr_loaded = False


@pytest.fixture(autouse=True)
def no_rough_open_count_outlives_its_test() -> Iterator[None]:
    """How many times each rough Zeiss stand was opened is forgotten after every test (m1 §8 D19, #1069).

    The rough Zeiss stand's login hangs on every second open of a process, counted by
    the stand's name in module state: a test that opened it twice would make the
    next test's first open the third, and its hang move with the order the tests ran
    in. The module is only read if a test imported it, as the MTB session's state is.
    """
    yield
    module = sys.modules.get("smc.testing.rough_stand")
    if module is not None:
        module.reset_open_counts()


@pytest.fixture(scope="session", autouse=True)
def stand_data_never_in_the_home(
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[Path]:
    """``SMC_STAND_DATA`` is a folder of the session's own before any fixture runs (m3 §30.7).

    The function-scoped fixture below runs after every module-scoped fixture, and
    twelve modules calibrate the camera inside one (a ``documents`` fixture): their
    keeps landed in ``~/.smc/stand-data`` on the developer's machine, and on a
    stand's PC, where the variable is set machine-wide, they would land in the
    stand's own store. An autouse session fixture is set up first of all.
    """
    root = tmp_path_factory.mktemp("stand-data-session")
    patch = pytest.MonkeyPatch()
    patch.setenv("SMC_STAND_DATA", str(root))
    try:
        yield root
    finally:
        patch.undo()


@pytest.fixture(autouse=True)
def stand_data_in_a_folder_of_the_test(
    monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory
) -> Path:
    """``SMC_STAND_DATA`` is a folder of the test's own in every test (m3 §30.7).

    A camera calibration that succeeds is kept in the stand's store, which is
    ``~/.smc/stand-data`` when the variable is unset: without this, every
    calibration test would write in the developer's home and on CI, and a test
    that reads the store would read what another test, or the developer's own
    stand, kept there. A test that needs the store's folder asks for this
    fixture by name.
    """
    root = tmp_path_factory.mktemp("stand-data")
    monkeypatch.setenv("SMC_STAND_DATA", str(root))
    return root


@pytest.fixture(autouse=True)
def no_stand_read_outlives_its_test() -> Iterator[None]:
    """A background stand read ends before the next test starts (m3 §15.4, #333).

    ``PlatePage.status()`` during an activity starts a daemon thread
    (``smc-stand-read``) that reads the stand, and a test that ends while it is
    still reading leaves it to run in the next test, against the core the first
    test's fixture closed: its ``state: ... read failed`` DEBUG lines then fall
    inside the window a log-counting test measures, whenever a loaded runner starts
    the thread late (FM-44). The wait is bounded and the thread is asserted gone, so
    a read that a test forgot to release is a named error, not a hang.
    """
    yield
    for thread in threading.enumerate():
        if thread.name == "smc-stand-read":
            thread.join(10)
            assert not thread.is_alive(), "a stand read outlived its test"


class _DiskUsage(NamedTuple):
    total: int
    used: int
    free: int


@pytest.fixture
def a_disk_with_1_tb_free(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every ``shutil.disk_usage`` answers 1 TB free, whatever the machine's disk holds (#1199).

    The plate folder's check refuses a plate that needs more than the disk has free, and three
    wells of a 24-well at 1 um a pixel need 3.0 GB: the Windows runners' temporary folder had
    2.5 GB free (#1158), so a verdict rested on the machine that ran the test. A module that
    reaches the check asks for this by name in its ``pytestmark``. The stand-in raises for a
    path that is not there, as ``shutil.disk_usage`` does (FM-260). A test that needs a disk
    too small patches it again, with the number in its own text.
    """

    def usage(path: str | os.PathLike[str]) -> _DiskUsage:
        if not Path(path).exists():
            raise FileNotFoundError(2, "No such file or directory", str(path))
        return _DiskUsage(2 * 10**12, 10**12, 10**12)

    monkeypatch.setattr(shutil, "disk_usage", usage)


@pytest.fixture
def fast_demo_xy(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every stand opened after it has the demo's XY at 100 000 mm/s, not 10 (#1206)."""
    from smc.hardware.microscope import Microscope

    if request.node.get_closest_marker("wallclock") is not None:
        return
    real = Microscope.__dict__["from_core"].__func__

    def from_core(cls, core, profile, *, dry_run=False):  # type: ignore[no-untyped-def]
        stand = real(cls, core, profile, dry_run=dry_run)
        if "XY" in core.getLoadedDevices() and core.hasProperty("XY", "Velocity"):
            core.setProperty("XY", "Velocity", "100000")
        return stand

    monkeypatch.setattr(Microscope, "from_core", classmethod(from_core))


@pytest.fixture
def handler_failures() -> Iterator[list[logging.LogRecord]]:
    """The failures of the plate page's and the operator's tool's handlers during the test; one the test did not expect fails it.

    ``PlatePageView._handler`` and ``ToolView._guarded`` swallow what a handler raises (it
    becomes a line of the page), and a test that triggers a handler through a widget asserts
    effects that may all have happened before the failure: a warning escalated to an error
    (FM-147) on a handler's last line would pass every one of them (#277). The page's
    test modules ask for it with ``pytestmark``; a test that expects a failure
    asserts it and clears the list.
    """
    seen: list[logging.LogRecord] = []
    messages = (
        "a handler of the plate page failed",
        "a handler of the operator's tool failed",
    )

    class Collect(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            if record.getMessage() in messages:
                seen.append(record)

    collector = Collect()
    logger = logging.getLogger("smc.ui")
    logger.addHandler(collector)
    try:
        yield seen
    finally:
        logger.removeHandler(collector)
    assert not seen, [repr(r.exc_info[1]) if r.exc_info else None for r in seen]


@pytest.fixture
def browser_text() -> Callable[[Any], str]:
    """What the browser shows for a text pane of the plate page, read from the model the browser is sent (FM-271).

    A pane's type and its ``.object`` are Panel's and the page's, not the browser's: Panel
    builds a ``Str`` as ``'<pre>' + str(obj) + '</pre>'`` and the browser parses it, so a
    ``<b>`` in the text is an element and a ``<its run document>`` is an unknown one that
    swallows its words (#625). The Bokeh model of the pane (the pane's clone, which leaves
    the live pane with no model) holds what is sent; ``html.unescape`` **once** gives the
    HTML the browser's own unescape produces, and ``HTMLParser`` gives the elements it
    builds out of it. Unescaping twice would undo the page's own escape and pass a page
    that is still broken, so there is no second pass here. The helper asserts that the one
    element is a ``pre`` (an unknown element counts: it is what ate the words), and no
    comment, declaration or processing instruction either; it returns the concatenated
    text, which is what a reader sees.

    Measured on Panel 1.9.5, 1.9.6, 1.10.0, 1.10.1, 1.10.2, 1.11.0, 1.11.1 and 1.11.2 (#740):
    the model's text is ``escape('<pre>' + body + '</pre>')`` on all of them, and what is in
    ``body`` (the text as it is, or escaped by Panel's own ``Str`` since 1.9.6, 1.10.2 and
    1.11.2) is what the page's ``TextPane`` measures and answers for, so the helper reads
    the browser's text whichever it is. In Chromium 1255 the text of a pane read this way
    is the ``pre``'s ``innerText``, on 1.10.0 and on 1.11.2.
    """
    from html.parser import HTMLParser

    from bokeh.document import Document

    class Parsed(HTMLParser):
        def __init__(self) -> None:
            super().__init__()
            self.starts: list[str] = []
            self.other: list[str] = []
            self.data: list[str] = []

        def handle_starttag(self, tag: str, attrs: Any) -> None:
            self.starts.append(tag)

        def handle_data(self, data: str) -> None:
            self.data.append(data)

        def handle_comment(self, data: str) -> None:
            self.other.append(f"comment {data!r}")

        def handle_decl(self, decl: str) -> None:
            self.other.append(f"declaration {decl!r}")

        def handle_pi(self, data: str) -> None:
            self.other.append(f"processing instruction {data!r}")

        def unknown_decl(self, data: str) -> None:
            self.other.append(f"declaration {data!r}")

    def read(pane: Any) -> str:
        model = pane.clone().get_root(Document())
        parsed = Parsed()
        parsed.feed(html.unescape(model.text))
        parsed.close()
        assert parsed.starts == ["pre"], (
            f"the browser builds {parsed.starts} from {model.text!r}, not one <pre>"
        )
        assert not parsed.other, f"the browser reads {parsed.other} in {model.text!r}"
        return "".join(parsed.data)

    return read


@pytest.fixture
def seed_camera_calibration() -> Callable[..., CameraCalibration]:
    """A factory that writes a ``done`` ``camera-calibration`` record into a run document (#327).

    The plate page maps the walls an operator names on the image to the stage's
    with this record's matrix (m3 §19), so a test that captures a wall or drives to
    one first seeds a calibration, as ``tests/test_scan_plan_demo.py``'s ``_seed``
    seeds one. ``matrix`` is the camera's, the Ti2-E's at 10x by default; its pixel
    size, rotation and mirror are read from it, written here and not taken from the
    code under test (``M = ps * R(theta) * diag(s, -1)``, ``s`` -1 when mirrored, so
    a mirrored camera has a positive determinant). ``profile`` is the stand under
    test's ``microscope.name``: ``demo`` on the demo and the fake stands.
    """
    from smc.plugins.slots import CameraCalibration
    from smc.run import StageRecord, StageStatus, write_stage

    def seed(
        run_doc: Path,
        matrix: Matrix2 = TI2E_MATRIX,
        *,
        profile: str = "demo",
        dry_run: bool = False,
        objective: str | None = None,
    ) -> CameraCalibration:
        (m00, m01), (m10, m11) = matrix
        determinant = m00 * m11 - m01 * m10
        mirrored = determinant > 0.0
        sign = -1.0 if mirrored else 1.0
        calibration = CameraCalibration(
            objective=objective,
            image_shape_px=(384, 512),
            matrix_um_per_px=matrix,
            pixel_size_um=math.sqrt(abs(determinant)),
            rotation_deg=math.degrees(math.atan2(sign * m10, sign * m00)),
            mirrored=mirrored,
            residual_um=0.01,
            response=0.97,
            return_error_um=0.4,
            step_um=48.0,
        )
        then = datetime(2026, 11, 9, 9, 30, tzinfo=timezone.utc)
        write_stage(
            run_doc,
            StageRecord(
                plugin="camera-calibration",
                provides="camera-calibration",
                attempt="a1",
                status=StageStatus.done,
                started_utc=then,
                finished_utc=then,
                profile=profile,
                dry_run=dry_run,
                smc_version="0",
                params={},
                result=calibration.model_dump(mode="json"),
            ),
        )
        return calibration

    return seed
