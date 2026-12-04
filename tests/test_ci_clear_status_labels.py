"""scripts/ci/clear_status_labels.py and its workflow: a closed issue keeps no `status:` label (#690).

At three Points in a row `/point` removed `status: in-review` by hand from the issues that a
merge had closed, five, six and seven at a time. The script runs in the workflow of the same
name when an issue is closed; these tests replace the one function that starts ``gh`` (no
real ``gh``, no real issue) and read the workflow's text for what a run needs to do its job.
"""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "clear-status-labels.yml"
REPO = "EPFL-TOP/smart-microscope-control"


@pytest.fixture
def mod(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "clear_status_labels", ROOT / "scripts" / "ci" / "clear_status_labels.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    monkeypatch.setenv("GITHUB_REPOSITORY", REPO)
    return module


class FakeGh:
    """A ``gh`` that holds an issue's labels and answers the two calls the script makes."""

    def __init__(
        self,
        labels: list[str],
        read: tuple[int, str] | None = None,
        delete: dict[str, tuple[int, str]] | None = None,
    ) -> None:
        self.labels = list(labels)
        self.read = read
        self.delete = delete or {}
        self.calls: list[list[str]] = []

    def run(self, cmd: list[str], **kwargs: Any) -> Any:
        self.calls.append(cmd)
        assert cmd[0] == "gh"
        # A `gh` child never shares the console (FM-22) and reads UTF-8 (FM-21), and its
        # undecodable bytes do not end the run (errors="replace").
        assert kwargs["capture_output"] is True
        assert kwargs["encoding"] == "utf-8"
        assert kwargs["errors"] == "replace"
        assert kwargs["stdin"] is subprocess.DEVNULL
        assert kwargs["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0)
        if "-X" not in cmd:
            code, err = self.read or (0, "")
            # The names, one per line, only for the jq that asks for them: any other
            # expression prints something else, and the script would find no label (a green
            # run that removes nothing, the defect the workflow exists to end).
            asked = cmd[cmd.index("--jq") + 1] if "--jq" in cmd else None
            names = (
                self.labels
                if asked == ".[].name"
                else [str(7000 + i) for i in range(3)]
            )
            return SimpleNamespace(
                returncode=code,
                stdout="".join(f"{n}\n" for n in names),
                stderr=err,
            )
        if cmd[1:4] != ["api", "-X", "DELETE"]:
            # Any other verb is refused by GitHub: the label stays.
            text = "gh: Method Not Allowed (HTTP 405)"
            return SimpleNamespace(returncode=1, stdout="", stderr=text)
        path = cmd[-1]
        code, err = self.delete.get(path, (0, ""))
        return SimpleNamespace(returncode=code, stdout="", stderr=err)

    @property
    def deleted(self) -> list[str]:
        return [c[-1] for c in self.calls if "-X" in c]


def _run(mod: ModuleType, fake: FakeGh, monkeypatch: pytest.MonkeyPatch) -> int:
    monkeypatch.setattr(mod, "_run", fake.run)
    return int(mod.main(["12"]))


def test_every_status_label_of_a_closed_issue_is_removed_and_no_other(
    mod: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake = FakeGh(
        [
            "type: chore",
            "status: in-review",
            "track: analysis",
            "status: needs-hardware",
            "priority: p2",
            "ci: full",
            "statuses: not a status label",
        ]
    )
    assert _run(mod, fake, monkeypatch) == 0
    base = f"repos/{REPO}/issues/12/labels/"
    assert fake.deleted == [
        base + "status%3A%20in-review",
        base + "status%3A%20needs-hardware",
    ]
    out = capsys.readouterr().out
    assert "removed status: in-review from #12" in out
    assert "removed status: needs-hardware from #12" in out


def test_an_issue_with_no_status_label_is_left_alone(
    mod: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake = FakeGh(["type: chore", "area: ci"])
    assert _run(mod, fake, monkeypatch) == 0
    assert fake.deleted == []
    assert "no status label on #12" in capsys.readouterr().out


def test_a_label_name_is_quoted_in_the_api_path(
    mod: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    # `status: in-review` holds a space and a colon, which a path must not carry as they are;
    # a slash in a name would end the path early, so nothing is left unquoted (safe="").
    fake = FakeGh(["status: a/b c"])
    assert _run(mod, fake, monkeypatch) == 0
    assert fake.deleted == [f"repos/{REPO}/issues/12/labels/status%3A%20a%2Fb%20c"]


def test_the_labels_are_read_from_the_issue_not_from_a_payload(
    mod: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A label added after the event was sent is read as it is now.
    fake = FakeGh(["status: ready"])
    _run(mod, fake, monkeypatch)
    assert fake.calls[0][:3] == ["gh", "api", f"repos/{REPO}/issues/12/labels"]
    assert "--paginate" in fake.calls[0]


def test_a_label_that_is_already_gone_is_no_failure(
    mod: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # Someone removed it between the read and the delete: the issue is as wanted.
    gone = f"repos/{REPO}/issues/12/labels/status%3A%20in-review"
    fake = FakeGh(
        ["status: in-review", "status: ready"],
        delete={gone: (1, "gh: Label does not exist (HTTP 404)")},
    )
    assert _run(mod, fake, monkeypatch) == 0
    assert len(fake.deleted) == 2
    assert "already gone: status: in-review" in capsys.readouterr().out


def test_a_failed_delete_ends_non_zero_after_the_other_labels_were_tried(
    mod: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    first = f"repos/{REPO}/issues/12/labels/status%3A%20in-review"
    fake = FakeGh(
        ["status: in-review", "status: ready"],
        delete={first: (1, "gh: Resource not accessible by integration (HTTP 403)")},
    )
    assert _run(mod, fake, monkeypatch) == 1
    assert len(fake.deleted) == 2  # the second label is still removed
    err = capsys.readouterr().err
    assert "status: in-review" in err
    assert "HTTP 403" in err


def test_a_failed_read_ends_non_zero_and_names_the_issue(
    mod: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake = FakeGh([], read=(1, "gh: Bad Gateway (HTTP 502)"))
    assert _run(mod, fake, monkeypatch) == 1
    assert fake.deleted == []
    err = capsys.readouterr().err
    assert "#12" in err
    assert "HTTP 502" in err


def test_a_missing_gh_ends_non_zero_with_a_message(
    mod: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def no_gh(cmd: list[str], **kwargs: Any) -> Any:
        raise FileNotFoundError("gh")

    monkeypatch.setattr(mod, "_run", no_gh)
    assert mod.main(["12"]) == 1
    assert "gh is not installed" in capsys.readouterr().err


def test_no_repository_in_the_environment_ends_with_a_message(
    mod: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("GITHUB_REPOSITORY")
    with pytest.raises(SystemExit) as stop:
        mod.main(["12"])
    assert "GITHUB_REPOSITORY" in str(stop.value)


@pytest.mark.parametrize("argv", [[], ["twelve"], ["12", "13"], ["-1"]])
def test_the_issue_is_one_positive_number(mod: ModuleType, argv: list[str]) -> None:
    with pytest.raises(SystemExit) as stop:
        mod.main(argv)
    assert stop.value.code == 2


def test_every_status_label_of_the_label_file_is_one_the_script_removes(
    mod: ModuleType,
) -> None:
    # A status label named otherwise (`state: x`, `Status: x`) would stay on closed issues.
    labels = json.loads(
        (ROOT / "scripts" / "github" / "labels.json").read_text(encoding="utf-8")
    )
    names = {label["name"] for label in labels}
    statuses = {n for n in names if n.lower().startswith(("status", "state"))}
    assert statuses
    assert set(mod.status_labels(sorted(names))) == statuses
    assert "status: in-review" in statuses


def test_the_workflow_runs_on_a_closed_issue_with_write_access_to_issues() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    # only when an issue is closed (a reopened issue gets its label from the next /plan)
    assert re.search(r"^on:\n  issues:\n    types: \[closed\]\n", text, re.MULTILINE)
    # write access to issues and read-only everything else, for the job's own token
    assert re.search(
        r"^permissions:\n  contents: read\n  issues: write\n", text, re.MULTILINE
    )
    assert "GH_TOKEN: ${{ github.token }}" in text
    # the issue number comes from the event and reaches the script as one quoted argument
    assert "ISSUE: ${{ github.event.issue.number }}" in text
    assert 'python3 scripts/ci/clear_status_labels.py "$ISSUE"' in text
    # a number from the event is never pasted into the shell line itself
    assert "run: python3 scripts/ci/clear_status_labels.py ${{" not in text
    assert "uses: actions/checkout@" in text
