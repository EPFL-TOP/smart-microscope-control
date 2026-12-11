"""The launcher of the operator's tool (m5 section 32, #949): the stand file, the probe, the waits, the page opener, QuickEdit.

No Panel and no stand: ``smc.launcher`` is stdlib and pydantic, so that ``smc`` still starts without
the ui extra and a PC's double-click can say what is wrong before anything heavy is imported.
The probe is tested against real listeners on a free port (a program that answers, one that does
not, one that closes), never against a stub of ``http.client``: what it must tell apart is what a
port can really do.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from smc import launcher
from smc.launcher import (
    DEFAULT_PORT,
    StandFile,
    StandFileError,
    read_stand_file,
    stand_file_path,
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
