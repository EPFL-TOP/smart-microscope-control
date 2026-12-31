"""``smc ui plate`` (m3 §15.3): the order of its checks, its Ctrl-C and what releases the stand.

``smc.ui.plate_page`` is replaced by a stand-in module with a ``serve`` of the
test's own, so none of this needs Panel and it runs on every CI job; the page
itself is tested in ``tests/unit/test_plate_page.py``. The runner pins the width
(FM-37) and clears ``SMC_PROFILE``, so an operator's ``SMC_PROFILE=nikon-ti2`` never
makes ``pytest`` open a real stand (FM-40). Interrupts are raised from the
stand-in, never sent as a signal (FM-44).
"""

from __future__ import annotations

import errno
import logging
import os
import re
import socket
import subprocess
import sys
import threading
import types
from collections.abc import Callable, Iterator
from importlib.metadata import EntryPoint
from pathlib import Path
from typing import Any, ClassVar, cast

import pytest
from pymmcore_plus import CMMCorePlus
from typer.testing import CliRunner, Result

import smc.cli as cli
import smc.ui.controller as controller_module
import smc.ui.session as session_module
from smc.cli import app
from smc.hardware import Microscope
from smc.hardware.capabilities import Camera, XYStage
from smc.hardware.errors import MicroscopeBusyError
from smc.hardware.profile import Profile
from smc.hardware.roles import Role
from smc.plugins.api import PluginParams, PluginResult, RunContext, StopRequested
from smc.plugins.errors import PluginRunError
from smc.plugins.registry import GROUP
from smc.testing import FakeCore
from smc.ui.controller import PageServerError, PlatePage

#: A stand file that is not there: ``smc ui`` reads one for the journal (m5 §44 D9), and
#: the developer's own must not decide what these tests see.
NO_STAND_FILE = str(Path(__file__).parent / "no-such-stand" / "stand.toml")

runner = CliRunner(
    env={
        "COLUMNS": "200",
        "SMC_PROFILE": None,
        "SMC_PROFILES": None,
        "SMC_STAND_FILE": NO_STAND_FILE,
    }
)

_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_PANEL = re.compile(r"[│╭╮╰╯─]")

FIX = 'install the ui extra: pip install -e ".[ui]"'


class NoParams(PluginParams):
    pass


class NoResult(PluginResult):
    pass


class Slow:
    """A run that goes on until it is stopped."""

    name = provides = "slow"
    summary = "A test plugin that waits."
    Params = NoParams
    Result = NoResult
    requires: tuple[type, ...] = ()
    reads: tuple[str, ...] = ()
    reads_optional: tuple[str, ...] = ()
    started: ClassVar[threading.Event] = threading.Event()

    def run(self, microscope: Any, params: NoParams, ctx: RunContext) -> NoResult:
        Slow.started.set()
        while True:
            ctx.wait_s(0.05)


class FailsOnStop(Slow):
    """A run that is inside a move when the stop lands: the move fails and so does the run."""

    name = provides = "fails"

    def run(self, microscope: Any, params: NoParams, ctx: RunContext) -> NoResult:
        Slow.started.set()
        try:
            while True:
                ctx.wait_s(0.05)
        except StopRequested:
            raise PluginRunError("fails", "the move was stopped") from None


class Stubborn(Slow):
    """A run that ignores the stop until the test lets it go."""

    name = provides = "stubborn"
    release: ClassVar[threading.Event] = threading.Event()

    def run(self, microscope: Any, params: NoParams, ctx: RunContext) -> NoResult:
        Slow.started.set()
        Stubborn.release.wait(30)
        return NoResult()


@pytest.fixture(autouse=True)
def _fresh_started() -> Iterator[None]:
    Slow.started = threading.Event()
    Stubborn.release = threading.Event()
    try:
        yield
    finally:
        Stubborn.release.set()  # a worker a failed test left behind ends


def _plain(result: Result) -> str:
    """The output without colour codes, box lines or runs of blanks (FM-72)."""
    text = _PANEL.sub(" ", _ANSI.sub("", result.output))
    return re.sub(r"[ \t]+", " ", text)


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("localhost", 0))
        return int(probe.getsockname()[1])


def _stand_in(monkeypatch: pytest.MonkeyPatch, serve: Callable[..., None]) -> None:
    """Put a module with this ``serve`` where ``smc.ui.plate_page`` is looked up."""
    module = types.ModuleType("smc.ui.plate_page")
    module.__dict__["serve"] = serve
    monkeypatch.setitem(sys.modules, "smc.ui.plate_page", module)


@pytest.fixture
def no_stand(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail the test if the command opens a microscope."""

    def refuse(cls: type[Microscope], *args: object, **kwargs: object) -> Microscope:
        pytest.fail("the command opened a microscope")

    monkeypatch.setattr(Microscope, "open", classmethod(refuse))


@pytest.fixture
def fake_stand(monkeypatch: pytest.MonkeyPatch) -> list[Microscope]:
    """Open a ``FakeCore`` stand, as the profile it is given; the list holds each one opened."""
    opened: list[Microscope] = []

    def open_stand(
        cls: type[Microscope], profile: object = "demo", *, dry_run: bool = False
    ) -> Microscope:
        built = profile if isinstance(profile, Profile) else Profile.demo()
        microscope = Microscope.from_core(
            cast("CMMCorePlus", FakeCore.demo_like()), built, dry_run=dry_run
        )
        opened.append(microscope)
        return microscope

    monkeypatch.setattr(Microscope, "open", classmethod(open_stand))
    return opened


@pytest.fixture
def closes(monkeypatch: pytest.MonkeyPatch) -> list[Microscope]:
    """Every facade that was closed, in order."""
    closed: list[Microscope] = []
    real = Microscope.close

    def close(self: Microscope) -> None:
        closed.append(self)
        real(self)

    monkeypatch.setattr(Microscope, "close", close)
    return closed


def _connected(page: PlatePage) -> None:
    """Connect, as the operator's click does: the page starts with the stand closed (m5 §7)."""
    page.connect()
    assert page.join(5)
    assert page.connected, page.status().outcome


def _plate(*args: str, doc: Path, port: int | None = None) -> Result:
    return runner.invoke(
        app,
        [
            "ui",
            "plate",
            "--run-doc",
            str(doc),
            "--port",
            str(port or _free_port()),
            *args,
        ],
    )


# --- the checks that need no stand --------------------------------------------------


def test_ui_plate_needs_a_run_document(no_stand: None) -> None:
    result = runner.invoke(app, ["ui", "plate"])
    assert result.exit_code == 2, result.output
    assert "--run-doc" in _plain(result)
    assert "a run needs --run-doc" in _plain(result)


def test_ui_plate_help_says_ctrl_c_sends_a_stop() -> None:
    # A stand may refuse the stop and let a sent move run to its target, so "stops
    # what is going" promised what the Ti2-E cannot do (m2 §11.11 E8, #224, #291).
    result = runner.invoke(app, ["ui", "plate", "--help"])
    assert result.exit_code == 0, result.output
    help_text = " ".join(_plain(result).split())  # the help wraps its lines
    assert "Ctrl-C sends a stop to any move under way" in help_text
    assert "A stand that refuses stop() lets a sent move run to its target" in help_text
    assert "Ctrl-C stops what is going" not in help_text


@pytest.mark.parametrize("empty", ["", "   "])
def test_an_empty_run_document_path_is_refused(no_stand: None, empty: str) -> None:
    # `Path("")` is the current folder (FM-78).
    result = runner.invoke(app, ["ui", "plate", "--run-doc", empty])
    assert result.exit_code == 2, result.output
    assert "is empty; name the file to write" in _plain(result)


def test_a_port_out_of_range_is_refused(no_stand: None, tmp_path: Path) -> None:
    for port in ("0", "65536"):
        result = runner.invoke(
            app,
            ["ui", "plate", "--run-doc", str(tmp_path / "run.json"), "--port", port],
        )
        assert result.exit_code == 2, result.output


def test_the_missing_ui_extra_is_named_with_its_fix(
    monkeypatch: pytest.MonkeyPatch, no_stand: None, tmp_path: Path
) -> None:
    # `import panel` raises as it would on a PC without the extra, and the page
    # module is imported afresh, so the stand-in of another test is not found.
    monkeypatch.setitem(sys.modules, "panel", None)
    monkeypatch.delitem(sys.modules, "smc.ui.plate_page", raising=False)
    result = _plate(doc=tmp_path / "run.json")
    assert result.exit_code == 1, result.output
    lines = result.output.splitlines()
    assert f"✗ {FIX}" in lines
    assert "import of panel halted; None in sys.modules" in lines


def test_a_taken_port_is_refused_before_the_stand_is_opened(
    monkeypatch: pytest.MonkeyPatch, no_stand: None, tmp_path: Path
) -> None:
    served: list[object] = []
    _stand_in(monkeypatch, lambda page, *, port: served.append(page))
    with socket.socket() as held:
        held.bind(("localhost", 0))
        port = held.getsockname()[1]
        result = _plate(doc=tmp_path / "run.json", port=port)
    assert result.exit_code == 2, result.output
    assert (
        f"✗ port {port} is in use; choose another with --port"
        in result.output.splitlines()
    )
    assert served == []


def test_an_unreadable_run_document_is_refused_and_left_alone(
    monkeypatch: pytest.MonkeyPatch, no_stand: None, tmp_path: Path
) -> None:
    served: list[object] = []
    _stand_in(monkeypatch, lambda page, *, port: served.append(page))
    doc = tmp_path / "run.json"
    doc.write_bytes(b"not json")
    result = _plate(doc=doc)
    assert result.exit_code == 1, result.output
    assert "is not valid JSON: Expecting value (line 1, column 1)" in _plain(result)
    assert doc.read_bytes() == b"not json"
    assert served == []


# --- serving ----------------------------------------------------------------------------


def test_ui_serves_with_the_stand_closed_and_releases_what_connect_opened(
    monkeypatch: pytest.MonkeyPatch,
    fake_stand: list[Microscope],
    closes: list[Microscope],
    tmp_path: Path,
) -> None:
    seen: list[tuple[PlatePage, int, bool, int, int, bool]] = []

    def serve(page: PlatePage, *, port: int) -> None:
        closed_at_start, opened_at_start = not page.connected, len(fake_stand)
        _connected(page)
        seen.append(
            (
                page,
                port,
                closed_at_start,
                opened_at_start,
                len(fake_stand),
                bool(closes),
            )
        )

    _stand_in(monkeypatch, serve)
    port = _free_port()
    result = _plate(doc=tmp_path / "run.json", port=port)
    assert result.exit_code == 0, result.output
    [(page, served_port, closed_at_start, before, after, closed_while_serving)] = seen
    assert isinstance(page, PlatePage)
    assert served_port == port
    assert closed_at_start
    assert (before, after) == (0, 1)
    assert not closed_while_serving
    assert closes == fake_stand
    assert not page.connected
    assert not tmp_path.joinpath(
        "run.json"
    ).exists()  # the page writes nothing by itself


@pytest.mark.parametrize(
    ("command", "journal", "recorded"),
    [
        ("ui", None, True),  # no stand file: recorded
        ("ui", "false", False),
        ("ui", "broken", False),  # there and not readable: off, never by mistake
        ("tool", "true", True),
        ("tool", "false", False),
    ],
)
def test_smc_ui_records_unless_the_stand_file_says_no(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    command: str,
    journal: str | None,
    recorded: bool,
) -> None:
    seen: list[bool] = []
    _stand_in(monkeypatch, lambda page, *, port: seen.append(page.journal.on))
    file = tmp_path / "stand.toml"
    port = _free_port()
    runs = tmp_path / "runs"
    runs.mkdir()
    if journal is not None:
        last = "profile = " if journal == "broken" else f"journal = {journal}"
        file.write_text(
            f"profile = 'demo'\nruns = '{runs}'\nport = {port}\n{last}\n",
            encoding="utf-8",
        )
    if command == "ui":
        arguments = ["ui", "--run-doc", str(runs / "run.json"), "--port", str(port)]
        env = {"SMC_STAND_FILE": str(file) if journal else NO_STAND_FILE}
        result = runner.invoke(app, arguments, env=env)
        assert result.exit_code == 0, result.output
    else:
        # The tool's own file is the one read, whatever the variable names.
        result = runner.invoke(app, ["tool", "--file", str(file), "--no-browser"])
        assert result.exit_code == 3, result.output

    assert seen == [recorded]


def test_ui_never_opens_the_stand_until_connect(
    monkeypatch: pytest.MonkeyPatch, no_stand: None, tmp_path: Path
) -> None:
    served: list[bool] = []
    _stand_in(monkeypatch, lambda page, *, port: served.append(page.connected))
    result = _plate(doc=tmp_path / "run.json")
    assert result.exit_code == 0, result.output
    assert served == [False]


def test_ui_dry_run_connects_the_stand_dry(
    monkeypatch: pytest.MonkeyPatch,
    fake_stand: list[Microscope],
    tmp_path: Path,
) -> None:
    def serve(page: PlatePage, *, port: int) -> None:
        _connected(page)

    _stand_in(monkeypatch, serve)
    assert _plate("--dry-run", doc=tmp_path / "run.json").exit_code == 0
    assert [microscope.dry_run for microscope in fake_stand] == [True]


def test_ui_prints_the_stop_refused_line_from_the_profile(
    monkeypatch: pytest.MonkeyPatch, no_stand: None, tmp_path: Path
) -> None:
    profile = tmp_path / "refusing.toml"
    profile.write_text(
        '[microscope]\nname = "refusing"\n\n[safety]\nstop_refused_by = ["xy_stage"]\n',
        encoding="utf-8",
    )
    _stand_in(monkeypatch, lambda page, *, port: None)
    result = _plate("-p", str(profile), doc=tmp_path / "run.json")
    assert result.exit_code == 0, result.output
    assert (
        "! the profile declares that this stand refuses stop() on xy_stage "
        "([safety] stop_refused_by): once sent, a move runs to its target, and "
        "Ctrl-C ends smc, not the move" in result.output.splitlines()
    )
    dry = _plate("-p", str(profile), "--dry-run", doc=tmp_path / "run.json")
    assert dry.exit_code == 0, dry.output
    assert "refuses stop()" not in dry.output


def test_a_release_that_raises_is_reported_and_exits_1(
    monkeypatch: pytest.MonkeyPatch,
    fake_stand: list[Microscope],
    tmp_path: Path,
) -> None:
    def busy(self: Microscope) -> None:
        raise MicroscopeBusyError("another call", 2.0, at_least=True)

    def serve(page: PlatePage, *, port: int) -> None:
        _connected(page)
        monkeypatch.setattr(Microscope, "close", busy)

    _stand_in(monkeypatch, serve)
    result = _plate(doc=tmp_path / "run.json")
    monkeypatch.undo()
    for microscope in fake_stand:
        microscope.close()
    assert result.exit_code == 1, result.output
    [line] = [line for line in result.output.splitlines() if line.startswith("✗ ")]
    assert line == f"✗ {MicroscopeBusyError('another call', 2.0, at_least=True)}"


def _ui(*args: str, doc: Path, port: int | None = None) -> Result:
    """``smc ui`` without the page word: the command as m5 §1 names it."""
    return runner.invoke(
        app, ["ui", "--run-doc", str(doc), "--port", str(port or _free_port()), *args]
    )


def test_ui_and_ui_plate_serve_the_same_page(
    monkeypatch: pytest.MonkeyPatch,
    fake_stand: list[Microscope],
    closes: list[Microscope],
    tmp_path: Path,
) -> None:
    seen: list[tuple[type, Path, int, bool]] = []

    def serve(page: PlatePage, *, port: int) -> None:
        seen.append((type(page), page.session._run_doc, port, page.status().dry_run))

    _stand_in(monkeypatch, serve)
    doc = tmp_path / "run.json"
    port = _free_port()
    assert _ui("--dry-run", doc=doc, port=port).exit_code == 0
    assert _plate("--dry-run", doc=doc, port=port).exit_code == 0
    # The word may also come after the options, as Typer parses it.
    after = runner.invoke(
        app, ["ui", "--run-doc", str(doc), "--port", str(port), "--dry-run", "plate"]
    )
    assert after.exit_code == 0, after.output
    assert seen == [(PlatePage, doc, port, True)] * 3
    assert closes == []  # nothing connected, so nothing opened


def test_ui_refuses_a_page_it_does_not_have(
    monkeypatch: pytest.MonkeyPatch, no_stand: None, tmp_path: Path
) -> None:
    served: list[object] = []
    _stand_in(monkeypatch, lambda page, *, port: served.append(page))
    # The word is checked first: with a run document, and without one.
    for args in (
        ["ui", "other", "--run-doc", str(tmp_path / "run.json")],
        ["ui", "other"],
    ):
        result = runner.invoke(app, args)
        assert result.exit_code == 2, result.output
        assert (
            "✗ unknown page other: smc ui serves one page" in result.output.splitlines()
        )
        assert "--run-doc" not in result.output
    assert served == []
    assert not tmp_path.joinpath("run.json").exists()


def test_ui_refuses_a_word_that_looks_like_markup_as_the_text_it_is(
    no_stand: None,
) -> None:
    # FM-36: the word is the operator's, printed as it is.
    result = runner.invoke(app, ["ui", "[red]plate[/red]"])
    assert result.exit_code == 2, result.output
    assert (
        "✗ unknown page [red]plate[/red]: smc ui serves one page"
        in result.output.splitlines()
    )


def test_ui_without_a_run_document_exits_2(no_stand: None) -> None:
    result = runner.invoke(app, ["ui"])
    assert result.exit_code == 2, result.output
    assert "--run-doc" in _plain(result)
    assert "a run needs --run-doc" in _plain(result)


@pytest.fixture
def demo(mm_available: bool) -> None:
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_ui_plate_serves_the_demo_and_releases_the_stand(
    monkeypatch: pytest.MonkeyPatch, closes: list[Microscope], tmp_path: Path
) -> None:
    pages: list[PlatePage] = []

    def serve(page: PlatePage, *, port: int) -> None:
        _connected(page)
        pages.append(page)

    _stand_in(monkeypatch, serve)
    result = _plate(doc=tmp_path / "run.json")
    assert result.exit_code == 0, result.output
    assert [type(page) for page in pages] == [PlatePage]
    assert len(closes) == 1


DEMO_SAMPLE_TOML = Path(__file__).resolve().parents[1] / "profiles" / "demo-sample.toml"


@pytest.mark.demo
@pytest.mark.usefixtures("demo")
def test_ui_plate_on_demo_sample_serves_frames_that_follow_the_stage(
    monkeypatch: pytest.MonkeyPatch, closes: list[Microscope], tmp_path: Path
) -> None:
    # Connect opens the facade `open` builds from the profile, so the camera its
    # tools snap is the sample's: plastic at the origin, a well at E7.
    means: list[float] = []

    def serve(page: PlatePage, *, port: int) -> None:
        _connected(page)
        camera = page.session._stand().require(Camera)
        means.append(float(camera.snap().mean()))
        page.session._stand().require(XYStage).move_to_um(4500.0, -4500.0)
        means.append(float(camera.snap().mean()))

    _stand_in(monkeypatch, serve)

    result = _plate("-p", str(DEMO_SAMPLE_TOML), doc=tmp_path / "run.json")

    assert result.exit_code == 0, result.output
    at_origin, on_a_well = means
    assert at_origin < 1500
    assert on_a_well > 2500
    assert len(closes) == 1


class _SpyPage(PlatePage):
    """A page that says when it was closed, and loads a slow plugin besides the installed ones."""

    close_calls: ClassVar[list[str]] = []
    order: ClassVar[list[str]] = []
    plugins: ClassVar[tuple[type, ...]] = (Slow,)

    def _setup(self, *args: Any, **kwargs: Any) -> None:
        # Both constructors (`PlatePage(...)` and `PlatePage.closed(...)`) call it.
        kwargs["entry_points"] = [
            EntryPoint(
                name=cast("Any", cls).name,
                value=f"{__name__}:{cls.__name__}",
                group=GROUP,
            )
            for cls in _SpyPage.plugins
        ]
        super()._setup(*args, **kwargs)

    def close(self) -> None:
        _SpyPage.close_calls.append("close")
        super().close()


class _SpySession(session_module.StandSession):
    """The session under a ``_SpyPage``: it says when it was told to stop, which ``close()`` asks of it."""

    def stop(self) -> None:
        _SpyPage.order.append("stop")
        super().stop()


@pytest.fixture
def spy_page(monkeypatch: pytest.MonkeyPatch) -> type[_SpyPage]:
    _SpyPage.close_calls = []
    _SpyPage.order = []
    _SpyPage.plugins = (Slow, FailsOnStop, Stubborn)
    monkeypatch.setattr(controller_module, "PlatePage", _SpyPage)
    monkeypatch.setattr(controller_module, "StandSession", _SpySession)
    return _SpyPage


@pytest.mark.parametrize(
    ("raises", "code", "line"),
    [
        pytest.param(
            RuntimeError("the server broke"),
            1,
            "✗ unexpected RuntimeError: the server broke — run it again as smc --debug … "
            "for the traceback, and file an issue",
            id="a-bug",
        ),
        pytest.param(
            PageServerError(
                "the plate page's server stopped on its own (is port 5006 taken?)"
            ),
            1,
            "✗ the plate page's server stopped on its own (is port 5006 taken?)",
            id="the-server-ended-alone",
        ),
    ],
)
def test_the_page_is_closed_whatever_ends_serve(
    monkeypatch: pytest.MonkeyPatch,
    fake_stand: list[Microscope],
    closes: list[Microscope],
    spy_page: type[_SpyPage],
    tmp_path: Path,
    raises: Exception,
    code: int,
    line: str,
) -> None:
    def serve(page: PlatePage, *, port: int) -> None:
        _connected(page)
        raise raises

    _stand_in(monkeypatch, serve)
    result = _plate(doc=tmp_path / "run.json")
    assert result.exit_code == code, result.output
    assert line in result.output.splitlines()
    assert spy_page.close_calls == ["close"]
    assert len(fake_stand) == 1
    assert closes == fake_stand


def test_a_run_that_is_going_when_the_server_ends_is_stopped_and_said_last(
    monkeypatch: pytest.MonkeyPatch,
    fake_stand: list[Microscope],
    closes: list[Microscope],
    spy_page: type[_SpyPage],
    tmp_path: Path,
) -> None:
    def serve(page: PlatePage, *, port: int) -> None:
        _connected(page)
        page.run("slow", [])
        assert Slow.started.wait(5)

    _stand_in(monkeypatch, serve)
    result = _plate(doc=tmp_path / "run.json")
    assert result.exit_code == 0, result.output
    assert result.output.splitlines()[-1] == "slow was stopped"
    assert spy_page.order == ["stop"]
    assert closes == fake_stand


def _starts(name: str) -> Callable[..., None]:
    """A stand-in ``serve`` that starts the run ``name`` and returns, as a Ctrl-C does."""

    def serve(page: PlatePage, *, port: int) -> None:
        _connected(page)
        page.run(name, [])
        assert Slow.started.wait(5)

    return serve


@pytest.fixture
def refusing_stand(monkeypatch: pytest.MonkeyPatch) -> list[Microscope]:
    """A stand whose XY stage refuses ``stop()``, as the Ti2-E's does, and says so in its profile."""
    opened: list[Microscope] = []

    def open_stand(
        cls: type[Microscope], profile: object = "demo", *, dry_run: bool = False
    ) -> Microscope:
        core = FakeCore.demo_like()
        core.stop_refused = {"XY"}
        demo = Profile.demo()
        declared = demo.model_copy(
            update={
                "safety": demo.safety.model_copy(
                    update={"stop_refused_by": (Role.xy_stage,)}
                )
            }
        )
        microscope = Microscope.from_core(
            cast("CMMCorePlus", core), declared, dry_run=dry_run
        )
        opened.append(microscope)
        return microscope

    monkeypatch.setattr(Microscope, "open", classmethod(open_stand))
    return opened


def test_a_stand_that_refuses_the_stop_is_not_told_as_stopped(
    monkeypatch: pytest.MonkeyPatch,
    refusing_stand: list[Microscope],
    spy_page: type[_SpyPage],
    tmp_path: Path,
) -> None:
    # FM-117: the run left its loop, but the stand said that a move under way runs to
    # its target. "was stopped" would be the incident of the Ti2-E again.
    _stand_in(monkeypatch, _starts("slow"))
    result = _plate(doc=tmp_path / "run.json")
    lines = result.output.splitlines()
    assert result.exit_code == 0, result.output
    assert "slow was stopped" not in lines
    [note] = [line for line in lines if line.startswith("slow told to stop; ")]
    assert note.startswith(
        "slow told to stop; the stand is halted (Resume clears the halt)"
    )
    assert "XY refuses a stop on this stand" in note
    assert "resume()" not in note
    assert lines[-2:] == [note, "slow stopped"]


def test_a_run_that_fails_while_it_is_stopped_says_how_it_ended(
    monkeypatch: pytest.MonkeyPatch,
    fake_stand: list[Microscope],
    spy_page: type[_SpyPage],
    tmp_path: Path,
) -> None:
    _stand_in(monkeypatch, _starts("fails"))
    result = _plate(doc=tmp_path / "run.json")
    assert result.exit_code == 0, result.output
    assert result.output.splitlines()[-2:] == [
        "fails told to stop; stopped: the stand is halted (Resume clears the halt)",
        "fails failed: fails: the move was stopped",
    ]
    assert "fails was stopped" not in result.output


def test_a_run_that_does_not_end_is_a_failure_and_the_stand_is_still_released(
    monkeypatch: pytest.MonkeyPatch,
    fake_stand: list[Microscope],
    closes: list[Microscope],
    spy_page: type[_SpyPage],
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(session_module, "_CLOSE_WAIT_S", 1.0)
    _stand_in(monkeypatch, _starts("stubborn"))
    result = _plate(doc=tmp_path / "run.json")
    lines = result.output.splitlines()
    Stubborn.release.set()
    assert result.exit_code == 1, result.output
    assert lines[-2:] == [
        "stubborn told to stop; stopped: the stand is halted (Resume clears the halt)",
        "✗ stubborn did not end within 1 s",
    ]
    assert closes == fake_stand


# --- the port probe ---------------------------------------------------------------


def _holds(family: int, address: str) -> socket.socket:
    held = socket.socket(family, socket.SOCK_STREAM)
    held.bind((address, 0))
    return held


def test_a_port_is_taken_on_either_loopback_address() -> None:
    for family, address in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1")):
        try:
            held = _holds(family, address)
        except OSError:
            continue  # this host has no such loopback address
        with held:
            assert cli._port_is_taken(held.getsockname()[1]), address
    assert not cli._port_is_taken(_free_port())


def test_a_port_held_on_ipv6_only_is_refused_before_the_stand_is_opened(
    monkeypatch: pytest.MonkeyPatch, no_stand: None, tmp_path: Path
) -> None:
    # Tornado binds every address `localhost` has, so the probe must try them all
    # (measured: held on [::1] only, an IPv4 probe passed and the stand was opened).
    try:
        held = _holds(socket.AF_INET6, "::1")
    except OSError:
        pytest.skip("this host has no IPv6 loopback")
    _stand_in(monkeypatch, lambda page, *, port: None)
    with held:
        port = held.getsockname()[1]
        result = _plate(doc=tmp_path / "run.json", port=port)
    assert result.exit_code == 2, result.output
    assert (
        f"✗ port {port} is in use; choose another with --port"
        in result.output.splitlines()
    )


def test_an_address_this_host_cannot_bind_is_not_a_taken_port(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    port = _free_port()
    real = socket.socket

    def make(
        family: int = -1, kind: int = -1, proto: int = -1, fileno: Any = None
    ) -> Any:
        if family == socket.AF_INET6:
            raise OSError(errno.EAFNOSUPPORT, "no IPv6 here")
        return real(family, kind, proto, fileno)

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("::1", port, 0, 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port)),
        ],
    )
    monkeypatch.setattr(socket, "socket", make)
    assert not cli._port_is_taken(port)


def test_a_second_ctrl_c_during_close_still_releases_the_stand(
    monkeypatch: pytest.MonkeyPatch,
    fake_stand: list[Microscope],
    closes: list[Microscope],
    tmp_path: Path,
) -> None:
    events: list[str] = []

    class Interrupted(session_module.StandSession):
        def stop(self) -> None:
            events.append("stop")
            super().stop()

        def join(self, timeout_s: float | None = None) -> bool:
            events.append("join")
            raise KeyboardInterrupt  # the operator's second Ctrl-C, from the stub (FM-44)

    monkeypatch.setattr(controller_module, "PlatePage", _SpyPage)
    monkeypatch.setattr(controller_module, "StandSession", Interrupted)

    def serve(page: PlatePage, *, port: int) -> None:
        # The base class's join: this session's own raises the second Ctrl-C.
        page.connect()
        assert session_module.StandSession.join(page.session, 5)
        page.run("slow", [])
        assert Slow.started.wait(5)

    _stand_in(monkeypatch, serve)
    result = _plate(doc=tmp_path / "run.json")
    # The stop was sent before the wait, and the stand was released after it.
    assert events == ["stop", "join"]
    assert closes == fake_stand
    assert result.exit_code == 130, result.output
    assert "✗ interrupted" in result.output
    assert "slow was stopped" not in result.output


def test_a_second_ctrl_c_in_close_keeps_the_note_of_the_motions_still_tracked(
    monkeypatch: pytest.MonkeyPatch,
    fake_stand: list[Microscope],
    closes: list[Microscope],
    tmp_path: Path,
) -> None:
    # A Ctrl-C landing after `close()` set its flag: `release()` refuses before that.
    # `release()` used to call `close()` directly, which lost the note that
    # `Microscope.__exit__` writes for the motions still tracked (m2 §11.11 E6, #305).
    class LateCtrlC(PlatePage):
        def close(self) -> None:
            super().close()
            raise KeyboardInterrupt

    monkeypatch.setattr(controller_module, "PlatePage", LateCtrlC)

    def serve(page: PlatePage, *, port: int) -> None:
        _connected(page)
        fake_stand[0]._executor.moving = lambda: ("xy",)  # type: ignore[method-assign]

    _stand_in(monkeypatch, serve)
    result = _plate(doc=tmp_path / "run.json")
    assert closes == fake_stand
    assert result.exit_code == 130, result.output
    line = next(ln for ln in result.output.splitlines() if ln.startswith("✗ "))
    assert "xy was still tracked as moving when the stand was released" in line


def test_ui_prints_what_release_added_to_the_closing_lines(
    monkeypatch: pytest.MonkeyPatch, no_stand: None, tmp_path: Path
) -> None:
    # `release()` may add to `close_lines` (a Connect that was still opening): they
    # are read after it, and `close_ended=False` is the exit code 1 (m5 §7.1).
    seen: list[str] = []
    added = {"ended": True}

    def release(self: PlatePage, unwinding: BaseException | None = None) -> None:
        seen.append("release")
        self.close_lines = (*self.close_lines, "connect: demo says what became of it")
        self.close_ended = added["ended"]

    monkeypatch.setattr(PlatePage, "release", release)
    _stand_in(monkeypatch, lambda page, *, port: None)
    result = _plate(doc=tmp_path / "run.json")
    assert seen == ["release"]
    assert result.exit_code == 0, result.output
    assert result.output.splitlines()[-1] == "connect: demo says what became of it"
    added["ended"] = False
    failed = _plate(doc=tmp_path / "run.json")
    assert failed.exit_code == 1, failed.output
    assert failed.output.splitlines()[-1] == "✗ connect: demo says what became of it"


def test_ui_logs_the_pages_outcomes_at_the_default_level_and_puts_the_level_back(
    monkeypatch: pytest.MonkeyPatch, no_stand: None, tmp_path: Path
) -> None:
    # A service has no `-v`: at the default WARNING its log held none of what the page
    # did (m5 §7.1, #305). Only `smc.ui` is raised, never the hardware layer's.
    ui_log = logging.getLogger("smc.ui")
    before = ui_log.level
    while_serving: list[int] = []

    def serve(page: PlatePage, *, port: int) -> None:
        while_serving.append(ui_log.level)
        ui_log.info("connect: demo connected, 14 devices")
        ui_log.debug("a debug line of the page")
        logging.getLogger("smc.hardware.microscope").info("a command sent to a device")

    _stand_in(monkeypatch, serve)
    result = _plate(doc=tmp_path / "run.json")
    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    assert "INFO connect: demo connected, 14 devices" in lines
    assert "a command sent to a device" not in result.output
    assert "a debug line of the page" not in result.output
    assert while_serving == [logging.INFO]
    assert ui_log.level == before

    # `--debug` keeps its lower level: the command never raises a logger.
    debug = runner.invoke(
        app,
        [
            "--debug",
            "ui",
            "--run-doc",
            str(tmp_path / "run.json"),
            "--port",
            str(_free_port()),
        ],
    )
    assert debug.exit_code == 0, debug.output
    assert "DEBUG a debug line of the page" in debug.output.splitlines()
    assert while_serving[-1] == before
    assert ui_log.level == before


def test_smc_starts_without_importing_panel() -> None:
    code = (
        "import sys, smc.cli\n"
        "loaded = [m for m in ('panel', 'bokeh', 'smc.ui.plate_page', 'smc.ui.controller') "
        "if m in sys.modules]\n"
        "assert not loaded, loaded\n"
    )
    # No `-I`: the interpreter keeps PYTHONPATH, so it imports the code under test
    # (`scripts/dev/mutant.py` puts a copy's `src` there) and not another checkout's.
    done = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, done.stderr


def test_smc_ui_help_says_what_it_serves_and_lists_its_options() -> None:
    result = runner.invoke(app, ["ui", "--help"])
    assert result.exit_code == 0, result.output
    text = _plain(result)
    words = " ".join(text.split())  # the help is wrapped to the terminal's width
    assert (
        "Serve the plate page (needs the ui extra): connect the stand, click wells, "
        "run the tools, snap a frame." in words
    )
    assert (
        "The page starts with the stand closed: Connect opens the profile's stand "
        "and Disconnect releases it, for NIS-Elements or ZEN." in words
    )
    for option in ("--profile", "--run-doc", "--port", "--dry-run"):
        assert option in text
    # `ui` is a command, not a group of pages, and the page word is not offered.
    assert "Commands" not in text
    assert "Arguments" not in text
    top = runner.invoke(app, ["--help"])
    assert re.search(r"\bui\b.*Serve the plate page", _plain(top))
