"""``scripts/windows/smc-tool.bat``: what a shortcut on the stand PC's desktop runs (m5 section 32 D10, #949).

The bytes are checked on every system (a batch file with LF-only line ends does not find its
labels: ``goto`` fails silently), and the file's rules are pinned as text so that nobody
"tidies" them. On Windows the file is run by ``cmd`` itself, with ``stdin`` closed: a window
that must stay says its sentence and then shows the prompt of ``pause``, and the exit code is
the command's. Nothing here can show what a double-click shows (Explorer, the console host, a
path with a space): that is the owner's walk at the PC (m5 section 32.7).
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BAT = ROOT / "scripts" / "windows" / "smc-tool.bat"
WINDOWS_ONLY = pytest.mark.skipif(
    sys.platform != "win32", reason="cmd.exe runs the batch file: Windows only"
)


def _lines() -> list[str]:
    return BAT.read_bytes().decode("ascii").split("\r\n")


def test_the_script_is_ascii_with_crlf_line_ends() -> None:
    raw = BAT.read_bytes()
    assert raw.isascii()
    # Every line ends with CRLF, and no carriage return or line feed is alone.
    assert raw.endswith(b"\r\n")
    assert raw.count(b"\n") == raw.count(b"\r\n")
    assert raw.count(b"\r") == raw.count(b"\r\n")
    # No tab, no byte-order mark, no character that a console reads another way.
    assert b"\t" not in raw
    assert not raw.startswith(b"\xef\xbb\xbf")


def test_gitattributes_keeps_bat_files_crlf() -> None:
    attributes = (ROOT / ".gitattributes").read_text(encoding="utf-8").splitlines()
    assert "*.bat text eol=crlf" in [line.strip() for line in attributes]


def test_the_rules_behind_the_script_hold() -> None:
    lines = _lines()
    text = "\n".join(lines)
    # Every `goto` has its label, and a label is where the script says it is.
    gotos = re.findall(r"goto :(\w+)", text)
    labels = {line[1:] for line in lines if re.fullmatch(r":\w+", line)}
    assert gotos
    assert set(gotos) <= labels
    # No `if ( ... )` block: a variable that can hold a `)` (a path under "Program Files (x86)")
    # ends the block early, so nothing here is expanded inside one.
    assert not any(line.rstrip().endswith("(") for line in lines)
    assert not any(line.strip() == ")" for line in lines)
    # `exit /b`, never a bare `exit`, which closes the window of a console it did not open.
    assert all(
        not re.match(r"\s*exit(?!\s+/b)\b", line, re.IGNORECASE) for line in lines
    )
    # The checkout's Python is where every shortcut looks (D10): the script's own folder, two
    # levels up, then the venv's. No other test reads this default: they all set SMC_PYTHON.
    pushd = next(line for line in lines if line.startswith("pushd "))
    assert pushd == 'pushd "%~dp0..\\.."'
    assert pushd.count("..") == len(BAT.relative_to(ROOT).parent.parts)
    assert 'set "PY=%CD%\\.venv\\Scripts\\python.exe"' in lines
    assert 'if defined SMC_PYTHON set "PY=%SMC_PYTHON%"' in lines
    # The code is read on the line after the command, outside any block.
    command = next(i for i, line in enumerate(lines) if "-m smc.cli tool" in line)
    assert lines[command + 1] == 'set "CODE=%ERRORLEVEL%"'
    # The window is held on every non-zero code, and only then.
    assert 'if "%CODE%"=="0" exit /b 0' in lines
    assert lines.count("pause") == 1
    # UTF-8 for the Python the script starts (the window's lines carry no non-ASCII, the page's do).
    assert 'set "PYTHONUTF8=1"' in lines
    # The first line printed comes before Python is started: the window is not blank for seconds.
    first_echo = next(
        i for i, line in enumerate(lines) if line.startswith("echo Starting")
    )
    assert first_echo < command


# --- on Windows, through cmd ------------------------------------------------------------------

PAUSE_PROMPT = "Press any key to continue"


def _run_bat(
    tmp_path: Path,
    *args: str,
    python: str | None = None,
    default_python: bool = False,
    bat: Path = BAT,
) -> tuple[int, str]:
    """Run the batch file as a shortcut does, stdin closed, its output in a file (FM-04).

    ``default_python`` leaves ``SMC_PYTHON`` out, so that the script looks where a desktop
    shortcut makes it look: the checkout's own venv.
    """
    env = {
        k: v for k, v in os.environ.items() if k not in ("SMC_STAND_FILE", "SMC_PYTHON")
    }
    if not default_python:
        env["SMC_PYTHON"] = python if python is not None else sys.executable
    log = tmp_path / "bat-output.txt"
    with log.open("wb") as out:
        child = subprocess.Popen(
            [str(bat), *args],
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=subprocess.STDOUT,
            env=env,
            cwd=tmp_path,
        )
        try:
            code = child.wait(timeout=180)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait(timeout=30)
            raise
    return code, log.read_bytes().decode("utf-8", errors="replace")


@WINDOWS_ONLY
def test_a_missing_stand_file_holds_the_window_with_its_sentence(
    tmp_path: Path,
) -> None:
    missing = tmp_path / "nowhere" / "stand.toml"
    code, output = _run_bat(tmp_path, "--file", str(missing))
    assert code == 2, output
    assert f"This PC has no stand file: {missing} does not exist." in output
    # The window stays: `pause` asked for a key, and the batch file ended with the command's code.
    assert PAUSE_PROMPT in output
    assert "Starting the operator's tool. This takes a few seconds." in output


@WINDOWS_ONLY
def test_a_missing_python_holds_the_window_and_says_where_it_looked(
    tmp_path: Path,
) -> None:
    nowhere = tmp_path / "no env" / "python.exe"
    code, output = _run_bat(tmp_path, python=str(nowhere))
    assert code == 1, output
    assert (
        "The operator's tool cannot start: there is no Python environment at" in output
    )
    assert str(nowhere) in output
    assert "docs\\hardware\\microscope-pc-setup.md" in output
    assert PAUSE_PROMPT in output
    # Python was never started.
    assert "is starting" not in output


@WINDOWS_ONLY
def test_without_smc_python_the_script_looks_in_its_checkouts_venv(
    tmp_path: Path,
) -> None:
    # What every desktop shortcut does: no variable, the checkout's own `.venv`. A copy of the
    # script in a checkout-shaped tree with no venv, under a folder with a space (a desktop
    # shortcut's usual path: "Program Files", a user's "My Documents"), says where it looked,
    # and that place is the copy's own root. No parenthesis in the name: `cmd /c` reads a quoted
    # command with one by another rule, which is the harness's concern, not the script's.
    checkout = tmp_path / "smc checkout"
    script = checkout / "scripts" / "windows" / "smc-tool.bat"
    script.parent.mkdir(parents=True)
    script.write_bytes(BAT.read_bytes())
    code, output = _run_bat(tmp_path, default_python=True, bat=script)
    assert code == 1, output
    where = checkout / ".venv" / "Scripts" / "python.exe"
    # Windows paths are not case-sensitive, and `%CD%` may spell the drive differently.
    assert str(where).lower() in output.lower(), output
    assert (
        "The operator's tool cannot start: there is no Python environment at" in output
    )
    assert PAUSE_PROMPT in output
