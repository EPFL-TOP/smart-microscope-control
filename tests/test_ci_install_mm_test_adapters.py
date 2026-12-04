"""scripts/ci/install_mm_test_adapters.py: the download survives a GitHub hiccup (#690).

The Windows job of #665's CI went red on one ``HTTP 503`` of ``gh api .../releases``, and a
red job stops the merges. The script asks ``gh`` for two things (the releases, then the
zip), so these tests replace the one function that starts a process and the one that sleeps:
no real ``gh``, no real wait (FM-44). What ``gh`` prints is measured: a 404 is
``gh: Not Found (HTTP 404)`` on stderr, a missing release ``release not found``.
"""

from __future__ import annotations

import importlib.util
import json
import sys
import zipfile
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]

DIV = "73"
TAG = "73.20250601"
OLDER_TAG = "73.20241201"
OTHER_DIV_TAG = "72.20250901"
RELEASES = json.dumps(
    [{"tag_name": t} for t in (OLDER_TAG, OTHER_DIV_TAG, TAG)],
)
ZIP_NAME = "mm-test-adapters-test-plat.zip"


@pytest.fixture
def mod(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "install_mm_test_adapters",
        ROOT / "scripts" / "ci" / "install_mm_test_adapters.py",
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "device_interface_version", lambda: DIV)
    monkeypatch.setattr(module, "platform_string", lambda: "test-plat")
    # The macOS-only `xattr` is a real process: this test host is whichever it is.
    monkeypatch.setattr(module.platform, "system", lambda: "Linux")
    return module


class FakeGh:
    """A runner that answers ``gh`` from a script: one answer per call, in order.

    An answer is ``(returncode, stdout, stderr)``, or an exception to raise. A call that
    downloads writes the zip where ``--dir`` says, as ``gh release download`` does.
    """

    def __init__(self, *answers: Any) -> None:
        self.answers = list(answers)
        self.calls: list[list[str]] = []
        self.sleeps: list[float] = []

    def run(self, cmd: list[str], **kwargs: Any) -> Any:
        self.calls.append(cmd)
        assert cmd[0] == "gh"
        # A `gh` child never shares the console (FM-22) and reads UTF-8 (FM-21).
        assert kwargs["capture_output"] is True
        assert kwargs["encoding"] == "utf-8"
        assert self.answers, f"an unexpected call: {cmd}"
        answer = self.answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        code, out, err = answer
        if code == 0 and cmd[1:3] == ["release", "download"]:
            target = Path(cmd[cmd.index("--dir") + 1]) / cmd[cmd.index("--pattern") + 1]
            with zipfile.ZipFile(target, "w") as zf:
                zf.writestr("mmgr_dal_DemoCamera.txt", "adapter")
        return SimpleNamespace(returncode=code, stdout=out, stderr=err)

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)


def _install(mod: ModuleType, fake: FakeGh, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mod, "_run", fake.run)
    monkeypatch.setattr(mod, "_sleep", fake.sleep)


OK_RELEASES = (0, RELEASES, "")
OK_DOWNLOAD = (0, "", "")
E503 = (1, "", "gh: Service Unavailable (HTTP 503)")


def test_a_503_on_the_first_call_is_retried_and_the_install_goes_on(
    mod: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake = FakeGh(E503, OK_RELEASES, OK_DOWNLOAD)
    _install(mod, fake, monkeypatch)
    assert mod.main(["--dest", str(tmp_path)]) == 0
    # the newest tag of this device interface, from the retried listing
    assert (tmp_path / f"Micro-Manager-{TAG}" / "mmgr_dal_DemoCamera.txt").is_file()
    assert [c[1] for c in fake.calls] == ["api", "api", "release"]
    assert fake.calls[0] == fake.calls[1]
    assert fake.sleeps == [5]
    assert f"installed {TAG}" in capsys.readouterr().out


def test_a_503_on_the_download_is_retried_too(
    mod: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake = FakeGh(OK_RELEASES, E503, OK_DOWNLOAD)
    _install(mod, fake, monkeypatch)
    assert mod.main(["--dest", str(tmp_path)]) == 0
    assert [c[1] for c in fake.calls] == ["api", "release", "release"]
    assert (tmp_path / f"Micro-Manager-{TAG}" / "mmgr_dal_DemoCamera.txt").is_file()


def test_a_404_is_not_retried_and_ends_with_the_error(
    mod: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake = FakeGh((1, '{"message":"Not Found"}', "gh: Not Found (HTTP 404)"))
    _install(mod, fake, monkeypatch)
    with pytest.raises(SystemExit) as stop:
        mod.main(["--dest", str(tmp_path)])
    assert "gh: Not Found (HTTP 404)" in str(stop.value)
    assert len(fake.calls) == 1
    assert fake.sleeps == []


@pytest.mark.parametrize(
    "stderr",
    [
        "release not found",
        "gh: Not Found (HTTP 404)",
        "HTTP 403: API rate limit exceeded for user ID 1. (https://api.github.com/x)",
        "gh: Bad credentials (HTTP 401)",
        "To get started with GitHub CLI, please run:  gh auth login",
    ],
)
def test_nothing_that_asking_again_would_not_change_is_retried(
    mod: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, stderr: str
) -> None:
    fake = FakeGh((1, "", stderr))
    _install(mod, fake, monkeypatch)
    with pytest.raises(SystemExit) as stop:
        mod.main(["--dest", str(tmp_path)])
    assert stderr in str(stop.value)
    assert len(fake.calls) == 1
    assert fake.sleeps == []


def test_after_the_third_5xx_the_exit_is_non_zero_and_the_message_holds_the_last_error(
    mod: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake = FakeGh(
        (1, "", "gh: Bad Gateway (HTTP 502)"),
        (1, "", "gh: Service Unavailable (HTTP 503)"),
        (1, "", "gh: Gateway Timeout (HTTP 504)"),
    )
    _install(mod, fake, monkeypatch)
    with pytest.raises(SystemExit) as stop:
        mod.main(["--dest", str(tmp_path)])
    message = str(stop.value)
    # a string in SystemExit is printed to stderr and the exit status is 1
    assert isinstance(stop.value.code, str)
    assert "HTTP 504" in message
    assert "HTTP 502" not in message
    assert "3 tries" in message
    assert len(fake.calls) == 3
    assert not (tmp_path / f"Micro-Manager-{TAG}").exists()


def test_the_pauses_are_taken_between_the_tries_and_not_after_the_last(
    mod: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeGh(E503, E503, E503)
    _install(mod, fake, monkeypatch)
    with pytest.raises(SystemExit):
        mod.gh("api", "repos/x/releases")
    assert fake.sleeps == [5, 15]


@pytest.mark.parametrize(
    "stderr",
    [
        "Get https://api.github.com/x: dial tcp: i/o timeout",
        "read tcp 10.0.0.2:5555->140.82.0.5:443: read: connection reset by peer",
        "Post https://api.github.com/graphql: net/http: TLS handshake timeout",
        "unexpected EOF",
        "wsarecv: An existing connection was forcibly closed by the remote host.",
        "HTTP 504: 504 Gateway Timeout (https://api.github.com/repos/x/releases)",
    ],
)
def test_a_network_error_is_retried_like_a_5xx(
    mod: ModuleType, monkeypatch: pytest.MonkeyPatch, stderr: str
) -> None:
    fake = FakeGh((1, "", stderr), (0, "answer", ""))
    _install(mod, fake, monkeypatch)
    assert mod.gh("api", "repos/x/releases") == "answer"
    assert fake.sleeps == [5]


def test_a_retry_is_said_on_stderr_with_its_pause(
    mod: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake = FakeGh(E503, E503, (0, "answer", ""))
    _install(mod, fake, monkeypatch)
    mod.gh("api", "repos/x/releases")
    err = capsys.readouterr().err.splitlines()
    assert err == [
        "gh api repos/x/releases failed (HTTP 503): try 2 of 3 in 5 s",
        "gh api repos/x/releases failed (HTTP 503): try 3 of 3 in 15 s",
    ]


def test_a_missing_gh_ends_with_a_message_and_no_retry(
    mod: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeGh(FileNotFoundError("gh"))
    _install(mod, fake, monkeypatch)
    with pytest.raises(SystemExit) as stop:
        mod.gh("api", "repos/x/releases")
    assert "gh is not installed" in str(stop.value)
    assert fake.sleeps == []


def test_a_good_first_answer_says_nothing_and_waits_for_nothing(
    mod: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake = FakeGh((0, "answer", ""))
    _install(mod, fake, monkeypatch)
    assert mod.gh("api", "repos/x/releases") == "answer"
    assert fake.sleeps == []
    seen = capsys.readouterr()
    assert (seen.out, seen.err) == ("", "")
