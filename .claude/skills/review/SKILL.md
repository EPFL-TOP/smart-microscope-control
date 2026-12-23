---
name: review
description: Design-session skill — a light, proportionate review of a pull request against its plan, the architecture rules and the develop session's own adversarial review, delegating any code reading to a cheaper subagent; posts a comment review with an explicit verdict (ready to merge / changes requested, at most three blocking items). Argument: the PR number.
---

# /review <pr-number>

You are the **design session**, and this review must stay cheap. The
develop session has already attacked its own change (`/adversarial-review`).
You judge the result against the plan and the rules; you do not re-review
every line.

Run it in a **fresh session**, launched from the latest Point list (Opus for
risk `moves-hardware` or design-heavy work, Sonnet otherwise). Start from
`CLAUDE.md` and the issue or PR, not from a previous session's memory; post
a verdict, do what it unlocks (labels, dependents), and end the session.

## Steps

1. Read: `gh pr view N` (body), `gh pr checks N`, the issue's `## Plan` and
   `## Report` (with its **Adversarial review** line), `gh pr diff N
   --name-only`, **`python scripts/dev/tracks.py --pr N`** (the track of the
   PR's issue and the paths that are not on it, ADR-0010), and only the parts
   of the diff that implement the
   interfaces the design doc names. **What a green PR looks like** (ADR-0009):
   three checks, `lint & types`, `tests (ubuntu-latest, py3.13)` and `tests
   (windows-latest, py3.14)`, plus `closing references` and `failure-mode ids`
   (red when the PR defines a checklist id that `main` or another open PR
   defines: a blocking item, renumber the entry, #891); five test jobs with
   the label `ci: full`. A PR that is only behind `main` is not a finding.
2. Decide on these points only, in order:
   1. **Scope** — the plan, plus "Beyond the plan" fixes that change no
      interface. A renamed or changed fixed interface is blocking. **The
      track** (rule 2 of ADR-0010): every `other track:` path that `tracks.py
      --pr N` printed is blocking, as a path outside §7.1 was. Two exceptions,
      each judged here, never decided by the script:
      - on the analysis side, a small append to a shared file
        (`pyproject.toml`'s entry points, `docs/design/failure-modes.md`,
        `scripts/github/labels.json`), or an interface change on which the
        issue records **both leads' agreement** and which the plan names. Such a
        crossing needs **the owner's approval on GitHub** before its merge, and
        the verdict says so;
      - on the stand side, an edit of an analysis path on which the issue
        records the analysis lead's agreement.
   2. **Rules** — ruff enforces most of `CLAUDE.md` (imports, `print`,
      encodings). Check what it cannot: roles rather than labels, safety
      guards that cannot be bypassed, measured versus assumed.
   3. **Evidence** — the plan's named tests exist; the adversarial review ran
      with the lenses its risk requires; every confirmed blocking finding is
      fixed or deferred with a reason. **The label**: when the diff is
      platform-specific (paths, encodings, subprocesses, file locking, a
      hardware bridge, the minimum Python) and the PR runs only the light set,
      add `ci: full` (`gh pr edit N --add-label "ci: full"`) and say in the
      review that its jobs must be re-run: the label is read when a run
      starts, so `gh run rerun <id>` (it runs `lint` again) or a push, not
      the label alone. Do not give a ready verdict before the five jobs are
      green. **An `area: ui` PR**: look at the page
      with `/ui-check`, from the PR's own worktree and its `.venv` (the
      develop session's `.claude/worktrees/issue-<N>-<slug>`, or `git worktree
      add .claude/worktrees/pr-<N> <branch>` and `python scripts/dev/worktree.py
      setup`), never by switching the main checkout, with `--out` your
      scratchpad, on `demo-sample` and on `--stand demo-zeiss` (the skill's
      *Both demo stands*). Read the viewport PNG of each state the PR changes and the
      summary's server-error line, and cite what you saw
      (`ui-check <state>.png: …`). The Report's **Verified** line names the
      develop session's own run.
   4. **The default path** — the question a cheap reviewer may miss: on the
      path the owner will actually use, can this change fail silently?
   5. **Report honesty** — "Verified / Not verified" matches the diff and CI.
3. When a point needs code reading, delegate it: one Agent call with
   `model: "sonnet"`, the exact question, the files, and the answer format
   you want. Keep only its conclusion.
4. Risk `moves-hardware` only: run `/code-review` on the PR and fold the
   confirmed findings in.
5. Post a **comment review** — never `--approve` or `--request-changes`:
   an agent's verdict is a comment; an approval is a lead's own act (and
   GitHub refuses one from a PR's own author, as every PR of a session is
   opened with its lead's account). Branch protection needs green CI, and the
   *Code owners* ruleset the owner's approval when a stand path is touched
   (ADR-0010). `gh pr review N --comment --body-file review.md`, with:

   ```markdown
   ## Review (design session, YYYY-MM-DD)

   **Verdict: ready to merge**        ← or: **Verdict: changes requested**

   **Checked**: scope · rules · evidence · default path · report
   **Blocking** (at most three, only with "changes requested"):
   - `path/file.py:42` — what to change, and why
   **Optional** (never blocking; what is not done goes to #follow-up):
   - …
   ```

   Anything that does not threaten the default path or break a rule is
   optional, or a follow-up issue you open.

   **A re-review after a fix round** (the PR carries a `## Review addressed`
   newer than a `changes requested`) is posted exactly as the first review, `gh
   pr review N --comment`, with its own verdict: that comment is what replaces
   `changes requested` where `point.py` and the lead read it. A lane note, a
   comment on the issue or a line of a Report is not a review: #1087 was merged
   while its last review on GitHub read `changes requested, then addressed: needs
   a re-review`, the fix round having been read only as a lane note.
6. **Ready to merge** → if the PR is still a draft, `gh pr ready N`. Tell
   **the lead of the PR's issue's track** (the owner for the stand, the
   collaborator for the analysis track) in one line that #N can be merged
   (squash) and what it unblocks; a crossing also names the approval it waits
   for (the owner's, on GitHub); set those issues to `status: ready` if their
   plan is posted and every dependency is merged. **Changes requested** →
   `gh pr ready N --undo`: the PR goes back to draft, so a green PR with an
   open blocking item cannot be merged by mistake (#72 was). Tell that lead to run
   `/develop <issue>` again: it finds this review, fixes the blocking items
   and marks the PR ready. When the review changes the
   design (a design-doc PR), also replace the issue's `## Plan` with a
   complete revised one (edit it in place, see `/plan`): the fix round and
   its adversarial reviewers read the plan, not the review (#54).

## In a lane

When `/lane` runs this skill (its brief says so), you are a **subagent** in
your own worktree (`isolation: "worktree"`), fresh, with only the PR number:
judge it from `CLAUDE.md`, the issue's plan and report and the PR, never from
anything a develop session told the lane. You cannot ask the owner anything:
where this skill would ask, stop and say what you need. For `/ui-check` (an
`area: ui` PR), check the PR out in your own worktree: `git fetch origin
<branch>` (a worktree session may refuse the `git -c url…insteadOf` form: write
the https URL out), `git switch --detach FETCH_HEAD` (never `origin/<branch>`
after the https form: it names the branch as of an older fetch, since only a
refspec writes it), `python scripts/dev/worktree.py setup`. The develop session's worktree holds
the branch, so you cannot check it out by name.

## Never

- Merge. Rewrite the PR yourself. Give a ready verdict with red CI.
- Read the whole diff of a `docs`, `pure`, `tooling` or `reads-hardware` change.
- Use `--approve` or `--request-changes`.
