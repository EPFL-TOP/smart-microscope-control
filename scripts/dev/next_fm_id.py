"""The failure-mode ids: the next free one, and a check that two branches did not take the same.

    python scripts/dev/next_fm_id.py            # the next id (local refs, main, open PRs)
    python scripts/dev/next_fm_id.py --local    # the local refs only, asks GitHub nothing
    python scripts/dev/next_fm_id.py --check N  # CI: the ids PR N adds, against main and the other open PRs
    python scripts/dev/next_fm_id.py --recheck  # CI, on main: re-run that check of every open PR

Parallel branches add entries to ``docs/design/failure-modes.md``, so the
highest id on ``main`` is not enough: ids collided between #84 and #10, and
#131's plan named an id that #130 had taken meanwhile. Two pull requests that
take the next free id from their own branch and merge in a row put two entries
under one id with no textual conflict and each green (#685 and #688: FM-276 and
FM-277, #714; #874 and #872: FM-314, `main` red from 11:17 to 13:32 on
2026-12-08, #880, #891). So the answer also counts the open pull requests, and
``--check`` is red on a pull request that defines an id which ``main`` or another
open pull request defines, before its merge.

The answer is **the one ``main`` would give**: the entry that the branch asking has
itself added (committed or not) is left out of the count, with the open pull request of
that branch, so that asking again at the last moment before the PR gives the id the
branch holds and not the next one (FM-349 on the branch that defines FM-348, FM-350 on
the one that defines FM-349: #973's and #1013's Reports, #1055). An id that ``main`` or
another open pull request defines too still counts: it is taken. The entry is told
from ``main`` as GitHub holds it, so with ``--local`` or no network nothing is left out
and the answer is the old one, a higher id than ``main`` would give and never a taken
one: the local ``main`` refs are not a comparison, they can be hours old.

Everything about GitHub is read through ``gh api``, never through the checkout:
a worktree cannot refresh its refs (#837), and a re-run of a check replays the
checkout of its first run, so only the API shows the ``main`` of now. Ids are
never reused, so removed lines count too. Only definitions count (the
`- **FM-nn` line), never a mention of an id.

What the check cannot see: an id taken in a branch that is not yet a pull request
(ask at the last moment before the PR); the minutes between a merge and the
re-run of the other pull requests' checks (the test on ``main`` is the net, as
before); a pull request opened before the check existed, one whose base is not
``main``, one from a fork; a collision with a pull request that was closed unmerged
(cleared at the next push). The check is not a required check of ``main``.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from collections import Counter
from collections.abc import Callable, Collection, Sequence
from pathlib import Path
from typing import Any, NamedTuple

ROOT = Path(__file__).resolve().parents[2]
CHECKLIST = "docs/design/failure-modes.md"
# The workflow `--recheck` re-runs: `.github/workflows/<WORKFLOW>` runs `--check`.
WORKFLOW = "fm-ids.yml"
# A definition is a checklist line `- **FM-nn Title.**`, in the file or as a
# `+` line of a diff. A mention ("see FM-9", a Report that names the id it
# will take) does not reserve an id: two branches that each quoted the other's
# next id moved it twice (#196, #330).
_ID = re.compile(r"^\+?- \*\*FM-(\d+)\b", re.MULTILINE)
# The line a patch removes: an entry that a pull request edits shows its header
# line once removed and once added, which is no new definition.
_REMOVED = re.compile(r"^-- \*\*FM-(\d+)\b", re.MULTILINE)
_GH_TIMEOUT_S = 120

# `gh` as the functions below call it: its arguments in, its stdout out, `GhError`
# for anything else. The tests pass a fake.
Gh = Callable[[Sequence[str]], str]


class GhError(RuntimeError):
    """``gh`` did not run, did not answer in time, or answered with an error."""


def defined_ids(texts: Sequence[str]) -> set[int]:
    """The ids that a definition line of any of ``texts`` carries."""
    return {int(n) for text in texts for n in _ID.findall(text)}


def own_ids(disk: str, main_texts: Sequence[str]) -> set[int]:
    """The ids that the checklist on disk defines and no text of ``main`` does: the branch's own.

    ``/develop`` asks for the next id once to draft an entry and again at the last moment
    before the PR, and the second answer counted the first one's entry: FM-349 on the
    branch that defines FM-348, FM-350 on the one that defines FM-349 (#973's and #1013's
    Reports). What this branch adds is read from the file on disk (committed or not)
    against ``main``, never from a range of commits: a worktree's ``origin/main`` can be
    older than ``main`` (#837), and a range would then hold what ``main`` itself added.
    """
    return defined_ids([disk]) - defined_ids(main_texts)


def next_id(
    texts: Sequence[str], local: Sequence[str] = (), own: Collection[int] = ()
) -> str:
    """The id after the highest one named in ``texts`` and in ``local``; ``FM-01`` for none.

    ``own`` are the ids the branch itself defines: they are left out of ``local`` (this
    repository's refs and disk, where the branch's own entry is) and still count where
    ``texts`` (``main``, the open pull requests) name them, because an id that ``main``
    took meanwhile is not free for the branch whoever wrote it first.
    """
    ids = defined_ids(texts) | (defined_ids(local) - set(own))
    return f"FM-{max(ids, default=0) + 1:02d}"


def duplicate_ids(text: str) -> list[int]:
    """The ids that more than one definition line of ``text`` carries, sorted.

    Two PRs that each take the next free id from their own branch and merge in a row
    put two entries under one id with no textual conflict (#685 and #688:
    FM-276 and FM-277, found by #714), and every later reference is ambiguous.
    ``tests/test_dev_next_fm_id.py`` runs this over the checklist on disk.
    """
    ids = [int(n) for n in _ID.findall(text)]
    return sorted({n for n in ids if ids.count(n) > 1})


def new_definitions(patch: str) -> list[int]:
    """The ids that a pull request's patch of the checklist defines for the first time.

    An old entry that the pull request edits (a line added to it, a test named)
    shows ``-- **FM-188`` and ``+- **FM-188`` in the patch: one removal cancels one
    addition, so that editing an entry is not taking its id (measured on #874's
    patch: FM-188 edited, FM-314 new). An id that the patch adds twice is listed
    twice.
    """
    removed = Counter(int(n) for n in _REMOVED.findall(patch))
    new: list[int] = []
    for n in (int(m) for m in _ID.findall(patch)):
        if removed[n] > 0:
            removed[n] -= 1
        else:
            new.append(n)
    return sorted(new)


def collisions(
    mine: Sequence[int], main_ids: set[int], others: dict[int, list[int]]
) -> dict[int, list[str]]:
    """For each new id of one pull request, who else has it: ``main``, ``#N`` or itself.

    ``others`` maps the number of every other open pull request to the ids it adds.
    An id that is free is not a key of the answer.
    """
    out: dict[int, list[str]] = {}
    for n in sorted(set(mine)):
        who: list[str] = []
        if n in main_ids:
            who.append("main")
        who.extend(f"open PR #{pr}" for pr, ids in sorted(others.items()) if n in ids)
        if list(mine).count(n) > 1:
            who.append("this PR, twice")
        if who:
            out[n] = who
    return out


def run_gh(args: Sequence[str]) -> str:
    """``gh <args>``: its stdout, or ``GhError`` with what it said.

    The stderr of ``gh api`` carries a ``hint:`` block that would break a JSON parse
    if it were merged into the stdout, so the two are kept apart. A missing ``gh``
    (an ``OSError``) and a hang are ``GhError`` too: the callers decide what a
    failure means for them.
    """
    try:
        proc = subprocess.run(
            ["gh", *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=_GH_TIMEOUT_S,
            stdin=subprocess.DEVNULL,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise GhError(f"gh did not run: {exc}") from exc
    if proc.returncode != 0:
        raise GhError(
            (proc.stderr or proc.stdout).strip() or f"gh exited {proc.returncode}"
        )
    return proc.stdout


def _pages(text: str) -> list[Any]:
    """The items of a ``gh api --paginate`` answer, whichever way gh joined the pages.

    gh 2.105 merges the pages of an array into one array; an older gh printed the
    arrays one after the other (``][``). Both are read, and a single object is one
    item.
    """
    decoder = json.JSONDecoder()
    items: list[Any] = []
    i = 0
    while i < len(text):
        if text[i].isspace():
            i += 1
            continue
        try:
            value, i = decoder.raw_decode(text, i)
        except json.JSONDecodeError as exc:
            raise GhError(f"gh answered text that is not JSON: {exc}") from exc
        items.extend(value if isinstance(value, list) else [value])
    return items


def read_main(gh: Gh) -> str:
    """The checklist on ``main`` as it is now, from the contents API (no ``ref``: the default branch)."""
    text = gh(
        [
            "api",
            "-H",
            "Accept: application/vnd.github.raw",
            f"repos/{{owner}}/{{repo}}/contents/{CHECKLIST}",
        ]
    )
    if not text.strip():
        raise GhError(f"main's {CHECKLIST} came back empty")
    return text


def open_prs(gh: Gh) -> list[dict[str, Any]]:
    """The open pull requests whose base is ``main``: ``number``, ``sha`` (head) and ``ref`` (head branch).

    Paged: a listing that returns a part and says nothing is FM-256's. A pull
    request with another base is another line of work and is not compared.
    """
    items = _pages(
        gh(
            [
                "api",
                "--paginate",
                "repos/{owner}/{repo}/pulls?state=open&base=main&per_page=100",
            ]
        )
    )
    try:
        return [
            {
                "number": int(p["number"]),
                "sha": str(p["head"]["sha"]),
                "ref": str(p["head"]["ref"]),
            }
            for p in items
        ]
    except (KeyError, TypeError, ValueError) as exc:
        raise GhError(
            f"the list of open pull requests has an unexpected shape: {exc!r}"
        ) from exc


def checklist_patch(gh: Gh, number: int) -> str | None:
    """Pull request ``number``'s patch of the checklist; ``None`` when it does not touch it.

    The files are paged (a listing of a pull request's files is not whole in one
    answer, FM-256), never read from ``gh pr list --json files``, which stops at
    100. A file that is there with no ``patch`` is one GitHub did not diff (too
    large): that is ``GhError``, not "no entry".
    """
    files = _pages(
        gh(
            [
                "api",
                "--paginate",
                f"repos/{{owner}}/{{repo}}/pulls/{number}/files?per_page=100",
            ]
        )
    )
    for f in files:
        if isinstance(f, dict) and f.get("filename") == CHECKLIST:
            patch = f.get("patch")
            if not isinstance(patch, str):
                raise GhError(
                    f"GitHub sent no patch of {CHECKLIST} for #{number} (the diff is too large)"
                )
            return patch
    return None


def open_pr_patches(
    gh: Gh, skip: int | None = None, skip_ref: str = ""
) -> tuple[dict[int, str], list[str]]:
    """The checklist patch of every open pull request that touches it, and what could not be read.

    ``skip`` is the pull request being checked, ``skip_ref`` the branch the answer is
    asked on: its own pull request holds its own entry, which is not a reason to take
    another id (a fix round asks again with the PR open). A pull request whose patch
    fails is a line of the second item and the others are still read: one unreadable
    pull request must not hide a collision with the rest.
    """
    patches: dict[int, str] = {}
    problems: list[str] = []
    for pr in open_prs(gh):
        if pr["number"] == skip or (skip_ref and pr["ref"] == skip_ref):
            continue
        try:
            patch = checklist_patch(gh, pr["number"])
        except GhError as exc:
            problems.append(f"#{pr['number']}: {exc}")
            continue
        if patch is not None:
            patches[pr["number"]] = patch
    return patches, problems


def _annotate(level: str, text: str) -> str:
    """``::error::text`` under GitHub Actions, where it becomes an annotation; plain text elsewhere."""
    return (
        f"::{level}::{text}"
        if os.environ.get("GITHUB_ACTIONS") == "true"
        else f"{level}: {text}"
    )


def check(gh: Gh, number: int) -> int:
    """Pull request ``number``'s new ids against ``main`` and the other open pull requests.

    0 when it adds no entry or every id it adds is free, 1 on a collision, 2 when
    the check could not read what it needs: a check that could not measure is not
    a check that found a fault (FM-263), and it is never a green either (FM-231).
    """
    try:
        mine_patch = checklist_patch(gh, number)
        if mine_patch is None:
            print(f"failure-mode ids: ok (#{number} does not touch {CHECKLIST})")
            return 0
        mine = new_definitions(mine_patch)
        if not mine:
            print(f"failure-mode ids: ok (#{number} edits entries and adds none)")
            return 0
        main_ids = {int(n) for n in _ID.findall(read_main(gh))}
        patches, problems = open_pr_patches(gh, skip=number)
    except GhError as exc:
        print(
            _annotate(
                "error",
                f"the failure-mode ids check could not read GitHub ({exc}); it decided nothing: re-run the job.",
            )
        )
        return 2
    for problem in problems:
        print(
            _annotate(
                "warning",
                f"the failure-mode ids of an open pull request were not read, {problem}",
            )
        )
    others = {pr: new_definitions(patch) for pr, patch in patches.items()}
    found = collisions(mine, main_ids, others)
    if not found:
        names = ", ".join(f"FM-{n}" for n in mine)
        print(
            f"failure-mode ids: ok (#{number} defines {names}; main and {len(others)} other open pull request(s) do not)"
        )
        return 0
    for n, who in found.items():
        print(
            _annotate(
                "error",
                f"FM-{n} is defined by this PR and also by {' and '.join(who)}. Ask"
                " `python scripts/dev/next_fm_id.py` for a free id (it counts main and the open"
                " pull requests), renumber the entry and every mention you wrote of it, and push.",
            )
        )
    return 1


def recheck(gh: Gh) -> int:
    """Re-run ``fm-ids.yml``'s latest run of every open pull request that touches the checklist.

    Run on a push to ``main``: a pull request that was green when it was opened can
    define an id that the merge just taken defines, and nothing else re-runs it.
    The re-run reads ``main`` through the API, so it sees the ``main`` of now. A
    failure on one pull request is a line, never an exit code: only a list of open
    pull requests that cannot be read is exit 2.
    """
    try:
        prs = open_prs(gh)
    except GhError as exc:
        print(_annotate("error", f"the open pull requests could not be listed: {exc}"))
        return 2
    for pr in prs:
        label = f"#{pr['number']}"
        try:
            if checklist_patch(gh, pr["number"]) is None:
                continue
            runs = json.loads(
                gh(
                    [
                        "run",
                        "list",
                        "--workflow",
                        WORKFLOW,
                        "--branch",
                        pr["ref"],
                        "--event",
                        "pull_request",
                        "--limit",
                        "30",
                        "--json",
                        "databaseId,headSha,status",
                    ]
                )
                or "[]"
            )
            mine = [r for r in runs if r.get("headSha") == pr["sha"]]
            if not mine:
                print(
                    f"{label}: no run of {WORKFLOW} on its head: it was opened before the check existed"
                )
            elif mine[0].get("status") != "completed":
                print(f"{label}: its check is running: skipped")
            else:
                gh(["run", "rerun", str(mine[0]["databaseId"])])
                print(f"{label}: its check re-run (run {mine[0]['databaseId']})")
        except (GhError, ValueError, KeyError, TypeError) as exc:
            print(_annotate("warning", f"{label}: its check was not re-run: {exc}"))
    return 0


class Local(NamedTuple):
    """What this repository holds of the checklist, in two parts, so that the branch's own entry can be told from the rest."""

    history: str  # every revision of the file on every local ref (`git log --all -p`)
    disk: str  # the file in the working tree, committed or not


def _git(*args: str) -> subprocess.CompletedProcess[str]:
    """``git <args>`` in the repository; a child with a timeout (FM-31), stdout decoded as UTF-8 whatever the console's code page (FM-20)."""
    return subprocess.run(
        ["git", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=_GH_TIMEOUT_S,
        stdin=subprocess.DEVNULL,
        check=False,
    )


def local_texts() -> Local:
    """The checklist as this repository holds it: its history and its file on disk.

    ``RuntimeError`` when ``git`` cannot read the history (not a repository, no
    ``git``, a hang): the caller prints it and gives no answer, since an id taken from
    nothing would be ``FM-01``.
    """
    try:
        proc = _git("log", "--all", "-p", "--", CHECKLIST)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"git did not run: {exc}") from exc
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr)
    on_disk = ROOT / CHECKLIST
    disk = on_disk.read_text(encoding="utf-8") if on_disk.is_file() else ""
    return Local(proc.stdout, disk)


def current_branch() -> str:
    """The branch the working tree is on; empty when it is detached or ``git`` cannot say."""
    try:
        proc = _git("branch", "--show-current")
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return proc.stdout.strip() if proc.returncode == 0 else ""


def next_free(gh: Gh | None) -> int:
    """Print the next free id: local refs, and with ``gh`` also ``main`` and the open pull requests.

    The answer is the one ``main`` would give: an entry that this branch itself has
    already added (committed or not) is left out of the count, and so is the open pull
    request of this branch (#1055). What is the branch's own is told against ``main`` as
    GitHub holds it, never against the local ``origin/main`` or ``main`` refs: a worktree
    starts from a ``HEAD`` and a ``main`` that can be hours old (#837), and measured on
    2026-12-17 ``--local`` took the three entries that ``main`` had added since for
    this branch's own and answered FM-362, a taken id. With no ``main`` read (``--local``,
    no network) nothing is left out: the answer is the old one, a higher id and never a
    taken one.

    Any failure to read GitHub gives the local answer with a note on stderr that
    says what was not counted: a session with no network still gets an id, and
    knows it may have to ask again before it opens its pull request.
    """
    try:
        local = local_texts()
    except RuntimeError as exc:
        sys.stderr.write(str(exc))
        return 2
    main_texts: list[str] = []
    others: list[str] = []
    if gh is not None:
        try:
            main_text = read_main(gh)
            others.append(main_text)
            main_texts.append(main_text)
            patches, problems = open_pr_patches(gh, skip_ref=current_branch())
            others.extend(patches.values())
            for problem in problems:
                sys.stderr.write(
                    f"note: the open pull requests were counted without {problem}\n"
                )
        except GhError as exc:
            sys.stderr.write(
                f"note: GitHub could not be read ({exc}): this is the local answer only"
                " (this repository's refs); ask again before you open the pull request.\n"
            )
    # With no `main` to compare with, everything on disk would be the branch's own: nothing
    # is left out, which is the old answer (a higher id, never a taken one).
    own = own_ids(local.disk, main_texts) if main_texts else set()
    if own:
        names = ", ".join(f"FM-{n}" for n in sorted(own))
        sys.stderr.write(
            f"note: {names} defined by this branch itself, left out of the count"
            " (compared with main on GitHub), so that the answer is the one main gives.\n"
        )
    elif not main_texts:
        sys.stderr.write(
            "note: main on GitHub was not read, so this branch's own entries count too:"
            " the answer is a higher id than main would give, never a taken one.\n"
        )
    print(next_id(others, [local.history, local.disk], own))
    return 0


def main(argv: Sequence[str] | None = None, gh: Gh = run_gh) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__.split("\n\n")[0] if __doc__ else None
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--local",
        action="store_true",
        help="count the local refs only; ask GitHub nothing",
    )
    group.add_argument(
        "--check",
        type=int,
        metavar="PR",
        help="CI: the ids PR adds, against main and the other open PRs",
    )
    group.add_argument(
        "--recheck",
        action="store_true",
        help="CI, on main: re-run that check of every open PR",
    )
    args = parser.parse_args(argv)
    if args.check is not None:
        return check(gh, args.check)
    if args.recheck:
        return recheck(gh)
    return next_free(None if args.local else gh)


if __name__ == "__main__":
    raise SystemExit(main())
