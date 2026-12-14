# 0015 — The process layer: any frame process local or served, ordered targets, local catch-up, the server's code kept in step

- **Status**: proposed
- **Date**: 2026-12-14
- **Issue**: #1019
- **Amends**: [0011](0011-where-the-models-run.md) (the bullet "No fallback
  from one place or one model to another", the bullet *During an
  acquisition*, the bullet on `SMC_MODEL_SERVER`, and "The server runs smc's
  own code" for how that code reaches the server)

## Context

- **The owner's request** (#975, 2026-12-10): decouple the processing from
  the scan to gain time, and have one generic layer over
  `imaging-server-kit` so that any process can run on external computing.
  The brief (#975, 2026-12-11) fixes the measure. From the last frame of a
  well's 10x map to the NIS list takes **at most 10 s a well**. The 10x
  map's time a field stays at or under the 589 ms of #884. This record is
  the brief's open decision, and #999, #1000, #1001, #1003, #1004, #1005 and
  #1002 are built on it.
- **The owner's decisions of 2026-12-11** (#975's brief):
  - The 10x detection is classical (`dark-objects`), with no model.
  - A server that is absent or late never stops the scan, and its frames
    are caught up locally.
  - The targets are, in order, the Dell rack in the server room (two CPUs,
    two GPUs, 512 GB of RAM), the Linux desktop that already runs
    `imaging-server-kit`, and the stand's PC.
  - The run switches target at most once, and only to local.
  - The layer carries one frame at a time, without state, with several
    frames in flight.
  - How smc's code reaches a server and is kept up to date is designed up
    front.
- **What runs after the scan today, on the stand's CPU** (`plate-to-nis`):
  - `objects` with `dark-objects` takes 0.48 s a frame on a laptop (#963),
    about 50 s for a well's 109 frames, and has not been timed on the
    stand's PC.
  - `low-mag-survey`'s `survey_well` takes 66 s a well on an M5 Pro (#997).
    It reads every frame for the tiles' texture, and the choice after it
    takes 2 to 3 s.
  - Each of them starts only after the map's last frame.
- **What exists** (`smc.inference`, ADR-0011, #685):
  - A served detector reaches `smc serve-models` (loopback by default, no
    login) through `HttpWire` (stdlib `http.client`, one connection a call)
    on the kit's `/<algorithm>/process` routes. The server exposes two kit
    algorithms, `models` and `detect`, in one `MultiAlgorithmServer` built
    by `build_app`.
  - A frame travels as a base64 TIFF in JSON. The answer is capped at
    4 MiB.
  - The identity checked is the weights' SHA-256 plus the pre-processing's.
    smc's own version is not compared.
  - Deadlines are per socket wait, not per call (#711).
  - There is no registry of processes. `dark-objects` is not a `Detector`
    (it needs the frame's stage position), and the live worker of #635
    refuses it.
- **The live worker of #635** (`smc.plugins.cells.live`):
  - It already feeds frames from the scan's `on_frame` without waiting, and
    caps its backlog at 256 MiB.
  - It names a missed frame with its kind and stops after 3 failures in a
    row.
  - `cells` finishes the missed frames after the scan, and uses a stored
    line only when its digest and identity match.
- **smc's version says nothing today.** `pyproject.toml` holds a static
  `0.0.1`. The stands install smc from a git checkout (`git pull`, then
  `pip install -e`, `docs/hardware/microscope-pc-setup.md`), so what a stand
  runs is a commit. The Ti2-E and the Zeiss can be on different commits.
- **The repository is public**, and no address is in it (ADR-0011). The lab's
  network is the only path to the servers, and the server has no login.

## Decision

### A process is a pure function of one frame, registered by name

- **A process** is a function `(frame, context, params) -> result`. `params`
  and `result` are pydantic models, and the result is JSON.
  - The **context** is what the frame cannot say of itself: the well, the
    field's index, the stage position (`x_um`, `y_um`, `z_um`), the pixel
    size, the camera's calibration matrix, and the time it was taken.
  - A process keeps **no state** between calls. It opens no file, and it
    reaches no hardware, since it may run on another machine.
- **Registration** is an entry point, `smc.processes`, as selectors are
  (`smc.selectors`). A process names its `Params`, its `Result`, its
  function, and the extra it needs (`detect` for a model). Adding a process
  changes neither the client nor the server. Everything registered is
  served by every server at the same commit.
- **Where the code lives.** The registry, the wire, the client, the engine
  and the server are in `smc.inference` (stand paths). A process's own
  module is an algorithm (ADR-0004's pure half), so it may be an analysis
  path. The part per frame of `low-mag-survey` (#1004) is one.
- **A process's identity** is its name, the digest of its `params`, and the
  commit it ran at. For a model, the card's identity (ADR-0011) is added.
  `dark-objects` keeps the identity it records today.
- **Not in this layer**: batches of frames and stateful processes. The
  tracker of ADR-0013 keeps that record's rules until a later record
  brings it here. The mosaic and `route`'s choice stay local, since they
  cost 0.26 s and 2 to 3 s a well.

### One wire, one server

- **`smc serve`** serves every registered process as one kit algorithm,
  `process`. It also has a listing, which gives the commit and the names
  of the processes. It reuses `build_app`, `HttpWire` and the frame's
  codec.
  - A call carries the process's name, its params, the context, the frame,
    and the caller's commit.
  - The answer carries the result, the identity, and the server's own
    timings (decode, compute, encode).
  - `smc serve-models` and the `detect` algorithm stay until #1003 brings
    the cell model through the layer.
- The `imaging-server-kit` pin stays exact (0.0.12), and only the wire's
  module and the server's know the kit.

### Targets in order, chosen before the run

- **The targets are a machine setting**, `SMC_PROCESS_TARGETS`, and never
  part of the repository or a profile. It is an ordered list of
  `label=address` pairs (for example `rack=…,desktop=…`), and **`local`
  always comes last**, implicitly. The record names a target by its label
  only, never by its address. `SMC_MODEL_SERVER` is read as a one-target
  list until #1003 removes it.
- **Before the run** the targets are checked in order, each with a short
  deadline. A target is chosen when it answers, runs the stand's commit,
  and serves the process. The record names the chosen target, and why each
  target before it was passed over (unreachable, another commit, a
  process missing).
- **The run keeps that target.** It never moves from one server to another
  during a run.

### During the run: the scan never waits, a missed frame is caught up locally

- The scan's `on_frame` hands the frame and its context to the engine and
  returns. **Several frames are in flight** at once. That number is a
  parameter, set from #1000's measurement.
- **Every call has a deadline for the whole call**, not one per socket wait
  (this takes over #711).
- **Local catch-up, for every process, models included** (the owner,
  2026-12-14). A frame whose call fails, misses its deadline or answers
  with another identity is computed on the stand's PC. Its result records
  where it ran (`served:<label>` or `local`) and, for a catch-up, why. A
  model's result also records its device, as today. A served model and
  its local catch-up may differ a little between a GPU and a CPU, and the
  record says which frames ran where.
- **The one switch.** After 3 failures in a row (as the live worker does
  today), the run stops sending to the server, says so, and computes the
  rest locally.
- **A frame that cannot be caught up is named, never dropped.** This covers
  a stand without the process's extra (a model on a PC with no torch) and a
  frame over the backlog's cap. The stage that collects the results
  (`objects`, `cells`, `route`) computes the frame after the scan, or ends
  `failed` with the diagnosis.
- **A server that is absent or late never stops the scan.**

### Same code on both sides: the commit is the version

- **The stand's version is its checkout's commit**, with a mark when the
  checkout has local changes. A server runs exactly that commit, or it is
  refused. A checkout with local changes is never served: it computes
  locally, and says why.
- The equality local = served is **tested for every registered process**
  by the contract suite, byte for byte. For a model, the test is the same
  boxes with scores within a tolerance that the card states, checked once
  at the stand (#1002, which covers #686).

### The server's code kept in step: commits side by side, one command

- **Several commits are served side by side** on one machine (the owner,
  2026-12-14). Each commit gets its own environment, installed from the
  public repository. Only published commits are installed, never a
  stand's working tree.
- **One address per machine.** A small front receives every call and routes
  it by the commit the call carries. Its listing gives the commits it
  holds and their processes. The front's routing is the one part that
  does not change with the commit, so it is kept minimal. A change to it
  is a change of this record.
- **One command run on the server** adds a commit, and the oldest unused
  ones are removed past a number the plan of #1001 fixes. Nothing installs
  code because a stand asked for it over the network.
- **A stand whose commit no server holds** is told, in one line, what to run
  on which server (by label), and computes locally meanwhile.
- **Who**: the owner keeps the servers (ADR-0011). How each machine starts
  the front and keeps it running after a reboot goes in
  `docs/hardware/model-server.md` (#1001, #686).

### Timings are taken by the code

- **Every call records its own timings**: the time waiting in the queue,
  encoding, in transfer, computing on the target and decoding, and where
  it ran.
- **The run's record keeps a summary per process**: the count, p50, p95,
  total and where each frame ran, with the first call of a target (cold)
  apart from the rest (warm). It also keeps **the time from the map's last
  frame to the end of the stage that collects**, and the report prints
  them.
- These numbers are the brief's measure. No other probe is needed to read
  it.

### Tests

- **The default suite needs no server.** A fake process server in
  `smc.testing` has knobs for absent, slow, dripping, dying mid-run,
  another commit and a missing process, and records its calls. It replaces
  the fake model server once #1003 is done.
- **A contract suite runs every registered process** locally and through
  the server on loopback. It needs no torch. A model's process runs where
  torch is installed.
- The serving front and two commits side by side are tested with two
  environments on one machine (#1001). The rack and the desktop are reached
  only in the hardware session (#1002).

## Alternatives considered

- **A pipeline per well** (scan well n + 1 while well n is processed as a
  batch). The last well still waits for its whole batch, about 50 s at
  0.5 s a frame, which misses the 10 s (the brief).
- **A shared folder** (the stand writes frames, a worker on the rack
  watches the folder and writes results back). It is a second contract
  beside `imaging-server-kit`. It depends on the latency and the file locks
  of a network share from Windows, and it makes the local catch-up harder
  (the brief).
- **One served path per tool, as `detect` is today.** It means one wire, one
  deadline rule and one set of timings per tool, and a server edit for
  every new process. The owner asked for one generic layer.
- **ADR-0011's "no fallback", kept for everything.** The list would wait for
  the server, and a scan without a server would end with nothing computed.
  The owner chose the catch-up (2026-12-11).
- **The catch-up for deterministic processes only, a model's missed frame
  being finished by `cells` later.** ADR-0011 gave two reasons: torch would
  load on the acquisition PC exactly when the network is bad, and a CPU
  computes a little differently from a GPU. The owner kept the catch-up for
  models too (2026-12-14). The Ti2-E's PC already has the `detect` extra,
  and the record says where each frame ran. A PC without torch still names
  the frame as missed.
- **Moving to the next server during a run.** One run's results would come
  from two servers, and the engine would have more states. Local is the
  only switch (the owner, 2026-12-11).
- **One version per server, updated with the stands.** The stands are on
  different commits, so one of them would be refused and run everything
  locally.
- **The server installs the commit a stand asks for.** No hand work, but a
  call from the network would trigger installs on the server. The first
  run of a new commit would compute locally anyway during the install's
  minutes. The owner chose one command (2026-12-14).
- **A version per process, bumped by hand, instead of the commit.** A bump
  that someone forgets, or a change in a module the process imports,
  would let two different codes pass as the same. The commit leaves no
  such gap.
- **A general task system (Dask, Ray, Celery).** It brings large
  dependencies on the stand's PC and on the servers, and it is not what
  the lab runs. `imaging-server-kit` is the owner's direction (ADR-0011).

## Consequences

- **The stand only moves and takes images.** `objects` and `route` collect
  results already computed, and the list follows the last field by
  seconds, if the measure of #999, #1005 and #1002 holds.
- **Adding a computation on images** is one registered function, with its
  test of local = served. It is the same work for either track.
- **A run is reproducible and comparable.** Its record says which process,
  which parameters, which commit, and where each frame ran.
- **What becomes harder**:
  - The owner keeps more on the servers: a front, environments per
    commit, and one command after each update of a stand.
  - A frame may now be computed in two places during one run.
  - A model's catch-up needs torch on the stand's PC.
- **What we must remember**:
  - Sending a 4 MB frame over the lab's network has never been measured,
    nor has `dark-objects` been timed on the stand's PC. #1002 measures
    both, cold and warm apart.
  - The front's routing is the one stable contract on the servers.
  - The server has no login, and this record does not change that.
- **To build** (each its own issue, from #975's brief):
  - #999, the skeleton;
  - #1000, the engine (it takes over #711);
  - #1001, the server's code in step and `docs/hardware/model-server.md`;
  - #1004, the survey's part per frame (analysis track);
  - #1005, the map feeds it and `route` reads it;
  - #1003, the cell model through the layer;
  - #1002, the measure at the Ti2-E.
- **On acceptance**, the merge also edits ADR-0011's status line and its row
  to "accepted (amended in part by 0015)".
