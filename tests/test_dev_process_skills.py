"""The process frictions of 2026-12-16 and 17 (#1113) and of 2026-12-18 to 23 (#1155), read where they were fixed: the skills.

A skill is a document that a session follows, so what a friction taught is a sentence
in it. Each test below fails when its sentence is taken out (a mutant was run for each,
FM-43). The texts are read with their line breaks taken out: the skills are wrapped.
"""

import importlib.util
import json
import re
import subprocess
import sys
import textwrap
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / ".claude" / "skills"
AGENTS = ROOT / ".claude" / "agents"
SCRIPT = ROOT / "scripts" / "dev" / "wait_for_run.py"


def text_of(path: Path) -> str:
    return " ".join(path.read_text(encoding="utf-8").split())


def skill(name: str) -> str:
    return text_of(SKILLS / name / "SKILL.md")


def all_texts() -> dict[str, str]:
    paths = [*sorted(SKILLS.glob("*/SKILL.md")), *sorted(AGENTS.glob("*.md"))]
    return {p.relative_to(ROOT).as_posix(): text_of(p) for p in paths}


# --- Items 1 and 2: a plan names symbols that exist, and the tests that pin them.


def test_plan_greps_every_new_name_and_the_tests_that_pin_what_it_changes() -> None:
    # #1045's plan fixed `NOT_LOCKED`, which the module already held; #1046's file list
    # missed three tests that only the whole suite found (FM-338, #989 before it).
    plan = skill("plan")
    assert "Look up what the plan names, before it is posted" in plan
    assert 'grep -rn "<name>" src tests scripts' in plan
    assert 'grep -rn "<symbol>" tests' in plan
    # The answer is in the plan, where the lead who reads it can see it was asked: the
    # step tells the planner to write the line, and the format shows where. Each is
    # asserted in its own part of the text, so that deleting one is seen (a count over
    # the whole file would pass on the other).
    step = plan[
        plan.index("Look up what the plan names") : plan.index(
            "Post the plan as a comment"
        )
    ]
    assert "names looked up:" in step
    template = plan[plan.index("Post the plan as a comment") :]
    assert "- names looked up:" in template
    # The step sits before the post, so the post is a later step than the lookup.
    assert plan.index("Look up what the plan names") < plan.index(
        "Post the plan as a comment"
    )


def test_develop_greps_the_tests_for_what_the_plan_changes_before_the_first_commit() -> (
    None
):
    develop = skill("develop")
    # Once at step 2 for what the plan names, once at step 6 for what the diff changed
    # that the plan did not name: the plan's *Files* is the floor, not the ceiling.
    assert develop.count('grep -rn "<symbol>" tests') >= 2
    assert "before the first commit" in develop


# --- Item 3: a log that an earlier suite left is the end of no suite.


def test_develop_removes_the_log_of_an_earlier_suite_before_it_starts_the_next() -> (
    None
):
    develop = skill("develop")
    remove = develop.index("rm -f pytest-run.txt")
    start = develop.index("pytest -n auto --dist worksteal -q > pytest-run.txt")
    assert remove < start


def run_wait_for_log(log: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "-I",
            str(SCRIPT),
            "--log",
            str(log),
            "--every",
            "0.1",
            "--timeout",
            "0.5",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        # The script prints the log's path, and `-I` makes the child ignore
        # PYTHONIOENCODING, so a Windows pipe in the ANSI code page and a temp folder
        # with an accent would be a UnicodeDecodeError here (FM-20). Every assertion
        # below is on ASCII.
        errors="replace",
        timeout=60,
        check=False,
    )


def test_a_log_left_by_an_earlier_suite_is_taken_for_its_end_and_a_missing_one_is_waited_for(
    tmp_path: Path,
) -> None:
    # The reason for the line above: the script cannot tell a summary that an earlier
    # suite left from the one a quick suite has just written.
    log = tmp_path / "pytest-run.txt"
    log.write_text("....  [100%]\n5 passed in 1.00s\n", encoding="utf-8")
    left = run_wait_for_log(log)
    assert left.returncode == 0
    assert "5 passed in 1.00s" in left.stdout
    log.unlink()
    missing = run_wait_for_log(log)
    assert missing.returncode == 2
    assert "still not there" in missing.stderr


# --- Items 4 and 5: two entries of the checklist, and the fetch that writes its ref.


def test_a_fixture_that_cuts_a_bound_is_named_by_the_checklist_and_the_tests_reviewer() -> (
    None
):
    # #1039: a fixture cut the login bound for every test and hid nine tests that
    # depended on the cut, found only when a verifier stalled the login with a plugin.
    checklist = text_of(ROOT / "docs" / "design" / "failure-modes.md")
    title = "A fixture that cuts a bound for every test hides the tests that depend on the cut"
    assert re.search(rf"\*\*FM-\d+ {re.escape(title)}\.\*\*", checklist)
    assert "cuts a bound" in text_of(AGENTS / "reviewer-tests.md")
    assert "cuts a bound" in skill("develop")


def test_a_comparison_with_a_local_ref_is_named_by_the_checklist() -> None:
    checklist = text_of(ROOT / "docs" / "design" / "failure-modes.md")
    title = "A comparison with a local ref that the session did not fetch"
    assert re.search(rf"\*\*FM-\d+ {re.escape(title)}\.\*\*", checklist)


_HTTPS_FETCH_OF_MAIN = re.compile(
    r"git fetch https://github\.com/\S+? main(?P<dst>:refs/remotes/origin/main)?"
    r"(?![\w:/.-])"
)
# The skills that compare with `origin/main` after a fetch of their own. `/point` fetches
# into `FETCH_HEAD` and fast-forwards from it, and `point.py` asks the API.
_COMPARES_WITH_ORIGIN_MAIN = ("develop", "plan", "adversarial-review")


def test_every_fetch_of_main_in_the_skills_writes_the_ref_the_skill_compares_with() -> (
    None
):
    # `git fetch <https url> main` writes FETCH_HEAD only: measured 2026-12-23,
    # `origin/main` stayed at the commit of the last fetch that wrote it while `main`
    # had moved on. A three-dot diff from that ref counts what main gained since as the
    # change (the review of #968, `next_fm_id.py`'s first draft).
    for name in _COMPARES_WITH_ORIGIN_MAIN:
        text = skill(name)
        for match in _HTTPS_FETCH_OF_MAIN.finditer(text):
            assert match.group("dst"), f"{name}: {match.group(0)}"
        # The SSH form is the refspec form too: one rule, not two.
        assert not re.search(r"git fetch origin main(?!:)", text), name
    # The two skills that write the https form out: a search that finds none would
    # pass the loop above for the wrong reason.
    for name in ("develop", "adversarial-review"):
        assert _HTTPS_FETCH_OF_MAIN.search(skill(name)), name
    # /hardware-session's rehearsal starts from the same fetch, in its own words.
    assert "fetched as `/develop` step 5 says" in skill("hardware-session")


def test_adversarial_review_takes_its_base_from_a_fetch_that_writes_origin_main() -> (
    None
):
    review = skill("adversarial-review")
    assert "`base` = `origin/main`" in review
    # The SSH form and the https form each carry the refspec: one occurrence would
    # satisfy the test for the form that an agent shell never uses.
    assert review.count("refs/remotes/origin/main") >= 2


def test_a_review_of_a_pr_branch_detaches_from_the_fetch_it_just_made() -> None:
    # `origin/<branch>` after the https form is the branch as of an older fetch.
    review = skill("review")
    assert "git switch --detach FETCH_HEAD" in review
    assert "`git switch --detach FETCH_HEAD` or `origin/<branch>`" not in review


# --- Item 7: the foreground limit is the same two numbers wherever a skill names it.


def test_the_foreground_limit_is_the_same_two_numbers_wherever_a_skill_names_it() -> (
    None
):
    seen = 0
    for name, text in all_texts().items():
        for match in re.finditer(r"foreground", text):
            window = text[match.end() : match.end() + 120]
            for number in re.findall(r"\b(\d+) s\b", window):
                seen += 1
                assert int(number) in (120, 180), f"{name}: {number} s"
    assert seen
    for name in ("lane", "plan", "develop"):
        text = skill(name)
        assert "120 s" in text, name
        assert "180 s" in text, name
        assert "2026-12-17" in text, name


# --- Item 8: a re-review after a fix round is a review on the pull request.


def test_lane_runs_the_re_review_after_a_fix_round_and_the_review_posts_it_on_the_pr() -> (
    None
):
    # #1087 was merged while its last review on GitHub read `changes requested, then
    # addressed: needs a re-review`: the lane had stopped on the fix round's own doubt
    # and the second review was never made.
    lane = skill("lane")
    assert "A fix round is followed by its re-review" in lane
    assert "gh pr review <pr> --comment" in lane
    assert "never a stop of the lane" in lane
    review = skill("review")
    assert "A re-review after a fix round" in review
    assert "`gh pr review N --comment`" in review


# --- Item 6: the allow list.


def test_the_allow_list_has_the_two_scripts_every_develop_session_calls() -> None:
    settings = json.loads(
        (ROOT / ".claude" / "settings.json").read_text(encoding="utf-8")
    )
    allow = settings["permissions"]["allow"]
    for script in ("wait_for_run.py", "next_fm_id.py"):
        for python in ("python", "python3"):
            assert f"Bash({python} scripts/dev/{script}:*)" in allow


# --- #1155: what a lane waits for, the worktree's browser, the counts of /ui-check.


def ui_snap() -> ModuleType:
    """``scripts/dev/ui_snap.py``, whose counts the skills repeat."""
    path = ROOT / "scripts" / "dev" / "ui_snap.py"
    spec = importlib.util.spec_from_file_location("ui_snap_for_the_skills", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # its dataclasses look themselves up here
    spec.loader.exec_module(module)
    return module


def ui_check_body() -> str:
    raw = (SKILLS / "ui-check" / "SKILL.md").read_text(encoding="utf-8")
    return raw.split("\n---\n", 1)[1]


def planned(snap: ModuleType, stand: str) -> int:
    return sum(p.reachable for p in snap.plan_states(stand, results=True))


def test_a_lane_waits_for_the_parallel_repeat_run_and_leaves_the_others() -> None:
    # #1151's review measured 4.5 to 6 min for the parallel run of 50, which the skill
    # told a lane never to wait for.
    develop = skill("develop")
    assert "`mode=parallel` run of 50 is waited for" in develop
    # The sentence whole: its verdict is *left*, not *waited for*.
    assert (
        "A `mode=serial` run (50 of the `cells_live` walks: 37 to 46 min,"
        " 2026-12-14), a larger count, or a run still `still` after 20 minutes is"
        " left: put its URL in the Report under *Not verified* and go on." in develop
    )
    assert "gh run rerun <id> --failed" in develop


def test_the_ui_check_skill_names_every_state_and_counts_those_of_the_script() -> None:
    snap = ui_snap()
    body = " ".join(ui_check_body().split())
    for name in snap.STATE_NAMES:
        assert f"| `{name}` |" in body, name
    tool = len(snap.TOOL_STATES)
    assert f"The {tool} `tool-*` states" in body
    assert f"walks {tool} states of it" in body
    assert f"After the bench's {len(snap.STATE_NAMES) - tool}," in body
    assert f"The {len(snap.TOOL_DRY_STATES)} dry-run tool states" in body
    assert f"of the {len(snap.TOOL_SCAN_STATES)} scan `tool-*` states" in body
    total = len(snap.STATE_NAMES)
    assert f"({total} states, {planned(snap, 'demo-sample')} reached)" in body


def test_the_ui_check_stand_table_says_the_states_each_stand_reaches() -> None:
    snap = ui_snap()
    rows = ui_check_body().splitlines()
    for stand in snap.ALLOWED_STANDS:
        row = next(line for line in rows if line.startswith(f"| `{stand}` "))
        found = re.search(r"\| (\d+) of (?:the )?(\d+)( before #\d+)?\b", row)
        assert found is not None, stand
        reached, total = int(found.group(1)), int(found.group(2))
        if found.group(3):
            # A stand not run since states were added keeps its measure and says which
            # issue it is older than: a new count here would be one that nobody read.
            assert reached < total < len(snap.STATE_NAMES), stand
            assert "not run with the" in row, stand
            continue
        assert total == len(snap.STATE_NAMES), stand
        assert reached == planned(snap, stand), stand


def test_the_ui_check_skill_says_what_a_chosen_set_brings_and_that_it_is_no_walk() -> (
    None
):
    # #1173: a chosen set read as a whole walk would be a page nobody looked at.
    snap = ui_snap()
    body = " ".join(ui_check_body().split())
    assert "`--states NAME[,NAME...]`" in body
    assert "`chosen states (not a whole walk): ...`" in body
    assert (
        "the run a Report cites for a change of the page stays the **whole** walk"
        in body
    )
    # What the skill says a name brings is what the script brings.
    for name in ("wells-timed", "results-all", "tool-mark-visited"):
        said = re.split(r"[;)]", body.split(f"`{name}` brings ", 1)[1], maxsplit=1)[0]
        brought = set(snap.with_needs((name,))) - {name}
        assert set(re.findall(r"`([a-z0-9-]+)`", said)) == brought, name


def test_develop_step_11_counts_the_zeiss_stand_as_the_script_does() -> None:
    snap = ui_snap()
    reached = planned(snap, "demo-zeiss")
    total = len(snap.STATE_NAMES)
    develop = skill("develop")
    assert (
        f"{reached} of the {total} states reached, the {total - reached} others"
        in develop
    )


def test_the_ui_check_skill_gives_a_worktree_its_own_browsers_folder() -> None:
    # A newer Playwright installs into the shared cache and removes the build that
    # the other worktrees use.
    text = skill("ui-check")
    assert "a worktree never installs into the shared cache" in text
    command = "env PLAYWRIGHT_BROWSERS_PATH=<worktree>/.venv/ms-playwright"
    assert text.count(command) == 2  # the install and the run
    assert "$env:PLAYWRIGHT_BROWSERS_PATH" in text


def test_the_skills_wait_for_a_ui_check_on_its_progress_log() -> None:
    snap = ui_snap()
    ui_check = skill("ui-check")
    log = f"<out>/{snap.PROGRESS_LOG}"
    assert f"wait_for_run.py --log {log}" in ui_check
    assert snap.END_LINE.format(code="<code>") in ui_check
    assert "rm -f <out>/progress.log" in ui_check
    for name in ("develop", "hardware-session"):
        assert snap.PROGRESS_LOG in skill(name), name


def test_the_skills_compare_two_runs_with_the_script_that_does_it() -> None:
    assert (ROOT / "scripts" / "dev" / "ui_compare.py").is_file()
    for name in ("ui-check", "develop"):
        assert "ui_compare.py" in skill(name), name


# --- #1235: a Point the lead can follow, and a plan that finds what pins a set.


def point_example() -> list[str]:
    """The lines of the Point that ``/point``'s skill shows, the one a session copies."""
    raw = (SKILLS / "point" / "SKILL.md").read_text(encoding="utf-8")
    block = raw.split("```markdown", 1)[1].split("```")[0]
    return textwrap.dedent(block).strip().splitlines()


def test_the_owners_lane_of_the_point_says_what_to_type_how_long_where_and_what_waits() -> (
    None
):
    # 2026-12-28: the owner's steps named a subject and no command, and the command given
    # in chat failed twice at his desk (#1215).
    point = skill("point")
    for sentence in (
        "how long it takes, what to type or open",
        "`result:` where the result is written",
        "`waits:` the step that waits for it",
        "A step that is done is not listed",
        "written as this session ran it",
        "its interpreter (`.venv/bin/python`",
        "on Windows `.venv\\Scripts\\python`",
        "One that was not run is not written",
    ):
        assert sentence in point, sentence
    # The example a session copies has the same shape: a time, a backticked command or
    # address, a result and what waits.
    steps = [line for line in point_example() if line.startswith("S3.")]
    assert len(steps) >= 2
    for step in steps:
        assert re.search(r"with you, \d+ (min|h):", step), step
        assert re.search(r"`[^`]+`", step), step
        assert "; result: " in step, step
        assert "; waits: " in step, step
    # A script in the example is run by the interpreter the skill names, never a bare
    # `python`.
    scripts = [
        command
        for step in steps
        for command in re.findall(r"`([^`]+)`", step)
        if ".py" in command
    ]
    assert scripts
    for command in scripts:
        assert command.startswith(".venv/bin/python "), command


def test_the_point_opens_with_facts_and_keeps_a_title_and_for_you_to_a_line() -> None:
    point = skill("point")
    assert "at most five lines of facts, one a line" in point
    assert (
        "what is merged, what is open, what is red, what the owner's lane still holds"
        in point
    )
    assert "No paragraph, nothing of how it came to be" in point
    assert "names its subject in a few words (six at most)" in point
    assert "the issues are on its steps, none in the title" in point
    assert "no list of files" in point
    assert (
        "**For you** is one line an item: the decision asked, the answer proposed,"
        " the issue" in point
    )
    example = point_example()
    heading = next(k for k, line in enumerate(example) if line.startswith("## Point"))
    assert heading == 0
    assert example.index("**Where we are**") == 2
    # Everything up to *Today*, blank lines included: a paragraph of history under the
    # facts would be read by nobody who stopped at the first blank line.
    facts = example[3 : example.index("**Today**")]
    while facts and not facts[-1].strip():
        facts.pop()
    assert 1 <= len(facts) <= 5
    assert all(line.startswith("- ") for line in facts), facts
    heads = [line for line in example if re.match(r"\*\*[SA]\d+ ", line)]
    assert len(heads) == 3
    for line in heads:
        title = re.fullmatch(r"\*\*[SA]\d+ \N{EM DASH} (.+)\*\*", line)
        assert title, line
        assert len(title.group(1).split()) <= 6, line
        assert "#" not in title.group(1), line
    start = next(k for k, line in enumerate(example) if line.startswith("**For you**"))
    items = []
    for line in example[start + 1 :]:
        if line.startswith("**"):
            break
        items.append(line)
    assert items
    for line in items:
        assert re.fullmatch(r"- .+\? Proposed: .+\. #\d+", line), line


def test_plan_looks_for_the_list_or_count_that_pins_a_set_it_adds_to() -> None:
    # #1169 added a `/ui-check` state and missed a count a test pins; #1185 added a module
    # and missed the module list of `test_plate_page_offsets.py`.
    plan = skill("plan")
    step = plan[
        plan.index("Look up what the plan names") : plan.index(
            "Post the plan as a comment"
        )
    ]
    assert "a literal list or a count that pins the set" in step
    # Both lookups, and both in the skills as well as the tests: the count #1169 missed
    # was in the /develop skill.
    assert 'grep -rn "<a member already in the set>" tests .claude/skills' in step
    assert 'grep -rnw "<the set\'s size now>" tests .claude/skills' in step
    assert "the answer under *Decided here*: `sets looked up:" in step
    assert "The files that hold one go into *Files*" in step
    assert "#1169" in step
    assert "#1185" in step
    template = plan[plan.index("Post the plan as a comment") :]
    assert "- sets looked up:" in template
