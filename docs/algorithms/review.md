# The review of fields

A person looks at the frames of a scan, one field after the other, and says of each
whether it is a field they want. The review keeps what they said in a file beside the
scan, so that it can be read later by someone else, by a script, or by a tool that
compares a selector's choice or a model's detections with it. The design is
[`docs/design/analysis.md`](../design/analysis.md) §2; the code is
`src/smc/analysis/review.py`.

- [What it is for](#what-it-is-for)
- [The file](#the-file)
- [The queues, and why a judgement names its queue](#the-queues-and-why-a-judgement-names-its-queue)
- [A review in Python](#a-review-in-python)
- [What it does not do yet](#what-it-does-not-do-yet)

## What it is for

- **Choosing the fields of an experiment.** A 10× survey proposes fields, a 40× scan
  images them, and the review of that 40× scan keeps or rejects each one (`wanted`,
  `not-wanted`). The wanted fields go to NIS-Elements later (#723).
- **A ground truth.** A selector is judged by the fields it chose against the fields a
  person wanted; a model by its boxes against what a person saw. The review makes those
  wanted fields exist. The comparisons themselves are later modules.

A field is judged as an **image**: `wanted`, `not-wanted` or `unsure` for the review's
**purpose** (a sentence written when the review starts, such as "fields with at least
three single cells and no debris, for the 40×"), with **tags** from the review's
vocabulary (`out-of-focus`, `bubble`, `droplet`, `wall`, `debris` by default) and a note.
Judging a model's output box by box comes later (#725).

## The file

`<run folder>/review/fields-<reviewer>.json`, one file per reviewer, so that two people
review the same scan without writing the same file. The reviewer is a name you choose,
a lowercase slug (`ana`, `clement-40x`), never read from the computer's login: the file
travels with a dataset. A dataset's `smc dataset check` ignores the `review/` folder,
and `smc dataset export` does not copy it.

| Field | What it holds |
|---|---|
| `schema_version` | `1`. An older file is upgraded when it is read; a newer one is refused. |
| `reviewer`, `purpose` | Who and what for. Another purpose is another reviewer name. |
| `tags` | The vocabulary. Tags can be added when the review is opened, never removed. |
| `scan_started_utc` | The scan's identity: the start of its `scan` record. A review of another scan (a scan run again) is refused. |
| `selection` | Where the fields came from when the scan's plan was made from a selection (the route's run document, the selector), `null` for a grid. |
| `outputs` | The models whose boxes were shown: name, weights, identity, score threshold, classes. `m1`, `m2`, ... |
| `queues` | The queues that asked about fields (below). |
| `image_judgements` | The judgements of the image, one per frame, keyed by the frame's `file`. |

A judgement holds the frame's `file`, `well` and `name`, the plan's `stop` it came from
(`null` in a grid), the `verdict`, the `tags`, the `note`, `boxes_shown` (the output
whose boxes were on the frame, `null` when they were hidden), `asked_by` (the queue, or
`by-hand`), `judged_utc`, and `digest`: the SHA-256 of the pixels that were seen. A scan
resumed in the middle of a well writes new pixels under the same file names; a
judgement whose digest is not that of the frame's pixels now is **stale**, and is never
counted as a judgement of those pixels. `judge_many` reads no pixels and writes no
digest.

Every write re-reads the file first and refuses when it changed since the review read
it (another window, a sync tool): nothing is overwritten, and the review must be opened
again. The file is written whole, atomically, in UTF-8.

## The queues, and why a judgement names its queue

A **queue** is the fields a **strategy** asks about, in the order it asks. Two exist:

- `in-order`: the fields in the scan's order;
- `random`: a random order drawn from a seed (an integer of 0 or more).

A queue takes the fields of a filter (a well, a verdict, a class of cell, a tag) and is
written to the file with the order it drew: the order is never drawn again, so a review
does not depend on Python's random numbers staying the same across versions. Its next
field is the first one nobody has judged yet. A queue can also **follow** the scan
(`follows=True`, `in-order` and a well only), for a scan still being taken: the fields
that arrive later are appended to it.

Each judgement records the queue that asked for it, or `by-hand`. Fields chosen because
they are hard (where models disagree, where a model is unsure) are no random sample: a
precision computed on them alone is biased. A random queue's prefix, up to its last
judged field, is a random sample whoever judged its fields, and that is what corrects
it.

## A review in Python

`smc.analysis` needs only the base install: no Micro-Manager, no view library.

```python
from smc.analysis import FieldFilter, ReviewSession, Verdict

review = ReviewSession.open(
    "local/work/run.json",
    reviewer="ana",
    purpose="fields with at least three single cells and no debris, for the 40x",
)

queue = review.start_queue("random", seed=7, flt=FieldFilter(well="B2"))
position = review.next_in_queue(queue.id)
field = review.field(position)
image = review.image(position)  # the pixels, read now
print(field.frame.name, len(field.cells), image.pixels.shape)
review.judge(
    position, Verdict.WANTED, tags=["bubble"], boxes_shown=True, asked_by=queue.id
)

# A rule applied from a script: one write, no pixels read, asked by hand.
rest = review.fields(FieldFilter(well="B2", verdict="unjudged"))
review.judge_many([f.position for f in rest], Verdict.NOT_WANTED)

print(review.counts())
```

To read a review without changing it, open it with `read_only=True`; to look at a scan
with no review at all, `reviewer=None` (nothing is read or written).

```python
import pandas as pd

from smc.analysis import ReviewSession

review = ReviewSession.open("local/work/run.json", reviewer="ana", read_only=True)
table = pd.DataFrame(review.table())
print(table[["well", "name", "verdict", "tags", "asked_by"]])
```

`table()` has one row per judged field of the scan, in the scan's order: `position`,
`well`, `name`, `file`, `stop`, `verdict`, `tags` (joined by `,`), `note`, `asked_by`,
`boxes_shown` (the model's name), `judged_utc`, and the frame's `x_um`, `y_um`,
`well_dx_um`, `well_dy_um` (`nan` when not recorded). pandas is not a dependency of
smc. A position is always the field's place in `scan.result.frames`, never its number in
its well: the cells of a field are those whose `frame` is its position.

Every refusal is a `ReviewError` (a `ValueError`) whose message names the file and why.

## What it does not do yet

- The page that asks the questions and its command (#677).
- Judging a model's boxes one by one, and the objects it missed (#725).
- Reading a scan still in progress: `load_scan` refuses one. A host that builds the
  `Scan` itself gives it to `ReviewSession.refresh` as it grows.
