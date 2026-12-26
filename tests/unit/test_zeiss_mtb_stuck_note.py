"""The note a process leaves when MTB's logout or login did not return, and the recovery block it points to (#1039, m4 §6).

The real connection's path is tested through ``default_factory_stand``: the fake
is served as ``session._default_factory``, with no ``use_api_factory`` block, so
that the note's guard (``factory is _default_factory``) holds. A fake stand
(inside a block) never reads, writes or clears the note. Every test that reaches
an exit handler patches ``session._hard_exit`` and ``logging.shutdown`` first
(FM-332); a test whose call must return sets a long bound (FM-44).
"""

from __future__ import annotations

import io
import json
import logging
import os
import sys
import threading
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from rich.console import Console

from log_lines import records_of
from smc import cli
from smc.hardware.backends.zeiss_mtb import session, stuck_note
from smc.hardware.backends.zeiss_mtb.api import MTBError, MTBSessionError
from smc.hardware.backends.zeiss_mtb.stuck_note import StuckNote
from smc.plugins import kept
from smc.testing.fake_mtb import FakeMTB

LOGGER = "smc.hardware.zeiss_mtb"
PAGE = Path(__file__).resolve().parents[2] / "docs" / "hardware" / "zeiss-observer7.md"


class _AtExit:
    """``atexit`` as ``session`` sees it: what is registered is kept, and nothing runs at the end of pytest."""

    def __init__(self) -> None:
        self.registered: list[Callable[[], None]] = []

    def register(self, handler: Callable[[], None]) -> Callable[[], None]:
        self.registered.append(handler)
        return handler

    def unregister(self, handler: Callable[[], None]) -> None:
        self.registered = [h for h in self.registered if h != handler]


@pytest.fixture
def at_exit(monkeypatch: pytest.MonkeyPatch) -> _AtExit:
    recorder = _AtExit()
    monkeypatch.setattr(session, "atexit", recorder)
    return recorder


@pytest.fixture
def process_end(monkeypatch: pytest.MonkeyPatch, at_exit: _AtExit) -> list[str]:
    """What the exit handler did to end the process, in order, instead of ending pytest (FM-332); the logout's bound cut to 0.2 s.

    The login's bound is left alone (``short_login_bound`` cuts it for a test
    whose login hangs on purpose): a login that must return runs under the real
    60 s, so that a thread late by 0.2 s on a loaded runner is not read as stuck
    (FM-44).
    """
    events: list[str] = []
    monkeypatch.setattr(
        session, "_hard_exit", lambda code: events.append(f"exit {code}")
    )
    monkeypatch.setattr(
        session.logging, "shutdown", lambda: events.append("logging.shutdown")
    )
    monkeypatch.setattr(session, "LOGOUT_TIMEOUT_S", 0.2)
    return events


@pytest.fixture
def short_login_bound(monkeypatch: pytest.MonkeyPatch) -> None:
    """The login's bound cut to 0.2 s, for a test whose login hangs on purpose."""
    monkeypatch.setattr(session, "LOGIN_TIMEOUT_S", 0.2)


@pytest.fixture
def default_factory_stand(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeMTB]:
    """A fake served as the real connection: the note's guard holds, and no ``use_api_factory`` block resets what ``_using`` would have.

    The teardown forgets the session, the stuck login and the note said, and
    releases the fake's events, so that no thread outlives the test.
    """
    fake = FakeMTB()
    monkeypatch.setattr(session, "_default_factory", lambda: fake)
    try:
        yield fake
    finally:
        fake.login_released.set()
        fake.logout_released.set()
        for thread in threading.enumerate():
            if thread.name in ("mtb-login", "mtb-logout"):
                thread.join(10)
        session._session = None
        session._logged_out = False
        session._login_stuck = None
        session._stuck_note_said = False


def _errors(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        r.getMessage() for r in records_of(caplog, "smc") if r.levelno == logging.ERROR
    ]


def _warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        r.getMessage()
        for r in records_of(caplog, "smc")
        if r.levelno == logging.WARNING
    ]


def _the_note() -> Path:
    path = stuck_note.note_path()
    assert path is not None
    return path


def _exit_the_process(session_made: session.MTBSession | None = None) -> None:
    """What ``atexit`` runs for the session of this process."""
    mtb = session_made if session_made is not None else session._session
    assert mtb is not None
    mtb._at_interpreter_exit()


# --- a note is left -------------------------------------------------------------


def test_a_note_is_left_when_the_logout_does_not_return(
    caplog: pytest.LogCaptureFixture,
    process_end: list[str],
    default_factory_stand: FakeMTB,
) -> None:
    default_factory_stand.logout_hangs = True
    session.shared()
    with caplog.at_level(logging.ERROR, logger=LOGGER):
        _exit_the_process()
    assert process_end == ["logging.shutdown", "exit 1"]
    note = StuckNote.model_validate_json(_the_note().read_text(encoding="utf-8"))
    assert note.kind == "logout"
    assert note.pid == os.getpid()
    assert note.at_utc.utcoffset() is not None
    hung = _errors(caplog)[0]
    assert hung.startswith(session.MTB_STUCK)
    assert "The next smc command on this PC will say so." in hung


def test_a_logout_that_returns_leaves_no_note(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    process_end: list[str],
    default_factory_stand: FakeMTB,
) -> None:
    monkeypatch.setattr(session, "LOGOUT_TIMEOUT_S", 30.0)  # it returns at once
    session.shared()
    with caplog.at_level(logging.INFO, logger=LOGGER):
        _exit_the_process()
    assert process_end == []
    assert not _the_note().exists()
    assert _errors(caplog) == []


def test_a_ctrl_c_in_the_logout_wait_leaves_no_note(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    process_end: list[str],
    default_factory_stand: FakeMTB,
) -> None:
    default_factory_stand.logout_hangs = True

    def interrupted(done: threading.Event, timeout_s: float) -> bool:
        raise KeyboardInterrupt

    monkeypatch.setattr(session, "_wait_for_logout", interrupted)
    session.shared()
    with (
        caplog.at_level(logging.ERROR, logger=LOGGER),
        pytest.raises(KeyboardInterrupt),
    ):
        _exit_the_process()
    assert not _the_note().exists()
    hung = _errors(caplog)[0]
    assert "(not confirmed)" in hung
    assert "will say so" not in hung
    # The process still ends.
    assert process_end == ["logging.shutdown", "exit 1"]


def test_a_ctrl_c_in_the_login_wait_leaves_no_note(
    monkeypatch: pytest.MonkeyPatch,
    process_end: list[str],
    default_factory_stand: FakeMTB,
) -> None:
    default_factory_stand.login_hangs = True

    def interrupted(done: threading.Event, timeout_s: float) -> bool:
        raise KeyboardInterrupt

    monkeypatch.setattr(session, "_wait_for_login", interrupted)
    with pytest.raises(KeyboardInterrupt):
        session.shared()
    assert not _the_note().exists()


def test_a_login_that_does_not_return_leaves_a_note_that_replaces_an_older_one(
    process_end: list[str],
    short_login_bound: None,
    default_factory_stand: FakeMTB,
) -> None:
    stuck_note.leave("logout")
    default_factory_stand.login_hangs = True
    with pytest.raises(MTBSessionError):
        session.shared()
    note = StuckNote.model_validate_json(_the_note().read_text(encoding="utf-8"))
    assert note.kind == "login"


# --- the next command says so ---------------------------------------------------


class _SnapshotWhenSaid(logging.Handler):
    """Keeps, for each ``MTB STUCK`` WARNING, the calls the fake had received when it was logged."""

    def __init__(self, fake: FakeMTB) -> None:
        super().__init__(level=logging.WARNING)
        self._fake = fake
        self.seen: list[tuple[int, str]] = []

    def emit(self, record: logging.LogRecord) -> None:
        message = record.getMessage()
        if session.MTB_STUCK in message:
            self.seen.append((len(self._fake.calls), message))


def test_the_next_login_says_so_before_it_connects(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    process_end: list[str],
    default_factory_stand: FakeMTB,
) -> None:
    monkeypatch.setattr(session, "LOGIN_TIMEOUT_S", 30.0)
    assert stuck_note.leave("logout") is not None
    handler = _SnapshotWhenSaid(default_factory_stand)
    logger = logging.getLogger(LOGGER)
    logger.addHandler(handler)
    try:
        with caplog.at_level(logging.INFO, logger=LOGGER):
            session.shared()
    finally:
        logger.removeHandler(handler)
    ((calls_when_said, message),) = handler.seen
    assert calls_when_said == 0, "the login connected before the note was said"
    assert message.startswith(f"{session.MTB_STUCK}: an earlier smc process (")
    assert f"pid {os.getpid()}" in message
    assert "stuck in its logout" in message
    assert session.MTB_RECOVERY in message
    assert default_factory_stand.logins == 1


def test_a_login_that_returns_clears_the_note_and_says_so(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    process_end: list[str],
    default_factory_stand: FakeMTB,
) -> None:
    monkeypatch.setattr(session, "LOGIN_TIMEOUT_S", 30.0)
    stuck_note.leave("login")
    with caplog.at_level(logging.INFO, logger=LOGGER):
        session.shared()
    assert not _the_note().exists()
    cleared = [r for r in caplog.records if "was cleared" in r.getMessage()]
    assert len(cleared) == 1
    assert cleared[0].levelno == logging.INFO


def test_a_login_that_returns_without_a_note_says_nothing_of_one(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    process_end: list[str],
    default_factory_stand: FakeMTB,
) -> None:
    monkeypatch.setattr(session, "LOGIN_TIMEOUT_S", 30.0)
    with caplog.at_level(logging.INFO, logger=LOGGER):
        session.shared()
    assert [r for r in caplog.records if session.MTB_STUCK in r.getMessage()] == []
    assert [r for r in caplog.records if "cleared" in r.getMessage()] == []


def test_a_login_that_fails_keeps_the_note(
    process_end: list[str], default_factory_stand: FakeMTB
) -> None:
    default_factory_stand.unreachable = True
    stuck_note.leave("logout")
    before = _the_note().read_bytes()
    with pytest.raises(MTBError):
        session.shared()
    assert _the_note().read_bytes() == before


def test_the_note_is_said_once_per_process_not_once_per_device(
    caplog: pytest.LogCaptureFixture,
    process_end: list[str],
    default_factory_stand: FakeMTB,
) -> None:
    default_factory_stand.unreachable = True
    stuck_note.leave("logout")
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        for _ in range(10):
            with pytest.raises(MTBError):
                session.shared()
    said = [w for w in _warnings(caplog) if "an earlier smc process" in w]
    assert len(said) == 1


def test_an_unreadable_note_is_said_with_its_path_and_never_raises(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    process_end: list[str],
    default_factory_stand: FakeMTB,
) -> None:
    monkeypatch.setattr(session, "LOGIN_TIMEOUT_S", 30.0)
    path = _the_note()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("not json {", encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        mtb = session.shared()
    assert isinstance(mtb, session.MTBSession)
    (said,) = [w for w in _warnings(caplog) if session.MTB_STUCK in w]
    # The path as an operator reads it: ASCII, so that a folder with an accent in
    # its name is escaped and not a UnicodeEncodeError on a cp1252 console (FM-20).
    assert stuck_note._ascii(str(path)) in said
    assert "cannot be read" in said
    assert said.isascii()
    # The login returned, so the note, readable or not, is cleared.
    assert not path.exists()


def test_a_note_that_cannot_be_written_is_a_warning_and_the_exit_still_ends_the_process(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    process_end: list[str],
    default_factory_stand: FakeMTB,
) -> None:
    afile = tmp_path / "a-file-not-a-folder"
    afile.write_text("x", encoding="utf-8")
    monkeypatch.setenv("SMC_STAND_DATA", str(afile))
    assert stuck_note.leave("logout") is None
    default_factory_stand.logout_hangs = True
    session.shared()
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        _exit_the_process()
    assert process_end == ["logging.shutdown", "exit 1"]
    assert any("could not leave a note" in w for w in _warnings(caplog))
    hung = next(e for e in _errors(caplog) if "did not return" in e)
    assert "will say so" not in hung


def test_a_note_that_is_a_folder_is_unreadable_and_a_file_as_the_folder_is_no_note(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # A path that cannot be read is said; a folder that cannot hold one has none.
    note = _the_note()
    note.mkdir(parents=True)
    text = stuck_note.describe()
    assert text is not None
    assert "cannot be read" in text
    afile = tmp_path / "a-file-not-a-folder"
    afile.write_text("x", encoding="utf-8")
    monkeypatch.setenv("SMC_STAND_DATA", str(afile))
    assert stuck_note.describe() is None
    assert stuck_note.clear() is False


def test_a_note_leaves_no_temporary_file_and_is_replaced_whole() -> None:
    first = stuck_note.leave("logout")
    assert first is not None
    stuck_note.leave("login")
    folder = first.parent
    assert sorted(p.name for p in folder.iterdir()) == [stuck_note.NOTE_NAME]
    assert json.loads(first.read_text(encoding="utf-8"))["kind"] == "login"


def test_a_note_is_left_in_a_stand_data_folder_that_does_not_exist_yet(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # The default folder is only made by a first calibration: on a fresh PC the
    # first hang meets none, and a note that is not written says nothing next time.
    folder = tmp_path / "not" / "yet"
    monkeypatch.setenv("SMC_STAND_DATA", str(folder))
    written = stuck_note.leave("logout")
    assert written == folder / stuck_note.NOTE_NAME
    assert written.is_file()


def test_the_note_names_the_process_that_left_it(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    process_end: list[str],
    default_factory_stand: FakeMTB,
) -> None:
    monkeypatch.setattr(session, "LOGIN_TIMEOUT_S", 30.0)
    monkeypatch.setattr(sys, "argv", [str(tmp_path / "bin" / "smc.exe"), "z", "get"])
    written = stuck_note.leave("logout")
    assert written is not None
    assert json.loads(written.read_text(encoding="utf-8"))["process"] == "smc.exe"
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        session.shared()
    (said,) = [w for w in _warnings(caplog) if session.MTB_STUCK in w]
    assert f"(smc.exe, pid {os.getpid()})" in said


def test_a_note_that_cannot_be_put_in_place_leaves_no_temporary_file_and_an_ascii_warning(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # On Windows a note another process holds open refuses the replace; the
    # sibling file must not stay in the shared folder, under a pid-named file.
    folder = _the_note().parent

    def refused(source: object, destination: object) -> None:
        raise PermissionError(13, f"Access is denied: '{chr(233)}'")

    monkeypatch.setattr(stuck_note.os, "replace", refused)
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        assert stuck_note.leave("logout") is None
    assert list(folder.iterdir()) == []
    (warning,) = _warnings(caplog)
    assert "could not leave a note" in warning
    assert warning.isascii()


def test_a_stand_data_folder_that_cannot_be_looked_into_is_no_note_and_a_file_that_cannot_be_read_is(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A drive that is not ready, a name Windows refuses: nothing was found, and
    # "MTB STUCK" with a block that stops the server would be a false alarm on
    # every command of the PC. A file that is there and cannot be read is said.
    def not_ready(self: Path, *args: object, **kwargs: object) -> str:
        raise OSError(21, "The device is not ready (fake)")

    monkeypatch.setattr(Path, "read_text", not_ready)
    assert stuck_note.describe() is None
    path = _the_note()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"{}")
    said = stuck_note.describe()
    assert said is not None
    assert "cannot be read" in said


def test_a_ctrl_c_in_the_note_write_of_a_stuck_login_still_leaves_the_exit_handler(
    monkeypatch: pytest.MonkeyPatch,
    process_end: list[str],
    short_login_bound: None,
    at_exit: _AtExit,
    default_factory_stand: FakeMTB,
) -> None:
    # The note's write can be slow (an antivirus on Windows): a Ctrl-C in it must
    # not leave a stuck flag and no exit that ends the process.
    default_factory_stand.login_hangs = True

    def interrupted(kind: str) -> Path | None:
        raise KeyboardInterrupt

    monkeypatch.setattr(stuck_note, "leave", interrupted)
    with pytest.raises(KeyboardInterrupt):
        session.shared()
    assert session._login_stuck is not None
    assert [
        h for h in at_exit.registered if h is session._end_process_after_stuck_login
    ]


def test_a_ctrl_c_in_the_note_write_of_a_stuck_logout_is_raised_after_the_error_and_the_process_ends(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    process_end: list[str],
    default_factory_stand: FakeMTB,
) -> None:
    default_factory_stand.logout_hangs = True
    session.shared()

    def interrupted(kind: str) -> Path | None:
        raise KeyboardInterrupt

    monkeypatch.setattr(stuck_note, "leave", interrupted)
    with (
        caplog.at_level(logging.ERROR, logger=LOGGER),
        pytest.raises(KeyboardInterrupt),
    ):
        _exit_the_process()
    hung = next(e for e in _errors(caplog) if "did not return" in e)
    assert "will say so" not in hung
    assert process_end == ["logging.shutdown", "exit 1"]


# --- where the note is ----------------------------------------------------------


def test_the_note_is_in_the_folder_the_calibrations_are_kept_in(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    folder = tmp_path / "stand-data-elsewhere"
    for value in (str(folder), f"  {folder}  ", "~/the-stand-data", "", "   "):
        monkeypatch.setenv("SMC_STAND_DATA", value)
        assert stuck_note.note_path() == kept.stand_data_root() / stuck_note.NOTE_NAME
    monkeypatch.delenv("SMC_STAND_DATA")
    assert stuck_note.note_path() == kept.stand_data_root() / stuck_note.NOTE_NAME
    assert stuck_note.note_path() == home / ".smc" / "stand-data" / stuck_note.NOTE_NAME


def test_a_relative_stand_data_folder_gives_no_path_and_no_exception(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # FM-78: kept refuses it, since it would be the working directory's.
    monkeypatch.setenv("SMC_STAND_DATA", "stand-data")
    assert stuck_note.note_path() is None
    assert stuck_note.describe() is None
    assert stuck_note.clear() is False
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        assert stuck_note.leave("logout") is None
    assert any("could not leave a note" in w for w in _warnings(caplog))


def test_a_home_the_os_cannot_name_gives_no_path_and_no_exception(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("SMC_STAND_DATA", raising=False)

    def no_home() -> Path:
        raise RuntimeError("Could not determine home directory.")

    monkeypatch.setattr(Path, "home", staticmethod(no_home))
    assert stuck_note.note_path() is None
    assert stuck_note.leave("login") is None


# --- a fake stand never touches the note ----------------------------------------


def test_a_fake_stand_never_reads_writes_or_clears_the_note(
    caplog: pytest.LogCaptureFixture,
    process_end: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A demo stand run on the stand's own PC must not clear what a real hang left.
    stuck_note.leave("logout")
    before = _the_note().read_bytes()
    returning, hanging_logout, hanging_login = FakeMTB(), FakeMTB(), FakeMTB()
    hanging_logout.logout_hangs = True
    hanging_login.login_hangs = True
    try:
        with caplog.at_level(logging.INFO, logger=LOGGER):
            with session.use_api_factory(lambda: returning):
                session.shared()
            assert _the_note().read_bytes() == before
            with session.use_api_factory(lambda: hanging_logout):
                session.shared()
            assert _the_note().read_bytes() == before
            monkeypatch.setattr(session, "LOGIN_TIMEOUT_S", 0.2)  # this one hangs
            with (
                session.use_api_factory(lambda: hanging_login),
                pytest.raises(MTBSessionError),
            ):
                session.shared()
            assert _the_note().read_bytes() == before
    finally:
        hanging_logout.logout_released.set()
        hanging_login.login_released.set()
        for thread in threading.enumerate():
            if thread.name in ("mtb-login", "mtb-logout"):
                thread.join(10)
    assert _the_note().read_bytes() == before
    assert [
        r for r in caplog.records if "an earlier smc process" in r.getMessage()
    ] == []
    assert [r for r in caplog.records if "was cleared" in r.getMessage()] == []
    assert not any("will say so" in e for e in _errors(caplog))
    assert process_end == []


# --- the recovery block ---------------------------------------------------------


def _balanced(line: str, opening: str, closing: str) -> bool:
    depth = 0
    for char in line:
        if char == opening:
            depth += 1
        elif char == closing:
            depth -= 1
            if depth < 0:
                return False
    return depth == 0


def test_the_recovery_block_can_be_pasted_as_it_is() -> None:
    lines = session.MTB_RECOVERY_LINES
    assert session.MTB_RECOVERY.isascii()
    # Header, then the commands and nothing after them.
    header, _, commands = session.MTB_RECOVERY.partition("\n")
    assert header.endswith(":")
    assert "\n" not in header
    assert "Restart-Service" in header  # what never to type
    assert commands == "\n".join(lines)
    assert session.MTB_RECOVERY.splitlines()[-len(lines) :] == list(lines)
    for line in lines:
        for placeholder in ("<", ">", "...", "Restart-Service"):
            assert placeholder not in line, line
        assert line.count("'") % 2 == 0, line
        assert line.count('"') % 2 == 0, line
        assert _balanced(line, "(", ")"), line
        assert _balanced(line, "{", "}"), line
        assert line == line.strip()
    assert sum("Stop-Process -Name ZISProtocolServerx64" in line for line in lines) == 1
    (loop,) = [line for line in lines if line.startswith("while")]
    for word in ("Stopped", "ZISProtocolServerx64", "MTBServer"):
        assert word in loop
    assert lines.index(loop) < len(lines) - 1
    assert "Start-Service" in lines[-1]
    assert "Stop-" not in lines[-1]


def test_the_hardware_page_carries_the_recovery_block_verbatim() -> None:
    # The block sits inside a list item of the page, so each of its lines carries
    # the item's indentation: the commands are compared as the renderer shows them.
    page = "\n".join(
        line.lstrip() for line in PAGE.read_text(encoding="utf-8").splitlines()
    )
    assert "\n".join(session.MTB_RECOVERY_LINES) in page


def test_the_cli_prints_the_recovery_block_line_for_line(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Rich would take `[System.IO.Directory]` for a markup tag if the text were not
    # a `Text`, and wrap the long lines if it were not soft-wrapped.
    out = io.StringIO()
    monkeypatch.setattr(
        cli, "console", Console(file=out, width=70, color_system=None, emoji=False)
    )
    cli._fail(f"the load failed; {session.MTB_RECOVERY}")
    printed = out.getvalue().splitlines()
    for line in session.MTB_RECOVERY_LINES:
        assert line in printed


def test_every_text_about_a_stuck_mtb_starts_with_the_words_to_look_for_and_is_ascii(
    caplog: pytest.LogCaptureFixture,
    process_end: list[str],
    short_login_bound: None,
    default_factory_stand: FakeMTB,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # FM-20: a redirected command on Windows prints cp1252 with strict errors.
    texts: list[str] = []
    stuck_note.leave("logout")
    default_factory_stand.login_hangs = True
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        with pytest.raises(MTBSessionError) as login_error:
            session.shared()
        texts.append(str(login_error.value))
        texts += [w for w in _warnings(caplog) if "earlier smc process" in w]
        diagnosis = session.take_unreachable_diagnosis()
    assert diagnosis is not None
    texts.append(diagnosis)
    # The logout's ERROR, on a connection that returns its login.
    other = FakeMTB()
    other.logout_hangs = True
    session._login_stuck = None
    session._stuck_note_said = False
    monkeypatch.setattr(session, "LOGIN_TIMEOUT_S", 30.0)  # this login returns
    monkeypatch.setattr(session, "_default_factory", lambda: other)
    try:
        session.shared()
        with caplog.at_level(logging.ERROR, logger=LOGGER):
            _exit_the_process()
        texts += [e for e in _errors(caplog) if "did not return" in e]
    finally:
        other.logout_released.set()
        for thread in threading.enumerate():
            if thread.name == "mtb-logout":
                thread.join(10)
    assert len(texts) == 4
    for text in texts:
        assert text.startswith(session.MTB_STUCK), text
        assert text.isascii(), text
