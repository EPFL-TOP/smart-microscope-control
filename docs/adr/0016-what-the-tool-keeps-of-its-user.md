# 0016 — What the tool keeps of its user: a journal that is deleted, labels that travel with the images, nobody named

- **Status**: **accepted** 2026-12-27 by the owner, as written
- **Date**: 2026-12-27
- **Issue**: #1200

## Context

- **Two requests of the owner** (#1054, 2026-12-16, translated): "a database on
  a dedicated machine that records all the gestures and all the experiments
  [...] to analyse and improve the tool", and "a place where we save properly
  the data labelled by the users, to train models afterwards". #1077 (the
  journal) and #1076 (the labels) wait for this record.
- **What a run document keeps today** (`src/smc/run/document.py`): the recipe's
  stamps per step, the marks on the wells, the edits of the 40x fields, and the
  model's cells judged on 40x frames. No person is named in it.
- **What it loses.** It is the tool's working state, not a history:
  - `stages` holds the last attempt of each plugin. *Choose again* replaces the
    proposal of the fields **and** drops its edits: afterwards neither is in the
    file (reproduced on `main`, 2026-12-27).
  - A mark that is removed is erased. A mark has no time, and nothing says that
    it was ticked, then unticked.
  - `smc dataset export` copies the judgements of the cells, but not the frames
    they were made on (`cells/checked/`, #1194).
- **What it cannot say.** At the Ti2-E's session 10 the choice screen took
  33 min 6 s, and nothing records what they were spent on (#1049). Jogs, Live,
  the band typed and *Choose again* leave no trace with a time.
- **What a write costs** (a laptop, 2026-12-27): appending one line to a file
  takes 0.03 ms; reading and rewriting a run document of 1.0 MB, the size of a
  40x scan's, takes 10.5 ms. Neither was measured on a stand's PC.
- **The analysis track has a format for judgements** (`docs/design/analysis.md`
  §2.4, §2.11): `review/fields-<reviewer>.json`, made at a desk by a reviewer who
  chose their name. Its missed object is a box. In the tool, a cell that the user
  adds is a point.
- **A time and a place are enough to find a person.** The page has no login, but
  a stand's booking calendar says who was there on a given afternoon.
- **The rule on monitoring at work.** Art. 26 of Ordinance 3 to the Swiss Labour
  Act forbids systems meant to monitor the behaviour of workers. The SECO's
  [guidance](https://www.seco.admin.ch/dam/de/sd-web/8lyeSNQ1DUCs/ArGV3-Artikel-26-SECO-AB-2023-DE.pdf)
  (February 2023) names activity trackers and mouse or keyboard logs as examples.
  It admits a system that serves another purpose under three conditions together:
  a clearly overriding interest, proportionality, and the workers' participation,
  which covers how long the data is kept. The persons are told beforehand, access
  is limited, and the data is deleted after a short period fixed in advance.
  Whether the rule binds EPFL, for its staff and its students, was **not
  checked**. This record takes it as the bar.
- The repository is public (FM-50).

## Decision

### Two records, because they have two lives

| | The journal | The labels |
|---|---|---|
| Answers | where the minutes of a visit went | what a person said of an image |
| File, beside the run document | `run.journal.jsonl` | `run.labels.jsonl` |
| Kept | 6 months | as long as the run's images |
| In a dataset export | never | always, with the frames they name |
| Read by | the two leads, to improve the tool | whoever trains or measures a model |

- Both files are named after their run document (`<name>.journal.jsonl`,
  `<name>.labels.jsonl`), because a folder can hold several.
- Both are JSON lines in UTF-8, **appended and flushed line by line, never
  rewritten**. A crash of the page or of the server loses at most the line being
  written, and a torn last line loses only itself (FM-352).
- **The run document does not change its role.** It stays what the screens show
  and what the list is made from. The two files are a history beside it, and no
  step of a recipe reads them.
- **They never stop the experiment.** When a line cannot be written, the page says
  so once, in one line, and the work goes on.

### Nobody is named

- Neither file holds a name, a login, a host, an address or a browser. The page
  asks nobody who they are.
- A person who wants to sign their judgements does it in `smc analysis review`,
  whose reviewer name is chosen.
- This makes the journal pseudonymous, not anonymous (see *Context*). The rules
  below on purpose, access and deletion hold for that reason.

### The journal

- **A line is an action of the tool**: one that the user asked for, and that the
  tool carried out or refused. It has its UTC time, the screen and the step, the
  action, what it changed, and how it ended, with the reason of a refusal. The
  actions are those that change the stand, the run or the list, Live started and
  stopped, the answers to a question, and a change of screen.
- **What is not recorded**: the mouse, the keys, zooming, scrolling, looking at an
  image, and any measure of inactivity. The reader shows the time between two
  lines as time, and never guesses what it was spent on.
- **The stand session writes it**, the one object that both pages use (ADR-0012),
  so the tool and the bench are covered alike. Consoles are not. Paths are
  scrubbed as in a dataset export.
- **The purpose is the tool, never the person.** The reader
  (`scripts/dev/recipe_times.py` or its successor) gives times and counts per
  screen, per step and per version of smc. It gives nothing per person. A visit by
  someone other than the owner is never published alone: only totals over several
  visits leave the lab.
- **The user is told**, on the first screen, in one line: `smc records the actions
  made here with their times, without your name, to improve the tool. Deleted
  after 6 months.`
- **Deletion is smc's work.** The first line of a journal carries its last day. At
  its start the tool deletes the journals past that day in the stand's folder of
  runs, and logs how many. A command does the same in any folder, for the copies.
- **A stand can switch it off**, with a key of its stand file. It is on by default.

### The labels

- **A label keeps both sides**: what smc proposed, and what the user made of it.
  - The **proposal** is copied into the file when it is made or first judged: its
    items and their places, the plugin or the model that made them, with its
    version or identity and its parameters. It no longer depends on the run
    document keeping it.
  - Each **judgement** names the item it is about, says what it became, and has
    its UTC time.
- **Three kinds of item**: a 40x field (deleted, moved, added), a cell (another
  class, not a cell, added), an object on a well's image (added, removed, ticked,
  unticked).
- **Nothing is erased.** An undo is a line that names the one it takes back.
  *Choose again*, a reload and a STOP remove no line.
- **What nobody judged is not a label.** An untouched item is *unknown*, not
  *right*. The file therefore also says which items the user was shown one by one,
  and which frames they declared all right.
- **A label says what the user did, not why.** A deleted field may have been a good
  field that overlapped another, and an object left unticked is not "not an
  object". The guide of the format says this to whoever trains on it.
- **A place is what the user gave.** A cell added by a click is a point. It is never
  saved as a box of an assumed size.
- **A label names its pixels**: the frame's file in the run folder, with its digest,
  since a scan that is resumed writes other pixels under the same name (`analysis.md` §2.4). A frame that would not
  be kept otherwise is kept once it is judged, as the editor already does.

### The contract with the analysis track

- **The tool writes, the analysis track reads.** The models of the lines live in one
  module of `smc.run`, a stand path. `smc.data` gives a scan's labels to a script or
  a notebook, and a dataset carries them. `docs/algorithms/` documents them with one
  worked example.
- **The words are those of `analysis.md` §2.11** wherever they mean the same thing:
  the output judged, the frame's digest, right, wrong class with the true one, not an
  object, missed, checked. #1076's plan maps them field by field.
- **`review/` stays the analysis track's own**: a second judgement, made at a desk, by
  a named reviewer. Neither file is ever written into the other. #725 can start a
  review from the tool's labels, and its missed object accepts a point as well as a
  box.
- **The format has a version.** An older file is read and upgraded, never refused
  (`analysis.md` §2.5). A change of the format needs both leads.
- The journal is no contract. Its format is the stand's, and may change.

### The place, now and later

- **The place is the run's folder.** A command lists the labels that a folder of runs
  holds, by kind and by run. The lab's share receives them through the dataset
  export, as it does the scans.
- **A machine that collects, and a database over it, are #1052's**, after January. This
  record sets their limits: the collector reads copies, a stand never waits for it and
  never needs it, and a journal that is collected keeps its last day and its rules.

## Alternatives considered

- **One journal of everything, the labels read out of it.** One file and one writer. But
  the labels could then neither travel without the times of all the person did, nor
  outlive them.
- **Everything in the run document.** It is where the edits are today. It forgets by
  design, it is rewritten whole at each change, and an older smc refuses a document
  with a key that it does not know. Someone training a model would also depend on the
  tool's working state, which changes with its screens.
- **A database on the stand's PC (SQLite).** Queries for free. But the file cannot be read
  over SSH as text while the tool runs, and a run's folder would no longer hold
  everything about the run.
- **Every gesture sent to a dedicated machine as it happens** (the owner's first idea). The
  stand would depend on a network and on a second machine during an experiment. Nothing
  is lost by collecting the files later.
- **A name typed at the start of a plate.** It would tell two people's labels apart. It adds
  a question to a page meant to ask little, and turns the journal into a record of what a
  named person did minute by minute. A name can be added later. It cannot be taken out of
  copies already made.
- **The Windows account.** On a stand it is the service's or a shared one, so it would name
  the wrong person or nobody.
- **Mouse, zoom and keys too.** They might explain more of the 33 minutes. They are the
  guidance's own example of behaviour monitoring, and the actions alone have not been tried
  yet.
- **No journal, only the recipe's stamps.** Nothing to explain to anybody. The minutes of the
  longest screens stay unexplained, and the tool is improved from memory.
- **The journal kept 12 months, or for good.** Six months covers the visits of two or three
  versions, and the totals outlive the lines.

## Consequences

- #1076 and #1077 can be planned, and do not wait for each other. For the January visits #1077
  is the more urgent: a visit held without a journal cannot be explained afterwards. Until
  #1076 is built, the judgements of the cells and their frames are already kept, but the edits
  dropped by *Choose again* and the marks removed are lost.
- **The deletion has to exist before the first journal is 6 months old.** The last day is written
  from the first journal on, so the command and the deletion at start can come after January.
- **Before someone other than the owner uses the tool**, the owner tells the stand's users what is
  recorded, why and for how long, hears them, and asks EPFL's data protection office whether the
  rule is read correctly here. Software cannot do this part.
- A run folder copied by hand takes its journal along. Whoever copies it for others uses the
  dataset export instead, or deletes the journal from the copy.
- A label carries its time, so a dataset shows the pace of the labelling. It shows nothing else of
  the visit, apart from the recipe's stamps, which `run.json` already carries.
- Without a name, two people's labels cannot be compared, and one person's habits can weigh on a
  model without being seen. The run is the unit to split a training set by.
- An edit is written twice, in the run document and in the labels. A test holds the two together:
  the labels read back give the edits, the ticks and the classes that the run document has.
- The session log of #639 takes the actions from the journal and adds what the page said. The rules
  above on names, purpose, access and deletion hold for it too.
- #725 must accept a point for a missed object. That is a request to the analysis track, to be put
  on its issue once this record is accepted.
