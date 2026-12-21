# `fields-edit`

Turns the 40x fields the selector proposed, and the edits you made to them by hand in the
tool, into **the list** that [`nis-export`](nis-export.md) writes. It measures nothing and
moves nothing, so it runs offline.

The tool's editor (*Look at the fields at the 40x*, [`docs/ui/tool.md`](../ui/tool.md))
lets you go from field to field at the 40x, recentre one, delete one, add one. Those edits
are kept in the run document apart from the proposal (`field_edits`): the `route` record
stays what the selector chose, and this tool makes the list of the two. The recipe
`plate-to-nis` runs it at its step `export`, right before `nis-export`; you need not run it
yourself.

```text
smc run fields-edit --run-doc run.json --offline
```

It has no parameter.

## What it does

- It reads the latest `route` record that is not its own (a tool that reads the slot it
  provides never reads its previous output), the cells of `cells`, and the run document's
  edits.
- It applies the edits in the order you made them: a **deleted** field leaves the list; a
  **moved** one keeps its name and its place in the order, at its new centre, with no Z
  (a Z read at the old point is not the new point's); an **added** one (`<well>_a001`,
  `<well>_a002`, ...) follows the field you were on, or ends the list. The order is then
  numbered again from 0, each well's cells are counted again (a moved field may take a
  cell from its neighbour), and the path's length is measured again.
- The centres stay in the 10x scan's frame, as the selector placed them: `nis-export`
  adds the measured shift between the 10x and the 40x once, when it writes the list.
- With no edit it gives the proposal unchanged, and its `assumed` says
  `Not edited: the list is the selector's proposal`. With edits it says
  `Edited by hand: 1 deleted, 3 moved, 1 added; moved and added fields carry no Z`.
- Fields that overlap, and fields with a corner outside the well's allowed area (the band
  along the wall and the excluded centre `route` was run with), are **said, not refused**:
  one line of `assumed` names the overlapping pairs, another the fields outside. You may
  keep a field that touches the band.

## What it refuses

- Edits made on **another choice of the fields** (a `route` run again since): `The edits
  were made on another choice of the fields: choose again, or undo them`. Nothing is
  written; the tool's *Choose again* asks before it throws the edits away.
- An edit that names a field not in the list, an added name already taken, and edits
  that leave no field at all.

## After it

`nis-export` reads this tool's record as the latest provider of `route`. A `route` run
again later (*Choose again*) is the latest provider again, and this record is then stale.

A moved or added field carries no Z, so once one field of the list has none `nis-export`
writes Z for none of the positions. That changes nothing today: the list NIS-Elements reads
carries no Z (m5 §28 D56). Read this again if D56 is read again after the visit.
