# The plate page as a service

On a microscope PC the [plate page](plate-page.md) can run as a Windows service, so
that it is there after a reboot and a logoff, at `http://localhost:5006/` (the
[operator's tool](tool.md); the bench is at `http://localhost:5006/bench`), without a
console left open. The service is the plain `smc ui` command, run by
[NSSM](https://nssm.cc/) as the lab already runs `nikon-control`'s dashboard. The
design is [`m5-web-ui.md`](../design/m5-web-ui.md) §7.

The page **starts with the stand closed** (see
[Connect and Disconnect](plate-page.md#connect-and-disconnect)): a service that starts
at boot, or restarts after a crash, never takes the stand from NIS-Elements or ZEN.
The stand is held only between **Connect** and **Disconnect** on the page.

The page listens on `localhost` only and has no login, as a service too. From a desk,
use the PC's remote desktop. Serving it from a lab server needs an ADR on
authentication first: it is not allowed until then.

## Install

From an administrator's command prompt, with `nssm.exe` on the `PATH`. The paths are
an example: the checkout in `C:\smc\smart-microscope-control`, its venv in `.venv`,
the site's profiles in `C:\smc\profiles`, the run document in `C:\smc\runs`, the log
in `C:\smc\logs`.

```bat
mkdir C:\smc\logs
nssm install smc-ui "C:\smc\smart-microscope-control\.venv\Scripts\python.exe" -m smc.cli ui -p nikon-ti2 --run-doc C:\smc\runs\run.json --port 5006
nssm set smc-ui AppDirectory C:\smc\smart-microscope-control
nssm set smc-ui AppEnvironmentExtra SMC_PROFILES=C:\smc\profiles SMC_STAND_DATA=C:\smc\stand-data PYTHONUTF8=1
nssm set smc-ui ObjectName ".\lab-user" "the account password"
nssm set smc-ui AppStdout C:\smc\logs\smc-ui.log
nssm set smc-ui AppStderr C:\smc\logs\smc-ui.log
nssm set smc-ui AppRotateFiles 1
nssm set smc-ui AppRotateOnline 1
nssm set smc-ui AppRotateBytes 10485760
nssm set smc-ui AppStopMethodConsole 30000
nssm set smc-ui AppNoConsole 0
nssm set smc-ui Start SERVICE_AUTO_START
```

Replace `lab-user` and the password, and keep the double quotes: `cmd.exe` reads an
unquoted `&`, `|`, `<`, `>` or `^` as its own. Quotes do not protect a `%`, which
must be doubled (`%%`) in a `.bat` file, and a password with a `"` cannot be quoted
at all: set the account with `nssm edit smc-ui` instead (its *Log on* tab), which no
shell reads.

`AppExit` is left at its default, `Restart`, with NSSM's throttle: a page that ends
alone is started again, closed.

## Start, stop, restart, remove

```bat
nssm start smc-ui
nssm status smc-ui
nssm stop smc-ui
nssm restart smc-ui
nssm stop smc-ui
nssm remove smc-ui confirm
```

Another profile or port is a change of its parameters, then a restart. The next **plate** is
not: *Start a new plate* on [the operator's tool](tool.md) makes the next run document
(`plate-<date>-<n>/run.json`, beside the one the service was given) in the running service, with
the stand held, so no `nssm set` and no restart sit between two plates. `--run-doc` is the
**default** of the first plate: the operator may type another folder for a plate on the tool's
plate screen (*Where the plate's files go* in [the tool](tool.md)), and the next plates are then
made beside that folder. A different run document for the service itself (another folder of runs,
to be the default of every first plate) is still a change of its parameters:

```bat
nssm set smc-ui AppParameters "-m smc.cli ui -p nikon-ti2 --run-doc C:\smc\runs\other.json --port 5006"
nssm restart smc-ui
```

## The double-click, beside the service

A lab member starts the operator's tool with a **double-click on the desktop**, with nothing to
type: a shortcut to `scripts\windows\smc-tool.bat` (made once per PC, see
[the PC's setup](../hardware/microscope-pc-setup.md#the-operators-tool-on-the-desktop)), which runs
`smc tool`. The design is [`m5-web-ui.md`](../design/m5-web-ui.md) §32. What the double-click does
depends on the PC's set-up, and it looks at the port first:

| Set-up | The double-click |
|---|---|
| **1. The service runs** (this page) | It finds the tool of this PC's stand answering on the port, opens its page in the browser, says so and ends: **its window closes by itself**. It starts nothing. |
| **2. No service** | It starts the tool **in its window** and opens the page when the tool answers (a few seconds: the window says so before anything is loaded). The tool lives as long as the window does. |

A **second double-click never starts a second server**. While the tool runs, in either set-up, it
opens the page of the first (the window of that second click closes by itself), and a start that
fails because a double-click was a moment ahead of it finds the first one's tool and does the
same. A port held by anything else is refused with a sentence and what to do: another stand's
tool, a program that is not the tool, a program that does not answer (the tool can be busy, so
it waits up to 30 s first).

### The stand file

The profile, the folder of the runs and the port are **not typed**: they come from the PC's stand
file, one small TOML file the installer writes once. Where it is, in this order: the option
`--file` of `smc tool`, the variable `SMC_STAND_FILE`, then `%PROGRAMDATA%\smc\stand.toml`
(machine-wide, so that the service's account, the expert's and the operator's read the same
file; `~/.smc/stand.toml` off Windows).

```toml
profile = "nikon-ti2"   # what `smc ui -p` takes: a name on the search paths, or the path of a .toml
runs = 'C:\smc\runs'    # an absolute folder: the run document is C:\smc\runs\run.json
port = 5006             # optional, 5006
journal = true          # optional, true: record the actions made on the pages (below)
```

- `journal = false` turns the record of the actions off: `smc ui`, and the service, which reads
  the same file, then write no `<stem>.journal.jsonl` and the pages do not say that they do
  ([what is recorded](tool.md#what-smc-records-of-your-actions)). The value is `true` or
  `false`, without quotes. **With no stand file the actions are recorded; a stand file that is
  there and cannot be read turns the record off**, with a line in the log that says why, so that
  a PC that switched it off is never recorded by mistake. **Before going back to an smc older
  than this key, take the key out**: that version refuses a stand file with a key it does not
  know, and does not start.
- **A Windows path goes between single quotes** (`'C:\smc\runs'`, a TOML literal string):
  between double quotes a backslash is an escape, and the file is refused (the sentence says so).
- `profile` and `runs` are required; a key that is not one of the four is refused by name, so a
  misspelt `prot` is not silently the default port. `runs` must be an absolute folder, and it is
  checked when a tool is **started** (a PC where the service runs needs no folder of its own).
- `runs` is the folder of the service's `--run-doc` (`<runs>\run.json`): set-up 1 and set-up 2
  serve the same document. **`port` must be the port of the service's parameters** (`--port`),
  or the double-click would look at another port than the one the service holds: then it finds a
  free port, starts a second tool on it, and the two fight for the stand at the first Connect.
- The profiles and the stand's kept measurements come from the machine environment as for a
  console (`SMC_PROFILES`, `SMC_STAND_DATA`, set with `setx ... /M`, see the PC's setup).

### What the window says, and how it stops

Set-up 2 prints, before anything heavy is loaded, five lines: the stand, the address the page
opens at, *keep this window open*, *the stand stays closed until you press "Connect the stand"
on the page: close NIS-Elements or ZEN first*, and how to stop. Then the lines of `smc ui` follow
(`serving the plate page on ...`, what the page does: `connect: ...`, STOP's note).

- **To stop: press Ctrl+C in the window and wait for the line**
  `The operator's tool has stopped and the stand is released.` A run that is going is told to
  stop, the server stops, the stand is released (the command's own order, §7.1), and the window
  stays open until a key is pressed (the exit code is 3: *the tool this window started has
  ended*).
- **Do not close the window with its X**: that ends the process at the system's own pace, is not
  a stop, and does not say that the stand was released. Whether the stand is held afterwards, and for
  how long, is not known (below). *Disconnect* on the page releases the stand for NIS-Elements or
  ZEN in both set-ups, and closing the browser tab stops nothing and releases nothing.
- **Do not click in the window while the tool runs**: a click or a drag in a Windows console
  starts a selection that freezes its output until a key is pressed, and the page's own lines are
  written there on the loop that handles STOP. The command clears the console's *QuickEdit* for as
  long as the tool runs (and puts it back), so a click does nothing; to copy text from the window
  use *Mark* in its menu (right-click the title bar, *Edit*, *Mark*).
- A start that fails ends with `The operator's tool did not start. The line above says why.` and
  the window stays: the sentence above is the one to read, and then to copy to whoever maintains
  smc on the PC.
- **Set-up 1** has nothing to stop in the double-click's window. The service is stopped with
  `nssm stop smc-ui`.

The exit codes (what the `.bat` ends with): `0` a tool that already ran was opened; `3` the tool
this window started has ended; `1` a failure (a start that did not work, a crash); `2` something
the operator or the installer can fix (a missing stand file, a held port, a folder). The `.bat`
holds its window on every non-zero code.

## What each setting is for

- **What it runs**: the venv's `python.exe -m smc.cli ui ...`. On Windows a venv's
  `Scripts\python.exe` is itself a launcher (a copy of `venvlauncher.exe`) that runs
  the base interpreter as a child process, as the `smc.exe` console script does: the
  interpreter that holds the stand is that child. It shares NSSM's console, so the
  Ctrl-C reaches it; that is to be checked at a stand (below). `--run-doc` is an
  absolute path.
- **The account** (`ObjectName`): the Windows account for which Micro-Manager, the
  vendor drivers and the venv were set up on that PC. Not `LocalSystem`, which has
  none of that account's environment.
- **The working directory and the environment**: `AppDirectory` is the checkout,
  whose `profiles\` is on the profile search path, and `SMC_PROFILES` names the
  site's profiles. `PYTHONUTF8=1`, because the log is a file, which Windows would
  otherwise write in cp1252 (`µm` would be lost). `SMC_STAND_DATA` names the store of
  the stand's kept measurements (a camera calibration per objective, [m3
  §30](../design/m3-plugins.md), [`camera-calibration`](../plugins/camera-calibration.md#the-stands-kept-calibration)).
  Unset, it is the account's own `~\.smc\stand-data`, and the service's account and
  the expert's console, which may run `smc run camera-calibration` as another account,
  would keep and read two stores: the calibration the expert measured would not be
  found by the page. So both name the same folder: the service here, the console by
  the machine environment variable of [the PC's setup](../hardware/microscope-pc-setup.md#the-stands-kept-measurements).
  On a service already installed, `nssm set smc-ui AppEnvironmentExtra` **replaces**
  the whole list: give the full line above again, or append with
  `nssm set smc-ui AppEnvironmentExtra +SMC_STAND_DATA=C:\smc\stand-data` (NSSM's
  documentation; not tried here). The value is a plain absolute path: `~` is
  expanded, a relative path would be read from the working directory.
- **The log**: stdout and stderr both go to `C:\smc\logs\smc-ui.log`, rotated at
  10 MB while the service runs. It holds what the command prints (the `!` line of a
  stand that refuses its stop, the serving line, and the closing lines: what the
  stop did to a run that was going), every warning and error, and, since the command
  puts the page's own logger (`smc.ui`) at INFO for its length, what the page did:
  each activity's outcome (`INFO connect: demo connected, 14 devices`, a Connect
  that failed, `INFO disconnect: demo released`) and STOP's note. Nothing is written
  per tick. The hardware layer's INFO lines (one per command sent to a device) stay
  off without `-v`, which prints them too (not measured: how fast they fill the
  log). **The format has no time** (`%(levelname)s %(message)s`): the lines are in
  order and undated, and a timestamp changes every `smc` log line, so it is the
  owner's to ask for.
- **The stop**: NSSM's first stop method is a Ctrl-C to the console it creates
  (`AppNoConsole 0`: without a console there is no Ctrl-C). That is the command's own
  Ctrl-C: a run that is going is told to stop, then the server stops, then the stand
  is released. NSSM waits only 1.5 s by default before its next method and ends with
  `TerminateProcess`, which releases nothing; `AppStopMethodConsole 30000` covers the
  page's 10 s wait for a run, the server's 10 s and the 8 s that `release()` waits
  for a Connect still opening a slow stand: 10 + 10 + 8 = 28 s. A test keeps the
  number above the sum. What `Microscope.close()` then waits for (a driver that does
  not answer, up to `device_timeout_ms`, 60 s by default) cannot be fitted in: NSSM
  ends the process, as it always did, and **no closing line is written**, since the
  command prints them only once the stand is released. The log then ends with its last
  line before the release, and whether the stand was released is not known. Not
  measured on Windows.
- **The start**: `SERVICE_AUTO_START`, at boot, before anyone logs on.

## What it changes for whoever uses the PC

- **The port is always held.** A `smc ui` started by hand on 5006 is refused with
  `port 5006 is in use`: use `http://localhost:5006/` (the tool) or `http://localhost:5006/bench`,
  or give another `--port`. The double-click is the operator's way to that page: it opens it
  when the tool of this PC's stand holds the port, and refuses a port that anything else
  holds. **The `port` of the PC's stand file is the service's `--port`**: on another port the
  double-click would find nothing, start a second tool and let it fight the service for the
  stand at the first Connect.
- **The stand is held only between Connect and Disconnect.** While it is held,
  NIS-Elements, ZEN and the `smc` commands cannot open it: press Disconnect first.
  Disconnect switches nothing off.
- **Anyone logged on to the PC** (any account, at the PC or over RDP) reaches
  `localhost:5006` and can drive the stand. There is no login.
- **It survives a logoff and a reboot**, and starts with the stand closed.
- **Files**: the run document and what the tools write belong to the service's
  account, so their folder must be writable by it, and so must a folder an
  operator types on the tool's plate screen: the page checks that by writing a
  file there and says so when it cannot. A service does not see mapped
  drive letters (`Z:`): give local or UNC paths, in `--run-doc` and in the box
  alike (the page says so for a drive it does not find).
- **Restarts**: a changed profile, or another runs folder, needs `nssm set smc-ui
  AppParameters ...` or `nssm restart smc-ui`. A restart ends a run that is going,
  as Ctrl-C does, and serves the run document in `--run-doc`, **not the newest
  plate** and **not a folder an operator typed**: a restart in the middle of the
  second plate opens on the first plate's document, whose screen is the one the
  first plate ended on, and a plate written in a typed folder is found again only
  by a service started on its `run.json` (which document a
  restart should serve is #920, still open). The plate and the wells the operator chose are
  kept in that run document with the answer to the plate's question, so a restart
  in the middle of a plate finds them again (`docs/ui/tool.md`); a document written
  before that holds none, and an older `smc` refuses one that does.
- **What the command prints**, and what the page did (above), goes to the log file,
  not to a console.
- **Stopping the PC**: press Disconnect first. How long Windows lets a service stop
  at shutdown is not known here.

## Not verified

None of this has run on a microscope PC yet. To check, at a stand:

- under NSSM, in session 0: whether the vendor SDK (Ti2 SDK, PVCAM, Zeiss MTB) and
  the camera driver open there, under the account chosen;
- Connect, then Disconnect, then NIS-Elements taking the stand, then Connect again;
- `nssm stop smc-ui` while a run goes: the Ctrl-C reaches the interpreter, the child
  of the venv's launcher, and the stand is released within `AppStopMethodConsole`;
- `nssm restart smc-ui` while a Connect is still opening a slow stand: after the
  page's 10 s wait, `release()` waits 8 s more for the open and the log says what
  became of it (`was opened after the page closed, and released`, or `is still opening
  after 18 s: ... whether the stand is left connected is not known`); whether the
  stand is free for NIS-Elements afterwards is the finding;
- a Disconnect pressed while a status tick reads a slow device, and an unload while a
  call is inside a device of a real core: the page waits up to 5 s for the read before
  it unloads, and whether MMCore survives an unload under a read when that wait gives
  up is not known (`disconnect: ..., with 1 read(s) still in flight after 5 s`);
- a Disconnect that finds the microscope busy (a hung driver): the page stays
  connected, says `the stand is still connected`, and a second Disconnect retries;
- a reboot and a logoff;
- how long Windows lets the service stop at shutdown;
- whether the lab's NSSM version names its rotation parameter `AppRotateFiles`, and
  whether its `set AppParameters` takes the quoted string as written;
- an account set through `nssm edit`, and the *Log on as a service* right it needs;
- a stand opened on the page's worker thread, where the command used to open it on
  its main thread;
- one store of kept measurements for both accounts: after `nssm restart smc-ui`, a
  calibration measured from the expert's console (`setx ... /M`, a new terminal) is
  found by the page's `from_kept`, and the other way round; and both accounts can
  write `C:\smc\stand-data` (the folder's inherited permissions are relied on).

The double-click ([above](#the-double-click-beside-the-service)) was built and tested on a
macOS machine and on the CI's Windows runners, which cannot show a console someone clicks in
or an Explorer shortcut. To check at the Ti2-E's PC and at the Observer 7's, from the desktop:

- the double-click opens the tool within the time the banner promises, and the browser the PC
  calls its default opens the page; how long the first look at a **free** port takes (Windows is
  said to retry a refused loopback connection for about two seconds, and `localhost` has two
  addresses: the CI's Windows runners show only that a refusal takes longer than 0.4 s, FM-335),
  since the window's first lines come after it;
- the second double-click opens the same page, and its window closes by itself; **when no browser
  takes the address** (a PC with no handler for `http`) the window also closes by itself, exit 0,
  and the sentence that gives the address is lost with it;
- the window's text and the order of the banner against the first lines of `smc ui`;
- a click in the window and then STOP on the page while the page writes a line: with QuickEdit
  cleared the output must not freeze (Windows Terminal and the console host differ);
- **Ctrl+C in the window while a run goes**, and the stand free afterwards for NIS-Elements or
  ZEN, and the venv launcher's child (`FM-186`) hearing it as the service's does; and whether
  `cmd` then asks `Terminate batch job (Y/N)?` under the stopped line, which would put a question
  where this page promises *Press any key* (answering `Y` ends the batch and closes the window;
  the stand is released by then, so only the promise would be wrong);
- **closing the window with its X while the stand is connected**: what is left held, and for
  how long (a handler of the console's close event is not built: it would have to end a shutdown
  of up to 28 s inside the 5 s Windows allows);
- the `.bat` under a path with a space (the CI runs a copy under `smc checkout`), under one
  with `(x86)` (no variable is expanded inside a block, but the `.bat` has never run under such a
  path), and under one with `!` or `&` in it, which the batch file does not guard against: a PC
  whose registry turns delayed expansion on would read the first as a variable;
- the service and the double-click on one PC, in both orders (the double-click first, then
  `nssm start smc-ui`: the service meets a held port; the service first: the double-click only
  opens the page).
