# 0017 — The dependencies are frozen in one file, and an update is an issue

- **Status**: proposed (the owner agreed to the principle in chat, 2026-12-31;
  the form below is for this review)
- **Date**: 2026-12-31
- **Issue**: #1251
- **Builds on**: [0015](0015-process-layer-over-imaging-server-kit.md) (its lock
  file), [0009](0009-light-ci-full-nightly.md) (its nightly's issue)

## Context

- **Every install resolves the versions again.** `pyproject.toml` gives ranges,
  so CI, a new worktree and a microscope PC each take what PyPI holds at that
  minute.
- **A release has turned `main` red with no commit four times since November**:
  typer 0.29 (2026-11-10, #396), mypy 2.5.0 (2026-12-16, #1061), numpy 2.6
  (2026-12-29, #1243) and `linkify-it-py` 3.0.0 (2026-12-30, #1245). While
  `main` is red, no pull request is merged (ADR-0009).
- **The last one was not only CI's.** With `linkify-it-py` 3.0.0, a new install on
  a stand would have served pages whose texts do not render.
- **Each was answered with a bound on the package that broke.** A bound says
  nothing of the next one: 112 packages are installed for `dev`, `ui` and
  `zeiss`, and 34 of them moved in December.
- **ADR-0015 asks for a lock file** that the stands and the servers install from,
  and makes its digest a part of the version. It is not built yet, and that
  record says nothing of CI, nor of how the file is updated.
- **One file can hold every target** (measured 2026-12-31 with
  `uv pip compile --universal`, from Python 3.10): 112 packages for `dev`, `ui`
  and `zeiss`, 33 of them with more than one version, chosen by the Python or the
  system. With `detect` and `serve` it holds 164, and none of the 112 changes.
- **pip reads that file as it is**, with `-c`. On a Mac, pip run by Python 3.10, 3.11
  and 3.13 resolved `.[dev,ui]` to the file's versions only. For the systems and
  Pythons of the five test jobs, `uv` did the same from the packages' metadata.
  Nothing was installed on Windows or Linux for this.
- **Dependabot** proposes the Python packages once a month, in one pull request.
  It has opened one since September (#729), which was closed without a merge.

## Decision

**One file, `constraints.txt`, at the root of the repository**, holds the exact
version of every package, for all the extras, from Python 3.10 on, on Linux, macOS
and Windows. It is the lock file of ADR-0015. `uv` writes it; nobody edits it by
hand, and nobody needs `uv` to install.

**Everybody installs from it**: CI, the repeat-test workflow, `worktree.py setup`,
the microscope PCs and the servers.

```text
pip install -c constraints.txt -e ".[dev,ui]"
```

**`pyproject.toml` keeps its ranges.** They say what the code supports; the file
says what is installed. A cap is written there only when the code does not work
with a release (`typer<0.29`, #398), never to protect CI.

**A pull request that changes a dependency changes the file with it**, and moves no
other package. The `lint & types` job fails when the file does not answer
`pyproject.toml`.

**An update is an issue.** Once a week, a scheduled run resolves the newest versions
and runs the full matrix on them, without touching `main`. When something moved, it
opens an issue, *Dependency update*, with the packages that moved and the tests that
fail. There is one such issue at a time: the next run rewrites it, as the nightly
does with its own.

- The lead of the stand track launches it when it suits, as any other issue. Its
  pull request carries the new file and the label `ci: full`.
- A release that needs work is held back in `pyproject.toml` and gets an issue of
  its own, so that the others do not wait for it.
- An open *Dependency update* does not stop the merges: `main` does not depend on it.
- A security alert on a package does not wait for the weekly run.

**Dependabot keeps the GitHub actions and leaves the Python packages**, which the
issue replaces.

## Alternatives considered

- **Caps in `pyproject.toml`**, as today. Each is written after the breakage it
  answers. A cap on every direct dependency would not have stopped
  `linkify-it-py`, which Panel brings.
- **Freeze CI only.** `main` would stay green while a new install on a stand takes
  what came out that morning, and CI would no longer show it.
- **One file per system and Python.** `pip` alone can write them (`pip lock`), each
  on its own system: five files that must move together.
- **`uv.lock`, and `uv` as the installer.** The same guarantee, with a new tool on
  every microscope PC and in every procedure.
- **Dependabot updates the file.** It would open a pull request a month, with no
  list of what fails before someone reads its CI. The owner asked for issues.
- **An update that merges itself when CI is green.** CI has no camera and no
  stage: what a new pymmcore does to a stand is seen at the stand.

## Consequences

- `main` turns red for a commit, and the commit is the one to read.
- A stand, a worktree and CI run the same versions, so a failure at a stand can be
  replayed on a laptop.
- **What is lost**: nothing arrives by itself any more, fixes included. If the issue
  is left open, the versions age and the next update is larger.
- A new release that breaks smc is seen within a week, in an issue, and not the same
  day on `main`.
- The install line grows by `-c constraints.txt`. Someone who forgets it gets
  today's behaviour, with no message.
- The build backend (`hatchling`) and `pip` are not covered by the file.
- **To build**, in one issue (#1253): the file, the install lines (CI, `worktree.py`,
  `docs/hardware/microscope-pc-setup.md` and the other pages that give one), the
  check in `lint & types`, the weekly run and its issue, and Dependabot's settings.
  #1001 then uses the file and no longer creates it.
- **On acceptance**, the line of ADR-0015 that gives the lock file to #1001 is read
  with this record.
