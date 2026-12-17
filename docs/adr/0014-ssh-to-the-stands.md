# 0014 — SSH to the stands: read-only first, then steps opened one at a time

- **Status**: **accepted** 2026-12-16 by the owner (note on #1010: "Accepted as written. Both stands stay at step 0; step 1 opens per stand only after the gate and the `command=` measurement at the stand.")
- **Date**: 2026-12-14
- **Issue**: #1010

## Context

- **The guide and the operator.** A hardware session is walked by a guide
  (a Claude session on a laptop beside the stand, the owner's preference)
  and an operator at the stand. The rule "the operator types; the session
  reads" (`/hardware-session`, *During* §1) keeps the person who presses
  Enter the one looking at the objective.
- **SSH since 2026-11-15.** The owner proposed SSH from the laptop to the
  stand's PC (fewer copy-pastes, exact logs) and decided **read-only
  first**, to be widened "petit à petit". The rule lives only in the skill
  (*Before* §12): read files, `git log` and `git status`, `scp -r` into new
  folders, one `smc doctor` while nothing else holds the stand. Every
  command that moves anything is typed by the operator.
- **What it has done.** Ti2-E sessions 5, 6, 7 and 9 and Observer 7
  sessions 1 and 2 used it. `smc doctor` over SSH exits 0 on the Ti2-E:
  PVCAM and the hub load from an SSH session (#550). `scp -r` brought back
  1.3 GB in 95 s (session 5). Session 9 read the page's log and the run
  document over SSH while the page ran (#884). On the Observer 7 the
  operator's console is a Remote Desktop session, and a file pasted through
  it arrives with CRLF endings (#881, F8).
- **What still costs.** Every read of the stand's state (`smc z get`,
  `smc autofocus get`, `smc objective get`) is typed by the operator and
  pasted back by hand. The guide compares every Z the operator pastes with
  the command before it (*During* §2); session 8's notes took a jog's
  target for its read (#836, F14). The page's own log (#639) will cover the
  page, not the consoles.
- **The lifecycle has failed four times in the seven sessions since it was
  installed.** Session 6: the laptop left the network with `sshd` and its
  rule in an unknown state (#620). Session 7: they stayed open after the
  laptop left (#737, F22). Session 8, which used no SSH: `sshd` ran all
  day, set to `Automatic` (#836, F7). Observer 7 session 1: a temporary
  key stayed in `administrators_authorized_keys`; its "expires 2026-12-09"
  was a comment, not an `expiry-time` option (#881, F12; #966). A
  reinstall of the OpenSSH server resets the rule to the `Private` profile,
  and port 22 then times out (sessions 5 and 7).
- **A console read loads the stand.** Each `smc` command loads the
  configuration. A load fails now and then on the Ti2-E (#411); a console
  command is refused while the page holds the stand, and the refusal names
  the camera, not the page (#836, F1). The Observer 7 logs into MTB on each
  load and once hung at logout (#966). Whether a load over SSH changes
  anything on a stand has been measured for `smc doctor` on the Ti2-E only.
- **The page is not a network service.** It listens on `localhost` with no
  login; whoever reaches the port can move the stage. A desk reaches it by
  Remote Desktop; an SSH tunnel is untried (`docs/ui/plate-page.md`).

## Decision

**SSH reach grows in steps, and each stand is at one step.** A step is
opened for one stand by a small PR of `/hardware-session` (and of the
stand's `docs/hardware/<stand>.md`), which the owner, lead of the stand
track (ADR-0010), merges after a session at the step below that met no
finding against it. A step is closed the same way, or on the day by the
operator, who stops `sshd`.

| Step | The guide may, over SSH | Opens when |
|------|-------------------------|------------|
| **0** | read files, `git log`, `git status`; `scp -r` into new folders on the laptop; `smc doctor` while nothing else holds the stand | now (the rule of 2026-11-15) |
| **1** | step 0, and the smc commands that read and move nothing: `version`, `profiles`, `devices`, `stage get`, `z get`, `autofocus get`, `autofocus offset` with no `--to` or `--floor`, `objective get`, `list` and `offset`, `condenser get` and `list`, `light get`, `presets list` and `show`, `dataset show` and `check` | the operator has watched each of them run once over SSH on that stand, with the stage, Z, the objective, the condenser, the light and the autofocus read before and after and unchanged |
| **2** | step 1, and the commands that act on the stand or the sample (`move`, `jog`, `set`, `engage`, `offset --to`, `light on`, `snap`, `run`), each one approved in the moment by the operator at the stand | step 1 has held for a session on that stand, and the session's checklist names the steps that use it |

What holds at every step:

- **The operator stays at the stand.** At step 2 the guide's laptop is in
  Claude Code's ask mode for every SSH command, never auto mode. The
  operator reads the command in the prompt and approves it while looking at
  the objective, not from Remote Desktop in another room. The layer's guards
  are unchanged: the guide never sends `--force`, never widens a bound, and
  never works around a refusal.
- **The stand decides what it runs.** From step 1, the session's key
  carries a forced command (`command=` in `administrators_authorized_keys`)
  that runs a gate on the stand's PC; the gate runs only the commands of the
  stand's step, and `scp`. What the stand accepts does not depend on what
  the laptop sends. Step 0 keeps the laptop's discipline and the operator's
  eye, as today.
- **Out of every step**: serving the page over SSH or tunnelling its port
  (it has no login); `pytest -m hardware` (ADR-0005: a human at the
  microscope); anything that writes on the stand's PC (its checkout, a
  profile, a driver, `install-driver`, `config build`). These stay the
  operator's.
- **The service's lifecycle is a rule with checks.** `sshd` is set to
  `Manual`. The firewall rule is enabled at a session's start with
  `-Profile Any -RemoteAddress <the laptop's address>`, and disabled at its
  end. A session's key carries an `expiry-time` option of the session's day
  and is removed on the line that stops `sshd`. The guide checks that port
  22 no longer answers before the laptop leaves the network; if the laptop
  leaves first, the operator gets the commands in the chat. Every session
  report's *SSH* section records the service, the rule and the key as found
  and as left, also in a session that used no SSH.
- **Nothing of the access is published.** The stand's address, its
  account and the laptop's address stay in the chat and out of notes,
  issues and the repository.

The stand's step is written in the *SSH* section of its
`docs/hardware/<stand>.md`. On 2026-12-14 the Ti2-E and the Observer 7 are
both at step 0.

## Alternatives considered

- **Codify read-only, no steps.** The present rule becomes the decision and
  any widening is a new ADR. Lost: the owner's direction is to widen, and
  the reads of state, which carry no risk once shown harmless, would stay
  copied by hand.
- **Open moving commands over SSH now.** The fewest copies at once. Lost:
  it ends "the operator types" before a console read has been shown to
  change nothing over SSH on each stand (#411, #836 F1, #966), and the
  first evidence would come from an incident.
- **One step for all stands.** Simpler to track. Lost: the stands differ
  in what a load does (PVCAM and the Ti2 hub; an MTB login that once hung
  at logout), and what the Ti2-E has shown says nothing about the
  Observer 7.
- **No SSH: the guide on the stand's PC.** Allowed but not recommended
  since 2026-12-07 (#836): no `gh`, notes copied beforehand, a shell that
  can reach the stand held back only by a deny rule. It stays the fallback
  when no laptop can be there.
- **The page's session log instead of SSH (#639).** Complementary: it
  covers the page, not the consoles, the files or the scan folders of
  several GB.
- **Enforce each step on the laptop only** (permission rules on `ssh`
  command lines). Lost as the sole guard: a rule on a command line is
  matched by prefix, and the line that reaches the stand is the laptop's to
  write. The gate on the stand holds whatever the laptop sends.

## Consequences

- `/hardware-session` *Before* §12 is rewritten around the steps: the
  stand's step, its list, and the lifecycle checks; CLAUDE.md's
  *Hardware sessions* line points to this record.
- Step 1 needs a gate on each stand's PC (a small script and a key line,
  kept in the repository with its test on the allowed and refused lines),
  and one measurement before it is trusted: whether Windows OpenSSH applies
  a key's `command=` and passes `scp` (and SFTP) through it. Until that is
  measured at the stand, step 1 does not open.
- The guide reads the state it checks rather than reading it from the
  operator's paste: the Z comparisons of *During* §2 come from `smc z get`,
  not from a pasted line.
- A session at step 2 is slower to set up (ask mode, the checklist's
  marked steps) and faster to run. The operator still sees every command
  before it runs.
- One more fact per stand to keep current: its step. A reinstall of the
  OpenSSH server or a new key procedure closes the stand back to step 0
  until the gate and the rule are checked again.
