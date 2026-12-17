"""scripts/dev/next_fm_id.py: the next checklist id, across branches."""

import importlib.util
import json
import re
import shutil
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "dev" / "next_fm_id.py"


@pytest.fixture(scope="module")
def fm():
    spec = importlib.util.spec_from_file_location("next_fm_id_script", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_the_highest_id_on_any_branch_wins(fm) -> None:
    main = "- **FM-12 A** text\n- **FM-85 B** text"
    other_branch = "+- **FM-86 C** text, see FM-9"
    assert fm.next_id([main, other_branch]) == "FM-87"


def test_ids_are_compared_as_numbers_not_text(fm) -> None:
    assert fm.next_id(["- **FM-9 A**", "- **FM-10 B**"]) == "FM-11"


def test_a_mention_of_an_id_does_not_reserve_it(fm) -> None:
    # A Report that names the id it will take, or a line that says "see FM-9",
    # moved the next id for another branch (#196, #330).
    main = "- **FM-12 A** text"
    report = "+this PR adds FM-13 and refers to FM-40 in its text"
    assert fm.next_id([main, report]) == "FM-13"


def test_no_entry_starts_at_one(fm) -> None:
    assert fm.next_id([]) == "FM-01"
    assert fm.next_id(["no ids here, PFM-3x"]) == "FM-01"


def test_a_definition_id_that_appears_twice_is_reported(fm) -> None:
    # #685 and #688 each took the next free id from its own branch and both merged:
    # FM-276 and FM-277 were defined twice (#714). A mention is no definition.
    text = (
        "- **FM-275 A** text\n"
        "- **FM-276 B** text\n"
        "- **FM-277 C** text, see FM-278\n"
        "- **FM-276 D** text\n"
        "- **FM-277 E** text\n"
        "- **FM-277 F** text\n"
    )
    assert fm.duplicate_ids(text) == [276, 277]


def test_the_repeated_ids_come_back_in_numeric_order(fm) -> None:
    # A set of small ints iterates out of order ({7, 8} gives [8, 7]), so a list built
    # from one without `sorted` is caught only by ids chosen for it.
    text = "- **FM-8 A**\n- **FM-7 B**\n- **FM-8 C**\n- **FM-7 D**\n"
    assert fm.duplicate_ids(text) == [7, 8]


def test_a_mention_of_an_id_is_not_a_second_definition(fm) -> None:
    text = "- **FM-9 A** text, see FM-10\n- **FM-10 B** text, after FM-9 and FM-9\n"
    assert fm.duplicate_ids(text) == []


def test_a_checklist_without_a_repeated_id_reports_none(fm) -> None:
    # Ids are not in order in the file (one section per topic) and some are never used.
    text = "- **FM-254 A**\n- **FM-20 B**\n- **FM-302 C**\n- **FM-286 D**\n"
    assert fm.duplicate_ids(text) == []
    assert fm.duplicate_ids("") == []


def test_an_id_is_compared_whole_not_by_its_leading_digits(fm) -> None:
    text = "- **FM-27 A**\n- **FM-277 B**\n- **FM-2 C**\n- **FM-277 D**\n"
    assert fm.duplicate_ids(text) == [277]
    assert fm.duplicate_ids("- **FM-27 A**\n- **FM-277 B**\n- **FM-2 C**\n") == []


def test_no_failure_mode_id_is_defined_twice_in_the_checklist(fm) -> None:
    # Each PR takes the next free id from its own branch, and two that merge in a row
    # can take the same one without a textual conflict (#714): the second to merge turns
    # `main` red here instead of leaving two entries under one id.
    on_disk = (ROOT / "docs" / "design" / "failure-modes.md").read_text(
        encoding="utf-8"
    )
    assert fm.duplicate_ids(on_disk) == []
    # The check is vacuous if the entries' shape stops matching its pattern (a `*`
    # bullet, two spaces): every bullet that opens with a bold FM id is seen by it.
    bullets = re.findall(r"^\s*[-*+]\s+\*\*FM-\d+", on_disk, re.MULTILINE)
    assert len(bullets) == len(fm._ID.findall(on_disk)) > 0


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_the_script_prints_an_id_beyond_the_checklist_on_disk(tmp_path) -> None:
    # The script, run as a command, in a repository that holds the real checklist on its
    # `main`: `--local`, so that a test of the default suite never reaches GitHub. Not the
    # checkout the suite runs in: on a branch that defines the highest id itself, the answer
    # is that id, by design (#1055), and "beyond the checklist" would be false there.
    repo = tmp_path / "repo"
    (repo / "scripts" / "dev").mkdir(parents=True)
    (repo / "docs" / "design").mkdir(parents=True)
    shutil.copy(SCRIPT, repo / "scripts" / "dev" / SCRIPT.name)
    checklist = ROOT / "docs" / "design" / "failure-modes.md"
    shutil.copy(checklist, repo / "docs" / "design" / checklist.name)
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "the checklist")
    out = subprocess.run(
        [sys.executable, str(repo / "scripts" / "dev" / SCRIPT.name), "--local"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    ).stdout.strip()
    on_disk = checklist.read_text(encoding="utf-8")
    highest = max(int(n) for n in re.findall(r"\bFM-(\d+)\b", on_disk))
    assert out.startswith("FM-")
    assert int(out[3:]) > highest


# --- The open pull requests (#891): the next id counts them, and a collision is red
# before the merge. `FakeGh` stands for `gh`: it answers the calls the script makes and
# raises for any other, so a call that cannot work (a wrong endpoint, FM-258) fails the
# test instead of being answered.

CHECKLIST = "docs/design/failure-modes.md"
RAW_MAIN = ["api", "-H", "Accept: application/vnd.github.raw"]


def entry(n: int, tail: str = "") -> str:
    return f"- **FM-{n} Title of {n}.** What happens.{tail}"


def patch_of(adds: Sequence[str] = (), edits: Sequence[int] = ()) -> str:
    """A GitHub-shaped patch of the checklist: new entries, and old ones edited."""
    lines = ["@@ -10,3 +10,4 @@", " an unchanged line"]
    for n in edits:
        lines += ["-" + entry(n), "+" + entry(n, " More, after a later finding.")]
    lines += ["+" + a for a in adds]
    return "\n".join(lines) + "\n"


class FakeGh:
    """``gh`` for the script: ``prs`` maps a number to its head, its files and its runs."""

    def __init__(
        self, main: str | None, prs: dict | None = None, runs: dict | None = None
    ):
        self.main = main
        self.prs = prs or {}
        self.runs = runs or {}
        self.calls: list[list[str]] = []
        # Older gh prints the pages of an array one after the other (`][`), a page of
        # one item here; gh 2.105 joins them.
        self.joined = True

    def _paged(self, items: list) -> str:
        if self.joined:
            return json.dumps(items)
        return "".join(json.dumps([item]) for item in items)

    def __call__(self, args):
        args = list(args)
        self.calls.append(args)
        if (
            args[:3] == RAW_MAIN
            and args[3] == f"repos/{{owner}}/{{repo}}/contents/{CHECKLIST}"
        ):
            if self.main is None:
                raise self.error("HTTP 502")
            return self.main
        if args[:2] == ["api", "--paginate"]:
            path = args[2]
            if path == "repos/{owner}/{repo}/pulls?state=open&base=main&per_page=100":
                return self._paged(
                    [
                        {"number": n, "head": {"sha": p["sha"], "ref": p["ref"]}}
                        for n, p in self.prs.items()
                    ]
                )
            for n, p in self.prs.items():
                if path == f"repos/{{owner}}/{{repo}}/pulls/{n}/files?per_page=100":
                    if p.get("error"):
                        raise self.error(p["error"])
                    return self._paged(p["files"])
        if args[:3] == ["run", "list", "--workflow"]:
            ref = args[args.index("--branch") + 1]
            assert args[3] == "fm-ids.yml"
            # `gh` returns the fields it was asked for, and nothing else: a script that
            # forgets `headSha` gets runs it cannot match (FM-258).
            fields = args[args.index("--json") + 1].split(",")
            # The latest run on a branch of the event the workflow listens to.
            assert args[args.index("--event") + 1] == "pull_request"
            return json.dumps(
                [{k: r[k] for k in fields} for r in self.runs.get(ref, [])]
            )
        if args[:2] == ["run", "rerun"]:
            return ""
        raise AssertionError(f"a call that the script should never make: {args}")

    @staticmethod
    def error(text: str) -> Exception:
        # The script's own `GhError`, from the module the `fm` fixture loaded.
        return sys.modules["next_fm_id_script"].GhError(text)

    def reruns(self) -> list[str]:
        return [c[2] for c in self.calls if c[:2] == ["run", "rerun"]]


def touching(patch: str | None) -> list[dict]:
    """The `files` of a pull request: an unrelated file, and the checklist if ``patch``."""
    files = [{"filename": "src/smc/other.py", "patch": "@@ -1 +1 @@\n-a\n+b\n"}]
    if patch is not None:
        files.append({"filename": CHECKLIST, "patch": patch})
    return files


def pr(number: int, patch: str | None, **extra) -> dict:
    return {
        "sha": f"sha{number}",
        "ref": f"feat/{number}-x",
        "files": touching(patch),
        **extra,
    }


@pytest.fixture(autouse=True)
def _plain_output(monkeypatch) -> None:
    # `::error::` is for a run under GitHub Actions; these tests read the plain form
    # unless they set it.
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)


@pytest.fixture(scope="module")
def real_current_branch(fm):
    """The script's own ``current_branch``, for the tests that read a repository's branch.

    Module-scoped, so that it is read before any test's patch: a function-scoped fixture
    of an earlier test is undone by the time it is first asked for.
    """
    return fm.current_branch


@pytest.fixture(autouse=True)
def _no_branch(fm, monkeypatch, real_current_branch) -> None:
    # The branch the tests run on is not the branch of any pull request they make up.
    monkeypatch.setattr(fm, "current_branch", lambda: "")


def fake_local(fm, history=(), disk=""):
    """``local_texts`` for the tests: what this repository holds, apart."""
    return lambda: fm.Local("\n".join(history), disk)


def test_an_entry_edited_in_a_patch_is_not_a_new_definition(fm) -> None:
    # The shape of #874's patch: FM-188 edited (removed and added), FM-314 new.
    patch = patch_of(adds=[entry(314)], edits=[188])
    assert [int(n) for n in fm._ID.findall(patch)] == [188, 314]
    assert fm.new_definitions(patch) == [314]
    assert fm.new_definitions(patch_of(edits=[188, 27])) == []


def test_an_id_a_patch_adds_twice_is_listed_twice(fm) -> None:
    # One removal cancels one addition, no more: an entry copied under the same id is
    # a collision with itself.
    assert fm.new_definitions(patch_of(adds=[entry(9), entry(9)])) == [9, 9]
    # An old entry edited (one removal, one addition) and copied (a second addition):
    # the copy is the new definition.
    edited_and_copied = patch_of(adds=[entry(7)], edits=[7])
    assert fm.new_definitions(edited_and_copied) == [7]


def test_collisions_name_who_else_has_the_id(fm) -> None:
    found = fm.collisions([314, 315, 316], {314, 200}, {872: [315], 900: [999]})
    assert found == {314: ["main"], 315: ["open PR #872"]}
    assert fm.collisions([5, 5], set(), {}) == {5: ["this PR, twice"]}
    assert fm.collisions([], {1}, {2: [1]}) == {}


def test_paged_json_is_read_whether_gh_joins_the_pages_or_not(fm) -> None:
    assert fm._pages('[{"a": 1}, {"a": 2}]') == [{"a": 1}, {"a": 2}]
    assert fm._pages('[{"a": 1}]\n[{"a": 2}][{"a": 3}]') == [
        {"a": 1},
        {"a": 2},
        {"a": 3},
    ]
    assert fm._pages('{"a": 1}') == [{"a": 1}]
    assert fm._pages("") == []
    with pytest.raises(fm.GhError):
        fm._pages("hint: gh event listen")


def test_a_branch_that_took_an_id_main_defines_since_is_red(fm, capsys) -> None:
    # #874 and #872: each took FM-314 from its own branch; the first merged, and the
    # second's checks were green from before.
    main = entry(313) + "\n" + entry(314, " Merged from the other PR.") + "\n"
    gh = FakeGh(main, {872: pr(872, patch_of(adds=[entry(314)]))})
    assert fm.main(["--check", "872"], gh=gh) == 1
    out = capsys.readouterr().out
    assert "FM-314" in out
    assert "also by main" in out
    assert "next_fm_id.py" in out


def test_an_error_line_is_an_annotation_under_github_actions(
    fm, capsys, monkeypatch
) -> None:
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    gh = FakeGh(entry(314), {872: pr(872, patch_of(adds=[entry(314)]))})
    assert fm.main(["--check", "872"], gh=gh) == 1
    assert capsys.readouterr().out.startswith("::error::FM-314 is defined by this PR")


def test_a_free_id_is_green(fm, capsys) -> None:
    gh = FakeGh(entry(314), {872: pr(872, patch_of(adds=[entry(315)]))})
    assert fm.main(["--check", "872"], gh=gh) == 0
    assert "ok (#872 defines FM-315" in capsys.readouterr().out


def test_a_pr_that_edits_an_entry_is_green_without_asking_main(fm) -> None:
    gh = FakeGh(None, {5: pr(5, patch_of(edits=[188]))})  # main unreadable: never asked
    assert fm.main(["--check", "5"], gh=gh) == 0


def test_a_pr_that_does_not_touch_the_checklist_is_green_without_asking_main(
    fm,
) -> None:
    gh = FakeGh(None, {5: pr(5, None)})
    assert fm.main(["--check", "5"], gh=gh) == 0
    assert not any(c[:3] == RAW_MAIN for c in gh.calls)


def test_a_check_that_could_not_read_main_is_exit_2_not_a_collision(fm, capsys) -> None:
    gh = FakeGh(None, {5: pr(5, patch_of(adds=[entry(315)]))})
    assert fm.main(["--check", "5"], gh=gh) == 2
    out = capsys.readouterr().out
    assert "decided nothing" in out
    assert "re-run" in out


def test_a_patch_github_did_not_send_is_exit_2_not_green(fm) -> None:
    # A very large diff has no `patch`: "no new entry" would be a pass the check never earned.
    gh = FakeGh(entry(1), {5: pr(5, None)})
    gh.prs[5]["files"].append({"filename": CHECKLIST})
    assert fm.main(["--check", "5"], gh=gh) == 2


def test_the_pr_itself_not_being_listed_is_exit_2(fm) -> None:
    class NoSuchPr(FakeGh):
        def __call__(self, args):
            if "pulls/9/files" in args[-1]:
                raise self.error("HTTP 404")
            return super().__call__(args)

    assert fm.main(["--check", "9"], gh=NoSuchPr(entry(1))) == 2


def test_an_unreadable_other_pr_is_a_warning_and_the_check_goes_on(fm, capsys) -> None:
    gh = FakeGh(
        entry(314),
        {
            5: pr(5, patch_of(adds=[entry(320)])),
            6: pr(6, None, error="HTTP 500"),
            7: pr(7, patch_of(adds=[entry(320)])),
        },
    )
    assert fm.main(["--check", "5"], gh=gh) == 1  # PR 7 was read after PR 6 failed
    out = capsys.readouterr().out
    assert "open PR #7" in out
    assert "warning: " in out
    assert "#6: HTTP 500" in out


def test_a_pr_that_has_to_be_skipped_is_never_compared_with_itself(fm) -> None:
    gh = FakeGh(entry(1), {5: pr(5, patch_of(adds=[entry(315)]))})
    assert fm.main(["--check", "5"], gh=gh) == 0


def test_the_next_id_counts_main_and_the_open_prs(fm, monkeypatch, capsys) -> None:
    monkeypatch.setattr(
        fm, "local_texts", fake_local(fm, history=["- **FM-313 A**\n", entry(314)])
    )
    main = entry(314) + "\n"
    with_pr = FakeGh(main, {7: pr(7, patch_of(adds=[entry(316)]))})
    assert fm.main([], gh=with_pr) == 0
    assert capsys.readouterr().out.strip() == "FM-317"
    without_pr = FakeGh(main, {})
    assert fm.main([], gh=without_pr) == 0
    assert capsys.readouterr().out.strip() == "FM-315"
    main_ahead = FakeGh(entry(330) + "\n", {})
    assert fm.main([], gh=main_ahead) == 0
    assert capsys.readouterr().out.strip() == "FM-331"


def test_no_network_gives_the_local_answer_and_says_so(fm, monkeypatch, capsys) -> None:
    monkeypatch.setattr(fm, "local_texts", fake_local(fm, history=[entry(314)]))
    assert fm.main([], gh=FakeGh(None, {})) == 0
    captured = capsys.readouterr()
    assert captured.out.strip() == "FM-315"
    assert "GitHub could not be read" in captured.err
    assert "local answer only" in captured.err


def test_gh_that_is_not_installed_is_the_same_note(fm, monkeypatch, capsys) -> None:
    monkeypatch.setattr(fm, "local_texts", fake_local(fm, history=[entry(314)]))
    monkeypatch.setattr(fm.subprocess, "run", _no_gh)
    assert fm.main([]) == 0
    captured = capsys.readouterr()
    assert captured.out.strip() == "FM-315"
    assert "GitHub could not be read" in captured.err


def _no_gh(*args, **kwargs):
    raise FileNotFoundError(2, "No such file or directory: 'gh'")


def test_an_open_pr_that_cannot_be_read_is_named_and_the_rest_counted(
    fm, monkeypatch, capsys
) -> None:
    monkeypatch.setattr(fm, "local_texts", fake_local(fm, history=[entry(314)]))
    gh = FakeGh(
        entry(314),
        {6: pr(6, None, error="HTTP 500"), 7: pr(7, patch_of(adds=[entry(320)]))},
    )
    assert fm.main([], gh=gh) == 0
    captured = capsys.readouterr()
    assert captured.out.strip() == "FM-321"
    assert "without #6" in captured.err


def test_local_asks_gh_nothing(fm, monkeypatch, capsys) -> None:
    monkeypatch.setattr(fm, "local_texts", fake_local(fm, history=[entry(314)]))

    def boom(args):
        raise AssertionError(f"--local asked gh: {args}")

    assert fm.main(["--local"], gh=boom) == 0
    assert capsys.readouterr().out.strip() == "FM-315"


# --- The branch's own entry is not counted against it (#1055).
#
# `/develop` asks for an id to draft an entry and again at the last moment before the PR;
# the second answer counted the first one's entry (FM-349 on the branch that defines
# FM-348, FM-350 on the one that defines FM-349: #973's and #1013's Reports).

BASE = "".join(entry(n) + "\n" for n in (1, 2, 3, 4))


def test_the_ids_a_branch_adds_are_the_disk_less_what_main_defines(fm) -> None:
    assert fm.own_ids(BASE + entry(5) + "\n", [BASE]) == {5}
    # An id that `main` defines is not the branch's, whoever wrote it first.
    assert fm.own_ids(BASE + entry(5) + "\n", [BASE + entry(5) + "\n"]) == set()
    # A checkout behind `main` holds less than it: nothing of its own.
    assert fm.own_ids(BASE, [BASE + entry(5) + "\n"]) == set()
    # Several texts of `main`: an id that any of them holds is not the branch's.
    assert fm.own_ids(BASE + entry(5) + "\n", [BASE, BASE + entry(5) + "\n"]) == set()


def test_the_own_ids_are_left_out_of_the_local_texts_and_of_those_only(fm) -> None:
    local = ["- **FM-4 A**\n- **FM-5 B**\n"]
    assert fm.next_id([], local, own={5}) == "FM-05"
    assert fm.next_id([], local) == "FM-06"
    # What `main` or a pull request names counts in full: the id is taken.
    assert fm.next_id([entry(5)], local, own={5}) == "FM-06"
    assert fm.next_id([], ["- **FM-5 B**\n"], own={5}) == "FM-01"


def test_a_branch_that_defines_its_own_entry_gets_the_answer_main_would_give(
    fm, monkeypatch, tmp_path, capsys
) -> None:
    repo = tmp_path / "repo"
    path = repo / CHECKLIST
    path.parent.mkdir(parents=True)
    _git(repo, "init", "-q", "-b", "main")
    path.write_text(BASE, encoding="utf-8", newline="\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "base")
    monkeypatch.setattr(fm, "ROOT", repo)
    main_now = BASE  # `main` on GitHub, which the fake `gh` reads

    def asked() -> tuple[str, str]:
        assert fm.main([], gh=FakeGh(main_now)) == 0
        captured = capsys.readouterr()
        return captured.out.strip(), captured.err

    def put(text: str) -> None:
        # LF whatever the platform: the ids do not depend on it, a diff of a CRLF file would.
        path.write_text(text, encoding="utf-8", newline="\n")

    assert asked() == ("FM-05", "")
    # The branch drafts its entry with the id it was given, and commits it.
    _git(repo, "switch", "-q", "-c", "feat/1-x")
    put(BASE + entry(5, " By the branch.") + "\n")
    _git(repo, "commit", "-q", "-a", "-m", "its entry")
    out, err = asked()
    assert out == "FM-05"
    assert "FM-5 defined by this branch itself" in err
    assert "main on GitHub" in err
    # A second entry drafted on disk and not committed yet is the branch's too.
    put(BASE + entry(5) + "\n" + entry(6) + "\n")
    assert asked()[0] == "FM-05"
    # `main` took FM-5 meanwhile (another PR merged): the branch's FM-5 is no longer its
    # own, and the answer moves past both.
    put(BASE + entry(5, " By the branch.") + "\n")
    main_now = BASE + entry(5, " By the other PR.") + "\n"
    assert asked()[0] == "FM-06"
    # A branch that is behind `main` holds less than it, and counts what `main` added.
    _git(repo, "switch", "-q", "-c", "feat/2-y", "main")
    assert asked()[0] == "FM-06"


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_local_refs_that_are_older_than_main_never_make_a_taken_id_look_free(
    fm, monkeypatch, tmp_path, capsys
) -> None:
    # Measured 2026-12-17: a worktree's `main` and `origin/main` were hours old and its
    # branch held the three entries that `main` had added since; comparing with those refs
    # took them for the branch's own and `--local` answered FM-362, a taken id. The refs
    # are never the comparison: `main` is read through GitHub, and with no GitHub nothing is
    # left out.
    repo = tmp_path / "repo"
    path = repo / CHECKLIST
    path.parent.mkdir(parents=True)
    _git(repo, "init", "-q", "-b", "main")
    path.write_text(BASE, encoding="utf-8", newline="\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "base")
    # The branch started from a `main` that took FM-5 since: the local `main` ref is behind.
    _git(repo, "switch", "-q", "-c", "feat/1-x")
    path.write_text(BASE + entry(5) + "\n", encoding="utf-8", newline="\n")
    _git(repo, "commit", "-q", "-a", "-m", "FM-5, merged in from main")
    monkeypatch.setattr(fm, "ROOT", repo)
    # Offline: all counted, a higher id than main would give, with the note that says so.
    assert fm.main(["--local"]) == 0
    captured = capsys.readouterr()
    assert captured.out.strip() == "FM-06"
    assert "main on GitHub was not read" in captured.err
    # Online, `main` has FM-5: it is taken, not the branch's.
    assert fm.main([], gh=FakeGh(BASE + entry(5) + "\n")) == 0
    assert capsys.readouterr().out.strip() == "FM-06"


def test_an_id_that_another_open_pr_takes_still_counts_against_the_branch(
    fm, monkeypatch, capsys
) -> None:
    monkeypatch.setattr(
        fm,
        "local_texts",
        fake_local(fm, history=[BASE, entry(5)], disk=BASE + entry(5) + "\n"),
    )
    gh = FakeGh(BASE, {8: pr(8, patch_of(adds=[entry(5, " Another branch's.")]))})
    assert fm.main([], gh=gh) == 0
    captured = capsys.readouterr()
    assert captured.out.strip() == "FM-06"
    assert "FM-5 defined by this branch itself" in captured.err
    assert "main on GitHub" in captured.err


def test_the_open_pr_of_this_branch_is_not_counted_against_it(
    fm, monkeypatch, capsys
) -> None:
    monkeypatch.setattr(
        fm,
        "local_texts",
        fake_local(fm, history=[BASE, entry(5)], disk=BASE + entry(5) + "\n"),
    )
    gh9 = FakeGh(BASE, {9: pr(9, patch_of(adds=[entry(5)]), ref="chore/1-x")})
    # Asked on the branch of PR 9 (a fix round, the PR open): the FM-5 it holds is its own.
    monkeypatch.setattr(fm, "current_branch", lambda: "chore/1-x")
    assert fm.main([], gh=gh9) == 0
    assert capsys.readouterr().out.strip() == "FM-05"
    # On another branch, or detached, PR 9 is somebody else's and its FM-5 is taken.
    monkeypatch.setattr(fm, "current_branch", lambda: "chore/2-y")
    assert fm.main([], gh=gh9) == 0
    assert capsys.readouterr().out.strip() == "FM-06"
    monkeypatch.setattr(fm, "current_branch", lambda: "")
    assert fm.main([], gh=gh9) == 0
    assert capsys.readouterr().out.strip() == "FM-06"
    # A third pull request is somebody else's whatever the branch.
    gh_two = FakeGh(
        BASE,
        {
            9: pr(9, patch_of(adds=[entry(5)]), ref="chore/1-x"),
            8: pr(8, patch_of(adds=[entry(6)])),
        },
    )
    monkeypatch.setattr(fm, "current_branch", lambda: "chore/1-x")
    assert fm.main([], gh=gh_two) == 0
    assert capsys.readouterr().out.strip() == "FM-07"


def _repo_on(tmp_path: Path, branch: str) -> Path:
    """A repository with the base checklist committed on ``main``, then switched to ``branch``."""
    repo = tmp_path / "repo"
    path = repo / CHECKLIST
    path.parent.mkdir(parents=True)
    _git(repo, "init", "-q", "-b", "main")
    path.write_text(BASE, encoding="utf-8", newline="\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "base")
    if branch != "main":
        _git(repo, "switch", "-q", "-c", branch)
    return repo


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_the_branch_is_read_from_git_and_a_detached_head_or_no_repository_is_none(
    fm, real_current_branch, monkeypatch, tmp_path
) -> None:
    # The other tests replace `current_branch`; a flag that git does not know, or a wrong
    # folder, would make `skip_ref` empty for ever with all of them green (FM-260).
    repo = _repo_on(tmp_path, "feat/1-x")
    monkeypatch.setattr(fm, "ROOT", repo)
    assert real_current_branch() == "feat/1-x"
    _git(repo, "switch", "-q", "--detach")
    assert real_current_branch() == ""
    monkeypatch.setattr(fm, "ROOT", tmp_path)
    assert real_current_branch() == ""


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_a_fix_round_with_the_pr_open_gets_the_id_the_branch_holds(
    fm, real_current_branch, monkeypatch, tmp_path, capsys
) -> None:
    # The whole path with the real branch reader: PR 9 is this branch's, it adds FM-5, and
    # so does the branch on disk. Asked again, the answer is FM-5, not the next one.
    repo = _repo_on(tmp_path, "chore/1-x")
    path = repo / CHECKLIST
    path.write_text(BASE + entry(5) + "\n", encoding="utf-8", newline="\n")
    _git(repo, "commit", "-q", "-a", "-m", "its entry")
    monkeypatch.setattr(fm, "ROOT", repo)
    monkeypatch.setattr(fm, "current_branch", real_current_branch)
    gh = FakeGh(BASE, {9: pr(9, patch_of(adds=[entry(5)]), ref="chore/1-x")})
    assert fm.main([], gh=gh) == 0
    assert capsys.readouterr().out.strip() == "FM-05"


def test_the_own_entry_is_left_out_when_only_the_pr_listing_failed(
    fm, monkeypatch, capsys
) -> None:
    # `main` was read; the listing of the open pull requests answered a 502. The note says
    # so, and what the branch added is still told from the `main` that was read.
    monkeypatch.setattr(
        fm,
        "local_texts",
        fake_local(fm, history=[BASE, entry(5)], disk=BASE + entry(5) + "\n"),
    )

    class ListingDown(FakeGh):
        def __call__(self, args):
            if "pulls?state=open" in args[-1]:
                raise self.error("HTTP 502")
            return super().__call__(args)

    assert fm.main([], gh=ListingDown(BASE)) == 0
    captured = capsys.readouterr()
    assert captured.out.strip() == "FM-05"
    assert "GitHub could not be read (HTTP 502)" in captured.err
    assert "FM-5 defined by this branch itself" in captured.err


def test_with_no_main_read_the_old_answer_and_a_note(fm, monkeypatch, capsys) -> None:
    # `--local`, or GitHub down: everything on disk would look like the branch's own, so
    # nothing is left out. A higher id, never a taken one.
    monkeypatch.setattr(
        fm,
        "local_texts",
        fake_local(fm, history=[BASE, entry(5)], disk=BASE + entry(5) + "\n"),
    )
    assert fm.main(["--local"]) == 0
    captured = capsys.readouterr()
    assert captured.out.strip() == "FM-06"
    assert "main on GitHub was not read" in captured.err
    assert fm.main([], gh=FakeGh(None)) == 0
    captured = capsys.readouterr()
    assert captured.out.strip() == "FM-06"
    assert "GitHub could not be read" in captured.err
    assert "main on GitHub was not read" in captured.err


def test_git_that_cannot_run_is_no_answer_not_a_traceback(
    fm, monkeypatch, capsys
) -> None:
    def no_git(*args, **kwargs):
        raise FileNotFoundError(2, "No such file or directory: 'git'")

    monkeypatch.setattr(fm.subprocess, "run", no_git)
    assert fm.main(["--local"]) == 2
    assert "git did not run" in capsys.readouterr().err


def test_recheck_reruns_only_completed_runs_on_the_head_sha_of_prs_that_touch_the_checklist(
    fm, capsys
) -> None:
    runs = {
        "feat/1-x": [{"databaseId": 11, "headSha": "sha1", "status": "completed"}],
        "feat/2-x": [{"databaseId": 22, "headSha": "sha2", "status": "in_progress"}],
        # PR 5: the latest run is on an older head (the branch was pushed again and that
        # run has not started): it is not the check of this head.
        "feat/5-x": [{"databaseId": 55, "headSha": "oldsha", "status": "completed"}],
    }
    gh = FakeGh(
        entry(1),
        {
            1: pr(1, patch_of(adds=[entry(315)])),
            2: pr(2, patch_of(adds=[entry(316)])),
            3: pr(
                3, patch_of(adds=[entry(317)])
            ),  # touches the checklist, never had a run
            4: pr(4, None),  # does not touch it: no `gh run` call at all
            5: pr(5, patch_of(adds=[entry(318)])),
        },
        runs,
    )
    assert fm.main(["--recheck"], gh=gh) == 0
    assert gh.reruns() == ["11"]
    out = capsys.readouterr().out
    assert "#2: its check is running" in out
    assert "#3: no run" in out
    assert "#5: no run" in out
    assert not any(c[:2] == ["run", "list"] and "feat/4-x" in c for c in gh.calls)


def test_recheck_goes_on_when_one_rerun_fails_and_says_so(fm, capsys) -> None:
    class RerunRefused(FakeGh):
        def __call__(self, args):
            if list(args)[:2] == ["run", "rerun"] and args[2] == "11":
                self.calls.append(list(args))  # the call was made, and refused
                raise self.error("HTTP 403: Resource not accessible by integration")
            return super().__call__(args)

    runs = {
        "feat/1-x": [{"databaseId": 11, "headSha": "sha1", "status": "completed"}],
        "feat/2-x": [{"databaseId": 22, "headSha": "sha2", "status": "completed"}],
    }
    gh = RerunRefused(
        entry(1),
        {1: pr(1, patch_of(adds=[entry(315)])), 2: pr(2, patch_of(adds=[entry(316)]))},
        runs,
    )
    assert fm.main(["--recheck"], gh=gh) == 0
    assert gh.reruns() == ["11", "22"]
    out = capsys.readouterr().out
    assert "#1: its check was not re-run: HTTP 403" in out
    assert "#2: its check re-run" in out


def test_recheck_that_cannot_list_the_prs_is_exit_2(fm) -> None:
    class Down(FakeGh):
        def __call__(self, args):
            raise self.error("HTTP 502")

    assert fm.main(["--recheck"], gh=Down(None)) == 2


# --- Two branches that take the same id, with the patches git itself writes.


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        [
            "git",
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@example.org",
            "-c",
            "core.autocrlf=false",
            *args,
        ],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    ).stdout


def _patch_of_branch(repo: Path, branch: str) -> str:
    """What GitHub puts in a file's `patch`: the diff against the merge base, from the first `@@`."""
    diff = _git(repo, "diff", f"main...{branch}", "--", CHECKLIST)
    return diff[diff.index("@@") :]


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_two_branches_that_take_the_same_id_are_red_through_their_real_patches(
    fm, tmp_path, capsys, monkeypatch
) -> None:
    repo = tmp_path / "repo"
    path = repo / CHECKLIST
    path.parent.mkdir(parents=True)
    base = (
        "## One\n\n" + entry(1) + "\n" + entry(2) + "\n\n"
        "## Two\n\n" + entry(3) + "\n" + entry(4) + "\n"
    )
    _git(repo, "init", "-q", "-b", "main")
    path.write_text(base, encoding="utf-8", newline="\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "base")
    # Each session asks for its id from what its branch holds, and puts its entry where
    # its topic is: two different places, so that git merges them with no conflict.
    taken = fm.next_id([base])
    assert taken == "FM-05"
    for branch, after in (("a", entry(2)), ("b", entry(4))):
        _git(repo, "switch", "-q", "-c", branch, "main")
        text = base.replace(
            after + "\n", after + "\n" + entry(5, f" By {branch}.") + "\n"
        )
        path.write_text(text, encoding="utf-8", newline="\n")
        _git(repo, "commit", "-q", "-a", "-m", f"entry of {branch}")
        _git(repo, "switch", "-q", "main")
    gh = FakeGh(
        base,
        {
            1: pr(1, _patch_of_branch(repo, "a")),
            2: pr(2, _patch_of_branch(repo, "b")),
        },
    )
    # Both are open: each is red for the other's entry.
    assert fm.main(["--check", "2"], gh=gh) == 1
    out = capsys.readouterr().out
    assert "FM-5 is defined by this PR and also by open PR #1" in out
    assert fm.main(["--check", "1"], gh=gh) == 1
    assert "also by open PR #2" in capsys.readouterr().out
    # With the other PR not open (closed, or never pushed): free.
    del gh.prs[1]
    assert fm.main(["--check", "2"], gh=gh) == 0
    # A third session asks for its id: it counts the entry of the open PR #1 that its own
    # refs (here, `base`) do not hold.
    monkeypatch.setattr(fm, "local_texts", fake_local(fm, history=[base]))
    capsys.readouterr()
    assert fm.main([], gh=gh) == 0
    assert capsys.readouterr().out.strip() == "FM-06"
    gh.prs[1] = pr(1, _patch_of_branch(repo, "a"))
    _git(repo, "merge", "-q", "--no-edit", "a")
    _git(repo, "merge", "-q", "--no-edit", "b")
    merged = path.read_text(encoding="utf-8")
    assert fm.duplicate_ids(merged) == [5]
    # `main` after the first merge: the second is red from the push-time re-run on.
    gh.main = base.replace(entry(2) + "\n", entry(2) + "\n" + entry(5, " By a.") + "\n")
    assert fm.main(["--check", "2"], gh=gh) == 1
    assert "also by main" in capsys.readouterr().out


def test_the_check_reads_pages_that_gh_prints_one_after_the_other(fm, capsys) -> None:
    # An older gh prints the pages of the open PRs and of a PR's files as `[..][..]`,
    # with the checklist on a later page than an unrelated file.
    gh = FakeGh(
        entry(314),
        {
            1: pr(1, patch_of(adds=[entry(320)])),
            2: pr(2, patch_of(adds=[entry(320)])),
        },
    )
    gh.joined = False
    assert fm.main(["--check", "1"], gh=gh) == 1
    assert "also by open PR #2" in capsys.readouterr().out


def test_a_check_that_could_not_list_the_open_prs_is_exit_2_not_green(
    fm, capsys
) -> None:
    class ListingDown(FakeGh):
        def __call__(self, args):
            if "pulls?state=open" in args[-1]:
                self.calls.append(list(args))
                raise self.error("HTTP 502")
            return super().__call__(args)

    gh = ListingDown(entry(314), {5: pr(5, patch_of(adds=[entry(315)]))})
    assert fm.main(["--check", "5"], gh=gh) == 2
    assert "decided nothing" in capsys.readouterr().out


def _completed(returncode: int, stdout: str = "", stderr: str = ""):
    return subprocess.CompletedProcess(["gh"], returncode, stdout=stdout, stderr=stderr)


def test_gh_that_exits_non_zero_is_a_gh_error_with_what_it_said(
    fm, monkeypatch
) -> None:
    monkeypatch.setattr(
        fm.subprocess, "run", lambda *a, **k: _completed(1, "", "HTTP 403: rate limit")
    )
    with pytest.raises(fm.GhError, match="HTTP 403: rate limit"):
        fm.run_gh(["api", "x"])
    # No stderr: what it printed on stdout, then the exit code itself.
    monkeypatch.setattr(
        fm.subprocess, "run", lambda *a, **k: _completed(1, '{"message": "boom"}', "")
    )
    with pytest.raises(fm.GhError, match="boom"):
        fm.run_gh(["api", "x"])
    monkeypatch.setattr(fm.subprocess, "run", lambda *a, **k: _completed(4))
    with pytest.raises(fm.GhError, match="exited 4"):
        fm.run_gh(["api", "x"])


def test_gh_that_hangs_is_a_gh_error(fm, monkeypatch) -> None:
    def hang(*args, **kwargs):
        raise subprocess.TimeoutExpired(["gh"], 120)

    monkeypatch.setattr(fm.subprocess, "run", hang)
    with pytest.raises(fm.GhError, match="did not run"):
        fm.run_gh(["api", "x"])


def test_a_rate_limited_gh_is_exit_2_through_the_real_runner_not_a_green(
    fm, monkeypatch, capsys
) -> None:
    # The error body of a rate-limited `gh api` has no `filename`: read as an answer, it
    # is "the PR does not touch the checklist", and the check passes unread.
    body = '{"message": "API rate limit exceeded"}'
    monkeypatch.setattr(
        fm.subprocess, "run", lambda *a, **k: _completed(1, body, "gh: HTTP 403")
    )
    assert fm.main(["--check", "5"]) == 2
    assert "decided nothing" in capsys.readouterr().out
    assert fm.main(["--recheck"]) == 2


def test_the_latest_run_on_the_head_decides_the_rerun(fm, capsys) -> None:
    # `gh run list` is newest first; a `reopened` makes a second run on one sha.
    runs = {
        "feat/1-x": [
            {"databaseId": 13, "headSha": "sha1", "status": "in_progress"},
            {"databaseId": 12, "headSha": "sha1", "status": "completed"},
        ],
        "feat/2-x": [
            {"databaseId": 24, "headSha": "sha2", "status": "completed"},
            {"databaseId": 23, "headSha": "sha2", "status": "in_progress"},
        ],
    }
    gh = FakeGh(
        entry(1),
        {
            1: pr(1, patch_of(adds=[entry(315)])),
            2: pr(2, patch_of(adds=[entry(316)])),
        },
        runs,
    )
    assert fm.main(["--recheck"], gh=gh) == 0
    assert gh.reruns() == ["24"]
    assert "#1: its check is running" in capsys.readouterr().out


# --- What the workflows and the skills must say, read as documents.

WORKFLOWS = ROOT / ".github" / "workflows"
SKILLS = ROOT / ".claude" / "skills"


def _code(path: Path) -> str:
    """A workflow's text without its comment lines: a word in a comment proves nothing."""
    lines = path.read_text(encoding="utf-8").splitlines()
    return "\n".join(line for line in lines if not line.lstrip().startswith("#")) + "\n"


def test_the_check_workflow_runs_the_script_on_the_pr_event() -> None:
    text = _code(WORKFLOWS / "fm-ids.yml")
    assert text.startswith("name: failure-mode ids\n")
    assert "    name: failure-mode ids\n" in text
    # The list, whole: `reopened` contains `opened`, so a word search cannot see one go.
    assert "    types: [opened, synchronize, reopened]\n" in text
    assert "\n  pull_request:\n" in text
    assert 'run: python3 scripts/dev/next_fm_id.py --check "$PR"\n' in text
    assert "PR: ${{ github.event.pull_request.number }}\n" in text
    assert "GH_REPO: ${{ github.repository }}\n" in text
    # It reads through the API: read permissions only, and no run of a PR's own code with a
    # write token.
    assert "\npermissions:\n  contents: read\n  pull-requests: read\n\njobs:" in text
    assert "write" not in text


def test_the_recheck_workflow_runs_on_pushes_to_main_with_actions_write(fm) -> None:
    text = _code(WORKFLOWS / "fm-ids-recheck.yml")
    assert "\n  push:\n    branches: [main]\n" in text
    # The one write permission, in the permissions block and not in a comment.
    assert (
        "\npermissions:\n  contents: read\n  pull-requests: read\n  actions: write\n"
        in text
    )
    assert text.count("write") == 1
    # One re-run at a time, none dropped: two merges in a row each get their pass.
    assert (
        "\nconcurrency:\n  group: fm-ids-recheck\n  cancel-in-progress: false\n" in text
    )
    assert "run: python3 scripts/dev/next_fm_id.py --recheck\n" in text
    assert "GH_REPO: ${{ github.repository }}\n" in text
    # The re-run targets the workflow the check lives in.
    assert (WORKFLOWS / fm.WORKFLOW).is_file()
    assert fm.WORKFLOW == "fm-ids.yml"


def test_the_skills_take_a_new_id_from_the_script_before_the_pr() -> None:
    develop = (SKILLS / "develop" / "SKILL.md").read_text(encoding="utf-8")
    adversarial = (SKILLS / "adversarial-review" / "SKILL.md").read_text(
        encoding="utf-8"
    )
    review = (SKILLS / "review" / "SKILL.md").read_text(encoding="utf-8")
    assert "scripts/dev/next_fm_id.py" in develop
    assert "scripts/dev/next_fm_id.py" in adversarial
    assert "last moment" in develop
    assert "last moment" in adversarial
    assert "failure-mode ids" in review
