# Architecture decision records

Decisions that shape this project, one file each, numbered in the order they
were made. A record is never edited once **accepted**: a change of mind is a
new record that supersedes it. That is what makes the folder useful two
years from now — it says not just what we do, but what we chose *against*
and why.

| # | Title | Status |
|---|-------|--------|
| [0001](0001-record-architecture-decisions.md) | Record architecture decisions | accepted |
| [0002](0002-pymmcore-plus-as-the-hardware-core.md) | Python, Micro-Manager and pymmcore-plus as the hardware core | accepted (amended in part by 0013) |
| [0003](0003-capabilities-roles-and-profiles.md) | The abstraction layer: capabilities, roles and profiles | accepted |
| [0004](0004-plugin-architecture.md) | Tools are plugins over capabilities | accepted (amended in part by 0013) |
| [0005](0005-testing-strategy.md) | Testing strategy: simulator first, hardware by session | accepted (amended in part by 0009) |
| [0006](0006-user-interface.md) | User interface: one simple interface for every microscope | accepted |
| [0007](0007-non-micromanager-hardware.md) | Hardware without a Micro-Manager adapter (Zeiss MTB, Viventis) | accepted (2026-11-16) |
| [0008](0008-repository-workflow.md) | Repository workflow: issues, branches, PRs, CI | accepted (amended in part by 0009, 0010) |
| [0009](0009-light-ci-full-nightly.md) | A light CI on pull requests, the full matrix every night (amends 0005, 0008) | accepted (amended in part by 0010) |
| [0010](0010-two-tracks.md) | Two tracks in one repository: the stand track and the analysis track (amends 0008, 0009) | accepted |
| [0011](0011-where-the-models-run.md) | Where the models run: one detector interface, local or served by imaging-server-kit | accepted |
| [0012](0012-the-operators-tool.md) | The operator's tool: a simple page beside the bench (amends 0006) | accepted |
| [0013](0013-time-lapse-loop-and-tracker-protocol.md) | The time-lapse loop and the tracker protocol: smc owns the loop, LiLiTTool is a library (amends 0002, 0004) | accepted |
| [0014](0014-ssh-to-the-stands.md) | SSH to the stands: read-only first, then steps opened one at a time | accepted |
| [0015](0015-process-layer-over-imaging-server-kit.md) | The process layer: any frame process local or served, ordered targets, local catch-up, the server's code kept in step (amends 0011) | accepted |
| [0016](0016-what-the-tool-keeps-of-its-user.md) | What the tool keeps of its user: a journal that is deleted, labels that travel with the images, nobody named | accepted |
| [0017](0017-frozen-dependencies.md) | The dependencies are frozen in one file, and an update is an issue (builds on 0009, 0015) | proposed |

## Statuses

`proposed` → `accepted` | `rejected` → later `superseded by NNNN` or `deprecated`.
An accepted record that a later one changes in part, without replacing it,
reads `accepted (amended in part by NNNN)`; the later record's *Amends* line
says which parts.

## Template

```markdown
# NNNN — Title

- **Status**: proposed | accepted | rejected | superseded by NNNN
- **Date**: YYYY-MM-DD
- **Issue**: #N

## Context
What forces are at play. Facts, not opinions.

## Decision
What we do. Present tense.

## Alternatives considered
Each with why it lost.

## Consequences
What becomes easier, what becomes harder, what we must remember.
```

Propose a decision by opening an *Architecture decision* issue, then a PR
adding the record with status `proposed`. The PR review is the discussion;
merging with status `accepted` is the decision.
