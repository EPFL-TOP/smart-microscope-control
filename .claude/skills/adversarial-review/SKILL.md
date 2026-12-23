---
name: adversarial-review
description: Execution-session skill — before a PR is opened, have cheap, narrowly scoped reviewer agents attack the change (real-world failure modes, tests, Windows), have a verifier agent reproduce or refute each finding, fix what is confirmed and in scope, and record the rest for the Report. Called by /develop; usable alone. Argument: the issue number.
---

# /adversarial-review <issue-number>

Cheap by construction: the reviewers run on Sonnet and the verifier on Haiku
(their models are set in `.claude/agents/`). Your job is to hand them a
precise task and to judge what comes back. Do not re-review the code
yourself.

1. **Inputs.** `base` = `origin/main`, fetched first with the refspec that
   writes it: `git fetch origin main:refs/remotes/origin/main`, or with no SSH
   key `git fetch https://github.com/<owner>/<repo>.git
   main:refs/remotes/origin/main` (the https form with no refspec writes
   `FETCH_HEAD` only and leaves `origin/main` as old as the last fetch that
   wrote it: the three-dot diff then counts what `main` gained since as the
   change, as #968's review met). `head` = `HEAD` of this worktree. The change is always
   `git diff <base>...<head>`, with **three dots**: that diff starts from the
   merge base. Two dots would show commits `main` gained after the branch
   point as this change's own changes, reversed (#68).
   Pick one scratch directory outside the repository: your session's
   scratchpad if the system prompt names one, otherwise run `mktemp -d` as a
   command on its own and note the path it prints. Do **not** retype the plan
   into a file: the reviewers and the verifier read the issue's latest
   `## Plan` comment themselves with `gh issue view N --comments` (give them
   the issue number and the header to select on; the latest *comment* is your
   own `Starting`, #205). A retyped `plan.md` cost a 3 000-word Write and lost
   the plan's **Tests that prove it** (#331, #353). Read the plan's **Risk**
   and **Failure modes to handle** lines yourself. The worktree's sandbox
   refuses heredocs, `$(...)` and pipes into an interpreter: one plain
   command per Bash call, and files through Write.
   **While the verifiers run their mutants, do not edit the worktree**:
   `mutant.py` copies the working tree, so an edit under way lands in the
   copy and can kill or spare a mutant for the wrong reason (#252, #332,
   #353). Hold the fixes until every verdict is in. A mutant's pattern is
   taken from `grep -n` of the file as it is, never from memory: the formatter
   hook reflows a file after every Write or Edit (#328, #353).
2. **Lenses by risk.**

   | Risk | Reviewers |
   |---|---|
   | `docs` | none — skip to step 7 and write "not run (docs)" |
   | `pure` | `reviewer-tests` |
   | `tooling` | `reviewer-tests`, `reviewer-windows` |
   | `reads-hardware` | `reviewer-failure-modes`, `reviewer-tests`, `reviewer-windows` |
   | `moves-hardware` | the same three; the design review will also run `/code-review` |

3. **Spawn** the reviewers in one message, one Agent call each
   (`subagent_type` = the agent's name), each prompt giving: the worktree
   path, `base`, `head`, the plan file, the risk, the failure modes to
   handle, `docs/design/failure-modes.md`, and a scratch directory of its
   own (`<scratch>/<agent-name>/`). Wait for all of them.
4. **Verify.** Merge and de-duplicate the findings. Spawn one `verifier` per
   `blocking` finding, and per nit you intend to act on — in one message, at
   most eight, each with its own scratch directory (`<scratch>/verifier-<n>/`).
   An unverified finding is not a fact.
5. **Act.**
   - CONFIRMED and in scope: fix it now, with a test that fails before the fix.
   - CONFIRMED but needing an interface change: `## Plan deviation` on the issue (see /develop), not a silent redesign.
   - CONFIRMED but out of scope: a follow-up in the Report.
   - REFUTED: one line in the Report.
   - UNVERIFIED and blocking: named as a risk in the Report's "Not verified".
   Then re-run `ruff check . && ruff format --check . && mypy && pytest`.
6. **Learn.** A confirmed finding whose category is missing from
   `docs/design/failure-modes.md` gets a new entry in this PR: an id, what
   happens, how to check. Parallel branches add entries too, so take the
   next id after the highest one on any branch, not only on `main`:
   `.venv/bin/python scripts/dev/next_fm_id.py` (ids collided between #84 and
   #10, in #131, and for FM-314 in #874 and #872; one plain command, since the
   worktree's sandbox refuses a pipe). It also reads `main` and the open PRs
   through `gh`, so a `git fetch` is no longer what it needs, and it says on
   stderr when GitHub could not be read. Draft the entry with the id it gives,
   and ask again at the last moment before the PR is opened (`/develop` step 13):
   a PR opened in between may have taken it. If an open PR is rewriting the
   same lines, put the entry's text under the Report's **Follow-ups**
   instead; `/point` adds it once that PR merges (#76).
7. **Record** for the Report, in this shape:

   ```markdown
   **Adversarial review**: failure-modes · tests · windows — 7 findings: 3 confirmed (2 fixed, 1 deferred → follow-up), 3 refuted, 1 unverified
   - fixed: `path:line` — claim
   - deferred: `path:line` — claim (why)
   - unverified: `path:line` — claim
   ```

## Never

- Let a reviewer or the verifier edit the repository; they write only under their scratch directories.
- Accept a finding without a file, a line and a scenario.
- Run a second round of fixes without re-running the checks.
