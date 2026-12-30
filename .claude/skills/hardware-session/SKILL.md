---
name: hardware-session
description: Prepare a session at a real microscope (pre-flight checklist, exact commands, safety), rehearse that checklist on the stand's rough demo before the visit, and afterwards turn the raw log into a Hardware session report issue plus follow-up issues, tests and profile entries. Use before and after any visit to a stand, and between them to rehearse.
---


# /hardware-session <microscope> [before|rehearse|during|after]

Hardware is only ever driven by a **human present at the stand**. From a
development machine you prepare and you write up; you never run
`pytest -m hardware` or move an axis. `rehearse` runs on a rough demo stand,
never on a real one (*Rehearse*).

## Before

Produce a one-page checklist for the operator:

1. Goal and the issues it unblocks. Order the steps by what they unblock
   and say which can be dropped: a visit cut short then still gives the
   most (Ti2-E session 2, #334, ended before steps 6–8).
   - **Step 0 reads the PC before any step assumes it**: the OS build, the
     vendor stack's version and the folder of each file the profile names
     (`[zeiss] mtb_api_dll`, the Ti2 SDK), the checkout and its commit,
     Python, Micro-Manager. They are compared with `docs/hardware/<stand>.md`.
     Where they differ, step 0 says stop, and the checklist carries an
     install-from-zero block for that case (`docs/hardware/microscope-pc-setup.md`
     §1, with the stand's extras). Zeiss session 1 found the PC reinstalled a
     week before: Windows 11, no git, no Python, MTB 3.14 on .NET 8. A
     checklist written for September's PC lost the day to the install and to
     two fixes (#881, F1–F3, #873, #878).
   - **Step 0 also looks for visits that nobody reported**: `git reflog` on
     the stand, the newest `session*` folders and scan folders. Ti2-E session
     10's checklist took session 9 for the last visit, and two had run since:
     its folder names were taken, and what they had measured was not in it
     (#1049, F1). The prep asks the owner the same question.
2. Power-on order and vendor-software state (NIS-Elements / ZEN / Ti2
   Control closed; Ti2: stand before controller; Observer 7: camera, then
   PC, then stand: the camera must be on before the PC, the owner's word;
   the checklist had said PC first, #966, F2).
3. `smc doctor --config <cfg>` (or `--profile`), expected output. Load a
   `.cfg` only if both checks print nothing: a `System`/`Startup` preset
   runs on every load, `--dry-run` included (#78), and so does a device
   property set during loading.
   ```bat
   findstr /n /i "ConfigGroup,System,Startup" <cfg>
   findstr /n /i /r "^Property," <cfg> | findstr /v /i /c:":Property,Core,"
   ```
   Not `findstr /i /r "^Property,[^C]"`: with `/i` the class ignores case
   too, so it skips every device whose label starts with C or c (a
   `CondenserTurret`).
4. Contract tests: `pytest -m hardware --profile <name> tests/contracts -x`.
5. The specific checks, each as a command with expected result and the
   safety note (clearance before any Z or turret move; jog guard on).
   Expected results are copied from a previous session's log, the design
   doc or the code, never written from memory: session 6 expected role
   names in the STOP note, which names device labels (#620). A map click is
   refused while Live runs, by design: the checklist ends Live before any
   drive from the map (#620, F1). A count is read on the commit the
   checklist runs on, or computed by the tool's own rule: session 7 expected
   19 tools where `f8d0452` registers 18, and about 460 fields at
   `coverage=0.3`, which is a fraction of the well's *width* and gave 169
   (#737, F3). A turn's expected Z is read in the code too: session 8
   expected Z left at the drop height, and #776 brings it back to where it
   was plus the stand's step (#836, F4); after a scan it comes back from
   the last field's Z, not the well's centre (session 9: 10.6 µm under the
   lock, #884). What smc chooses (the
   registration's wells, a calibration's field) is written as its first
   try, not as the result: session 8 named B2, C5, B4 and smc registered on
   B5, C3, B3.
6. What to paste back: raw outputs, `smc version`, commit hash.
7. The console set-up of every step sets `SMC_PROFILE=<name>`: a command
   without `-p` otherwise opens the demo and says nothing (Ti2-E session
   1, #208: a snap meant for the Prime 95B came from the demo camera).
   The console of every step that is not redirected to a file is saved
   before it is closed (title bar, *Edit → Select All*, Enter, then paste
   into `terminal.log`), so the console comes back as well as the notes.
   - Every console block sets every variable its commands use (`SC`, `W1`,
     `W2`, `CAL40`, …): a variable set in another console is not there, and
     `cmd` passes `%W1%` literally (Ti2-E session 6: `wells not
     understood: '%W1%', '%W2%'`, a `failed` stage written).
   - When two consoles hold different folders (`SC`), each console's title
     says its folder (`title SC=…`) and every step names its console: a
     reuse typed in the wrong console ran on the practice run document and
     left its calibration `failed` (#620, F15; #626).
   - Every start of the page, and every rerun of a redirected command, writes
     to a **new** file name (`page1.log`, `page2.log`, …; `offsets-run2b.log`):
     `>` overwrites. In Ti2-E session 7 the afternoon's start of the page
     reused `page1.log`, and the morning's console (two calibrations,
     `plate-walls`, the 40× scan, the Results) is lost; a rerun of
     `objective-offsets` overwrote its first log (#737).
   - Every console's set-up runs `chcp 65001`: `type` of a log that smc wrote
     in UTF-8 otherwise shows `µ` as `┬Á` and `✗` as `Ô£ù` (#737). It works
     in `conhost` (Ti2-E sessions 8 and 9), and at Zeiss session 1 `type` of
     smc's logs showed `✓` and `µ` as written (#881, F11).
   - Every path under `%USERPROFILE%` is quoted: the Ti2-E account's home
     holds a space, and `dir %USERPROFILE%\.smc\…` split in two and read
     "cannot find the path", a false stop of 4 min (session 9, #884, F2). An
     unset variable is printed as typed in `cmd`: `echo [%SMC_STAND_DATA%]`
     reads `[%SMC_STAND_DATA%]`, not `[]` (F1).
8. Every item left over from earlier notes on the session issue goes
   into the checklist, or is marked as left for later.
9. Ask the owner what is on the stage before writing wells, coverage or
   wall positions: the plate type (and its brand, if known), or a dish.
   Ti2-E session 2 met a 24-well plate where the checklist assumed a
   96-well one. Ask too what is **in** the wells, well by well: cells,
   beads or debris, medium or dry. Step 1 of the checklist has the operator
   confirm it at the stand. Ti2-E sessions 3 and 5 assumed cells and had
   none (#550, F5), and a wet well and a dry one do not behave alike (#539,
   #548). Step 1's state read also names the condenser module per objective
   (Ti2-E: Ph1 for the 10×, N2 for the 40×, turned by hand, #628) and asks
   whether anyone worked on the stand since the last visit: the camera had
   been turned by 0.9° (Ti2-E session 6, #620, F4, F13). The stand is
   shared: step 1 expects another user's plate on the stage and any
   objective in place, and its first move takes the plate off and turns
   with the drop on the turn's line (Ti2-E session 7: a plate from the week
   before and the 40× in place, #737, F1, F4). When another user's
   checklist for the same day is on the session issue, the prep reads it:
   what it measures, what it keeps, what it leaves on the stand. Session 9's
   guide took the analysis track's `from_kept=true` checks for calibrations
   that had not reached the kept store (#884, F5).
   **Step 1's answers gate the first step that uses the sample**: the guide
   gives that step only once what each well holds and who worked on the
   stand are written down. Session 8 never recorded either: the camera had
   turned by 0.93°, and the walls' dim insides could not be traced to the
   wells' state (#836, F10, #837).
10. Right after any switch-on of an autofocus that drives Z to its
    offset's plane (the Ti2-E's PFS, from smc or from the stand's own
    button), the next line of the checklist reads Z and compares it with
    the focus found by eye, before anything else runs. It says what to do
    if Z moved: switch the autofocus off with the stand's button, then
    write down both values. The jump went unnoticed in Ti2-E sessions 1
    and 2 (+235 µm, +206.6 µm; #205, #331).
    - A by-eye focus at the higher objective is the **first** sharp plane met
      coming **up** from below the glass. The line after it compares it with
      the lower objective's by-eye focus at the same field, against the
      stand's known difference (Ti2-E: the 40×'s glass plane is under the
      10×'s focus, 23 µm in session 7, 60 µm in session 5). A difference of
      the wrong sign is a **stop**, not a question: in Ti2-E session 7 the
      40×'s focus read 27 µm *above* the 10×'s, the session went on, and the
      scan and its NIS list were taken 47 µm above the glass (#731, F10,
      F16).
    - The lower objective's by-eye focus is written into a variable
      (`Z_eye10`) and **every later focus at that objective in the same
      well is compared with it at once**, within ±15 µm, the recipe's
      included. Session 8's recipe locked and mapped at the 10× 80 µm under
      the morning's focus, on a plane with debris and no cells. Only the
      40×'s start check saw it, 70 min later (#836, F16, #840).
    - Under a lock, the plane is compared by its **offset** too: once the map
      is written, the guide reads the frames' `pfs_offset` in the run
      document and compares it with the last offset on cells **of the same
      plate, at the same visit**, within ±50 units (Ti2-E at the 10×: 0.1575 µm
      a unit). Z under one offset differs from well to well (13.6 µm across
      one well), and the offset does not.
      **Never with another plate's offset**: the cells' offset was 7466–7556
      on three visits and 7812–7858 at the next. Session 10's guide trusted
      the old band against the operator's eye, and had the first well locked
      about 56 µm too low (#1049, F10, #1047). On a new plate the references
      are the eye's Z and, better, the 40×'s focus plus the turn's step (F15).
    - Where the 10× focus is hard to judge, the criterion given to the operator
      is: the rings around small objects close, and the dots are smallest.
      "Find the sharp plane" took 25 min in session 10, and this one about
      2 min (#1049, F6).
    - Before *go on* at the 10× ask, the guide reads `locked` on the strip.
      Without a lock the recipe locks from the floor, 1.2 mm under the cells,
      and then says that the plate moved (#1045). Until it is fixed, three
      refusals of the plate check in a row are read as this.
    - On the tool at `/` the 10× Live frame is 520 px high, with no
      *Enlarge* (#885): the operator zooms with the mouse wheel before
      naming Z_eye10. In session 9 the owner could not tell a 10× focus on
      it, and stepped through the cells' plane without seeing it (#884, F3).
    - After NIS-Elements (or any vendor program) has held the stand, the
      next smc step is `smc autofocus get` and `smc autofocus offset`. NIS
      leaves PFS **on** and its own offset: Ti2-E session 7 read `autofocus
      on, not locked` and the 40×'s offset at 8 (#737, F18, F19). PFS is
      switched off (`smc autofocus disengage`, or the stand's button) and the
      offset written down before anything else runs.
11. **Commands are typed in Windows `cmd`, as written** (Ti2-E sessions 5
    and 6, #550, #620):
    - Every value is a number, never a placeholder: `<Z − 200>` was typed
      as it stood, and `<` and `>` are redirections (F9). Where a value
      comes from a read at the stand, the line says so and the guide gives
      the number.
    - A duration is timed with delayed expansion,
      `cmd /v:on /c "echo !time! & <command> & echo !time!"`. A plain
      `echo %time% & … & echo %time%` prints the same time twice (F1).
    - The drop that clears a turn sits on the turn's own line, so that the
      turn runs only after it: `smc z move 3720 && smc objective set
      "3-Plan Apo LmbdD0.25 40x" --confirm` (F16).
    - A long `-v` run is redirected to a file under `%S%`. The result is
      read from the run document or from the file's last lines, not from the
      scrolled console, where the owner could not find it (session 6, #620,
      F10).
12. **SSH, read-only, where the stand has it** (the Ti2-E since session 5,
    the Observer 7 since its session 1; owner decision 2026-11-15):
    - **At the start**, the guide gives the operator the whole line with
      its laptop's current address written in (`ipconfig getifaddr en0`),
      in the chat and never on GitHub. The operator runs `Start-Service
      sshd` and `Set-NetFirewallRule -Name OpenSSH-Server-In-TCP -Enabled
      True -Profile Any -RemoteAddress <the address>`. `-Profile Any` is not
      optional: a reinstall of the OpenSSH server resets the rule to
      `Private`, and port 22 then times out from the laptop (Ti2-E sessions
      5 and 7, #737, F2).
    - **At the end**, the operator runs `Stop-Service sshd` and
      `Set-NetFirewallRule -Name OpenSSH-Server-In-TCP -Enabled False`,
      and the guide checks that port 22 no longer answers, before the laptop
      leaves the stand's network (*During* §5).
    - **Over SSH the guide may only:**
      - read files, `git log` and `git status`;
      - run `smc doctor` while nothing else holds the stand;
      - `scp -r` folders into **new** folders on the laptop.
    - smc over SSH is prefixed with `set PYTHONUTF8=1&&`, or `✓` and `µ`
      arrive in the console's code page (F18).
    - `-p` is an option of each command, not of `smc`: `smc doctor -p
      nikon-ti2` works and `smc -p nikon-ti2 doctor` is refused. Over SSH
      prefer `set SMC_PROFILE=<name>&&` (session 6, #620).
    - Every command that moves anything is still typed by the operator.
    - Where the guide runs on the stand's PC (Ti2-E session 8), no SSH is
      needed, and the first and last steps still read `Get-Service sshd` and
      the rule's state. Session 8 found `sshd` running and set to
      `Automatic` all day (#836, F7). `Stop-Service` and
      `Set-NetFirewallRule` are PowerShell commands: typed in `cmd`
      they fail (`'Stop-Service' is not recognized`), so the line names the
      shell, and the guide reads the result.
    - A key added for one session is removed in the checklist's last step,
      on the line that stops `sshd`. Zeiss session 1 left a temporary key in
      `administrators_authorized_keys` (#881, F12).
    - The checklist reads each key by its **last** 60 characters, the key's
      end and its comment. Every `ssh-ed25519` key starts with the same 37
      characters, so session 2's read of the first 48 showed too little of
      each key to tell them apart. An "expires" in a comment is not an `expiry-time` option, so
      such a key still works (#966, F1).
    - Where the operator's console is a **Remote Desktop** session (the
      Observer 7, #881, F4), a file pasted through it arrives with CRLF line
      endings. Its sha256 then differs from the guide's copy (F8). The
      checklist gives each file's hash for CRLF too, or the file comes by
      `git pull` from a pushed branch, never by the clipboard.
13. **A lock set with the knob** (the Ti2-E's PFS: under a lock the page's
    Z buttons relock to the offset's plane, and the layer refuses an offset
    move; #836, F14):
    - The operator is **at the stand for every lock step**: a remote
      operator cannot set it. Session 8's recipe waited 52 min at its 10×
      ask.
    - The floor is written right before the first lock, with **no turn in
      between**: every turn to the 10× restores 9370, and the page then
      refuses *Autofocus on*. Session 8 typed the floor three times (F11).
    - After the knob, Live is held 5 s, hands off, before *End live*, so
      that smc reads the last offset. Session 8's knob ended 11 units past
      the last read, and the page refused to engage there (F19).
    - A lock is made at the recipe's ask, not before it: the recipe's drive
      to the well switches a lock off (m2 §12.2 D2), and session 8 lost 2 min
      of knob that way.
14. **A stand driven through MTB 3.14** (the Observer 7):
    - Every smc process logs in and out, and MTB starts and stops the whole
      stand for it: about 12 s per command (#966, F7). The time plan counts
      it.
    - A logout can hang MTB (#966, F8, #967). The Python process then does
      not exit, and Ctrl-C does not reach it. MTB accepts no new client. A
      login to such a server is bounded too (#1039): it gives up after 60 s.
    - **`MTB STUCK` in a command's output is the sign.** The guide searches
      every command's output, whole and not only its last line, for those words:
      the ERROR of a hung logout comes 20 s after a correct result, as the last
      of many lines, and a redirected log hides it (session 3 missed the first
      one, #1039). smc prints, after `MTB STUCK`, the recovery block (the same
      block is in `docs/hardware/zeiss-observer7.md`), which is pasted **as it
      is** into an administrator PowerShell on the stand's PC: it stops
      `ZISProtocolServerx64` and the service, waits for the service, the process
      and the pipe to be gone (1 to 2 min: `Stopped` comes about 15 s before the
      old process and its pipe end, #1036), then starts the service. Never
      `Restart-Service`: the new instance crashed on the old pipe (exit 1067) and
      the recovery took 15 min in session 2. The guide reads each result over
      SSH. A service that was already `Stopped` (the diagnosis of a refused
      login) is started by hand. The block has not been run at a stand yet: the
      first time it is, the write-up says what changed.
    - **A console that has not come back 2 min after its last line** is
      treated as a hang too, whatever it printed.
    - **`exit code 1` after a correct result is a hang** (#980's ERROR, and the
      stuck login's, #1039): look for `MTB STUCK` in what it printed. After a
      hang the next command on the PC says `MTB STUCK` before it connects (a note
      left by the process that met it, cleared by a login that returns), and
      waits at most a minute for a stuck server.
    - **After a hang, nothing is typed or pasted in the stand's console until
      the recovery is over**: a line that waits there runs as soon as the
      console comes back. In session 3 a `smc stage move` ran during the
      recovery, and was refused only because MTB was stopped.
    - The touch screen shows Z. The operator reads it beside `smc z get` at
      the start and after every turn. The two agree until the first turn
      after a power-on; after it smc's Z is absolute (#968, explained in
      `docs/hardware/zeiss-observer7.md`). The first turn is made early,
      with nothing on the stage, and a Z from before it is never used after.
    - **XY restarts at each power-on** (#1038), and rows go toward +Y
      (#1037): no XY from another day goes into a checklist, and only the
      registered row is scanned until #1037 is fixed.
    - **Focus is found at the 10×, then carried to the 5× by the turn.** By
      eye at the 5× it was 142 µm off, and 98 fields were taken out of focus
      (session 3, F13). A snap at the scan's Z is looked at, full size,
      before the scan starts.
    - By-eye steps lose the TL light at every smc command, which closes the
      shutter at its start and end: the checklist says so, and the light is
      reopened at the stand after each read (or XY is read on the touch
      screen, once it is shown to agree with `smc stage get`).
    - A program of the vendor is named by its full path. Session 3's
      "MTBMonitor in the Start menu" led to *MTB2011 Configuration*, which
      edits the stand's description (F6).
15. **The draft is checked before it is posted**: `.venv/bin/python
    scripts/dev/rehearse.py check <draft>` reads the checklist for a command, an
    option, a plugin or a plugin parameter, a screen, a recipe step or a variable
    that the tool at the commit lacks, and its findings are fixed first. It needs
    no rough stand, so a stand that has none gets it too. The checklist writes a
    screen as ``the `choice` screen`` and a recipe step as ``step 12
    (`calibrate-scan`)``: that is how the two checked classes are written. Ti2-E
    session 6's `%W1%` and `smc -p nikon-ti2 doctor` are the two cases it was written
    for, both met at the stand.
16. **The note ends with its next step.** When `rehearse.py rough <stand>` prints a
    profile, the last line is `Next: /hardware-session <stand> rehearse (rough
    stand: <profile>), a fresh session after the last merge`. When it exits 3, the
    last line is `no rough stand for <stand> yet: no rehearsal`.

## Rehearse

`/hardware-session <stand> rehearse` walks the checklist that `before` posted, on the
stand's rough demo, before the visit. It finds what the tool at a commit cannot do: a
command that is not there, a count or a text that changed, a screen that was renamed, a
variable that no line sets. It cannot find what only the real devices do. **A rehearsal
is never run at a stand and never replaces the pre-flight** (*Before* §3, §4, §12), and
it is not run in a lane (`lane.py` stops at any `/hardware-session` step): it is a fresh
session of the lead's, Sonnet, run **after `before` has posted its note and after the
last merge**, so that it runs the code the visit will pull. It takes the stand's note
only when that note ends on `Next: /hardware-session <stand> rehearse` (*Before* §16).

1. **Isolate.** One worktree and its own `.venv` (`python scripts/dev/worktree.py
   setup`), on `origin/main` fetched as `/develop` step 5 says (the refspec
   writes the ref, so it is today's `main` and not the one of the last fetch that
   wrote it): the rehearsal runs the code of `main`. Never on a
   stand's PC, never with a real profile. Every `smc` line runs with
   `SMC_PROFILE=<the profile `rehearse.py rough` prints>` exported, any `-p` /
   `--profile` / `set SMC_PROFILE=` of the line replaced by it, `PYTHONUTF8=1`, and
   the run folders under the scratchpad (`%S%` and `%SC%` become folders there, `\`
   becomes `/`). `smc` is the worktree's `.venv/bin/smc`, and a Bash call is a fresh
   shell, so the two variables are the prefix of each call: `SMC_PROFILE=<profile>
   PYTHONUTF8=1 .venv/bin/smc z get`. Never `pytest -m hardware`.
2. **Take the checklist and read it.** The script reads and checks and **never runs**:
   a checklist is written for `cmd` on a Windows PC, and turning a line into one that
   runs on the laptop is a judgement (which value, which label, which path), so the
   session does it, line by line, and writes what it mapped in the verdict.
   ```text
   .venv/bin/python scripts/dev/rehearse.py rough <stand>
   .venv/bin/python scripts/dev/rehearse.py fetch <stand> --out <scratchpad>/checklist.md
   .venv/bin/python scripts/dev/rehearse.py check <scratchpad>/checklist.md
   .venv/bin/python scripts/dev/rehearse.py lines <scratchpad>/checklist.md
   ```
   - `rough` prints the profile, by its file's name, which is what `SMC_PROFILE` and
     `-p` take (exit 3: no rough stand, so no rehearsal: stop).
   - `fetch` writes the newest `## Note (hardware session prep` of the stand's
     session issue (#198 for the Ti2-E, #27 for the Observer 7; `--issue N` for
     another) and prints its URL on stderr.
   - `check` prints one finding for each line that names what the tool lacks, and
     exits 1 when there is any. A finding is **failed** at once, whoever is wrong. Its
     last line names the fences it read as output (a language that is not a shell's:
     a `yaml` fence is one) and says when it read nothing: read it, a clean answer
     over a checklist it did not read is no answer.
   - `lines` is what it read, as JSON: the ids the verdicts use (`L316`), their
     sections and their kinds (`cli`, `python`, `pc`, `plumbing`, `unknown`; the
     session classifies an `unknown` one). It reads fenced blocks and inline code
     spans only: a command in a table cell or a screenshot is not in it, and the post
     says how many lines the checklist has that it lacks, if the session can tell.
3. **The CLI half.** Each line of kind `cli`, `python`, `pc` or `unknown`, in the
   checklist's order, is run as written on the rough stand, with the values mapped.
   A label, an absolute Z or an offset is a **value of the stand**: it is read on the
   rough stand (`smc objective list`, `smc doctor`, `profiles/<the profile>.toml`)
   and mapped, never copied. Two examples, measured on `demo-sample-rough` at
   `ad91bda`: `smc objective set "2-Plan Fluor 10x" --confirm` is refused (`has no
   position`: its labels are the demo's), and `smc z move 4150` is refused (`outside
   the soft limits [-1000.0, 1000.0]`), because the rough stand's Z is the Ti2-E's
   minus 4200 um (`smc.testing.rough_stand`, m1 §8 D13). There is no table of
   mappings here: it would drift from the catalogue. A line of kind `plumbing` has no
   verdict of its own: it is the session's translation.
4. **The tool half**, through the page, as `/ui-check` drives it: `scripts/dev/ui_snap.py
   --stand <the profile>`, once, in the background with its output in a file, and
   waited for with the bounded call of `/develop` step 10 on its
   `<out>/progress.log` (`/ui-check`, *Run*). It takes about 12 minutes: start it
   first and read the CLI lines while it runs. Each tool step of the checklist
   is matched to the state that does it. A step that no state reaches is walked by a
   Playwright script written for the occasion in the scratchpad, with `ui_snap.py`'s
   helpers, and **its text is quoted in the post**, so that the lead reads what was
   pressed. `ui_snap.py` serves only repository profiles with a fake stand, and the
   bench with `--dry-run`: a real profile is never served. Where the tool has the
   field editor (m5 §36), `before` writes its walk into the tool's section at the
   question `choice` (next and previous, a recentre by a click, a delete, an add,
   Save, then the Time line read), and the rehearsal walks it like any step. **A person who
   wants to see a screen for himself** serves the same stand with `python
   scripts/dev/walk_stand.py <the rough profile>` (`.venv/bin/python` in the rehearsal's
   worktree; `--port` to run beside the script), never with `smc ui -p <profile>` alone, on which
   no camera calibration is kept and the recipe ends at `calibrate-map` (#1215).
5. **Three verdicts, the words fixed.** Each numbered tool step and each line of kind
   `cli`, `python`, `pc` or `unknown` has one:
   - **passed**: the line ran as written, or with the mapped values the verdict
     names, and gave what the checklist expects;
   - **failed**: it ran and did not, or it names what does not exist; the output is
     quoted;
   - **needs the stand**, with its class, one of these and no other: (1) it reads or
     changes the stand's PC or its vendor software (the Windows build, hotfixes, the
     Ti2 SDK's folder, `sshd`, NIS-Elements, MTB, a `git pull` on that PC); (2) it is
     a person's act (the plate on, the knob, the objective watched from the side, the
     stand's own PFS button); (3) it is a value only the real devices give (an
     offset's number, the duration of a move or a scan, a pixel size); (4) it is what
     a known misbehaviour of the real stand does and no fake shows yet, with the open
     issue named.

   A line that is none of these and did not pass is **failed**, whoever is wrong: the
   checklist, the tool, or a fake that is missing. The issue says which. **A count or
   a text of smc's own output is read on the rehearsal's commit**, never excused as
   the PC's: `smc run --list` printed 22 lines at `ad91bda` where session 10's note,
   written at `152b028`, expected 20, so that line **failed** and the checklist is the
   thing to correct.
6. **The post and its issues.** `## Rehearsal (hardware session, <date>)` on the
   issue that holds the checklist (the one `fetch` read): the note's URL and the commit
   it names, the rough profile and the commit of `main` it ran on, one line `N lines: P
   passed, F failed, S need the stand`, and the sentence that a rehearsal is not a
   pre-flight. Then **Failed** (a table: line id, section, text, output, issue),
   **Needs the stand** (line id, text, class and reason), **Passed** (the ids, one
   line), and the findings of `check`. A rehearsal with nothing failed says so in its
   first line. **One issue for each cause**, named by every failed line it explains:
   `type: bug` when the tool or a fake is wrong, `type: chore` + `area: docs` when the
   checklist is (it is corrected by the next `before`), the `scope:` label of the
   stand, `priority: p1` when the line is in a step the visit's measure needs and
   `p2` otherwise, `Refs` the issue of the post and #1054, the line and its output in
   the body.

## During

A session that sits beside the operator at the stand and walks the
checklist with them, **on a laptop beside the stand: the default, and the
owner's preference**. Used for the first time at
Ti2-E session 3 (2026-11-10): it caught in the moment what sessions 1 and 2
had missed (a Z read against the by-eye focus right after a PFS switch-on,
an objective not seated, a plate whose pitch is not useq's).
**On the stand's PC** (owner decision 2026-12-07, after Ti2-E session 8,
#836): allowed, but not recommended, when a laptop cannot be there or cannot
reach the stand. It needs no SSH and reads the consoles at their source. A
shell on that PC can reach the stand, so these guards hold:
- **Before the guide starts**, the stand's checkout carries a deny rule in
  `.claude/settings.local.json`, never committed, so that the rule "the
  operator types" is enforced rather than kept by discipline:
  ```json
  {"permissions": {"deny": ["Bash(smc:*)", "Bash(python -m smc:*)", "Bash(pytest:*)"]}}
  ```
  The guide checks that the rule is in place before step 0. The operator
  runs every `smc` command, `smc doctor` included.
- `gh` is not on that PC, so the checklist and the session issue's notes
  are copied into `local/surveys/<stand>/session<N>-guide/` beforehand.
  Nothing is posted from there.
- The notes stay in `session<N>-guide/`, outside `session<N>/` (§4).
- `sshd` and its rule are read at the start and at the end, and are left
  stopped and disabled (*Before* §12).
- At the end, `session<N>/`, `session<N>-guide/` and the scan folders go to
  the laptop or the lab share as one archive, before the session ends
  (§5).

1. **The operator types; the session reads.** It never runs a command that
   reaches the stand, except the SSH reads of *Before* §12. It never widens
   a bound, never works around a refusal of the layer, and never decides a
   profile key outside the checklist's own procedure.
2. Read the checklist and the notes on the session issue (`gh issue view N
   --comments`) and `docs/hardware/<stand>.md` first. For each step: the
   exact command, the expected result, the safety reads it needs (Z against
   the by-eye focus, the soft limits, the objective in place, the PFS offset
   after a turn: the Ti2-E restores one per objective). Check what the
   operator pastes against them and say **go** or **stop** before the next
   step. After any probe that writes an autofocus offset, the objective's
   offset is set back to the stand's own value before turning away (Ti2-E:
   17794 at the 40×, 9370 at the 10×): the stand restores the last offset
   per objective, and session 6 left the 40× at 2 for the next users (#620,
   F8).
   - **Every Z the operator pastes is compared with the command before
     it**, and a miss of 1 µm or more is logged with both numbers. Session
     8's end reads landed 7–8 µm off nineteen times, and smc printed no
     warning (#838). Each turn's step is compared with the stand's known
     steps (Ti2-E: ±47.4 µm between the 10× and the 40×, ±8.7 µm between
     the 10× and the 4×). A step off by 8 µm brings the new objective 8 µm
     nearer the sample.
   - Before the first console command that reaches the stand, the guide
     checks that the page is not connected. In session 8 the page held the
     stand from 12:23 while C1's commands were refused, and the refusal
     named the camera, not the page (#836, F1–F3, #411).
3. On a blocking finding: record it with the raw lines, give the
   checklist's fallback if it has one, and move on; what has no fallback is
   left for the write-up, not improvised.
4. Keep `local/surveys/<stand>/session<N>-guide/notes.md` as a running log
   (step, time, command, outcome, finding `F<n>`). It sits outside
   `session<N>/`, which the copy from the stand brings back: session 3's
   copy erased its log. Remind the operator to save each console into
   `terminal<k>.log` before it is closed, the page's server console of
   every run of the page included, not only the first: session 6's
   afternoon one was not saved (#620). Name every file the operator saves
   (run documents, frames, Z-stacks) with its path.
   - The laptop's clock and the stand's differ: the notes take their times
     from the run documents' UTC stamps where they exist. Otherwise the
     time of each line is read from the laptop's clock (`date +%H:%M`),
     never estimated: the `~` times ran 30 min ahead in session 5 and up to
     30 min late in session 6 (#620). Zeiss session 2's notes put at "~11:10"
     steps that MTB's server log puts at 14:36–14:51 (#966). Where a vendor
     server logs each client (MTB's `MTB2011.log.xml`), the write-up takes
     each process's time from it.
   - A Z that differs from the last read, with no command known in between,
     is not written down as a drift until the operator has scrolled back in
     the **same** console. Zeiss session 2's 20 µm "drift" across a hang was
     a third `smc z jog -20` that the notes had missed (#966, F9).
   - A run document keeps only the last attempt of each tool: a refusal met
     several times is pasted into the log each time. Session 6's
     calibration refusals on cells survive only in the notes (#625).
   - The page's `-v` log carries no time on any line (#639): each page
     action is timed in the notes as it happens.
   - A jog line `z: move_by <d> µm to <T>` names the jog's **target** `T`,
     not where Z ended; the read comes on its own line. Session 8's notes
     took the targets for the relocks (#836, F14).
5. **Before the guide's laptop leaves the stand's network**, three things
   are done, because after it they cannot be (Ti2-E session 6, #620):
   - the put-back is confirmed with the operator: plate off, objective and
     its autofocus offset back to the stand's own value (§2);
   - the SSH service and its firewall rule are closed (*Before* §12);
   - the large scan folders are copied as each plate ends, not at the end.
   The laptop left at 16:59 with the 13 GB folder and the put-back unseen,
   and the VPN address could not reach port 22 afterwards.
   If the guide has to leave first, it hands the operator these three in
   the chat, as commands, and the checklist's last step carries them for
   the operator, not for the guide: in Ti2-E session 7 the laptop left
   after 16:08, `sshd` and its rule stayed open, and plate 2's folder and
   the consoles stayed on the stand (#737, F22).
6. At the end, write a **Summary for `/hardware-session <stand> after`** at
   the bottom of the notes: done, not done, the findings in order, what the
   findings unblock offline and what needs the stand again. File only the
   issues the owner asks for that evening (p0, the next visit's critical
   path), named in the notes so that the write-up does not file them twice.

## After

From the raw log the operator pastes:

1. File a **Hardware session report** issue (template) — raw log included,
   as excerpts with the account name, host name and serial numbers
   redacted: the repository is public, and the whole folder stays in
   `local/surveys/<stand>/`. Say which excerpts are summarised or
   translated.
2. Extract every finding into: a profile entry, a `FakeCore` test, a
   heuristic with a test, or a line in `docs/hardware/inventory.md`.
3. Open follow-up issues with the right `scope:` label; link them from the
   report.
4. Post a `## Note (hardware session write-up, <date>)` on every open
   issue the session measured something for, and on the session issue
   what is left for the next visit.
5. Read the saved consoles and the run documents themselves, not only the
   guide's notes. The page's server console of Ti2-E session 5 held 16
   objective turns and a whole scan that the notes never saw (#550, F19
   and step 14).
   - A cause the notes suspect is replayed on the frames or the reads
     before it becomes a follow-up's premise. Session 8's notes suspected
     the Z the walls were imaged at. The frames showed each wall sharp, and
     the detector's threshold at fault (#837).
   - **A message's cause is checked on the frames' own metadata** (Z, XY, the
     autofocus's state). "The plate moved" on 2026-12-09 was walls imaged
     1.19 mm out of focus (#1045). A text in a result can be old too: a reused
     calibration names the well of the day it was measured (#1048).
   - Visits with no report are written up with the next one, from their files,
     and said as such (#1049).
   - The timeline is taken from the run documents' events, failed passes
     included. `recipe_times.py` prints each step's recovery (a failed pass
     to its retry) and a `wall:` line that adds up to the run (#842); its
     count is of the asks answered only: the operator's jogs, Live starts
     and locks are in the page's console log, which has no times (#639), and
     are counted from it by hand.
6. Findings about the checklist or the commands go into this skill by a
   small PR.
