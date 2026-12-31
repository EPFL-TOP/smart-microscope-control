"""The launcher of the operator's tool (m5 section 32, #949): the stand file, the probe, the waits, the page opener, QuickEdit.

No Panel and no stand: ``smc.launcher`` is stdlib and pydantic, so that ``smc`` still starts without
the ui extra and a PC's double-click can say what is wrong before anything heavy is imported.
The probe is tested against real listeners on a free port (a program that answers, one that does
not, one that closes), never against a stub of ``http.client``: what it must tell apart is what a
port can really do.
"""

from __future__ import annotations

import json
import socket
import sys
import time
import webbrowser
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from launcher_listeners import free_port as _free_port
from launcher_listeners import http_server as _http
from launcher_listeners import identity_body as _identity
from launcher_listeners import raw_listener as _raw
from log_lines import records_of
from smc import launcher
from smc.launcher import (
    DEFAULT_PORT,
    STAND_FILE_TODO,
    PageOpener,
    StandFile,
    StandFileError,
    ToolProbe,
    another_stand_refusal,
    banner_lines,
    found_line,
    journal_wanted,
    open_page,
    other_refusal,
    probe_tool,
    profile_refusal,
    quick_edit_off,
    read_stand_file,
    runs_refusal,
    silent_refusal,
    stand_file_path,
    tool_url,
    wait_for_tool,
)

# --- the stand file: where it is -----------------------------------------------------------


def test_the_stand_file_is_the_variables_before_the_machine_wide_place(
    tmp_path: Path,
) -> None:
    named = tmp_path / "mine.toml"
    for platform in ("win32", "linux", "darwin"):
        place = stand_file_path(
            environ={
                launcher.STAND_FILE_ENV: str(named),
                "PROGRAMDATA": str(tmp_path / "ProgramData"),
            },
            platform=platform,
            home=tmp_path / "home",
        )
        assert place == named, platform


def test_an_empty_variable_is_not_a_path(tmp_path: Path) -> None:
    # FM-78: Path("") is the working directory; an unset variable that a shell
    # leaves empty must fall through to the default place, never name a folder.
    place = stand_file_path(
        environ={launcher.STAND_FILE_ENV: "  "},
        platform="linux",
        home=tmp_path / "home",
    )
    assert place == tmp_path / "home" / ".smc" / "stand.toml"


def test_on_windows_the_place_is_program_data_and_elsewhere_the_home(
    tmp_path: Path,
) -> None:
    program_data = tmp_path / "ProgramData"
    home = tmp_path / "home"
    assert stand_file_path(
        environ={"PROGRAMDATA": str(program_data)}, platform="win32", home=home
    ) == (program_data / "smc" / "stand.toml")
    for platform in ("linux", "darwin"):
        # PROGRAMDATA means nothing off Windows, even when it is set.
        assert stand_file_path(
            environ={"PROGRAMDATA": str(program_data)}, platform=platform, home=home
        ) == (home / ".smc" / "stand.toml")


def test_windows_without_program_data_falls_back_to_the_home(tmp_path: Path) -> None:
    home = tmp_path / "home"
    for environ in ({}, {"PROGRAMDATA": ""}, {"PROGRAMDATA": "   "}):
        assert stand_file_path(environ=environ, platform="win32", home=home) == (
            home / ".smc" / "stand.toml"
        ), environ


# --- the stand file: what it says ----------------------------------------------------------


def _write(path: Path, text: str) -> Path:
    path.write_bytes(text.encode("utf-8"))
    return path


def _lit(path: Path) -> str:
    """The path as a TOML literal string: single quotes, so a Windows path's backslashes are read as written."""
    return f"'{path}'"


def test_a_stand_file_with_profile_and_runs_has_the_default_port(
    tmp_path: Path,
) -> None:
    runs = tmp_path / "runs"
    file = _write(
        tmp_path / "stand.toml",
        f'profile = "nikon-ti2"\nruns = {_lit(runs)}\n',
    )
    stand = read_stand_file(file)
    assert stand == StandFile(profile="nikon-ti2", runs=runs, port=DEFAULT_PORT)
    assert stand.port == 5006
    assert stand.run_document == runs / "run.json"
    # Read, never checked (D3): the folder does not exist, and that is not this reader's business.
    assert not runs.exists()


def test_a_stand_file_with_its_port_keeps_it(tmp_path: Path) -> None:
    file = _write(
        tmp_path / "stand.toml",
        f'profile = "demo"\nruns = {_lit(tmp_path)}\nport = 5071\n',
    )
    assert read_stand_file(file).port == 5071


def test_a_stand_file_with_a_byte_order_mark_is_read(tmp_path: Path) -> None:
    # Notepad before Windows 10 1903 starts a "UTF-8" file with a mark (FM-80), and
    # tomllib refuses it at a line that is fine.
    file = tmp_path / "stand.toml"
    file.write_bytes(
        b"\xef\xbb\xbf" + f'profile = "demo"\nruns = {_lit(tmp_path)}\n'.encode()
    )
    assert read_stand_file(file).profile == "demo"


def test_a_missing_stand_file_names_the_path_and_what_to_do(tmp_path: Path) -> None:
    missing = tmp_path / "ProgramData" / "smc" / "stand.toml"
    with pytest.raises(StandFileError) as caught:
        read_stand_file(missing)
    assert str(caught.value) == (
        f"This PC has no stand file: {missing} does not exist."
    )
    assert caught.value.todo == (
        "Write it as docs/hardware/microscope-pc-setup.md says (The operator's tool "
        "on the desktop), or ask whoever installed smc on this PC."
    )


def test_a_folder_where_the_stand_file_should_be_is_named_not_a_crash(
    tmp_path: Path,
) -> None:
    folder = tmp_path / "stand.toml"
    folder.mkdir()
    with pytest.raises(StandFileError) as caught:
        read_stand_file(folder)
    assert str(folder) in str(caught.value)
    assert "cannot be read" in str(caught.value)


def test_a_windows_path_in_double_quotes_gets_the_single_quote_hint(
    tmp_path: Path,
) -> None:
    # The lab writes paths with backslashes; in a TOML basic string `\s` is an
    # escape that does not exist. The hint is added because the file holds a
    # backslash and does not parse, not because of the library's own wording.
    file = _write(
        tmp_path / "stand.toml", 'profile = "nikon-ti2"\nruns = "C:\\smc\\runs"\n'
    )
    with pytest.raises(StandFileError) as caught:
        read_stand_file(file)
    sentence = str(caught.value)
    assert str(file) in sentence
    assert "not valid TOML" in sentence
    assert "runs = 'C:\\smc\\runs'" in sentence
    assert "single quotes" in sentence


@pytest.mark.parametrize(
    "written",
    [
        "D:\\runs",
        "C:\\new\\runs",
        "C:\\temp",
        "C:\\bin",
    ],  # \r, \n, \t and \b are escapes
)
def test_a_windows_path_in_double_quotes_that_parses_as_escapes_gets_the_hint(
    tmp_path: Path, written: str
) -> None:
    # `runs = "D:\runs"` is valid TOML: the file parses, the backslash is read as a carriage
    # return, and the value is a control character in the middle of a path. The refusal must
    # still say that the backslash was the cause, and must not print the control character
    # (a carriage return would overwrite the start of the line in the window).
    file = _write(
        tmp_path / "stand.toml", f'profile = "nikon-ti2"\nruns = "{written}"\n'
    )
    with pytest.raises(StandFileError) as caught:
        read_stand_file(file)
    sentence = str(caught.value)
    assert str(file) in sentence
    assert "'runs'" in sentence
    assert "runs = 'C:\\smc\\runs'" in sentence
    assert "single quotes" in sentence
    assert all(ord(char) >= 0x20 for char in sentence), repr(sentence)


def test_a_stand_file_that_does_not_parse_and_has_no_backslash_has_no_hint(
    tmp_path: Path,
) -> None:
    file = _write(tmp_path / "stand.toml", 'profile = "nikon-ti2\nruns = "x"\n')
    with pytest.raises(StandFileError) as caught:
        read_stand_file(file)
    assert "not valid TOML" in str(caught.value)
    assert "single quotes" not in str(caught.value)


def test_an_unknown_key_is_named(tmp_path: Path) -> None:
    file = _write(
        tmp_path / "stand.toml",
        f'profile = "demo"\nruns = {_lit(tmp_path)}\nprot = 5071\n',
    )
    with pytest.raises(StandFileError) as caught:
        read_stand_file(file)
    sentence = str(caught.value)
    assert str(file) in sentence
    assert "'prot'" in sentence
    # What the keys are, so that a misspelt one is found at once.
    assert "'profile'" in sentence
    assert "'runs'" in sentence
    assert "'port'" in sentence
    assert caught.value.todo


@pytest.mark.parametrize(
    ("text", "key"), [("", "profile"), ('profile = "demo"\n', "runs")]
)
def test_a_missing_key_is_named(tmp_path: Path, text: str, key: str) -> None:
    file = _write(tmp_path / "stand.toml", text)
    with pytest.raises(StandFileError) as caught:
        read_stand_file(file)
    assert f"'{key}'" in str(caught.value)
    assert str(file) in str(caught.value)


def test_an_empty_profile_is_refused(tmp_path: Path) -> None:
    file = _write(tmp_path / "stand.toml", f'profile = " "\nruns = {_lit(tmp_path)}\n')
    with pytest.raises(StandFileError) as caught:
        read_stand_file(file)
    assert "'profile'" in str(caught.value)


def test_a_relative_runs_is_refused(tmp_path: Path) -> None:
    # FM-78: a relative folder is another folder for every process that reads it.
    file = _write(tmp_path / "stand.toml", 'profile = "demo"\nruns = "runs"\n')
    with pytest.raises(StandFileError) as caught:
        read_stand_file(file)
    sentence = str(caught.value)
    assert "'runs'" in sentence
    assert "absolute" in sentence
    assert "runs" in sentence


@pytest.mark.parametrize("port", ["0", "65536", "-1", "5006.5", '"5006"', "true"])
def test_a_port_of_0_or_65536_is_refused(tmp_path: Path, port: str) -> None:
    file = _write(
        tmp_path / "stand.toml",
        f'profile = "demo"\nruns = {_lit(tmp_path)}\nport = {port}\n',
    )
    with pytest.raises(StandFileError) as caught:
        read_stand_file(file)
    assert "'port'" in str(caught.value)
    assert "1 to 65535" in str(caught.value)


def test_the_journal_is_on_without_a_stand_file_and_off_when_the_file_cannot_be_read(
    tmp_path: Path,
) -> None:
    # A stand that switched the record off is never recorded by mistake (m5 §44 D9).
    absent = tmp_path / "none" / "stand.toml"
    assert journal_wanted(absent) == (True, "")

    text = f'profile = "demo"\nruns = {_lit(tmp_path)}\n'
    plain = _write(tmp_path / "plain.toml", text)
    off = _write(tmp_path / "off.toml", f"{text}journal = false\n")
    broken = _write(tmp_path / "broken.toml", "profile = \n")
    folder = tmp_path / "folder.toml"
    folder.mkdir()

    assert journal_wanted(plain) == (True, "")
    assert journal_wanted(off) == (False, "")
    for unreadable in (broken, folder):
        wanted, why = journal_wanted(unreadable)
        assert wanted is False
        assert why.startswith("the actions are not recorded: ")
        assert str(unreadable) in why


@pytest.mark.parametrize("value", ['"no"', '"false"', "0", "1", "[false]"])
def test_a_journal_key_that_is_not_true_or_false_is_refused(
    tmp_path: Path, value: str
) -> None:
    file = _write(
        tmp_path / "stand.toml",
        f'profile = "demo"\nruns = {_lit(tmp_path)}\njournal = {value}\n',
    )
    with pytest.raises(StandFileError) as caught:
        read_stand_file(file)
    assert "'journal' must be true or false" in str(caught.value)
    assert journal_wanted(file)[0] is False


@pytest.mark.parametrize("raw", [b'profile = "caf\xe9"\n', b"\xff\xfe"])
def test_a_stand_file_that_is_not_utf8_is_refused(tmp_path: Path, raw: bytes) -> None:
    # cp1252 and UTF-16 are what Notepad can save; no decoder here tells them from
    # a typo (FM-80), so the sentence says how to save it.
    file = tmp_path / "stand.toml"
    file.write_bytes(raw)
    with pytest.raises(StandFileError) as caught:
        read_stand_file(file)
    assert str(file) in str(caught.value)
    assert "UTF-8" in str(caught.value)


def test_runs_expands_the_home_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    file = _write(tmp_path / "stand.toml", 'profile = "demo"\nruns = "~/smc-runs"\n')
    stand = read_stand_file(file)
    assert stand.runs == tmp_path / "smc-runs"
    assert stand.runs.is_absolute()


def test_the_stand_file_model_is_frozen_and_refuses_what_it_does_not_know(
    tmp_path: Path,
) -> None:
    from pydantic import ValidationError

    stand = StandFile(profile="demo", runs=tmp_path)
    with pytest.raises(ValidationError):
        stand.port = 1  # type: ignore[misc]
    with pytest.raises(ValidationError):
        StandFile(profile="demo", runs=tmp_path, prot=1)  # type: ignore[call-arg]


# --- the probe: what is on the port ---------------------------------------------------------

#: Short, so that a listener that never answers costs a fraction of a second, not the 3 s of the
#: command. Only the test whose point is the deadline uses it (FM-44: a test that expects an
#: answer gives the probe seconds, since a loaded runner stalls a connection for longer than 0.4 s).
FAST_S = 0.4
#: A probe that is expected to be answered: the timeout is a ceiling, not a duration waited.
ANSWER_S = 5.0
#: The ceiling for a probe whose answer is a refusal, which Windows takes seconds to give.
REFUSED_CEILING_S = 15.0


def test_the_tools_identity_is_the_tool() -> None:
    with _http(body=_identity("nikon-ti2", "0.9.1")) as port:
        found = probe_tool(port, timeout_s=ANSWER_S)
    assert found == ToolProbe("tool", "nikon-ti2", "0.9.1", "")


def test_the_tools_identity_without_a_version_is_still_the_tool() -> None:
    body = json.dumps({"app": "smc-ui", "stand": "demo"}).encode("utf-8")
    with _http(body=body) as port:
        found = probe_tool(port, timeout_s=ANSWER_S)
    assert (found.kind, found.stand, found.version) == ("tool", "demo", None)


def test_another_programs_404_and_another_apps_json_are_other() -> None:
    cases: list[tuple[dict[str, Any], str]] = [
        # Another program's web server: nothing at the route.
        ({"status": 404, "body": b"Not Found", "kind": "text/plain"}, "HTTP 404"),
        # A redirect is not followed and is not the tool.
        ({"status": 302, "body": b""}, "HTTP 302"),
        # Another app that happens to serve JSON at this path.
        ({"body": _identity(app="something-else")}, "JSON"),
        # The right app with a stand that is not text: the stand is compared, so it must be one.
        ({"body": _identity(stand=7)}, "JSON"),
        ({"body": json.dumps({"app": "smc-ui"}).encode()}, "JSON"),
        # Not an object, not JSON, not UTF-8.
        ({"body": b"[1, 2]"}, "JSON"),
        ({"body": b"<html>hello</html>", "kind": "text/html"}, "JSON"),
        ({"body": b"\xff\xfe\x00"}, "JSON"),
        # The right body with the wrong status is a page of something else.
        ({"status": 500, "body": _identity()}, "HTTP 500"),
    ]
    for answer, detail in cases:
        with _http(**answer) as port:
            found = probe_tool(port, timeout_s=ANSWER_S)
        assert found.kind == "other", answer
        assert found.stand is None, answer
        assert detail in found.detail, (answer, found.detail)


def test_a_listener_that_never_answers_is_silent() -> None:
    with _raw(None) as port:
        found = probe_tool(port, timeout_s=FAST_S)
    assert found.kind == "silent"
    assert found.stand is None


def test_nothing_listening_is_free() -> None:
    # Not FAST_S: a refused connection is milliseconds on Linux and macOS, but Windows retries a
    # refused loopback connection for about two seconds, once for each of the two addresses of
    # `localhost`. A timeout shorter than that reads "refused" as "nobody answered" (the CI's
    # Windows legs said `silent`). The timeout is a ceiling here, not a duration the test waits.
    found = probe_tool(_free_port(), timeout_s=REFUSED_CEILING_S)
    assert found.kind == "free"
    assert (found.stand, found.version) == (None, None)


def _hang_up(conn: socket.socket) -> None:
    conn.close()


def _speak_ssh(conn: socket.socket) -> None:
    conn.sendall(b"SSH-2.0-OpenSSH_9.0\r\n")


def _answer_with_garbage(conn: socket.socket) -> None:
    conn.sendall(b"\x00\x01\x02 not http at all\r\n\r\n")


@pytest.mark.parametrize(
    "behaviour", [_hang_up, _speak_ssh, _answer_with_garbage], ids=lambda f: f.__name__
)
def test_a_listener_that_closes_or_speaks_another_protocol_is_other(
    behaviour: Callable[[socket.socket], None],
) -> None:
    with _raw(behaviour) as port:
        found = probe_tool(port, timeout_s=ANSWER_S)
    assert found.kind == "other"
    # The class of what went wrong, for the sentence that names it: never empty, never the bare word.
    assert found.detail


def test_the_probe_reads_no_proxy_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    # http.client has none; urllib would send localhost through a proxy a PC sets for the web.
    for name in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.setenv(name, "http://127.0.0.1:9")
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)
    with _http(body=_identity()) as port:
        assert probe_tool(port, timeout_s=ANSWER_S).kind == "tool"


def test_the_tool_url_is_localhost_and_the_port() -> None:
    assert tool_url(5006) == "http://localhost:5006/"
    assert tool_url(8123) == "http://localhost:8123/"


# --- the waits ------------------------------------------------------------------------------


class _Clock:
    """A clock that only moves when it is slept on, and what it was slept for."""

    def __init__(self) -> None:
        self.now = 100.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def _script(*kinds: str) -> Callable[[int], ToolProbe]:
    """A probe that answers ``kinds`` in turn, then the last one for ever; it also counts its calls."""
    answers = [
        ToolProbe(kind, "demo" if kind == "tool" else None, None, "") for kind in kinds
    ]
    calls: list[int] = []

    def probe(port: int) -> ToolProbe:
        calls.append(port)
        # Bounded, so that a wait that stops sleeping (and so never moves this clock) fails
        # here and does not freeze the whole `pytest -n auto` job (FM-44).
        assert len(calls) < 500, "the wait probes for ever"
        return answers[min(len(calls), len(answers)) - 1]

    probe.calls = calls  # type: ignore[attr-defined]
    return probe


def test_wait_for_tool_waits_while_silent_and_returns_the_tool() -> None:
    clock = _Clock()
    probe = _script("silent", "silent", "tool")
    found = wait_for_tool(
        5006, wait_s=30.0, probe=probe, clock=clock, sleep=clock.sleep
    )
    assert found.kind == "tool"
    assert len(probe.calls) == 3  # type: ignore[attr-defined]
    assert probe.calls == [5006, 5006, 5006]  # type: ignore[attr-defined]
    # Two waits between three probes, in slices (FM-83: never one long sleep).
    assert clock.slept == [0.25, 0.25]


def test_wait_for_tool_gives_up_and_returns_the_last_probe() -> None:
    clock = _Clock()
    probe = _script("silent")
    found = wait_for_tool(5006, wait_s=1.0, probe=probe, clock=clock, sleep=clock.sleep)
    assert found.kind == "silent"
    # One second in slices of a quarter: five probes, four waits, and never past the deadline.
    assert len(probe.calls) == 5  # type: ignore[attr-defined]
    assert clock.slept == [0.25] * 4
    assert clock.now == pytest.approx(101.0)


def test_wait_for_tool_never_sleeps_past_its_deadline() -> None:
    clock = _Clock()
    probe = _script("silent")
    wait_for_tool(
        5006, wait_s=0.6, interval_s=0.25, probe=probe, clock=clock, sleep=clock.sleep
    )
    assert clock.slept == [0.25, 0.25, pytest.approx(0.1)]
    assert clock.now == pytest.approx(100.6)


def test_wait_for_tool_does_not_wait_on_free_unless_told() -> None:
    clock = _Clock()
    for kind in ("free", "other", "tool"):
        probe = _script(kind)
        found = wait_for_tool(
            5006, wait_s=30.0, probe=probe, clock=clock, sleep=clock.sleep
        )
        assert found.kind == kind
        assert len(probe.calls) == 1, kind  # type: ignore[attr-defined]
    assert clock.slept == []
    # The thread that opens the page waits while nothing answers yet, or only silence.
    probe = _script("free", "silent", "other")
    found = wait_for_tool(
        5006,
        wait_s=30.0,
        wait_while=("free", "silent"),
        probe=probe,
        clock=clock,
        sleep=clock.sleep,
    )
    assert found.kind == "other"
    assert clock.slept == [0.25, 0.25]


def test_wait_for_tool_looks_its_defaults_up_at_the_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = _Clock()
    probe = _script("silent", "tool")
    monkeypatch.setattr(launcher, "probe_tool", probe)
    # The module's own name for ``time``, never the real module's functions: a test that patches
    # ``time.sleep`` itself changes it for every thread of the process.
    monkeypatch.setattr(
        launcher, "time", SimpleNamespace(monotonic=clock, sleep=clock.sleep)
    )
    assert wait_for_tool(7, wait_s=5.0).kind == "tool"
    assert probe.calls == [7, 7]  # type: ignore[attr-defined]
    assert clock.slept == [0.25]


# --- the page --------------------------------------------------------------------------------


def test_open_page_is_false_when_the_opener_raises_or_refuses() -> None:
    seen: list[str] = []

    def took(url: str) -> bool:
        seen.append(url)
        return True

    def refused(url: str) -> bool:
        seen.append(url)
        return False

    def raises(url: str) -> bool:
        raise webbrowser.Error("could not locate runnable browser")

    assert open_page("http://localhost:1/", opener=took) is True
    assert open_page("http://localhost:2/", opener=refused) is False
    assert open_page("http://localhost:3/", opener=raises) is False
    assert seen == ["http://localhost:1/", "http://localhost:2/"]


def test_open_page_looks_the_browser_up_at_the_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[str] = []
    monkeypatch.setattr(webbrowser, "open", lambda url: seen.append(url) or True)
    assert open_page("http://localhost:5006/") is True
    assert seen == ["http://localhost:5006/"]


def _until(condition: Callable[[], bool], what: str, within_s: float = 15.0) -> None:
    """Wait for ``condition`` against a deadline, never for a duration (FM-318)."""
    deadline = time.monotonic() + within_s
    while not condition():
        assert time.monotonic() < deadline, f"gave up waiting for {what}"
        time.sleep(0.01)


class _Browser:
    """An ``opener`` that records what it was asked to open and answers ``took``."""

    def __init__(self, took: bool = True) -> None:
        self.took = took
        self.asked: list[str] = []

    def __call__(self, url: str) -> bool:
        self.asked.append(url)
        return self.took


def _opener(
    port: int,
    stand: str = "demo-stand",
    *,
    browser: _Browser,
    said: list[str],
    no_browser: bool = False,
) -> PageOpener:
    return PageOpener(
        port, stand, say=said.append, opener=browser, no_browser=no_browser
    )


def test_the_page_is_opened_once_when_this_stands_tool_answers() -> None:
    browser, said = _Browser(), []
    with _http(body=_identity("demo-stand")) as port:
        opener = _opener(port, browser=browser, said=said)
        opener.start()
        _until(lambda: not opener.is_alive(), "the opener to finish")
    assert browser.asked == [tool_url(port)]
    assert said == [f"Opened http://localhost:{port}/ in your browser."]


def test_the_page_is_opened_when_the_tool_answers_late() -> None:
    # The server is still importing for seconds: `free`, then the answer. A free port that a
    # server takes after the opener started.
    port = _free_port()
    browser, said = _Browser(), []
    opener = _opener(port, browser=browser, said=said)
    opener.start()
    try:
        time.sleep(
            0.3
        )  # a few polls find nothing; the opener must not give up on `free`
        assert opener.is_alive()
        assert browser.asked == []
        with _http(body=_identity("demo-stand"), port=port):
            _until(lambda: not opener.is_alive(), "the opener to finish")
    finally:
        opener.stop()
    assert browser.asked == [tool_url(port)]


def test_the_page_is_not_opened_for_another_stand() -> None:
    # The tool on the port is another stand's: that is not this window's page, and the command
    # reports the refusal, not this thread.
    browser, said = _Browser(), []
    with _http(body=_identity("another-stand")) as port:
        opener = _opener(port, browser=browser, said=said)
        opener.start()
        _until(lambda: not opener.is_alive(), "the opener to finish")
    assert browser.asked == []
    assert said == []


def test_no_browser_opens_nothing() -> None:
    browser, said = _Browser(), []
    with _http(body=_identity("demo-stand")) as port:
        opener = _opener(port, browser=browser, said=said, no_browser=True)
        opener.start()
        _until(lambda: not opener.is_alive(), "the opener to finish")
    assert browser.asked == []
    assert said == []


def test_the_opener_says_the_address_when_no_browser_took_it() -> None:
    browser, said = _Browser(took=False), []
    with _http(body=_identity("demo-stand")) as port:
        opener = _opener(port, browser=browser, said=said)
        opener.start()
        _until(lambda: not opener.is_alive(), "the opener to finish")
    assert browser.asked == [tool_url(port)]
    assert said == [
        f"No browser opened by itself: open http://localhost:{port}/ in a browser."
    ]


def test_stopping_the_opener_ends_its_thread(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The probe answers `free` at once: what is tested is the wait between probes, which must be
    # an Event's. With a real closed port the thread would sit inside its first connection
    # attempt, which Windows takes seconds to refuse and which `stop` cannot interrupt.
    monkeypatch.setattr(launcher, "probe_tool", lambda port: ToolProbe("free"))
    browser, said = _Browser(), []
    opener = _opener(_free_port(), browser=browser, said=said)
    opener.start()
    assert opener.is_alive()
    opener.stop()
    # `stop` joins for at most a second, and the waits are an Event's: it is gone, not pending.
    assert not opener.is_alive()
    assert browser.asked == []
    assert said == []


def test_an_opener_that_was_never_started_can_be_stopped() -> None:
    opener = _opener(1, browser=_Browser(), said=[])
    opener.stop()
    assert not opener.is_alive()


def test_the_opener_says_when_the_page_never_answered(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(launcher, "OPEN_WAIT_S", 0.3)
    browser, said = _Browser(), []
    port = _free_port()
    opener = _opener(port, browser=browser, said=said)
    opener.start()
    _until(lambda: not opener.is_alive(), "the opener to give up")
    assert browser.asked == []
    assert said == [launcher.page_timeout_line(port, 0.3)]
    assert said[0].startswith("The page did not answer within ")


def test_an_opener_that_fails_is_logged_and_never_raises_into_the_console(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def say(line: str) -> None:
        raise OSError("the console is gone")

    with _http(body=_identity("demo-stand")) as port:
        opener = PageOpener(port, "demo-stand", say=say, opener=_Browser())
        with caplog.at_level("WARNING", logger="smc.launcher"):
            opener.start()
            _until(lambda: not opener.is_alive(), "the opener to finish")
    assert "the page opener stopped: OSError: the console is gone" in caplog.text


# --- what the window says ---------------------------------------------------------------------


def test_the_banner_is_pinned_with_and_without_a_browser() -> None:
    stop = (
        'To stop the tool, press Ctrl+C in this window and wait for the line "The '
        "operator's tool has stopped and the stand is released.\" Do not close the "
        "window with its X before that."
    )
    keep = [
        "Keep this window open: the tool runs in it.",
        'The stand stays closed until you press "Connect the stand" on the page. '
        "Close NIS-Elements or ZEN first.",
        stop,
    ]
    assert banner_lines("nikon-ti2", 5006, no_browser=False) == [
        "The operator's tool for nikon-ti2 is starting. This takes a few seconds.",
        "Its page opens in your browser by itself: http://localhost:5006/",
        *keep,
    ]
    assert banner_lines("nikon-ti2", 5071, no_browser=True) == [
        "The operator's tool for nikon-ti2 is starting. This takes a few seconds.",
        "Open it in a browser: http://localhost:5071/",
        *keep,
    ]


def test_found_line_says_what_was_done_with_the_page() -> None:
    kwargs = {"stand": "nikon-ti2", "version": "0.9.1", "port": 5006}
    assert found_line(**kwargs, no_browser=False, opened=True) == (
        "The operator's tool (nikon-ti2, smc 0.9.1) is already running: opened "
        "http://localhost:5006/ in your browser."
    )
    assert found_line(**kwargs, no_browser=True, opened=False) == (
        "The operator's tool (nikon-ti2, smc 0.9.1) is already running at "
        "http://localhost:5006/."
    )
    assert found_line(**kwargs, no_browser=False, opened=False) == (
        "The operator's tool (nikon-ti2, smc 0.9.1) is already running at "
        "http://localhost:5006/ - open it in a browser."
    )
    # A version the tool did not say is left out, never guessed.
    assert found_line("nikon-ti2", None, 5006, no_browser=True, opened=False) == (
        "The operator's tool (nikon-ti2) is already running at http://localhost:5006/."
    )


def test_the_refusals_are_pinned(tmp_path: Path) -> None:
    file = tmp_path / "stand.toml"
    assert another_stand_refusal(5006, "zeiss", "nikon-ti2", file) == (
        "Port 5006 already serves the operator's tool for zeiss, and this PC's stand "
        "is nikon-ti2.",
        f"Stop that tool, or give the right port as 'port' in {file}.",
    )
    assert silent_refusal(5006, file) == (
        "Port 5006 is held by a program that does not answer.",
        "If the operator's tool is running and busy, wait a minute and double-click "
        f"again. Otherwise give a free port as 'port' in {file}.",
    )
    assert other_refusal(5006, "HTTP 404", file) == (
        "Port 5006 is used by a program that is not the operator's tool (HTTP 404).",
        f"Close that program, or give a free port as 'port' in {file}; if a service "
        "runs the tool, give the same port in its parameters.",
    )
    assert profile_refusal("nikon-ti3", file) == (
        'The stand file names the profile "nikon-ti3", which does not load:',
        f"Correct 'profile' in {file}, or ask whoever installed smc on this PC.",
    )
    assert runs_refusal(tmp_path / "runs", file) == (
        f"The runs folder {tmp_path / 'runs'} does not exist.",
        f"Create it, or correct 'runs' in {file}.",
    )
    assert launcher.STOPPED_LINE == (
        "The operator's tool has stopped and the stand is released."
    )
    assert launcher.NOT_STARTED_LINES == (
        "The operator's tool did not start. The line above says why.",
        "If it does not, copy this window's text to whoever maintains smc on this PC.",
    )
    assert launcher.page_timeout_line(5006, 120.0) == (
        "The page did not answer within 120 s. Open http://localhost:5006/ when this "
        'window shows "serving the plate page".'
    )
    assert launcher.silent_wait_line(5006, 30.0) == (
        "Port 5006 holds a program that does not answer yet: waiting up to 30 s for it."
    )


def test_every_text_is_ascii_and_has_no_brackets() -> None:
    # A window that decodes cp1252 and a console that reads brackets as markup (FM-20, FM-36):
    # the operator reads these on a PC nobody can open a debugger on. Paths are the caller's
    # (a user's name may be anything), so the ones here are plain.
    file = Path("stand.toml")
    texts = [
        *banner_lines("nikon-ti2", 5006, no_browser=False),
        *banner_lines("nikon-ti2", 5006, no_browser=True),
        launcher.opened_line(5006),
        launcher.no_browser_took_it_line(5006),
        launcher.page_timeout_line(5006, 120.0),
        launcher.silent_wait_line(5006, 30.0),
        found_line("a", "1", 5006, no_browser=False, opened=True),
        found_line("a", "1", 5006, no_browser=True, opened=False),
        found_line("a", None, 5006, no_browser=False, opened=False),
        launcher.STOPPED_LINE,
        *launcher.NOT_STARTED_LINES,
        STAND_FILE_TODO,
        *another_stand_refusal(5006, "b", "a", file),
        *silent_refusal(5006, file),
        *other_refusal(5006, "HTTP 404", file),
        *profile_refusal("p", file),
        *runs_refusal(Path("runs"), file),
    ]
    for text in texts:
        assert text.isascii(), text
        assert "[" not in text, text
        assert "]" not in text, text
        assert "\n" not in text, text


# --- QuickEdit --------------------------------------------------------------------------------

ENABLE_QUICK_EDIT_MODE = 0x0040
ENABLE_EXTENDED_FLAGS = 0x0080
#: A console's input mode as Windows gives a new window: processed input, line input, echo,
#: mouse, insert and QuickEdit on, ``ENABLE_EXTENDED_FLAGS`` set.
CONSOLE_MODE = 0x01F7 | ENABLE_QUICK_EDIT_MODE | ENABLE_EXTENDED_FLAGS


class _FakeKernel32:
    """The three functions of ``kernel32`` that ``quick_edit_off`` calls, recording each call.

    ``get_ok``/``set_ok`` make a call fail as the real one does (a zero return);
    ``fail_set_after`` lets that many ``SetConsoleMode`` calls through before they fail.
    """

    def __init__(
        self,
        mode: int = CONSOLE_MODE,
        *,
        get_ok: bool = True,
        fail_set_after: int | None = None,
        raises: bool = False,
    ) -> None:
        self.mode = mode
        self.get_ok = get_ok
        self.fail_set_after = fail_set_after
        self.raises = raises
        self.calls: list[tuple[Any, ...]] = []

    def GetStdHandle(self, which: int) -> int:  # noqa: N802
        self.calls.append(("GetStdHandle", which))
        if self.raises:
            raise OSError("no kernel32 here")
        return 7

    def GetConsoleMode(self, handle: int, out: Any) -> int:  # noqa: N802
        self.calls.append(("GetConsoleMode", handle))
        if not self.get_ok:
            return 0
        out.contents.value = self.mode
        return 1

    def SetConsoleMode(self, handle: int, mode: int) -> int:  # noqa: N802
        self.calls.append(("SetConsoleMode", handle, mode))
        sets = sum(1 for call in self.calls if call[0] == "SetConsoleMode")
        if self.fail_set_after is not None and sets > self.fail_set_after:
            return 0
        self.mode = mode
        return 1


def _run_block(fake: _FakeKernel32, seen: list[int], how: BaseException | None) -> None:
    """The tool's run: it notes the console's mode and ends as ``how`` says (None: it returns)."""
    with quick_edit_off(kernel32=fake) as off:
        assert off is True
        seen.append(fake.mode)
        if how is not None:
            raise how


def test_quick_edit_is_cleared_and_put_back_whatever_ends_the_block() -> None:
    for how in (None, RuntimeError("the tool failed"), KeyboardInterrupt()):
        fake = _FakeKernel32()
        seen: list[int] = []
        if how is None:
            _run_block(fake, seen, how)
        else:
            with pytest.raises(type(how)):
                _run_block(fake, seen, how)
        # While the block runs: QuickEdit off, and the flag that Windows needs for the clear to hold.
        (inside,) = seen
        assert inside & ENABLE_QUICK_EDIT_MODE == 0, how
        assert inside & ENABLE_EXTENDED_FLAGS == ENABLE_EXTENDED_FLAGS, how
        # Every other bit of the mode is the console's own, untouched.
        assert inside | ENABLE_QUICK_EDIT_MODE == CONSOLE_MODE, how
        # After it: the mode the console had, whatever ended the block.
        assert fake.mode == CONSOLE_MODE, how
        assert fake.calls == [
            ("GetStdHandle", -10),
            ("GetConsoleMode", 7),
            ("SetConsoleMode", 7, inside),
            ("SetConsoleMode", 7, CONSOLE_MODE),
        ], how


def test_quick_edit_sets_extended_flags_when_the_console_lacked_them() -> None:
    fake = _FakeKernel32(mode=0x0007 | ENABLE_QUICK_EDIT_MODE)
    with quick_edit_off(kernel32=fake) as off:
        assert off is True
        assert fake.mode == 0x0007 | ENABLE_EXTENDED_FLAGS
    # Put back as it was, extended flags unset again.
    assert fake.mode == 0x0007 | ENABLE_QUICK_EDIT_MODE


def test_quick_edit_is_left_alone_when_the_mode_cannot_be_read(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # No console behind the input (a redirected stdin): nothing to clear, nothing to restore.
    fake = _FakeKernel32(get_ok=False)
    with (
        caplog.at_level("WARNING", logger="smc.launcher"),
        quick_edit_off(kernel32=fake) as off,
    ):
        assert off is False
    assert [call[0] for call in fake.calls] == ["GetStdHandle", "GetConsoleMode"]
    assert fake.mode == CONSOLE_MODE
    assert [r.levelname for r in records_of(caplog, "smc.launcher")] == ["WARNING"]


def test_quick_edit_is_left_as_it_is_when_the_clear_is_refused(
    caplog: pytest.LogCaptureFixture,
) -> None:
    fake = _FakeKernel32(fail_set_after=0)
    with (
        caplog.at_level("WARNING", logger="smc.launcher"),
        quick_edit_off(kernel32=fake) as off,
    ):
        assert off is False
    # One attempt, and no "restore" of a mode that was never changed.
    assert [call[0] for call in fake.calls].count("SetConsoleMode") == 1
    assert fake.mode == CONSOLE_MODE
    assert [r.levelname for r in records_of(caplog, "smc.launcher")] == ["WARNING"]


def test_a_restore_that_fails_is_a_warning_not_a_crash_of_the_command(
    caplog: pytest.LogCaptureFixture,
) -> None:
    fake = _FakeKernel32(fail_set_after=1)
    with (
        caplog.at_level("WARNING", logger="smc.launcher"),
        quick_edit_off(kernel32=fake) as off,
    ):
        assert off is True
    assert [r.levelname for r in records_of(caplog, "smc.launcher")] == ["WARNING"]


def test_a_kernel32_that_raises_is_not_a_crash(
    caplog: pytest.LogCaptureFixture,
) -> None:
    fake = _FakeKernel32(raises=True)
    with (
        caplog.at_level("WARNING", logger="smc.launcher"),
        quick_edit_off(kernel32=fake) as off,
    ):
        assert off is False
    assert [r.levelname for r in records_of(caplog, "smc.launcher")] == ["WARNING"]
    assert "OSError" in caplog.text


def test_quick_edit_off_is_false_off_windows(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    with caplog.at_level("DEBUG", logger="smc.launcher"), quick_edit_off() as off:
        assert off is False
    # Not a failure: there is nothing to say on a PC that has no such console.
    assert records_of(caplog, "smc.launcher") == []


@pytest.mark.skipif(sys.platform != "win32", reason="the real kernel32 is Windows'")
def test_quick_edit_off_without_a_console_does_not_raise() -> None:
    # A runner's stdin is not a console: the real call fails, and the command goes on.
    with quick_edit_off() as off:
        assert isinstance(off, bool)
