"""Look at the plate page: serve it on a demo stand and write what a user sees.

Nothing else looks at the rendered page: the tests build it and click on it
without a browser, and a defect that only a Bokeh session shows (the typed range
of #277) passes all of them (FM-161). This script serves ``smc ui plate`` on a
simulator stand in dry run, drives it with a headless Chromium through the states
that matter, and writes a PNG of each, plus ``summary.txt`` with the texts a
canvas hides. A session reads the PNGs with its Read tool (``/ui-check``).

    python scripts/dev/ui_snap.py [--stand {demo-sample,demo,demo-zeiss,demo-sample-rough,demo-zeiss-rough}]
                                  [--out DIR] [--width 1280] [--height 800]
                                  [--no-results] [--keep-work] [--states NAME[,NAME...]]

``--states`` walks the named states and every state they go on from, and no other: ``summary.txt``
opens with ``chosen states (not a whole walk): ...`` and so does the count line of
``progress.log``. It is for the looks in between a change, never for the run a report cites.

The page can move a stage, so the script takes no profile: ``--stand`` is one of
the five demo stands, checked again against the repository's own file, which is
passed by absolute path (a name is looked up in the working directory and in
``$SMC_PROFILES``, and an operator's directory can shadow it). ``demo-zeiss`` is the Zeiss-like
one (m1 §8, #867): the Zeiss's Python devices over a fake MTB, a one-shot autofocus, and a 24-well
plate where ``demo-sample`` has 96 wells, so the states register and scan that plate (``SAMPLES``)
and the few it cannot give are named (``STAND_CANNOT``, and the tool's ended screen).
``demo-sample-rough`` is ``demo-sample`` over a ``FakeCore`` that misbehaves as the Ti2-E's do, every
misbehaviour that has a fake switched on at once (m1 §8, #1066, #1070): the same plate, the same dark copy for
the scan server, and every state ``demo-sample`` reaches. Its XY takes time to travel as the demo's does
(m1 §8 D23, #1156), so the STOP catches the map's scan. Its first
lock does not come, so the walk presses *Lock the autofocus* once more where the warning line says
it did not (``FIRST_LOCK_REFUSED_STANDS``), and its 40x is sharp over a few um only, so at
the question of the scan objective's focus the walk presses *Z +1* first (``FORTY_SHALLOW_STANDS``);
a browser walk meets the misbehaviours
as a person does, and the page's 1 s tick may consume a read that a misbehaviour owes, so a run can
differ from the one before it (``FakeCore`` is not thread-safe beyond the GIL). ``demo-zeiss-rough``
is ``demo-zeiss`` over a ``FakeMTB`` that misbehaves as the Zeiss did (m1 §8 D24, #1069, #1156),
served as shipped: its plate is not where the profile says, so the time-lapse recipe asks for one
well first and the walk brings B2 with the page's arrows (``FINDS_PLATE_STANDS``), and what the
stand refuses the run names with the page's words. The page is always
served with ``--dry-run``. The chain of tools that fills the run document runs
*without* it, on the demo's simulated stage: in dry run the stage does not move,
every frame is plastic, and no state past the first three could be reached. The four
guided states (``wells-laid-out``, ``wells-timed``, ``scanned``, ``scan-focus-map``) press the
guided screens' own buttons, *Register the plate*, *Lay out the fields* and *Start the scan*, on
the dry-run page, where each is a run that moves nothing, and so does ``results-all``, which
presses the Results screen's *Run all that are left* over the chain's results (the report and
the export, which move nothing); ``wells-timed`` runs one real ``timing`` beside the page, as the
chain's steps are, and reads the Wells screen's ``Time`` line under the scan's three autofocus
modes; ``scan-focus-map`` types ``map`` in the Scan screen's ``cell_focus`` field and reads the
focus map lines it draws (on the dry-run page, none is kept: ``FOCUS_MAP_NONE`` and the anchor
line, m5 §25); the script never presses a tool's own *Run*. The two Stand states seed the calibration they are about
with a real ``camera-calibration`` beside the page, as the chain's steps are (the dry-run page
"cannot measure the camera"): ``stand-620`` a good one, on ``demo-sample`` only, and
``stand-failed-620`` one that fails (a 2000 µm probe), last; each says where the first line of its
pane sits in the 620 px page (#658). A calibration that succeeds is kept for the stand (m3 §30),
so the server and every step of the chain keep it in ``<work>/stand-data`` (``SMC_STAND_DATA``,
whatever the caller's environment says): the developer's own store is never written (FM-293).

The operator's tool, served at ``/`` beside the bench, is walked on three servers of its own after
the bench's (#859, #888, #927, #861): its ten scan states (``tool-focus-enlarged``,
``tool-lock-refused``, the focus screen after a lock that did not come with the row under the frame
read at both heights (#1169, on ``demo-sample-rough`` only, whose first lock does not come),
``tool-ask-plane``,
the question of B3's plane at 1280 x 620 before it is confirmed, ``tool-going-scan``,
``tool-well-mosaic``, the well on the right half once the map's scan ended, ``tool-going-offline``,
the fields' going screen that says the stand does not move, the two of the
choice of the fields, ``tool-choice`` and ``tool-choice-band``, m5 §34 D13, m5 §30.15 D108, and the two
of its second view, ``tool-shift`` and ``tool-shift-620``, m5 §37 D9) on one that is
**not** in dry run (a dry run's scan takes no frame), and its states of the design (``tool-closed``, ``tool-closed-short``,
``tool-recipe``, ``tool-lacks``, ``tool-wells``, ``tool-folder-refused``, ``tool-folder-used``,
``tool-focus``, ``tool-focus-short``, ``tool-focus-condenser``, ``tool-dry-end``) on one in dry run,
and the time-lapse recipe's walk to its marks screen (timelapse D36, §4.6 D72, #1144): the plate
screen at 1280 x 620 while the frame of Z is in doubt (``tool-lapse-plate``, §4.9 D83, #1233, on
``demo-zeiss-rough`` only, the one stand in doubt), its focus question as it opens (``tool-lapse-focus``), its scan going (``tool-lapse-going``), a STOP in it with the ended screen's card and *Resume* and *Try again* after it (``tool-halted``, m5 §45 D3, D4, #1204), the marks
screen (``tool-marks``) and that screen at 1280 x 620 with the page loaded again
(``tool-marks-620``), the objects it proposes ticked and visited (``tool-mark-visited``, §4.4 D52,
D53, #1068), ``N``, ``K`` and ``D`` pressed with a card's box focused (``tool-mark-keys``) and a
drive to a mark (``tool-mark-driven``, §4.3 D44, #1067), the time-lapse while it runs
(``tool-lapse-imaging``, §4.10 D96, #1073: *Chosen: go on* pressed and the progress line of a time
point read; not where Z is in doubt, since no time-lapse starts there) and last what that press gave
(``tool-lapse-end``, §4.9, #1233: the done screen of a time-lapse that took its images, or, in doubt, the
refusal's line at the marks), on a third that is not in dry run either, each with its run document,
stand data and log (``tool-server.log``, ``tool-dry-server.log``, ``tool-lapse-server.log``) and, on ``demo-sample``, a real
calibration seeded beside it, since the recipe reads the stand's kept one. ``tool-focus-condenser``
picks another position of the focus screen's condenser select at 1280 x 620 and presses *Set
condenser*; the bench's ``snap`` says whether the Drive bar draws the condenser's select (m5 §31 D12,
#745). A stand whose recipe is refused before its first step (the plain demo's profile lacks what
the recipe reads; ``demo-zeiss``'s autofocus focuses one shot at a time, which only the NIS
recipe's map cannot use) reaches ``tool-lacks``, the
card that names the lack with no button, and the tool's other states of that recipe are named not reached
(``NEEDS_REFUSED``, m5 §35 D9, #868); ``demo-sample`` lacks nothing and does not reach it. The
time-lapse recipe is not refused on ``demo-zeiss`` or ``demo-zeiss-rough`` (timelapse §4.3, #1067): its walk to the marks
presses no *Lock the autofocus* and confirms no plane there (``ONE_SHOT_STANDS``), the operator's focus
by eye being the question, and the walk's states (``TOOL_LAPSE_STATES``) are
reached on it, where the wells hold embryos (``embryos_per_well``) that the recipe finds: the
tool has no preset control, so the third server serves a copy of the profile whose scan-plan
suggestion is the pair of the ``zeiss-embryos`` preset (``embryo_profile``, §4.4 D54). The two folder
states (m5 §33 D13, #950) type a folder in the plate screen's row **without
Enter** and press *Use this folder*, as an operator does, so that the text that reaches the server
is the input's ``value_input``: a folder that holds files (the red line, the suggestion, the folder
in use unchanged) and a new one (the line with the free space, the row showing the new folder).
The scan server of ``demo-sample`` and of ``demo-sample-rough`` serves a copy of the profile with its cells dark
(``[sample] cell_radius_um = 6.0`` and ``cell_intensity = -2500.0``) through ``ui_snap_dark.py``,
which also draws the glass the survey reads as smooth (the 10x's frames; the 40x's keep the demo's
own, so that the recipe's check of the scan objective's kept calibration reads its field, #1025)
and keeps the camera calibrations at both objectives: the recipe then goes on after the map by itself to the choice of the fields, which
``tool-choice`` photographs at the stand's band and ``tool-choice-band`` again after a band of
``TOOL_BAND_UM`` um was typed and *Choose again* pressed with the mouse (the press commits the
number), reading for each the counts, the band in use, the well select, the figure's title and
inner frame, whether the drawn picture fills the inner height within ``TOOL_FILL_PX`` px, and the
shift's line. The same copy gives the 40x the shift the Ti2-E measured (``[sample]
objective_shift_um = {40x = [16.0, -40.0]}``, ``SHIFT_FORTY_UM``), so that the recipe's
``objective-shift`` step measures one from the texture on every edge and the choice screen offers
its second view (m5 §37, #1056): ``tool-shift`` presses *The shift* (1280 x 800) and
``tool-shift-620`` *Without the shift* at 1280 x 620, each reading the switch's and the select's
options, the picture's title, the legend, the edge's words, the picture's drawn size and where
every control lies against the window. Then the field editor at the 40x (m5 §36 D15, #1074):
``tool-edit`` presses *Look at the fields at the 40x*, waits for the first field's frame and times
``N`` in the browser, from Playwright's press to the frame's title naming the next field (the first
press cold, the median of five more warm); ``tool-edit-cells`` walks ``N`` to a frame the model
(a fake server of ``ui_snap_dark.py``, no torch) found cells on, presses ``C``, clicks a box, clicks
off every box and presses ``V``, then leaves the mode (m5 §41 D11): it says the cells line after each
step, the time from the image to the boxes in the browser, the boxes' texts and that no click moved
the field (the frame's title is the same); ``tool-edit-moved`` presses ``N``, clicks 60 camera pixels
right of the frame's centre, ``D``, ``A``, walks back to the well's first field, then picks the
step ``50 um`` by its button, presses ``ArrowRight`` and puts the field and the step back
(``arrow after the step:``); ``tool-edit-620`` reads the editor at 1280 x 620. Each reads the
frame's title, the editor's card and the lines under the buttons. Every ``tool-*`` state also says ``page width: <scrollWidth> of <innerWidth>``,
``rail: <words>``, ``rail time: <words>``, ``tab title: <title>`` and ``header row: <h> px`` (m5
§38, #1072; §40, #1143; #1179): a page wider than its window is a finding of the summary, the
rail's words say where the recipe is, its time says how long is left (from times made up for the
picture: ``ui_snap_dark.py seed`` keeps them on the simulated stand, so a dry run's states read
``time left not known yet``), the tab's title says whose turn it is, and the header row's height
says when the header grew. ``tool-folder-refused`` presses the suggestion button
the refusal draws (``suggestion button:``, ``suggestion pressed:``), and ``tool-lacks`` reads the
closing step of the card that names the recipe to choose instead.

A run takes about twelve minutes. Each state is a line as it ends, on stdout and in
``<out>/progress.log``, and the last line is ``ui-check: exit <code>``: a session waits for it with
``wait_for_run.py --log <out>/progress.log``. Two runs of one commit's ``summary.txt`` are compared
with ``ui_compare.py``.

Exit codes: 0 every state reached, the server logged no error and stopped by
Ctrl-C; 1 the job could not be done (no playwright, no browser, the server never
served); 2 refused (the guard, or a bad option); 3 the PNGs are written and
something needs reading (a state not reached, a server or browser error, a server
that did not stop cleanly); 130 interrupted.

Stdlib only at import (``playwright`` is imported inside ``load_playwright``), ASCII
output, UTF-8 files. Measured on macOS only (#268); Windows stops the server with
``terminate()`` and says that the Ctrl-C path was not exercised.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import math
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
PROFILES_DIR = ROOT / "profiles"
DEFAULT_OUT = ROOT / ".claude" / "ui-check"

#: The stands the script may serve, a constant and not a parameter (#268). ``demo-sample-rough`` is
#: ``demo-sample`` over a ``FakeCore`` that misbehaves (m1 §8, #1066): no adapter, no vendor DLL.
#: ``demo-zeiss-rough`` is ``demo-zeiss`` over a ``FakeMTB`` that misbehaves (m1 §8 D24, #1156).
ALLOWED_STANDS = (
    "demo-sample",
    "demo",
    "demo-zeiss",
    "demo-sample-rough",
    "demo-zeiss-rough",
)

SERVING_LINE = "serving the plate page"
#: The page redraws on a 1 s tick (m5 §3): one pause after each action.
SETTLE_MS = 1500
#: Playwright waits 30 s for a disabled control by default: a state is not worth that
#: (FM-162).
DEFAULT_TIMEOUT_MS = 10_000
#: How long Connect may take to show on the strip: the demo opens in 17 ms, and the
#: strip follows on the next 1 s tick.
CONNECT_TIMEOUT_MS = 15_000
STEP_TIMEOUT_S = 120.0
SERVE_TIMEOUT_S = 60.0
READY_POLL_S = 0.1
#: A wait is sliced so that Python runs its Ctrl-C handler between two of them (FM-83).
WAIT_SLICE_S = 0.25
STOP_GRACE_S = 25.0
TERMINATE_GRACE_S = 10.0
KILL_GRACE_S = 5.0

#: The first five need no chain and are reached on both stands (``enlarged`` presses the image's
#: *Enlarge* after the snap, m5 §24.6, and ``expert`` stays before the chain's states for the
#: same reason, m5 §17.8); the next five need the results of a real run of the workflow
#: (``results-all`` presses *Run all that are left* over them, m5 §17.11.4, and
#: ``well-framed`` double-clicks the well of the chain's first frame, clicks that frame and
#: presses *Whole plate*, m5 §24.6, before ``turned`` renames the wells); the next
#: two are the short-page shots of D12 (m5 §17.2, §17.8), reached alone again, after them; the
#: last four walk the Wells and Scan screens by their own buttons (m5 §17.10.4, #445), the
#: second reading the Wells screen's ``Time`` line under the scan's three autofocus modes
#: (§17.12.12 D42, #592) and the fourth the Scan screen's focus map lines with ``map`` typed
#: (§25 D2, D3, #634): they need a sample to register the plate from, so ``demo-sample``
#: only, and nothing of the chain. ``scan-focus-map`` follows ``scanned`` and leaves the field
#: as it is, since nothing after it scans. ``stand-failed-620`` is the last: the Stand screen after a
#: calibration that failed (m5 §22.2, #625), at the short height, reached alone on both stands;
#: its failed record replaces the calibration ``stand-620`` seeded, so nothing may come after it
#: (#658).
ALONE_STATES = ("empty", "wells-selected", "snap", "enlarged", "expert")
CHAIN_STATES = ("after-density", "with-route", "results-all", "well-framed", "turned")
SHORT_STATES = ("stand-620", "plate-620")
GUIDED_STATES = ("wells-laid-out", "wells-timed", "scanned", "scan-focus-map")
FAILED_STATES = ("stand-failed-620",)
#: The operator's tool at ``/`` (m5 §30.8 D22, #888), after the bench's seventeen, on a server
#: of its own that is **not** in dry run (a dry run's scan takes no frame and reports nothing):
#: the focus screen with the frame enlarged and zoomed by the wheel, then the going screen in
#: the middle of the map's scan, then the well's mosaic on the right half once the scan the first
#: STOP interrupted has been resumed and has ended (m5 §30.11 D49, #927). The recipe then turns to
#: the scan objective and asks its focus (version 9, #988: ``tool-well-mosaic`` waits for the
#: question and ``tool-going-offline`` answers it), goes on by itself, and stops at the choice of
#: the fields (version 8): the two choice states (m5 §34 D13, #947) photograph that screen, then
#: again after a band of
#: ``TOOL_BAND_UM`` um was typed and *Choose again* pressed. ``tool-ask-plane`` (m5 §30.15 D108,
#: #1042) photographs B3's plane question at 1280 x 620 before it is confirmed, between
#: ``tool-focus-enlarged`` and ``tool-going-scan``; ``tool-going-offline`` photographs the going
#: screen of the ``fields`` step, while ``route`` runs and the page says the stand does not move,
#: between ``tool-well-mosaic`` and ``tool-choice``. ``demo-sample`` only (the plain demo
#: has nothing to register), served with its cells dark (``ui_snap_dark.py``).
#: ``tool-lock-refused`` (#1169) comes after ``tool-focus-enlarged`` and is reached on a stand of
#: ``FIRST_LOCK_REFUSED_STANDS`` only: it presses *Lock the autofocus*, waits for the warning line,
#: reads at 1280 x 800 and at 1280 x 620 whether *Live*, *Z +1* and *Lock the autofocus* are in the
#: window, photographs the shorter one and only then locks and goes on. On another stand
#: ``tool-focus-enlarged`` locks and goes on itself.
TOOL_CHOICE_STATES = ("tool-choice", "tool-choice-band")
#: The choice screen's second view (m5 §37 D9, #1056), after ``tool-choice-band`` on the same server:
#: ``tool-shift`` presses *The shift* (1280 x 800) and reads the first edge with its shift applied,
#: ``tool-shift-620`` presses *Without the shift* at 1280 x 620. The served profile gives the 40x the
#: Ti2-E's shift (``dark_profile``), so that the recipe's measure reads one from the texture.
TOOL_SHIFT_STATES = ("tool-shift", "tool-shift-620")
#: The field editor at the 40x (m5 §36 D15, #1074), after the shift's states on the same server (the
#: edits they write would change no state before them): ``tool-edit`` presses *Look at the fields at
#: the 40x* and reads the first field's frame, then times ``N`` in the browser, once cold and
#: ``TOOL_EDIT_WARM_PRESSES`` times warm; ``tool-edit-cells`` walks ``N`` to a frame the model found
#: cells on and corrects them in the cells mode, which it then leaves off (m5 §41 D11): a field
#: that shows cells stays as it was, since no click moves it in the mode; ``tool-edit-moved`` presses
#: ``N``, clicks ``TOOL_EDIT_CLICK_PX`` px right of the frame's centre, ``D``, ``A`` (a field added
#: where the stage is, beside the one ``D`` went to: an overlap), goes back to the well's first field,
#: then picks the step ``TOOL_EDIT_BIG_STEP`` and presses ``ArrowRight`` while its button has the
#: focus; ``tool-edit-620`` photographs the editor at 1280 x 620.
TOOL_EDIT_STATES = (
    "tool-edit",
    "tool-edit-cells",
    "tool-edit-moved",
    "tool-edit-620",
)
TOOL_SCAN_STATES = (
    "tool-focus-enlarged",
    "tool-lock-refused",
    "tool-ask-plane",
    "tool-going-scan",
    "tool-well-mosaic",
    "tool-going-offline",
    *TOOL_CHOICE_STATES,
    *TOOL_SHIFT_STATES,
    *TOOL_EDIT_STATES,
)
#: The tool's five states of m5 §30.2 D11 (#859) and the focus screen at the stand's height
#: (§30.9 D27, #911), on a third server, in dry run like the bench's, with a fresh run document of
#: its own: the closed stand at 1280 x 800 and at 1280 x 620 (the page as it opens, so before
#: anything connects it), the plate screen with two wells tapped, the focus screen with Live going
#: at both heights and the dry run's end after the map. ``tool-closed-short`` is the second and not
#: the last as D11 lists it: the stand is open after the next state's Connect, and a closed screen
#: cannot be photographed again on the same server. ``tool-focus-short`` follows ``tool-focus`` and
#: puts the viewport back, so that ``tool-dry-end`` presses its button where the others did.
#: ``tool-focus-condenser`` (m5 §31 D12, #745) follows ``tool-focus-short``: at the short height again
#: it picks another position of the condenser's select, presses *Set condenser* and waits for the line.
#: ``tool-lacks`` (m5 §35 D9, #868) follows ``tool-recipe``: the tool of a stand whose recipe is
#: refused before its first step, with the card that names what the stand lacks and no button
#: (on the plain demo, the page as it opens; on ``demo-zeiss``, after *Connect the stand*, whose
#: press opens the stand and judges the recipe on it). It is the last state a stand of that kind
#: reaches: every state after it needs a press the page no longer offers there.
#: The two folder states (m5 §33 D13, #950) follow ``tool-wells``, on the plate screen: the folder
#: is open only until the plate's question is answered, which ``tool-focus`` does; the refusal is
#: first because it changes nothing, and the use is second because it switches the document (the
#: wells stay chosen, so ``tool-focus`` goes on in the new folder).
TOOL_DRY_STATES = (
    "tool-closed",
    "tool-closed-short",
    "tool-recipe",
    "tool-lacks",
    "tool-wells",
    "tool-folder-refused",
    "tool-folder-used",
    "tool-focus",
    "tool-focus-short",
    "tool-focus-condenser",
    "tool-dry-end",
)
#: The time-lapse recipe's marks screen (timelapse D36, #861) on a fourth server of its own, **not**
#: in dry run (a dry run's map takes no frame, so no mosaic exists to mark): the recipe chosen in
#: the plate screen's select, the plate, the focus question (``tool-lapse-focus``), the lock,
#: B3's plane, the map's scan (``tool-lapse-going``), a STOP in that scan and the ended screen's
#: card, then *Resume* and *Try again*, which go on (``tool-halted``, m5 §45 D3, D4, #1204), then a
#: mark on each of B2 and B3 by a click on the well's mosaic (``tool-marks``), the same screen at
#: 620 px (``tool-marks-620``), a tick and a
#: visit (``tool-mark-visited``), ``N``, ``K`` and ``D`` from a card's box (``tool-mark-keys``,
#: timelapse §4.6 D72, #1144), ``tool-mark-driven`` (timelapse §4.3 D44, #1067): *Drive*
#: pressed, a click on B2's mark, and the line the page says once the stage went there;
#: ``tool-lapse-imaging`` (§4.10 D96, #1073): *Chosen: go on* pressed and the time-lapse
#: photographed while it runs (``NO_LAPSE_IN_DOUBT`` on a stand of ``Z_IN_DOUBT_STANDS``); and
#: ``tool-lapse-end`` last (§4.9, #1233), since *Chosen: go on* leaves the marks screen: the done
#: screen, or the refusal's line on a stand of ``Z_IN_DOUBT_STANDS``. ``tool-lapse-plate`` is the
#: first, the plate's question at 620 px on such a stand only (``Z_IS_SET`` elsewhere). Reached on
#: ``demo-sample`` and on ``demo-zeiss`` (the walk there is the eye's: no lock and no plane,
#: ``ONE_SHOT_STANDS``); named ``NEEDS_REFUSED`` on a stand in ``LAPSE_REFUSED_STANDS``.
TOOL_LAPSE_STATES = (
    "tool-lapse-plate",
    "tool-lapse-focus",
    "tool-lapse-going",
    "tool-halted",
    "tool-marks",
    "tool-marks-620",
    "tool-mark-visited",
    "tool-mark-keys",
    "tool-mark-driven",
    "tool-lapse-imaging",
    "tool-lapse-end",
)
#: Every state of the tool, in the order of the servers that take them.
TOOL_STATES = (*TOOL_SCAN_STATES, *TOOL_DRY_STATES, *TOOL_LAPSE_STATES)
#: The tool states photographed at ``SHORT_VIEWPORT_HEIGHT_PX``: the viewport goes back after each.
TOOL_SHORT_STATES = (
    "tool-lock-refused",
    "tool-ask-plane",
    "tool-shift-620",
    "tool-edit-620",
    "tool-closed-short",
    "tool-focus-short",
    "tool-focus-condenser",
    "tool-lapse-plate",
    "tool-marks-620",
)
#: The dry-run states that need no recipe step: the stand is closed (reached on both stands).
#: ``tool-recipe`` is the closed plate screen with the second recipe chosen in its select; the
#: press that goes on is the next state's, which chooses the first again before it connects.
TOOL_CLOSED_STATES = ("tool-closed", "tool-closed-short", "tool-recipe")
#: The state a tool state goes on from: it is not reached when that one was not (it starts where
#: the other ended). A state that is in no key is independent: a failed ``tool-closed-short``
#: blocks nothing, since ``tool-wells`` connects by itself.
TOOL_NEEDS = {
    "tool-lock-refused": "tool-focus-enlarged",
    "tool-ask-plane": "tool-focus-enlarged",
    "tool-going-scan": "tool-ask-plane",
    "tool-well-mosaic": "tool-going-scan",
    "tool-going-offline": "tool-well-mosaic",
    "tool-choice": "tool-well-mosaic",
    "tool-choice-band": "tool-choice",
    "tool-shift": "tool-choice",
    "tool-shift-620": "tool-choice",
    "tool-edit": "tool-choice",
    "tool-edit-cells": "tool-edit",
    "tool-edit-moved": "tool-edit",
    "tool-edit-620": "tool-edit",
    "tool-folder-refused": "tool-wells",
    "tool-folder-used": "tool-wells",
    "tool-focus": "tool-wells",
    "tool-focus-short": "tool-focus",
    "tool-focus-condenser": "tool-focus",
    "tool-dry-end": "tool-focus",
    "tool-lapse-going": "tool-lapse-focus",
    "tool-halted": "tool-lapse-going",
    "tool-marks": "tool-halted",
    "tool-marks-620": "tool-marks",
    "tool-mark-visited": "tool-marks",
    "tool-mark-keys": "tool-mark-visited",
    "tool-mark-driven": "tool-marks",
    # The objects ticked, on every stand (``demo-zeiss``'s proposals are not until then).
    "tool-lapse-imaging": "tool-mark-visited",
    "tool-lapse-end": "tool-mark-visited",
}
#: The state a bench state goes on from, for ``--states`` only (``with_needs``): a whole walk goes
#: through them in order anyway, and the bench's walk does not skip a state for them.
BENCH_NEEDS = {
    "snap": "wells-selected",
    "enlarged": "snap",
    "after-density": "wells-selected",
    "with-route": "after-density",
    "results-all": "with-route",
    "well-framed": "after-density",
    "turned": "after-density",
    "wells-timed": "wells-laid-out",
    "scanned": "wells-laid-out",
    "scan-focus-map": "wells-laid-out",
}
STATE_NAMES = (
    *ALONE_STATES,
    *CHAIN_STATES,
    *SHORT_STATES,
    *GUIDED_STATES,
    *FAILED_STATES,
    *TOOL_STATES,
)
REACHABLE_ALONE = len(ALONE_STATES)
#: The states photographed at ``SHORT_VIEWPORT_HEIGHT_PX``: the viewport goes back after each.
SHORT_PAGE_STATES = (*SHORT_STATES, *FAILED_STATES)

#: Why the guided states are not reached on the plain demo (m5 §17.10.4): its plate has no
#: references to register from, and a registration from three centres by eye is a hand's work.
NO_SAMPLE_TO_REGISTER = "the demo has no sample to register from"
#: Why the tool goes no further than its lacks card on a stand whose recipe is refused (m5 §35 D9,
#: #868): the recipe judges what it needs before its first step, the page then draws the card that
#: names the lack and no button, so no state that goes on from a press can be reached. The plain
#: demo's profile names none of the three things the recipe reads there (``[recipe]``'s two
#: objectives and ``[holder]``'s centre), and ``demo-zeiss``'s autofocus focuses one shot at a
#: time (m4 §11.9), which the recipe, locking it for the map's scan, cannot use (both measured with
#: ``smc recipes check``). ``tool-lacks`` photographs the refusal.
NEEDS_REFUSED = "the recipe is refused before its first step on this stand (#868)"
#: The stands ``plate-to-nis`` (the tool's default recipe, which the scan and dry-run servers walk)
#: is refused on, by what their profile or their autofocus lacks (above); a test pins each fact,
#: so that a stand that gains what it lacked turns this red.
REFUSED_STANDS = frozenset({"demo", "demo-zeiss", "demo-zeiss-rough"})
#: The stands ``plate-to-timelapse`` (the time-lapse server's recipe) is refused on: it never turns
#: to the scan objective and, where the autofocus does not hold focus, has the operator focus by
#: eye (timelapse §4.3 D41, #1067), so the plain demo's profile, which names no objective and no
#: holder, is the one stand of the three that lacks. A test pins the fact against
#: ``PLATE_TO_TIMELAPSE.needs``.
LAPSE_REFUSED_STANDS = frozenset({"demo"})
#: Why ``tool-lacks`` is not reached on ``demo-sample``: its profile and its autofocus give the
#: recipe everything it needs, so the card is never drawn there.
NOTHING_LACKS = "demo-sample lacks nothing the recipe needs"
#: Why ``tool-lock-refused`` is not reached on a stand whose first lock comes: nothing there
#: refuses a lock, so there is no warning line to photograph.
LOCK_COMES = (
    "this stand's first lock comes: there is no refused lock to photograph (#1169)"
)
#: Why the tool's three closed screens are not reached on the plain demo: its profile lacks what
#: the recipe reads, so the page opens on the lacks card, with no *Connect the stand* button for
#: them to show (``tool-lacks`` photographs that page).
LACKS_AT_THE_START = (
    "the demo profile lacks what the recipe needs, so the page opens on the card that says "
    "so, with no Connect button: see tool-lacks"
)
#: Why ``wells-timed`` is not taken on ``demo-zeiss`` (measured, #893): its autofocus holds focus
#: one shot at a time and is never locked (m4 §11.9), so ``timing`` has no lock time to measure
#: (``refocus_ms`` is null) and the plan's two figures are equal: the Time line reads the same under
#: the scan's three autofocus modes (``guide.time_line``), and the state, which waits for the line
#: to change after each typed mode, timed out ten seconds after the first one.
ONE_SHOT_NO_TIME_LINE = (
    "the stand's autofocus holds focus one shot at a time and is never locked: timing has no lock "
    "time to measure, so the Time line reads the same under the three autofocus modes (measured: "
    "it did not change within 10 s of typing off)"
)
#: The states a stand cannot give, by stand and state (never silent: ``plan_states`` names them).
#: The tool's states that go on past the focus question are not here: the page says why itself, on
#: its ended screen (``_wait_dry``, ``_act_tool_going_scan``).
STAND_CANNOT = {
    "demo-zeiss": {"wells-timed": ONE_SHOT_NO_TIME_LINE},
    "demo-zeiss-rough": {"wells-timed": ONE_SHOT_NO_TIME_LINE},
}
#: The stands whose autofocus holds focus one shot at a time and is never locked (m4 §11.9): the
#: tool's walk does not wait for the strip to read the lock there (``_wait_for_the_lock``).
ONE_SHOT_STANDS = frozenset({"demo-zeiss", "demo-zeiss-rough"})
#: The stands whose first lock after a connection does not come (m1 §8 D12, #1045 F19, #1070): the
#: autofocus reads on and not locked for ``lock_timeout_s``, then the layer switches it off. The
#: operator presses *Lock the autofocus* once more, and the walk does (``_wait_for_the_lock``). A
#: test pins the fact, so that a stand whose first lock comes turns this red.
FIRST_LOCK_REFUSED_STANDS = frozenset({"demo-sample-rough"})
#: The stands whose 40x is sharp only within a few um of the plane (the rough profile's ``[sample]
#: depth_of_field_um``, m1 §8 D9): at the question of the scan objective's focus the walk focuses
#: first, as the operator does (``_focus_the_forty``), or the recipe's check of the 40x's kept
#: calibration cannot read its field. A test pins the fact, so that a stand that gains or loses a
#: depth of field turns this red.
FORTY_SHALLOW_STANDS = frozenset({"demo-sample-rough"})
#: How many times that walk presses *Z +1*: the layer's lock at the map objective ends ``below_um``
#: (10 um) under the plane (m1 §8 D13), and the tool's focus screen shows no Z, so the presses are
#: counted and not read (D23).
FORTY_FOCUS_PRESSES = 10
#: The stands whose XY restarts at each power-on, so that the time-lapse recipe asks the operator
#: to bring one well before its focus question (``find-plate``, timelapse §4.5 D58, m1 §8 D24): the
#: walk answers it with the page's arrows. A test pins the fact against each stand's ``[holder]``.
FINDS_PLATE_STANDS = frozenset({"demo-zeiss-rough"})
#: The stands whose Z is in a frame of its own until the first objective turn after a power-on, as
#: the Zeiss's is (timelapse §4.9, #1233): the plate's card asks for the turn first
#: (``tool-lapse-plate``) and *Chosen: go on* is refused at the marks (``tool-lapse-end``). A test
#: pins the fact against each profile's ``[rough]``.
Z_IN_DOUBT_STANDS = frozenset({"demo-zeiss-rough"})
#: Why ``tool-lapse-plate`` is not reached on the other stands: ``tool-wells`` is their plate card.
Z_IS_SET = "this stand's Z is absolute: the plate's card asks for no turn there (#1233)"
#: Why ``tool-lapse-imaging`` is not reached there (timelapse §4.10 D96).
NO_LAPSE_IN_DOUBT = "the frame of Z is in doubt: no time-lapse starts, so none runs to photograph (#1233)"

#: The viewport the page is designed for (m5 §17.3): the strip, the step bar, both
#: figures and the drive bar are on screen at 1280 x 800, the floor of a stand PC.
VIEWPORT_WIDTH_PX = 1280
VIEWPORT_HEIGHT_PX = 800

#: The page of the owner's walk of #431: a 1280 x 800 window gave a 1280 x 623 page, and the
#: Stand and Plate screens must show their title, lead, fields and first action in it (m5
#: §17.2 D12). ``stand-620`` and ``plate-620`` shoot those two screens at this height.
SHORT_VIEWPORT_HEIGHT_PX = 620

#: The screens' titles, as the page draws them (``guide.SCREEN_TITLES``, which a test pins
#: this to: this script imports nothing of smc at import).
SCREEN_TITLE_OF = {
    "stand-620": "Which stand, and which preset?",
    "stand-failed-620": "Which stand, and which preset?",
    "plate-620": "Where is the plate?",
    # The Scan screen's title names the plan's wells (``guide.scan_title``): the two wells
    # ``wells-laid-out`` types, in plate order.
    "wells-laid-out": "Which wells?",
    # ``wells-timed`` stays on the Wells screen (m5 §17.12.12 D42).
    "wells-timed": "Which wells?",
    "scanned": "Scan B2 and B11",
    # ``scan-focus-map`` is on the Scan screen, with the plan's two wells (m5 §25 D2).
    "scan-focus-map": "Scan B2 and B11",
    # The Results screen's title is the screen's own name (``guide.SCREEN_TITLES``).
    "results-all": "Results",
}

#: What the Stand screen's two calibration panes start with (m5 §23.2 D3, §22.2 D1), as the page
#: draws them and a test pins to ``guide`` (this script imports nothing of smc at import): the
#: numbers pane's first line ``Camera calibration at <objective>, measured <when>.`` (or
#: ``Camera calibration (objective not recorded), ...``) and the failed line ``The last
#: calibration failed: <the tool's words>``. The states wait for these texts, never a delay, and
#: read each pane's first line (``FIRST_LINE_PARTS``).
CALIBRATION_NUMBERS = re.compile(r"^Camera calibration (at |\()")
CALIBRATION_FAILED = re.compile(r"^The last calibration failed")
NUMBERS_PART = "calibration numbers, first line"
FAILED_PART = "calibration failed, first line"
#: The parts that are read by their first line: the numbers pane is three lines and the failed
#: line wraps, and a box of the whole pane says ``NO`` for a pane whose first line is in view.
FIRST_LINE_PARTS = (NUMBERS_PART, FAILED_PART)
#: What the demo stand says when it is not seeded: its camera images no sample, and the same
#: ``camera-calibration`` run fails there (``the two moves gave parallel shifts``).
NOT_SEEDED = "not seeded (the demo camera images no sample: it cannot be measured)"

#: What the Results screen says (m5 §17.4.5, §17.11), as the page draws it and a test pins to
#: ``guide`` (this script imports nothing of smc at import): the five rows' plain names in the
#: checklist's order, the chain's button and the files block's heading. A row whose tool is done
#: has the state line ``Done <date> ...``; the chain's own line says ``Done: ...`` and does not
#: match ``DONE_ROW``.
RESULT_ROWS = (
    "Count the cells",
    "Density per well",
    "Route through the densest fields",
    "Report",
    "Export for NIS-Elements",
)
RUN_ALL = "Run all that are left"
#: The label of the offsets block's *Measure the offsets* (``guide.OFFSETS_MEASURE_LABEL``): the
#: script looks for the block by its button, with a copy that a test pins to the guide's and to
#: the widget's (this script imports nothing of smc at import, FM-45; m5 §18.6 D23).
OFFSETS_MEASURE = "Measure the offsets"
FILES_HEADING = "Where the files are"
DONE_ROW = re.compile(r"^Done \d{4}-\d\d-\d\d")
#: The image's toggle and its two labels (``smc.ui.image_view.ENLARGE_LABEL`` and ``REDUCE_LABEL``,
#: which a test pins this to: this script imports nothing of smc at import). The button reads
#: *Reduce* while the view is enlarged, and its ``bk-active`` class is what ``enlarged`` waits for.
ENLARGE_LABEL = "Enlarge"
REDUCE_LABEL = "Reduce"
#: How close to the viewport's width the enlarged canvas must be to be said to span it, in pixels
#: (m5 §24.6: 1270 of 1280), the least height it is said to be tall enough at, and how far the
#: canvas after *Reduce* may be from the one before and still be called the same box. They decide
#: a word in ``summary.txt``, never an exit code.
ENLARGED_WIDTH_SLACK_PX = 10.0
ENLARGED_MIN_HEIGHT_PX = 400.0
SAME_BOX_TOLERANCE_PX = 1.0
#: The two figures' names and the map's *Whole plate* (``smc.ui.plate_map.MAP_FIGURE_NAME`` and
#: ``WHOLE_PLATE_LABEL``, ``smc.ui.image_view.IMAGE_FIGURE_NAME``, which a test pins these to:
#: this script imports nothing of smc at import). ``well-framed`` finds the figures through
#: BokehJS by these names (m5 §24.5, §24.6).
MAP_FIGURE_NAME = "smc-plate-map"
IMAGE_FIGURE_NAME = "smc-image-view"
WHOLE_PLATE_LABEL = "Whole plate"
#: How far apart two readings of the map's ranges may be and still be called the same, in µm:
#: a frame of 100 mm is drawn at about a hundred micrometres a pixel. A word in ``summary.txt``.
SAME_RANGES_UM = 1.0
#: The operator's tool's words and names (``smc.ui.tool``'s labels, ``smc.ui.tool_page``'s names
#: and lines, which a test pins these to: this script imports nothing of smc at import). The
#: tool's states press its own controls by these names (m5 §30.8 D22).
TOOL_CONNECT = "Connect the stand"
#: The first press of a held stand that nothing was posted to (``smc.ui.tool.LABEL_BEGIN``, m5
#: §30.10 D29): no state of this script reaches it (the stand is closed at the start and the
#: first press connects), and a page served on a stand that is held reads it.
TOOL_BEGIN = "Begin"
TOOL_PLATE_ON = "The plate is on: go on"
TOOL_FOCUSED = "In focus: go on"
TOOL_TRY_AGAIN = "Try again"
#: The header's button that clears the halt a STOP leaves (``tool_page``'s ``resume_button``): *Try
#: again* is refused until it is pressed (``guide.SCAN_HALTED``).
TOOL_RESUME = "Resume"
#: The right half's controls on the focus and going screens once the map's scan builds the wells'
#: mosaics (``tool_page``: ``RIGHT_VIEW_NAME``, ``MOSAIC_WELL_NAME``, ``MOSAIC_BACK_NAME`` and
#: ``MOSAIC_BACK_LABEL``, which a test pins these to, m5 §30.11 D45): the *Frames* / *Well* radio
#: and the well select are found by their class names, the way back by its label. The radio
#: reads ``TOOL_WELL_VIEW`` when the well is drawn.
TOOL_RIGHT_VIEW_CLASS = "smc-tool-right-view"
TOOL_MOSAIC_WELL_CLASS = "smc-tool-mosaic-well"
TOOL_MOSAIC_BACK = "Back to the well"
TOOL_WELL_VIEW = "Well"
#: The choice screen (m5 §34, #947), by what a test pins to ``smc.ui.tool.LABEL_SAVE_LIST`` and
#: ``smc.ui.tool_page``'s ``BAND_INPUT_NAME``, ``CHOICE_WELL_NAME``, ``CHOOSE_AGAIN_LABEL`` and
#: its three lines: *Save* is the screen's own button, the band's number is typed into an input
#: found by its class, the lines are found by what each begins with (``TOOL_COUNTS_LINE``: ``At
#: 800 um: 14 fields ...``, ``TOOL_BAND_LINE``: ``In use: ...``, ``TOOL_SHIFT_LINE``: ``The fields
#: are chosen on ...``).
TOOL_SAVE_LIST = "Save the list for NIS-Elements"
TOOL_CHOOSE_AGAIN = "Choose again"
TOOL_BAND_CLASS = "smc-tool-band"
TOOL_CHOICE_WELL_CLASS = "smc-tool-choice-well"
TOOL_COUNTS_LINE = re.compile(r"^At (\d+(?:\.\d+)?) um: ")
TOOL_BAND_LINE = re.compile(r"^In use: ")
TOOL_SHIFT_LINE = re.compile(r"^The fields are chosen on the ")
#: The choice screen's second view (m5 §37, #1056), by what a test pins to ``smc.ui.shift_overlay``'s
#: ``SHIFT_SWITCH_NAME``, ``SHIFT_EDGE_NAME``, ``SHIFT_APPLIED_NAME``, ``SHIFT_SWITCH`` and
#: ``SHIFT_APPLIED``, and its lines to what each begins with (the legend ``SHIFT_LEGEND``, the edge's
#: words ``SHIFT_WORDS`` and the hint ``SHIFT_ZOOM_HINT``): the switch and the toggle are
#: radio groups found by their class, their buttons by their labels, and the select by its class.
TOOL_SHIFT_SWITCH_CLASS = "smc-tool-shift-switch"
TOOL_SHIFT_EDGE_CLASS = "smc-tool-shift-edge"
TOOL_SHIFT_APPLIED_CLASS = "smc-tool-shift-applied"
TOOL_THE_FIELDS = "The fields"
TOOL_THE_SHIFT = "The shift"
TOOL_WITH_THE_SHIFT = "With the shift"
TOOL_WITHOUT_THE_SHIFT = "Without the shift"
TOOL_SHIFT_LEGEND = re.compile(r"^Magenta: ")
TOOL_SHIFT_WORDS = re.compile(r" sees this edge \(")
TOOL_SHIFT_HINT = re.compile(r"^Wheel: zoom in \(")
#: An edge as the shift view's select offers it (``SHIFT_EDGE_OPTION``): the well and the side the
#: picture's title then names (``SHIFT_TITLE``). One with a shift ends in ``um``.
TOOL_SHIFT_OPTION = re.compile(r"^(\S+) (\S+) \(wall at the \w+\): .* um$")
#: The field editor at the 40x (m5 §36 D15, #1074), by what a test pins to ``smc.ui.field_editor``'s
#: words and ``smc.ui.tool_page``'s ``EDIT_NAME`` and ``EDIT_MAP_NAME``: *Look at the fields at the
#: 40x* opens it from the choice's column, *Back to the band* leaves it, its buttons carry the class
#: ``TOOL_EDIT_CLASS``, the well's picture is the figure ``TOOL_EDIT_MAP_NAME``, and the 40x frame's
#: title names the field and its place (``B2_r003, field 4 of 14 in B2: as proposed``). The lines
#: under the buttons are found by what each begins with.
TOOL_WALK = "Look at the fields at the 40x"
TOOL_EDIT_BACK = "Back to the band"
TOOL_EDIT_CLASS = "smc-tool-edit"
TOOL_EDIT_MAP_NAME = "smc-tool-edit-map"
TOOL_EDIT_BUTTONS = (
    "Next (N)",
    "Previous (P)",
    "Delete (D)",
    "Add here (A)",
    "Undo (Z)",
    "Redo (Y)",
    "Take again (T)",
    "Live (L)",
)
TOOL_EDIT_STEP = "Arrows move the field by (um)"
#: The step's buttons (``smc.ui.field_editor``'s ``NUDGE_STEPS_UM``, m5 §39 D5): ``tool-edit-moved``
#: picks the largest, presses an arrow while that button has the focus, then puts the default back.
TOOL_EDIT_BIG_STEP = "50 um"
TOOL_EDIT_DEFAULT_STEP = "10 um"
#: The editor's request card (``smc.ui.tool.EDIT_CARD``, m5 §38 D3.4): the headline it starts with
#: and how many panes it draws (the headline, the keys as one pane of two steps, the press: no why).
TOOL_EDIT_CARD_HEADLINE = "Look at each field at the 40x"
TOOL_EDIT_CARD_PANES = 3
TOOL_EDIT_TITLE = re.compile(r"^(\S+), field (\d+) of (\d+) in (\S+): ")
TOOL_EDIT_FIELD_LINE = re.compile(r"^\S+: field \d+ of \d+, ")
TOOL_EDIT_PROBLEMS = re.compile(r"^(\d+ overlaps? and |No overlap)")
TOOL_EDIT_TIME = re.compile(r"^Key to image: ")
TOOL_EDIT_LIGHT = re.compile(r"^Light: ")
TOOL_EDIT_FOCUS = re.compile(r"^Not sharp\? ")
#: ``tool-edit``'s Live (m5 §36 D11, D12), by the words of ``LIVE_TITLE``, ``LIVE_ENDED_TITLE``
#: and ``LIGHT_LIVE``, which a test pins.
TOOL_EDIT_LIVE = "; Live: L ends it"
TOOL_EDIT_LIVE_ENDED = "; Live ended: "
TOOL_EDIT_LIGHT_LIVE = "Light: Live takes one frame after another"
#: The cell classes' row under the 40x frame (m5 §41 D10, ``smc.ui.field_editor``'s labels and
#: ``smc.ui.field_cells``'s words, which a test pins): the line begins with the counts, with why
#: there are none or with the wait, and in the cells mode ends with the hint.
TOOL_EDIT_CELLS_BUTTON = "Cells (C)"
TOOL_EDIT_ACCEPT_BUTTON = "All right (V)"
TOOL_EDIT_CELLS_LINE = re.compile(r"^(\d+ cells?\b|No classes: |Looking for the cells)")
TOOL_EDIT_NO_CLASSES = "No classes: "
TOOL_EDIT_CELLS_HINT = "A click on a cell changes its class"
TOOL_EDIT_CHECKED = re.compile(r"; checked(;|$)")
#: How many fields ``tool-edit-cells`` walks at most for a frame with a cell, the clearance of its
#: click off every cell, as a part of the frame's width, and the points it tries, a side.
TOOL_EDIT_CELLS_TRIES = 6
TOOL_EDIT_CLEARANCE = 0.02
TOOL_EDIT_POINTS_A_SIDE = 19
#: The frame's title of a field moved by a click, and of one added (``STATE_MOVED``, ``STATE_ADDED``).
TOOL_EDIT_MOVED = ": moved by ("
#: How far that move was, ``(dx, dy)`` um: the arrow after the step is picked must move by the
#: step (m5 §39 D5), within ``smc.ui.field_editor``'s ``REACHED_TOLERANCE_UM``.
TOOL_EDIT_BY = re.compile(r": moved by \(([+-]\d+\.\d), ([+-]\d+\.\d)\) um")
TOOL_EDIT_BY_TOLERANCE_UM = 1.0
TOOL_EDIT_ADDED = ": added"
#: D15's key to image in the browser: one press of ``N`` cold, then this many more for the median.
TOOL_EDIT_WARM_PRESSES = 5
#: ``tool-edit-moved``'s click, this many camera pixels right of the frame's centre (D15).
TOOL_EDIT_CLICK_PX = 60.0
#: How often the editor's walk reads the frame's title: the resolution of its key to image.
TOOL_EDIT_POLL_MS = 50
#: The 40x's shift in the served profile (``dark_profile``): the Ti2-E's own (m3 §34.8), at which the
#: walk of ``demo-sample`` measured (+16.4, -40.0) um from the texture on all four edges (m5 §37.1).
SHIFT_FORTY = "Nikon 40X Plan Fluor ELWD"
SHIFT_FORTY_UM = (16.0, -40.0)
#: The band ``tool-choice-band`` types: not the stand's 800 um, and one the demo's cells keep
#: fields at (``tests/test_tool_choice_demo.py``: the same fields as at 800 um in both wells).
TOOL_BAND_UM = 1500
#: How long ``tool-choice-band``'s mouse rests between down and up on *Choose again*: a hand's
#: click, in which the typed number is committed and the button enabled by the server.
TOOL_PRESS_MS = 150
#: The drawn picture's side is the figure's inner height within this many screen pixels (m5 §34
#: D9: the picture fills the free height).
TOOL_FILL_PX = 2.0
#: ... and keeps its own proportions within this fraction (width over height against ``dw`` over
#: ``dh``): a figure that pads one range alone draws it stretched.
TOOL_ASPECT_TOLERANCE = 0.01
#: The condenser row (m5 §31 D12, #745). On the tool's focus screen the select is found by its class
#: name (``tool_page``'s ``CONDENSER_SELECT_NAME``), the button by ``guide.SET_CONDENSER`` and the
#: line by what every outcome of the condenser's action begins with (``guide.CONDENSER_ACTIVITY`` and
#: ``: ``); on the bench the select is found by its label (``guide.CONDENSER_TITLE``). A test pins
#: each to the page's own constant.
TOOL_CONDENSER_CLASS = "smc-tool-condenser"
TOOL_SET_CONDENSER = "Set condenser"
TOOL_CONDENSER_OUTCOME = "condenser set: "
BENCH_CONDENSER_LABEL = "Condenser"
#: Where the click on the well's picture lands, as fractions of the image's canvas from its
#: middle (``tool-well-mosaic``): the middle first, then a cross of points around it, until a
#: click opens a field's frame (a field is not under every point: the map's coverage is 40 %).
TOOL_TAP_OFFSETS = (
    (0.0, 0.0),
    (0.1, 0.0),
    (-0.1, 0.0),
    (0.0, 0.1),
    (0.0, -0.1),
    (0.2, 0.0),
    (-0.2, 0.0),
    (0.0, 0.2),
    (0.0, -0.2),
)
#: What the image's title says once a click opened a field's frame whole (``tool_page``'s
#: ``MOSAIC_FIELD_TITLE``, which a test pins this to), and when no field was under the click.
TOOL_FIELD_TITLE_PART = "at full resolution"
TOOL_NO_FIELD_PART = "no field under the click"
#: The done screen's own button (``smc.ui.tool.LABEL_NEW_PLATE``, which a test pins this to): a
#: dry run's end offers it as the real done screen does (#911). It is no recipe button: its press
#: makes the next plate's run document and runs nothing of the recipe's timeline, so the summary
#: says so (``TOOL_DONE_BUTTON_NOTE``) and a reader never takes it for the recipe's one button
#: (#910: ``tool-dry-end`` said ``button: none`` while its PNG showed it).
TOOL_NEW_PLATE = "Start a new plate"
#: What the summary's ``button:`` line adds after ``TOOL_NEW_PLATE``.
TOOL_DONE_BUTTON_NOTE = "the done screen's own button, not the recipe's"
#: The buttons the tool's screens draw by themselves, whichever screen it is on
#: (``smc.ui.tool_page``: each screen's label, the recipe's *Run*, and the done screen's own
#: ``TOOL_NEW_PLATE``): ``tool-dry-end`` and the other four of ``TOOL_DRY_STATES`` say which of
#: them is on the page and whether it can be pressed.
TOOL_BUTTON_LABELS = (
    TOOL_CONNECT,
    TOOL_BEGIN,
    TOOL_PLATE_ON,
    TOOL_FOCUSED,
    TOOL_TRY_AGAIN,
    TOOL_NEW_PLATE,
)
#: The plate screen's folder row (m5 §33 D13, #950; ``tool_page``'s ``LABEL_USE_FOLDER``,
#: ``FOLDER_INPUT_NAME``, ``FOLDER_LINE_NAME`` and ``WRITTEN_TO``, and ``plate_folder``'s
#: ``FOLDER_HOLDS_FILES`` and ``FOLDER_USED_BARE``, which a test pins these to): the input and the
#: line are found by their class names, the button by its label. The red line of a folder that
#: holds files has ``TOOL_FOLDER_REFUSED_PART`` in it, the line of a folder used begins with
#: ``TOOL_FOLDER_USED_START`` and the done screen's line with ``TOOL_WRITTEN_TO``.
TOOL_USE_FOLDER = "Use this folder"
TOOL_FOLDER_CLASS = "smc-tool-folder"
TOOL_FOLDER_LINE_CLASS = "smc-tool-folder-line"
TOOL_FOLDER_REFUSED_PART = "already holds files"
#: The light button under a refused folder's line (``smc.ui.tool_page.SUGGESTION_NAME``, m5 §38
#: D3.3, pinned), and the first word of its label, which the folder's last component follows.
TOOL_SUGGESTION_CLASS = "smc-tool-folder-suggestion"
TOOL_SUGGESTION_VERB = "Use "
TOOL_FOLDER_USED_START = "This plate's files go to "
TOOL_WRITTEN_TO = "Written to "
#: The folder ``tool-folder-used`` types: new, inside the run folder (which exists), so that the
#: tool makes it (one level, D6) and the plate's next steps are written there.
TOOL_FOLDER_NEW = "plate-folder-used"
TOOL_LOCK = "Lock the autofocus"
#: The strip's autofocus part once the lock took (``microscope.describe_autofocus``):
#: ``_wait_for_the_lock`` waits for it before *In focus: go on*.
TOOL_LOCKED = "autofocus locked"
#: How the warning line of a lock that did not come begins (``drive.engage_autofocus``, said by the
#: tool since #1134): what ``_wait_for_the_lock`` reads to press again on
#: ``FIRST_LOCK_REFUSED_STANDS`` (#1070), and what ``tool-lock-refused`` waits for. A test pins it
#: against the layer's words.
TOOL_LOCK_REFUSED_LINE = "autofocus did not lock"
TOOL_Z_UP_1 = "Z +1"
#: The controls of the ``find-plate`` question (``tool_page.ARROW_STEP_NAME`` and ``ARROW_STEPS_UM``,
#: ``tool.xy_arrows`` and ``LABEL_PLATE_SHOWN``, which a test pins these to): the step select's
#: class, its option for the longest step, and the answer's label.
TOOL_ARROW_STEP_CLASS = "smc-tool-arrow-step"
TOOL_ARROW_STEP = "5000 µm"
TOOL_PLATE_SHOWN = "The well is there: go on"
#: The presses that bring B2 under the objective on ``demo-zeiss-rough``: its plate lies
#: ``rough_stand.XY_RESTART_SHIFT_UM`` from where ``demo-zeiss``'s does, so B2's centre is at
#: (-19811, -13653) um, 1.4 mm from where four presses *Left* and three *Back* end (-20000,
#: -15000), inside the "about 2 mm" of the question. Which way each arrow goes is ``[holder]
#: right`` and ``back``'s (a test).
TOOL_ARROW_JOGS: tuple[tuple[str, int], ...] = (("Left", 4), ("Back", 3))
#: How long the walk rests after each press of an arrow: the next press is refused while a move
#: goes.
TOOL_ARROW_REST_MS = 2000
TOOL_NO_FRAME_YET = "Press Live to see the cells"
#: The label of the tool's plate list (``tool_page``'s ``plate_select``): the control is found by
#: it, and the option chosen is the stand's own plate (``StandSample.plate``).
TOOL_PLATE_LABEL = "Plate"
#: The two wells the tool states tap, wells of every stand's plate (a 24-well plate has rows A to D
#: and columns 1 to 6, ``SAMPLES``): B2 and B3, and for ``tool-wells`` (m5 §30.2 D11) B5 and C5,
#: two wells of two rows, as an operator's two wells.
TOOL_WELLS = ("B2", "B3")
TOOL_DRY_WELLS = ("B5", "C5")
#: What the done screen of a dry run starts with: the recipe's own words, ``guide.RECIPE_DRY_RUN_END``
#: with its first letter a capital (the tool's ``_sentence``), which a test pins.
TOOL_DRY_END = "A dry run ends after the focus map"
#: The bound of a wait of the dry-run states for what the page draws: the stage does not move in a
#: dry run, so the whole recipe takes about 1.5 s (measured, #859); a failure is said in the words
#: of the ended screen at once, and this bound is for a page that draws neither.
TOOL_DRY_TIMEOUT_S = 30
#: How often those waits read the page again.
TOOL_DRY_POLL_MS = 250
#: How far from the viewport's bottom-right corner the mouse rests (no click) after a tap, so that
#: no hover tooltip (measured over the last tap, ``C5``) hides a well's ring in the photograph.
TOOL_MOUSE_MARGIN_PX = 10
TOOL_BIG_MAP_NAME = "smc-tool-big-map"
TOOL_WELL_MAP_NAME = "smc-tool-well"
#: The bound of every wait of the tool's walk that waits for the stand (D22): the map's step took
#: 64 s at the demo's own stage speed, which a server that is not the tests' keeps.
TOOL_SCAN_TIMEOUT_S = 240
#: ``tool-going-scan`` is photographed once the working panel's words read ``n of 72: ...`` with
#: ``n`` at least this.
TOOL_MIN_FIELDS = 10
#: How the question of the second well's plane starts on the focus screen: its headline
#: (``plate_to_nis.CONFIRM_PLANE``, #926, m5 §30.15 D101, which a test pins this to): the walk
#: taps B2 then B3. The page draws the headline in a pane of its own, so a wait for the
#: question reads a pane that *starts* with these words.
TOOL_PLANE_ASKED = "Check the focus in B3 at "
#: The other-well button beside the plane question's one button (``FOCUS_AGAIN_LABEL`` with B2,
#: m5 §30.13.8 D89), and the chip and the working panel's CSS classes (m5 §30.15 D98, D103).
TOOL_FOCUS_AGAIN = "Focus B2 again"
TOOL_MODE_CHIP_CLASS = "smc-tool-mode"
TOOL_STATE_PANEL_CLASS = "smc-tool-state-panel"
#: The header row itself (``smc.ui.tool_page.HEADER_ROW_NAME``, pinned): ``header row:``, its
#: height on every tool state, so that a header that grows by a pixel is said and not only
#: seen as a map that no longer fits (#1179).
TOOL_HEADER_CLASS = "smc-tool-header"
#: The rail of the header row (``smc.ui.tool_page.RAIL_NAME``, m5 §38 D2, pinned) and the class of
#: the element inside it that holds its words: ``/ui-check`` reads them as ``rail:`` on every tool
#: state, so that a screen that does not say where the recipe is shows in ``summary.txt``.
TOOL_RAIL_CLASS = "smc-tool-rail"
TOOL_RAIL_WORDS_CLASS = "smc-tool-rail-words"
#: The class of the time on the rail's bar line (``smc.ui.tool_page.RAIL_TIME_NAME``, m5 §40 D4,
#: pinned): ``rail time:`` of every tool state, beside the tab's title (``tab title:``), which
#: says whose turn it is where the tab is not looked at (D7).
TOOL_RAIL_TIME_CLASS = "smc-tool-rail-time"
#: The four words of the chip (``smc.ui.tool.MODE_WORDS``, pinned): the chip is a ``pre`` before
#: the strip, which ``_panes`` leaves out so that the strip stays the first pane.
TOOL_CHIP_WORDS = frozenset(
    {"smc is working", "smc is waiting for you", "smc stopped", "smc is done"}
)
#: What the working panel says of an activity that never drives the stand
#: (``smc.ui.tool.STILL_LINE``, pinned) and the part of the going screen's headline that names the
#: ``fields`` step (``plate_to_nis``'s title, pinned): ``tool-going-offline`` waits for both.
TOOL_STILL_LINE = "The stand does not move: smc is working on what it already measured."
TOOL_FIELDS_TITLE_PART = "fields and their route"
#: The tool's servers' logs, beside the bench's ``server.log``: the scan states', the dry-run
#: states' (#859) and the time-lapse's (#861).
TOOL_SERVER_LOG = "tool-server.log"
TOOL_DRY_SERVER_LOG = "tool-dry-server.log"
TOOL_LAPSE_SERVER_LOG = "tool-lapse-server.log"
#: The file in ``--out`` that a session waits on (``wait_for_run.py --log``): a line per state as
#: it ends and, last, ``ui-check: exit <code>``. A run takes about twelve minutes and said nothing
#: until its end, so a wait could only say ``still`` (#1025, #1067, #1113). The script writes the
#: file itself: no shell redirect, which PowerShell 5.1 would write as UTF-16.
PROGRESS_LOG = "progress.log"
#: The last line of every run that passed the guard; ``wait_for_run.py`` matches it.
END_LINE = "ui-check: exit {code}"
#: The plate screen's recipe select (``tool_page.RECIPE_SELECT_NAME``, which a test pins this to)
#: and the titles of the two recipes it offers (``PLATE_TO_NIS.title`` and
#: ``PLATE_TO_TIMELAPSE.title``, pinned the same way): the control is found by its class name and
#: an option by its title (timelapse D35).
TOOL_RECIPE_CLASS = "smc-tool-recipe"
TOOL_RECIPE_NIS = "From the plate to the NIS list"
TOOL_RECIPE_LAPSE = "From the plate to a tracked time-lapse"
#: What the headline of the card of a stand that lacks something the recipe needs says after the
#: recipe's title (``smc.recipes.LACKS_HEADLINE``, which a test pins this to, m5 §35 D4): the card
#: is found by it, and ``tool-lacks`` waits for it.
TOOL_LACKS_PART = "cannot run on this stand"
#: How the why of a request card starts (``smc.ui.tool``: ``Why: ...``).
TOOL_WHY_START = "Why: "
#: The button of the marks screen once an object is marked (``smc.ui.tool.LABEL_MARKED``, pinned),
#: and how the marks question starts: its headline (``plate_to_timelapse.ASK_MARKS``, pinned the
#: same way).
TOOL_MARKED = "Chosen: go on"
TOOL_MARKS_ASKED = "Choose the objects to image"
#: The headline of the plate's card while the frame of Z is in doubt
#: (``plate_to_timelapse.Z_BEFORE_THE_PLATE``) and how the refusal of the marks' answer starts there
#: (``Z_NOT_SET``), each pinned by a test (timelapse §4.9, #1233).
TOOL_TURN_FIRST = "Before the plate goes on, turn the objective once"
TOOL_Z_NOT_SET = "the time-lapse cannot start: smc cannot set the stand's height"
#: The review of the proposals (timelapse §4.4 D52, D53, #1068), each pinned to the page's own: the
#: Next button and its class, the sheet's class and a card's, the line of the visit
#: (``tool_page.MARK_AT``: ``B2_1: 1 of 6, to image``), the line over the sheet
#: (``TICKED_LINE``) and the words of a card's checkbox.
TOOL_NEXT = "Next (N)"
TOOL_NEXT_CLASS = "smc-tool-next"
TOOL_SHEET_CLASS = "smc-tool-sheet"
TOOL_CARD_CLASS = "smc-card"
#: The sheet's scrolling box and the current card (``tool_page.SHEET_BOX_NAME``,
#: ``CURRENT_CARD_NAME``), and what *Next* says at the end of the sheet (``LAST_MARK``), each
#: pinned by a test (timelapse §4.8 D80, #1185).
TOOL_SHEET_BOX_CLASS = "smc-tool-sheet-box"
TOOL_CURRENT_CARD_CLASS = "smc-current"
TOOL_LAST_MARK = "{name} is the last one"
TOOL_MARK_AT = re.compile(r"^(\S+): (\d+) of (\d+), (to image|not to image)$")
#: A visit that did not get there (``marks.NOT_REACHED_MARK``), the line of a tick by *K* and *D*
#: (``StandSession.tick_mark``), and the line with marks and none current (``marks.FIRST_STEP``).
#: A test pins each to the page's own (timelapse §4.6 D69).
TOOL_NOT_REACHED = re.compile(r"^(\S+) was not reached: ")
#: How a visit's tool says it failed: ``guide.tool_title("goto-point")`` and ``failed``.
TOOL_VISIT_FAILED = "Go to a mark failed"
TOOL_KEPT = "{name} will be imaged"
TOOL_DROPPED = "{name} will not be imaged"
TOOL_FIRST_STEP = "press N to go to the first object"
#: What ``tool-lapse-going`` says when the scan ended before it read a progress line.
TOOL_SCAN_ENDED_FIRST = "the scan ended before it was read"
#: The class of the tool's warning line (``tool_page.WARNING_LINE_NAME``), pinned by a test:
#: ``tool-halted`` reads that no such line is up after *Try again* (m5 §45 D3, #1204).
TOOL_WARNING_CLASS = "smc-tool-warning"
#: How ``tool-lapse-imaging`` finds the time-lapse's progress on the working panel (the plugin's
#: own words, ``time point <n> of <m>``, timelapse §4.10 D96), and what it says when the
#: time-lapse ended before it read one.
TOOL_LAPSE_NOTE = re.compile(r"time point (\d+) of (\d+)")
TOOL_LAPSE_ENDED_FIRST = "the time-lapse ended before it was read"
#: Said after the picture when the done screen is up: the picture may be of it (one object with
#: no interval between time points, ``demo-sample``, is over in less than a second).
TOOL_LAPSE_ENDED_AFTER = "the time-lapse ended while it was photographed: the picture may be the done screen's"
TOOL_TICKED_LINE = re.compile(r"^(\d+) of (\d+) ticked: ")
TOOL_CARD_TICK = " image it"
#: The pair ``zeiss-embryos`` (``profiles/presets/zeiss-embryos.toml``) gives the wells' scan: the
#: tool has no preset control (the bench has), so the tool walk on ``demo-zeiss`` serves a copy of the
#: profile whose scan-plan suggestion is the preset's pair, both wells scanned whole so that their
#: embryos are on the mosaics (timelapse §4.4 D54). A test pins this to the preset file.
EMBRYO_PRESET = "zeiss-embryos"
EMBRYO_SCAN_PLAN = ("coverage=1.0",)
#: The marks screen's *Drive* toggle (``tool_page.DRIVE_LABEL``), the line it says while armed
#: (``DRIVE_ON``) and the line of a drive that started (``GOING_TO_MARK``, whose first words these
#: are). A drive that ends ``done`` leaves the line of where the stage is (``TOOL_MARK_AT``,
#: timelapse §4.6 D69), one that does not ``TOOL_NOT_REACHED``. A test pins each to the page's own.
TOOL_DRIVE = "Drive (a click on a mark moves the stage there)"
TOOL_DRIVE_ON = "Drive is on: click a mark to go to it"
TOOL_GOING_TO_MARK = "Going to "
#: The line a click on a mark says with Drive off: ``<name> removed`` (``StandSession.remove_mark``).
TOOL_MARK_REMOVED = re.compile(r"\S+ removed")
#: What the working panel's words say while the map's scan runs (``smc.ui.tool.progress_words``:
#: ``12 of 72: B3_0011 (0:20 so far)``, m5 §30.15 D103).
TOOL_SCAN_NOTE = re.compile(r"^(\d+) of (\d+): ")
#: The rest before the going screen is read at the short height: the layout follows the viewport
#: at once, and the scan it reads goes on (about seven seconds on the demo), so it is short.
TOOL_SHORT_SETTLE_MS = 400
#: How far the wheel turns over the enlarged frame: about a zoom of two in Bokeh's wheel zoom,
#: what one camera pixel to a screen pixel needs at 1280 x 800 (m5 §30.8.1).
TOOL_WHEEL_DELTA = -500
#: The notch over the editor's picture of the well, small on purpose: in multiplies the x range by
#: about ``1 - d / 600`` and out by ``1 + d / 600`` (measured), so that one of each leaves the
#: picture within 1 % of where it was and the later states photograph the well whole.
TOOL_MAP_WHEEL_DELTA = -60
#: The last control of the drive bar (m5 §17.12 D15): the *Drive* toggle, the lowest of the bar's
#: controls (the notes under it may be below the fold). Its name starts ``Drive``; nothing else
#: button-shaped does.
_DRIVE_TOGGLE = re.compile(r"^Drive\b")

# A child sharing the console can change its code page (FM-22).
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_ERROR_LINE = re.compile(r"\bERROR\b")
#: The strip of a closed stand (``<stand> | not connected``); the Connect row's own
#: line says ``is not connected:``, never this.
_CLOSED_STRIP = re.compile(r"\| not connected\b")
_TRACEBACK = "Traceback (most recent call last)"
#: The setting of the stand's store (``smc.plugins.kept.STAND_DATA_ENV``; the script imports
#: nothing of ``smc`` at import, a test pins the two names equal).
_STAND_DATA_ENV = "SMC_STAND_DATA"
#: A lab PC's model server must not answer for a demo's frames: ``ui_snap_dark.py serve`` sets
#: its own (m5 §41 D11), and the other servers run no model.
_DROPPED_FROM_CHILD_ENV = (
    "SMC_PROFILE",
    "SMC_PROFILES",
    _STAND_DATA_ENV,
    "SMC_MODEL_SERVER",
    "SMC_MODEL_TIMEOUT_S",
)


class RefusedStandError(Exception):
    """The stand is not one this script may serve (exit 2)."""


class ChainFailedError(Exception):
    """A step of the chain did not end well; the message says which and how."""


class PageNotReadyError(Exception):
    """The page did not load or never showed its STOP button (exit 1)."""


@dataclass(frozen=True)
class Step:
    """One ``smc run`` of the documented workflow (``docs/plugins/README.md``)."""

    plugin: str
    params: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class StandSample:
    """The plate a stand's camera images, as the states that register it and choose its wells need it.

    The plate from its two corners, and two wells of it for the chain's scan and the guided
    screens: ``plate-finding`` would take 7 minutes of demo-stage travel, and a well that the
    plate has no column for (B11 on a 24-well plate) is a plan that fails. The refs are the
    centres of A1 and of the far corner, in um, on the plate centred on the stage origin
    (``smc.testing.sample_stand.centred_a1_um``).
    """

    plate: str
    refs: tuple[tuple[str, float, float], ...]
    wells: tuple[str, str]

    @property
    def wells_text(self) -> str:
        """The two wells as the Wells box takes them: ``B2,B11``."""
        return ",".join(self.wells)

    @property
    def scan_title(self) -> str:
        """The Scan screen's title for the two wells (``guide.scan_title``): ``Scan B2 and B11``."""
        return f"Scan {self.wells[0]} and {self.wells[1]}"

    def refs_json(self) -> str:
        """The refs as ``plate-registration``'s ``refs`` takes them."""
        return json.dumps(
            [{"well": w, "x_um": x, "y_um": y} for w, x, y in self.refs],
            separators=(",", ":"),
        )


#: The 96-well plate of ``demo-sample``: A1 and H12 of the centred plate (9 mm pitch).
DEMO_SAMPLE = StandSample(
    "96-well",
    (("A1", -49500, 31500), ("H12", 49500, -31500)),
    ("B2", "B11"),
)
#: The 24-well plate of ``demo-zeiss``: A1 and D6 of the centred plate (19 mm pitch, 4 rows by 6
#: columns), two wells of columns the plate has. Its rows run toward +Y, as the Zeiss's do (its
#: [holder] back and right, #1037), so A1 is at the -X -Y corner.
DEMO_ZEISS_SAMPLE = StandSample(
    "24-well",
    (("A1", -47500, -28500), ("D6", 47500, 28500)),
    ("B2", "B5"),
)
#: ``demo-zeiss``'s plate as ``demo-zeiss-rough``'s camera images it: the XY of the Zeiss restarts
#: at each power-on, so the profile's sample lies ``rough_stand.XY_RESTART_SHIFT_UM`` from where its
#: ``[holder]`` says (m1 §8 D18, D24; a test pins the shift).
DEMO_ZEISS_ROUGH_SAMPLE = StandSample(
    "24-well",
    (("A1", -38811.2, -32652.5), ("D6", 56188.8, 24347.5)),
    ("B2", "B5"),
)
#: The stands whose camera images a sample: the others (``demo``) have none to register from. The
#: rough Ti2-E's is ``demo-sample``'s, the very object: its ``[sample]`` is a byte for byte copy (a
#: test keeps it equal, ``tests/unit/test_profile_rough.py``).
SAMPLES = {
    "demo-sample": DEMO_SAMPLE,
    "demo-zeiss": DEMO_ZEISS_SAMPLE,
    "demo-sample-rough": DEMO_SAMPLE,
    "demo-zeiss-rough": DEMO_ZEISS_ROUGH_SAMPLE,
}


def chain_steps(sample: StandSample) -> tuple[Step, ...]:
    """The documented workflow's steps on a stand's own plate: registered from its corners, two wells scanned."""
    return (
        Step(
            "plate-registration",
            (("plate", sample.plate), ("refs", sample.refs_json())),
        ),
        Step("scan-plan", (("wells", sample.wells_text), ("coverage", "0.4"))),
        Step("scan"),
        Step("cells", (("detector", "blobs"),)),
        Step("density"),
    )


CHAIN = chain_steps(DEMO_SAMPLE)
ROUTE_STEP = Step("route", (("labels", json.dumps(["single", "doublet"])),))
#: The one ``timing`` run of ``wells-timed`` (m5 §17.12.12 D42): one repeat, a real run on the
#: demo's simulated stage like the chain's steps, since ``timing`` refuses a dry run (its calls
#: take no time to measure) and so cannot be a click of the page.
TIMING_STEP = Step("timing", (("repeats", "1"),))
#: The calibration ``stand-620`` seeds (#658): a real run beside the page, on the simulated stage,
#: since the dry-run page "cannot measure the camera" (the tool refuses a dry run). 0.2 s on
#: ``demo-sample``: pixel size 1.0, rotation 0.0, not mirrored, the 10X.
CALIBRATION_STEP = Step("camera-calibration")
#: The calibration ``stand-failed-620`` seeds, which must fail: a probe step of 2000 µm (the
#: tool's own largest) is further than the frames correlate on ``demo-sample`` (``the frames
#: barely correlate ... a step over 40 % of the field may wrap``) and on the plain demo it ends as
#: its default does (``the two moves gave parallel shifts``): exit 1 on both stands (measured,
#: #658). Its record ends ``failed`` with the tool's words, which the Stand screen's line says.
FAILING_CALIBRATION_STEP = Step("camera-calibration", (("step_um", "2000"),))
#: The exit code of ``smc run`` for a tool that failed. Another one (2, a renamed parameter) is
#: not the failure a seed wants.
FAILED_EXIT_CODE = 1
#: How the summary names a seed (``seed_facts``).
SEED_LABEL = "calibration seed"
FAILING_SEED_LABEL = "failing calibration seed"

#: The label of the ``scan`` tool's ``autofocus`` field on the Wells screen (``plate_page``'s
#: ``_AUTOFOCUS_FIELD``, which a test pins this to: this script imports nothing of smc at import).
AUTOFOCUS_FIELD = "autofocus"
#: What the Wells screen's known block says once a plan has a duration (``guide.time_line``):
#: the wait of ``wells-timed`` is for this text, never a delay (FM-162), and it is not in the
#: unknown line (``Time: not known``), so a plan with no timing does not satisfy it.
TIME_LINE = re.compile(r"Time: about")
#: What ``wells-timed`` types into the field for each read of the ``Time`` line: nothing (the
#: tool's default, ``if-engaged``), then ``off`` and ``required``.
TIME_READS = (("default", ""), ("off", "off"), ("required", "required"))

#: The label of the ``scan`` tool's ``cell_focus`` field on the Scan screen (``plate_page``'s
#: ``_CELL_FOCUS_FIELD``, which a test pins this to), and what the focus map pane of the screen
#: starts with (``guide.focus_map_lines``: the kept map, a typed one, none, or one that cannot be
#: read; a test pins these to ``guide`` too). ``scan-focus-map`` waits for this text, never a
#: delay (FM-162).
CELL_FOCUS_FIELD = "cell_focus"
FOCUS_MAP_STARTS = ("No focus map kept yet", "Focus map:", "The kept focus map")
FOCUS_MAP_LINE = re.compile(r"No focus map kept yet|Focus map:|The kept focus map")

#: The Scan screen's check that counts the cells as the scan goes (``guide.COUNT_CELLS_LABEL``),
#: and what the line under it starts with: the pairs, or the dry run's words
#: (``guide.count_cells_note``, ``guide.COUNT_CELLS_DRY``; a test pins these to ``guide``). The
#: ``scanned`` state reads them with *Start the scan*'s box (m5 §27.6).
COUNT_CELLS_LABEL = "Count the cells as the scan goes"
COUNT_CELLS_NOTE_STARTS = (
    "With the cells settings of the Results screen:",
    "In a dry run the scan takes no frame",
)
#: The labels of the two readings ``scanned`` hands to its facts.
COUNT_CELLS_CHECK = "count cells check"
START_THE_SCAN_BOX = "start the scan box"


@dataclass(frozen=True)
class ScannedFrame:
    """The frame ``well-framed`` clicks: its field, its readback and its well's outline ``(x0, y0, x1, y1)``."""

    well: str
    name: str
    x_um: float
    y_um: float
    outline: tuple[float, float, float, float]


@dataclass(frozen=True)
class StatePlan:
    """Whether a state can be reached, and when it cannot, why."""

    name: str
    reachable: bool
    reason: str | None = None


@dataclass
class StateRecord:
    """What the session read from the page after one state."""

    name: str
    reached: bool
    reason: str | None = None
    step: str | None = None
    wells: str | None = None
    texts: list[str] = field(default_factory=list)
    on_screen: list[str] = field(default_factory=list)
    #: What a state is about, read out of its texts by name (``scanned``: the progress lines
    #: and the result line), so that the summary says them and a session does not hunt for them.
    facts: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class StopOutcome:
    """How the server ended, in the words that go into the summary."""

    how: str
    returncode: int | None
    seconds: float
    text: str
    clean: bool


@dataclass(frozen=True)
class StepOutcome:
    """How one ``smc run`` of the chain ended."""

    label: str
    exit_code: int | None
    seconds: float
    last_line: str
    timed_out: bool = False
    timeout_s: float = 0.0

    @property
    def ok(self) -> bool:
        return not self.timed_out and self.exit_code == 0

    def failure(self) -> str | None:
        """The sentence for a step that failed (``None`` when it passed)."""
        if self.ok:
            return None
        last = self.last_line or "(no output)"
        if self.timed_out:
            return f"{self.label} did not end within {self.timeout_s:g} s: {last}"
        return f"{self.label} exited {self.exit_code}: {last}"


# --- the guard and the commands --------------------------------------------


def stand_profile(name: str, profiles_dir: Path = PROFILES_DIR) -> Path:
    """The repository's own profile file for a demo stand, as an absolute path.

    Why so many checks for two names: the page this script serves can move a
    stage, and a profile name is looked up in the working directory and in
    ``$SMC_PROFILES``, so a name alone could reach an operator's stand. The name
    must be one of the two; the file must be the checkout's own, load, call itself
    by that name and use the simulator's configuration (``config = ""``). The path,
    never the name, goes to the child.
    """
    if name not in ALLOWED_STANDS:
        raise RefusedStandError(
            f"{name!r} is not one of the demo stands; this script drives a page "
            "that can move a stage"
        )
    path = profiles_dir / f"{name}.toml"
    if not path.is_file():
        raise RefusedStandError(f"{path} does not exist")
    from smc.hardware.profile import Profile, ProfileError

    try:
        profile = Profile.load(path)
    except ProfileError as exc:
        raise RefusedStandError(
            f"{path} does not load: {_first_line(str(exc))}"
        ) from exc
    if profile.microscope.name != name:
        raise RefusedStandError(
            f"{path.name} names itself {profile.microscope.name!r}, not {name!r}"
        )
    if profile.micromanager.config != "":
        _refuse_unless_the_fake_stand(profile, path)
    return path.resolve()


def _refuse_unless_the_fake_stand(profile: Any, path: Path) -> None:
    """Let a ``.cfg`` through only where every device it loads is a fake.

    A ``.cfg`` is the one thing the demo stands' ``config = ""`` never had: it can name a
    vendor adapter, and the page can then move a real stage. The Zeiss-like demo stand (m1
    §8, #867) has one, whose Python devices run over ``FakeMTB`` (``[fake_mtb]``, which the
    loader refuses beside a ``[zeiss]`` DLL) and whose camera the loader holds to the demo's
    whenever ``[sample]`` is there. So both tables are required, and the file is the one
    beside the profile: a ``config`` that climbs out of the directory or is absolute names a
    file the checkout does not own.
    """
    config = profile.micromanager.config
    if profile.fake_mtb is None or profile.sample is None:
        raise RefusedStandError(
            f"{path.name} names a Micro-Manager configuration ('{config}'); only the "
            'simulator\'s (config = "") or a fake Zeiss stand ([fake_mtb] with [sample] '
            "over its .cfg) may be served here"
        )
    cfg = profile.config_path()
    if cfg is None or cfg.resolve().parent != path.resolve().parent:
        raise RefusedStandError(
            f"{path.name} names a configuration ('{config}') that is not a file beside "
            "the profile: only the repository's own .cfg may be served here"
        )


def child_env(base: Mapping[str, str], stand_data: Path) -> dict[str, str]:
    """The environment of a child: no operator profile, its own store, UTF-8 and unbuffered output.

    ``SMC_PROFILE`` and ``SMC_PROFILES`` would let a lab PC's own directory
    shadow the name a command takes; the encodings keep a redirected log
    readable on Windows (FM-20), and unbuffered output lets the ready line be
    seen as it is written.

    A calibration that succeeds is kept in the stand's store (m3 §30), and the seeds
    of the Stand states are real calibrations: left to the environment, each run
    would write a ``demo-sample`` record in the developer's ``~/.smc/stand-data``, or
    in the stand's own store where ``SMC_STAND_DATA`` is set machine-wide (FM-293, a
    tool that runs the real code writes in the real store). So the caller's value is
    dropped in any case (``stand_data`` is required: a caller cannot forget it) and
    the children share the one folder, made by the first keep.
    """
    dropped = {key.upper() for key in _DROPPED_FROM_CHILD_ENV}
    env = {key: value for key, value in base.items() if key.upper() not in dropped}
    env[_STAND_DATA_ENV] = str(stand_data)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env["PYTHONUNBUFFERED"] = "1"
    return env


#: The stands whose scan states are served with dark cells, and the script that serves them and seeds
#: their calibrations over the glass the survey reads as smooth (m5 §34 D13, #947). The rough stand
#: is the same plate and the same recipe over a misbehaving core (#1066).
DARK_STANDS = frozenset({"demo-sample", "demo-sample-rough"})
DARK_SCRIPT = ROOT / "scripts" / "dev" / "ui_snap_dark.py"
#: The two keys of the profile's ``[sample]`` the dark variant sets (m5 §34 D14): cells of 6 um
#: that the 10x sees as dark things, which ``dark-objects`` finds (``tests/
#: test_recipe_ten_x_end_demo.py``'s ``DARK_RADIUS_UM`` and ``DARK_INTENSITY``).
DARK_RADIUS_UM = "6.0"
DARK_INTENSITY = "-2500.0"
_RADIUS_LINE = re.compile(r"(?m)^cell_radius_um\s*=.*$")
_INTENSITY_LINE = re.compile(r"(?m)^#\s*cell_intensity\s*=.*$")
_SHIFT_LINE = re.compile(r"(?m)^#\s*objective_shift_um\s*=.*$")


def dark_profile(profile: Path, folder: Path) -> Path:
    """A copy of ``profile`` in ``folder`` with the demo's cells dark and the 40x shifted: ``cell_radius_um = 6.0``, ``cell_intensity = -2500.0`` (m5 §34 D13, D14) and ``objective_shift_um = {40x = [16.0, -40.0]}`` (m5 §37 D9).

    The repository's own file is never changed. The copy is read back through ``Profile.load``
    and refused (``ChainFailedError``, so that the scan states are *not reached* with the
    reason, never a quiet pass on bright cells or on a plate with no shift to see) when a line
    the edit looks for is not there exactly once (the profile was rewritten) or the copy does not
    load with the three values.
    """
    from smc.hardware.profile import Profile, ProfileError

    text = profile.read_text(encoding="utf-8")
    for pattern, key in (
        (_RADIUS_LINE, "cell_radius_um"),
        (_INTENSITY_LINE, "cell_intensity"),
        (_SHIFT_LINE, "objective_shift_um"),
    ):
        if len(pattern.findall(text)) != 1:
            raise ChainFailedError(
                f"{profile.name} has no single {key} line to set for the dark cells"
            )
    text = _RADIUS_LINE.sub(f"cell_radius_um = {DARK_RADIUS_UM}", text)
    text = _INTENSITY_LINE.sub(f"cell_intensity = {DARK_INTENSITY}", text)
    text = _SHIFT_LINE.sub(
        f'objective_shift_um = {{ "{SHIFT_FORTY}" = '
        f"[{SHIFT_FORTY_UM[0]}, {SHIFT_FORTY_UM[1]}] }}",
        text,
    )
    path = folder / f"{profile.stem}-dark.toml"
    path.write_text(text, encoding="utf-8")
    try:
        loaded = Profile.load(path)
    except ProfileError as exc:
        raise ChainFailedError(
            f"the dark copy of {profile.name} does not load: {_first_line(str(exc))}"
        ) from exc
    sample = loaded.sample
    if (
        sample is None
        or sample.cell_radius_um != float(DARK_RADIUS_UM)
        or sample.cell_intensity != float(DARK_INTENSITY)
    ):
        raise ChainFailedError(f"the dark copy of {profile.name} lost its cell values")
    if sample.objective_shift_um != {SHIFT_FORTY: SHIFT_FORTY_UM}:
        raise ChainFailedError(
            f"the dark copy of {profile.name} lost the 40x's shift (read "
            f"{sample.objective_shift_um!r})"
        )
    return path.resolve()


_SUGGESTED_SCAN_PLAN = re.compile(r"(\[suggest\.scan-plan\]\nparams = )\[[^\]\n]*\]")


def embryo_profile(profile: Path, folder: Path) -> Path:
    """A copy of ``profile`` in ``folder`` whose scan-plan suggestion is ``EMBRYO_SCAN_PLAN``, the pair of the ``zeiss-embryos`` preset (timelapse §4.4 D54).

    The repository's own file is never changed, and the profile's configuration is copied beside
    the copy (the guard wants it there, ``_refuse_unless_the_fake_stand``). Refused
    (``ChainFailedError``) when the suggestion's line is not there exactly once, or the copy does
    not load with the pair.
    """
    from smc.hardware.profile import Profile, ProfileError

    text = profile.read_text(encoding="utf-8")
    if len(_SUGGESTED_SCAN_PLAN.findall(text)) != 1:
        raise ChainFailedError(
            f"{profile.name} has no single [suggest.scan-plan] params line to set for the embryos"
        )
    pairs = ", ".join(f'"{pair}"' for pair in EMBRYO_SCAN_PLAN)
    text = _SUGGESTED_SCAN_PLAN.sub(lambda match: f"{match.group(1)}[{pairs}]", text)
    path = folder / f"{profile.stem}-embryos.toml"
    path.write_text(text, encoding="utf-8")
    source = Profile.load(profile)
    config = source.config_path()
    if config is not None:
        shutil.copy(config, folder / config.name)
    try:
        loaded = Profile.load(path)
    except ProfileError as exc:
        raise ChainFailedError(
            f"the embryos' copy of {profile.name} does not load: {_first_line(str(exc))}"
        ) from exc
    suggestion = loaded.suggest.get("scan-plan")
    if suggestion is None or tuple(suggestion.params) != EMBRYO_SCAN_PLAN:
        raise ChainFailedError(
            f"the embryos' copy of {profile.name} lost its scan-plan pair"
        )
    return path.resolve()


def tool_profile(profile: Path, folder: Path, *, dark: bool, embryos: bool) -> Path:
    """The profile a server of the operator's tool is given: the dark copy, the embryos' copy, or ``profile`` itself, the copy written in ``folder``.

    One preparation for the script's own server and for the person who walks the stand
    (``walk_stand.py``, #1215), so that both see the same plate.

    Raises:
        ChainFailedError: The copy could not be made (``dark_profile``, ``embryo_profile``).
    """
    if dark:
        return dark_profile(profile, folder)
    if embryos:
        # The wells' embryos are on the mosaics only when the wells are scanned whole (D54).
        return embryo_profile(profile, folder)
    return profile


def server_command(
    python: str,
    profile: Path,
    run_doc: Path,
    port: int,
    *,
    dry_run: bool = True,
    dark: bool = False,
) -> list[str]:
    """``smc ui plate`` on the guarded profile, in dry run unless told otherwise.

    The bench's states are served in dry run, and so are the tool's five of m5 §30.2 D11
    (#859). The tool's scan states are not (§30.8 D22): a dry run's scan takes no frame
    and reports nothing, so nothing of a scan in progress could be photographed. The profile
    is the guarded one in every case (``stand_profile``), so the stage that moves is the
    simulator's. ``dark`` serves it through ``ui_snap_dark.py``, over the glass the survey
    reads as smooth (the choice states, m5 §34 D13).
    """
    start = [python, str(DARK_SCRIPT), "serve"] if dark else [python, "-m", "smc.cli"]
    return [
        *start,
        "ui",
        "plate",
        "-p",
        str(profile),
        "--run-doc",
        str(run_doc),
        *(["--dry-run"] if dry_run else []),
        "--port",
        str(port),
    ]


def run_command(python: str, step: Step, profile: Path, run_doc: Path) -> list[str]:
    """One step of the chain: a real run on the demo's simulated stage."""
    command = [python, "-m", "smc.cli", "run", step.plugin]
    for key, value in step.params:
        command += ["--param", f"{key}={value}"]
    return [*command, "-p", str(profile), "--run-doc", str(run_doc)]


def plan_states(
    stand: str, *, results: bool, chain_failure: str | None = None
) -> list[StatePlan]:
    """Which states can be reached on a stand, and why not for the others (never silent): ``_plan_states``, less what the stand cannot give (``STAND_CANNOT``)."""
    cannot = STAND_CANNOT.get(stand, {})
    return [
        StatePlan(plan.name, False, cannot[plan.name])
        if plan.reachable and plan.name in cannot
        else plan
        for plan in _plan_states(stand, results=results, chain_failure=chain_failure)
    ]


def with_needs(chosen: Iterable[str], stand: str = "demo-sample") -> tuple[str, ...]:
    """``chosen`` and every state one of them goes on from on ``stand`` (``TOOL_NEEDS``, ``BENCH_NEEDS``), in ``STATE_NAMES``' order: a state reads the page where the one before left it.

    On a stand of ``FIRST_LOCK_REFUSED_STANDS`` it is ``tool-lock-refused`` that locks and answers
    the focus question (#1169), so ``tool-ask-plane`` goes on from it there.
    """
    needs = {**BENCH_NEEDS, **TOOL_NEEDS}
    if stand in FIRST_LOCK_REFUSED_STANDS:
        needs["tool-ask-plane"] = "tool-lock-refused"
    wanted: set[str] = set()
    for name in chosen:
        current: str | None = name
        while current is not None and current not in wanted:
            wanted.add(current)
            current = needs.get(current)
    return tuple(name for name in STATE_NAMES if name in wanted)


def _tool_plan(name: str, stand: str) -> StatePlan:
    """Whether the tool's state ``name`` is reached on ``stand``, and the reason when it is not (m5 §35 D9, #868).

    The recipe is refused before its first step on a stand in ``REFUSED_STANDS``: the page then
    draws the card that says what the stand lacks and no button, so ``tool-lacks`` is the one
    state that stand reaches past its closed screens, and every state that goes on from a press
    is named ``NEEDS_REFUSED``. The plain demo's profile lacks what the recipe reads, so it
    opens on that card too and its closed screens have no *Connect the stand* to show
    (``LACKS_AT_THE_START``); it also has no sample, which the scan and time-lapse servers
    register the plate from. ``demo-sample`` lacks nothing: it reaches every state but
    ``tool-lacks``. ``demo-sample-rough`` does too, and reaches what ``demo-sample`` does. The
    time-lapse states (``TOOL_LAPSE_STATES``) are judged on ``LAPSE_REFUSED_STANDS``: that
    recipe's needs are not ``plate-to-nis``'s, and ``demo-zeiss`` and ``demo-zeiss-rough`` have
    them all.
    """
    if name == "tool-lacks":
        if stand in REFUSED_STANDS:
            return StatePlan(name, True)
        return StatePlan(name, False, NOTHING_LACKS)
    if name in TOOL_CLOSED_STATES:
        if stand == "demo":
            return StatePlan(name, False, LACKS_AT_THE_START)
        return StatePlan(name, True)
    if name not in TOOL_DRY_STATES and stand not in SAMPLES:
        return StatePlan(name, False, NO_SAMPLE_TO_REGISTER)
    refused = LAPSE_REFUSED_STANDS if name in TOOL_LAPSE_STATES else REFUSED_STANDS
    if stand in refused:
        return StatePlan(name, False, NEEDS_REFUSED)
    if name == "tool-lock-refused" and stand not in FIRST_LOCK_REFUSED_STANDS:
        return StatePlan(name, False, LOCK_COMES)
    if name == "tool-lapse-plate" and stand not in Z_IN_DOUBT_STANDS:
        return StatePlan(name, False, Z_IS_SET)
    if name == "tool-lapse-imaging" and stand in Z_IN_DOUBT_STANDS:
        return StatePlan(name, False, NO_LAPSE_IN_DOUBT)
    return StatePlan(name, True)


def _plan_states(
    stand: str, *, results: bool, chain_failure: str | None = None
) -> list[StatePlan]:
    """Which states can be reached, and why not for the others, whatever the stand's autofocus.

    The four of ``CHAIN_STATES`` need the results of a real run of the workflow: the demo
    camera images no sample, ``--no-results`` skips the chain, and a chain step that failed
    leaves them without their input. The two short-page states of D12 need none, and are
    reached on every stand, and so is the failed-calibration state, which comes last. A stand
    whose camera images a sample (``SAMPLES``) reaches the guided states and the tool's.
    """
    plans = [StatePlan(name, True) for name in ALONE_STATES]
    short = [StatePlan(name, True) for name in SHORT_STATES]
    failed = [StatePlan(name, True) for name in FAILED_STATES]
    # The guided states register the plate from the sample themselves and run no chain, so
    # they are reached with ``--no-results`` and after a chain that failed: ``demo-sample``
    # only, since the plain demo has nothing to register from.
    guided = [
        StatePlan(
            name,
            stand in SAMPLES,
            None if stand in SAMPLES else NO_SAMPLE_TO_REGISTER,
        )
        for name in GUIDED_STATES
    ]
    # The tool's states run on three servers of their own after the bench's (``_tool_plan``).
    failed = [*failed, *(_tool_plan(name, stand) for name in TOOL_STATES)]
    if stand not in SAMPLES:
        reason: str | None = (
            "the demo camera images no sample: no cells, no density; "
            "use --stand demo-sample"
        )
    elif not results:
        reason = "skipped by --no-results"
    else:
        reason = None
    if reason is not None:
        return [
            *plans,
            *(StatePlan(n, False, reason) for n in CHAIN_STATES),
            *short,
            *guided,
            *failed,
        ]
    if chain_failure is not None:
        return [
            *plans,
            StatePlan("after-density", False, chain_failure),
            *(
                StatePlan(name, False, f"needs the chain: {chain_failure}")
                for name in CHAIN_STATES[1:]
            ),
            *short,
            *guided,
            *failed,
        ]
    chain = [StatePlan(n, True) for n in CHAIN_STATES]
    return [*plans, *chain, *short, *guided, *failed]


# --- what is read back -----------------------------------------------------


def server_errors(text: str) -> list[str]:
    """The lines of a server log that report an error (a level, or a traceback)."""
    return [
        line
        for line in text.splitlines()
        if _ERROR_LINE.search(line) or line.startswith(_TRACEBACK)
    ]


def browser_hint(message: str) -> str | None:
    """What to run when Playwright says its browser is not there; else ``None``."""
    if "Executable doesn't exist" not in message:
        return None
    return (
        "the browser is not installed: run: python -m playwright install chromium "
        "(on Linux add --with-deps). In a git worktree set PLAYWRIGHT_BROWSERS_PATH to a "
        "folder of its own first, on the install and on each run, or the install removes "
        "the build the other worktrees use (/ui-check, 'Once per PC')"
    )


def format_summary(
    records: Sequence[StateRecord],
    *,
    server: str,
    server_errors: Sequence[str],
    browser_errors: Sequence[str],
    browser_warnings: Counter[str] | None = None,
) -> str:
    """``summary.txt``: one block per state, then how the server and browser fared.

    The plate map and the image are canvas, so they are in the PNGs only; the
    blocks hold what the page's text panes say (read through the shadow DOM).
    ``?`` marks a read the page did not allow, never a guess. The browser's warnings are
    the total and then the most frequent kinds with their counts (``warning_kind``, #911).
    """
    warnings = Counter() if browser_warnings is None else browser_warnings
    lines: list[str] = []
    for record in records:
        lines.append(f"== {record.name} ==")
        if record.reached:
            lines.append("reached")
            lines.append(f"step: {record.step or '?'}")
            lines += [f"on screen: {part}" for part in record.on_screen]
            lines += list(record.facts)
            if record.wells is not None:
                lines.append(f"Wells: {record.wells!r}")
            for text in record.texts:
                lines += ["", text]
        else:
            lines.append(f"not reached: {record.reason}")
        lines.append("")
    lines.append(f"server: {server}")
    lines.append(f"server errors: {len(server_errors)}")
    lines += [f"  {line}" for line in server_errors[:3]]
    lines.append(f"browser errors: {len(browser_errors)}")
    lines += [f"  {line}" for line in browser_errors[:3]]
    lines.append(f"browser warnings: {sum(warnings.values())}")
    lines += [
        f"  {count} x {kind}"
        for kind, count in warnings.most_common(WARNING_KINDS_SHOWN)
    ]
    if len(warnings) > WARNING_KINDS_SHOWN:
        lines.append(f"  and {len(warnings) - WARNING_KINDS_SHOWN} other kinds")
    return "\n".join(lines) + "\n"


def exit_code(
    records: Sequence[StateRecord],
    outcome: StopOutcome,
    server_error_lines: Sequence[str],
    browser_error_lines: Sequence[str],
) -> int:
    """0 when there is nothing to read, 3 when the session must read the output."""
    clean = (
        all(record.reached for record in records)
        and outcome.clean
        and not server_error_lines
        and not browser_error_lines
    )
    return 0 if clean else 3


# --- processes -------------------------------------------------------------


def wait_in_slices(
    child: Any, timeout_s: float, slice_s: float = WAIT_SLICE_S
) -> int | None:
    """Wait for ``child`` up to ``timeout_s`` and return its exit code, else ``None``.

    On Windows ``Popen.wait(timeout)`` is one blocking call that a Ctrl-C does not
    interrupt, so a long wait leaves the terminal frozen (FM-83): wait in slices
    against a deadline, so that Python runs its signal handler between two.
    """
    deadline = time.monotonic() + timeout_s
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        try:
            return int(child.wait(timeout=min(slice_s, remaining)))
        except subprocess.TimeoutExpired:
            continue


def _read_log(log: Path) -> str:
    try:
        return log.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _tail(text: str, lines: int = 20) -> str:
    return "\n".join(text.splitlines()[-lines:])


def wait_for_serving(
    child: Any, log: Path, timeout_s: float = SERVE_TIMEOUT_S
) -> str | None:
    """``None`` once the server's log says it serves, else why it will not.

    The child is asked on every pass: a server that died at once (a profile that
    was not found, a port taken) is a failure now, naming its exit code and the
    end of its log, not after the whole timeout (FM-44).
    """
    deadline = time.monotonic() + timeout_s
    while True:
        text = _read_log(log)
        if SERVING_LINE in text:
            return None
        code = child.poll()
        if code is not None:
            return (
                f"the server ended with exit {code} before it served; "
                f"the end of its log:\n{_tail(text)}"
            )
        if time.monotonic() >= deadline:
            return (
                f"the server did not print {SERVING_LINE!r} within {timeout_s:g} s; "
                f"the end of its log:\n{_tail(text)}"
            )
        time.sleep(READY_POLL_S)


def _escalate(child: Any) -> tuple[str, int | None]:
    """``terminate()``, then ``kill()``: how the child ended and with which code.

    Killed is not gone (FM-35): the wait after ``kill()`` is bounded, and a child
    that is still there is said so, not waited for.
    """
    child.terminate()
    code = wait_in_slices(child, TERMINATE_GRACE_S)
    if code is not None:
        return "terminated", code
    child.kill()
    code = wait_in_slices(child, KILL_GRACE_S)
    return ("killed" if code is not None else "unkillable"), code


def stop_server(
    child: Any, *, windows: bool = os.name == "nt", grace_s: float = STOP_GRACE_S
) -> StopOutcome:
    """Stop the page's server the way Ctrl-C does, and say what ended it.

    POSIX: SIGINT (what Ctrl-C sends), then ``terminate()`` and ``kill()`` after a
    grace period, and the outcome names which one ended the child: a server that
    does not end on SIGINT is a finding (FM-160). Windows: a Ctrl-C cannot be sent
    to a child, and ``CTRL_BREAK_EVENT`` ends a Python child without its
    ``finally``, so it would prove nothing more: ``terminate()``, and the text says
    that the page's Ctrl-C path was not exercised.
    """
    started = time.monotonic()
    code = child.poll()
    if code is not None:
        return StopOutcome(
            "ended", code, 0.0, f"had already ended with exit {code}", False
        )

    def elapsed() -> float:
        return time.monotonic() - started

    if windows:
        how, code = _escalate(child)
        seconds = elapsed()
        if how == "terminated":
            text = (
                "stopped by terminate() (Windows: the page's Ctrl-C path was not "
                f"exercised), exit {code}"
            )
            return StopOutcome("terminated-windows", code, seconds, text, True)
        return StopOutcome(
            how, code, seconds, _escalation_text(how, "terminate()", code), False
        )
    try:
        child.send_signal(signal.SIGINT)
    except OSError:  # it ended between the poll and the signal
        code = child.poll()
    else:
        code = wait_in_slices(child, grace_s)
    if code is not None:
        seconds = elapsed()
        text = f"stopped by SIGINT, exit {code} in {seconds:.1f} s"
        return StopOutcome("sigint", code, seconds, text, code == 0)
    how, code = _escalate(child)
    seconds = elapsed()
    lead = f"did not end on SIGINT within {grace_s:g} s; "
    return StopOutcome(
        how, code, seconds, lead + _escalation_text(how, "terminate()", code), False
    )


def _escalation_text(how: str, first: str, code: int | None) -> str:
    if how == "terminated":
        return f"terminated, exit {code}"
    if how == "killed":
        return f"did not end on {first} within {TERMINATE_GRACE_S:g} s; killed, exit {code}"
    return (
        f"did not end on {first} nor on kill() within {KILL_GRACE_S:g} s: "
        "it may still be running"
    )


def run_step(
    command: Sequence[str],
    *,
    label: str,
    log: Path,
    cwd: Path,
    env: Mapping[str, str],
    timeout_s: float = STEP_TIMEOUT_S,
) -> StepOutcome:
    """Run one command of the chain and append its output to ``log``.

    The output goes to a file, never a pipe (FM-04), and a step that does not end
    in time is ended and named, so a hung plugin is a finding and not a hang.
    """
    started = time.monotonic()
    with tempfile.TemporaryFile() as capture:
        child = subprocess.Popen(
            list(command),
            cwd=cwd,
            env=dict(env),
            stdin=subprocess.DEVNULL,
            stdout=capture,
            stderr=subprocess.STDOUT,
            creationflags=_NO_WINDOW,
        )
        try:
            code = wait_in_slices(child, timeout_s)
            if code is None:
                _escalate(child)
        except BaseException:
            _escalate(child)
            raise
        capture.seek(0)
        output = capture.read().decode("utf-8", errors="replace")
    # A Windows child writes CRLF, and a text-mode write would turn each "\n" of it
    # into "\r\n" again: normalise, and write "\n" as it is on every system.
    output = output.replace("\r\n", "\n")
    seconds = time.monotonic() - started
    shown = "timeout" if code is None else str(code)
    with log.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(f"$ {label} exit {shown} in {seconds:.1f} s\n{output}")
        if output and not output.endswith("\n"):
            handle.write("\n")
    last = next((ln.strip() for ln in reversed(output.splitlines()) if ln.strip()), "")
    return StepOutcome(label, code, seconds, last, code is None, timeout_s)


def free_port() -> int:
    """A port the OS has just offered on ``localhost`` (the server checks it again)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("localhost", 0))
        return int(probe.getsockname()[1])


# --- the page --------------------------------------------------------------


def _first_line(text: str) -> str:
    return next((line.strip() for line in text.splitlines() if line.strip()), text)


#: How a browser warning is named in ``summary.txt`` (#911): its first line, every number folded
#: to ``N`` (a Bokeh id, a count, a size) and cut here, so that one warning repeated on a hundred
#: ids is one kind with a count and not a hundred lines. The summary names the eight most
#: frequent kinds; none is ever filtered out of the total (FM-308).
WARNING_KIND_CHARS = 100
WARNING_KINDS_SHOWN = 8
_NUMBER = re.compile(r"\d+(?:\.\d+)?")


def warning_kind(text: str) -> str:
    """The kind of a browser console warning: its first line, numbers folded to ``N``, cut at ``WARNING_KIND_CHARS`` characters."""
    line = _NUMBER.sub("N", _first_line(text))
    if len(line) <= WARNING_KIND_CHARS:
        return line
    return line[: WARNING_KIND_CHARS - 3] + "..."


@dataclass
class Stand:
    """What the states need to run the chain beside the page."""

    python: str
    profile: Path
    run_doc: Path
    chain_log: Path
    env: dict[str, str]
    #: The viewport of the run, which a short-page state puts back after its photograph.
    viewport: tuple[int, int] = (VIEWPORT_WIDTH_PX, VIEWPORT_HEIGHT_PX)
    #: Whether the stand's camera images a sample: the calibration ``stand-620`` seeds can be
    #: measured only on ``demo-sample`` (the plain demo's frames hold no texture, #658).
    images_sample: bool = True
    #: The plate that camera images, for the states that register it and choose its wells.
    sample: StandSample = DEMO_SAMPLE
    #: Whether the stand's autofocus can read locked (not in ``ONE_SHOT_STANDS``).
    holds_a_lock: bool = True
    #: Whether its first lock does not come and the operator presses again (``FIRST_LOCK_REFUSED_STANDS``).
    first_lock_refused: bool = False
    #: Whether the walk focuses the 40x with *Z +1* before it answers its question
    #: (``FORTY_SHALLOW_STANDS``).
    focuses_the_forty: bool = False
    #: Whether the recipe asks for one well first and the walk brings it with the arrows
    #: (``FINDS_PLATE_STANDS``).
    finds_plate: bool = False
    #: Whether the frame of its Z is in doubt, so that no time-lapse starts (``Z_IN_DOUBT_STANDS``).
    z_in_doubt: bool = False
    #: The image figure's box before *Enlarge*, which ``enlarged`` gives back after *Reduce*
    #: (m5 §24.6); ``None`` when the browser gave none.
    image_box: dict[str, float] | None = None
    #: The frame ``well-framed`` clicks and the map's ranges before its double-click (m5 §24.6),
    #: which its after-action compares with the ranges *Whole plate* gives back.
    scanned_frame: ScannedFrame | None = None
    map_ranges: tuple[float, float, float, float] | None = None
    #: The tool's image as ``tool-focus-enlarged`` read it after the wheel (``_TOOL_IMAGE_JS``),
    #: which its after-action compares with the image two frames later (m5 §30.8 D22).
    tool_image: dict[str, Any] | None = None
    #: Where ``tool-marks``' click placed each well's mark, as ``TOOL_TAP_OFFSETS``' fractions of
    #: the picture from its middle, by well: ``tool-mark-driven`` clicks the same point again
    #: with Drive armed, so that the click lands on the mark it was placed by (timelapse §4.3 D44).
    mark_taps: dict[str, tuple[float, float]] = field(default_factory=dict)

    def first_frame(self) -> ScannedFrame:
        """The chain's scan's first frame (``first_frame`` on this stand's run document)."""
        return first_frame(self.run_doc)

    def _run(self, step: Step) -> StepOutcome:
        return run_step(
            run_command(self.python, step, self.profile, self.run_doc),
            label=step.plugin,
            log=self.chain_log,
            cwd=ROOT,
            env=self.env,
        )

    def run_chain(self, steps: Sequence[Step]) -> None:
        for step in steps:
            failure = self._run(step).failure()
            if failure is not None:
                raise ChainFailedError(failure)

    def run_dark_seed(self, scratch: Path, *, times: bool = True) -> None:
        """Keep a camera calibration at the map objective and at the scan objective, over the glass the dark cells' survey reads (``ui_snap_dark.py seed``): the recipe checks the scan objective's kept one (#988). ``times=False`` keeps none of the step times made up for the picture (``--no-times``, #1215)."""
        outcome = run_step(
            [
                self.python,
                str(DARK_SCRIPT),
                "seed",
                str(self.profile),
                str(scratch),
                *([] if times else ["--no-times"]),
            ],
            label="camera-calibration at the two objectives",
            log=self.chain_log,
            cwd=ROOT,
            env=self.env,
        )
        failure = outcome.failure()
        if failure is not None:
            raise ChainFailedError(failure)

    def run_failing(self, step: Step) -> str:
        """Run ``step``, which must fail as a tool does (exit 1), and say how it failed.

        A seed that is meant to leave a ``failed`` record: a step that passed, hung or ended
        with another code (2, a renamed parameter) is no such record, so the state is *not
        reached* with that sentence and a regression of the tool is never a quiet pass. Exit 1
        is shared with a run document that cannot be read or written (``smc run`` says so with
        ``<path>: ...`` where a tool's own failure says ``<tool>: ...``, FM-82): that line is
        no failed record either, and the sentence names it, since no failed line would come.
        """
        outcome = self._run(step)
        if outcome.ok:
            raise ChainFailedError(f"{step.plugin} was to fail and passed")
        if outcome.timed_out or outcome.exit_code != FAILED_EXIT_CODE:
            raise ChainFailedError(
                f"{outcome.failure()} (wanted a failed record, exit {FAILED_EXIT_CODE})"
            )
        # ``<mark> <tool>: <words>``: the line is the tool's own when its head names the tool.
        if not outcome.last_line.split(":", 1)[0].endswith(step.plugin):
            raise ChainFailedError(
                f"{outcome.failure()} (exit {FAILED_EXIT_CODE}, but not {step.plugin}'s "
                "own failure: the run document may not be readable or writable)"
            )
        return outcome.failure() or ""


def keep_tool_calibrations(
    stand: Stand, scratch: Path, *, dark: bool, times: bool = True
) -> None:
    """Keep the camera calibrations the tool's recipe reads, before its server starts.

    On a dark stand the calibrations are those of both objectives, over the survey's glass
    (``run_dark_seed``); on another it is the map objective's alone, where the demo opens.
    ``walk_stand.py`` calls this same function, so that a person walks the stand with what
    ``/ui-check`` walks it with (#1215). ``times`` reaches the dark seed alone: the other
    seed keeps none.

    Raises:
        ChainFailedError: A calibration did not end ``done``.
    """
    if dark:
        stand.run_dark_seed(scratch, times=times)
    else:
        stand.run_chain([CALIBRATION_STEP])


def _act_empty(page: Any, stand: Stand) -> None:
    """The page as it opens, with the stand closed (m5 §7): nothing to do."""


def _connect(page: Any) -> None:
    """Click *Connect*, then wait until the strip no longer says ``not connected``.

    Only an enabled button is clicked: Playwright waits out its timeout on a
    disabled one, and a later state would then start on a page that never
    connected (FM-162). The wait has its own bound for the same reason. The name is
    exact, since *Disconnect* contains *Connect*.
    """
    button = page.get_by_role("button", name="Connect", exact=True)
    if button.is_enabled():
        button.click()
    page.locator("pre").filter(has_text=_CLOSED_STRIP).wait_for(
        state="detached", timeout=CONNECT_TIMEOUT_MS
    )


def _step_button(page: Any, number: int, title: str) -> Any:
    """A step's button by its accessible name, which starts with its number (m5 §17.5).

    The label gains ``✓`` when the step is done, so the name is matched from its
    start: ``Wells`` alone is also the box's label and the *Plate* the map's, which is
    why a bare title was ambiguous (#395).
    """
    return page.get_by_role("button", name=re.compile(rf"^{number}\. {title}"))


def _act_wells_selected(page: Any, stand: Stand) -> None:
    _connect(page)
    # The *Wells* box is on the Wells screen only: its label is one match, which ends
    # #395's double one (the Wells screen's box and the expert view's list of it).
    _step_button(page, 3, "Wells").click()
    box = page.get_by_label("Wells", exact=True)
    box.fill("A1:B2")
    box.press("Enter")


def _act_snap(page: Any, stand: Stand) -> None:
    # The image is beside the map: Snap is always in view, and no screen changes.
    page.get_by_role("button", name="Snap").click()
    page.locator("pre").filter(has_text="snap: ").first.wait_for()


def _as_box(value: Any) -> dict[str, float] | None:
    """A browser's bounding box as four floats, or ``None`` for anything else (a fake page, a part not drawn): never a guess."""
    keys = ("x", "y", "width", "height")
    if not isinstance(value, dict) or not all(
        isinstance(value.get(k), int | float) and not isinstance(value.get(k), bool)
        for k in keys
    ):
        return None
    return {k: float(value[k]) for k in keys}


def _image_box(page: Any) -> dict[str, float] | None:
    """The box of the image's figure (the last ``.bk-Figure``: the map's is the first), or ``None`` when the browser gives none."""
    try:
        return _as_box(page.locator(".bk-Figure").last.bounding_box())
    except Exception:
        return None


def _box_text(box: dict[str, float] | None) -> str:
    """A box as ``x 0 to 1280, y 45 to 585 (1280 x 540)``; ``?`` when it is not known."""
    if box is None:
        return "?"
    return (
        f"x {box['x']:.0f} to {box['x'] + box['width']:.0f}, "
        f"y {box['y']:.0f} to {box['y'] + box['height']:.0f} "
        f"({box['width']:.0f} x {box['height']:.0f})"
    )


def _act_enlarged(page: Any, stand: Stand) -> None:
    """The image's *Enlarge*, and the wait for it: the pressed toggle's button reads *Reduce* and has ``bk-active``.

    The figure's box before is kept on ``stand`` for ``_after_enlarged``, which gives the
    numbers once the photograph is taken (m5 §24.6): the canvas takes the page's width, a
    second STOP is in the window, and *Reduce* gives back the box it had.
    """
    stand.image_box = _image_box(page)
    page.get_by_role("button", name=ENLARGE_LABEL, exact=True).click()
    page.locator("button.bk-active").filter(has_text=REDUCE_LABEL).wait_for()


def _after_enlarged(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """What the enlarged canvas measured, then *Reduce* and what that gave back (m5 §24.6).

    Read while the view is still enlarged (the photograph is taken), then the same toggle
    puts the page back and the page settles for one tick before the box is read again: the
    summary says the box after *Reduce* against the one before, so that a canvas that did not
    come back shows. Words only, never an assertion: a session reads them.
    """
    enlarged = _image_box(page)
    viewport = page.viewport_size
    words = _box_text(enlarged)
    if enlarged is not None and isinstance(viewport, dict):
        spans = enlarged["width"] >= float(viewport["width"]) - ENLARGED_WIDTH_SLACK_PX
        tall = enlarged["height"] >= ENLARGED_MIN_HEIGHT_PX
        words += (
            f"; spans the page's width: {'yes' if spans else 'NO'}"
            f"; at least {ENLARGED_MIN_HEIGHT_PX:.0f} px high: {'yes' if tall else 'NO'}"
        )
    page.get_by_role("button", name=REDUCE_LABEL, exact=True).click()
    page.locator("button.bk-active").filter(has_text=REDUCE_LABEL).wait_for(
        state="detached"
    )
    page.wait_for_timeout(SETTLE_MS)
    after = _image_box(page)
    before = stand.image_box
    if before is None or after is None:
        same = "?"
    else:
        same = (
            "yes"
            if all(abs(before[k] - after[k]) <= SAME_BOX_TOLERANCE_PX for k in before)
            else "NO"
        )
    return [
        ("canvas before Enlarge", _box_text(before)),
        ("canvas enlarged", words),
        ("canvas after Reduce", f"{_box_text(after)}; same box as before: {same}"),
    ]


def _reduce_if_enlarged(page: Any) -> None:
    """Press *Reduce* when the view is enlarged, so that a state that failed leaves the next ones the page they expect (as ``_after_short`` does for the 620 px page)."""
    toggle = page.get_by_role("button", name=REDUCE_LABEL, exact=True)
    if toggle.count():
        toggle.click()
        page.locator("button.bk-active").filter(has_text=REDUCE_LABEL).wait_for(
            state="detached"
        )


def _expert_switch(page: Any) -> Any:
    return page.get_by_role("button", name="Expert view")


def _act_expert(page: Any, stand: Stand) -> None:
    """The expert switch on, and the wait for it: a pressed Toggle's button has ``bk-active``.

    Measured: ``bk-btn bk-btn-light bk-active``. The photograph is taken by the caller
    and ``_after_expert`` then puts the switch off, so that the next state starts on a
    step's screen.
    """
    _expert_switch(page).click()
    page.locator("button.bk-active").filter(has_text="Expert view").wait_for()


def _after_expert(page: Any, stand: Stand) -> None:
    """The switch off again, after the photograph (m5 §17.8); waits for the class to go."""
    _expert_switch(page).click()
    page.locator("button.bk-active").filter(has_text="Expert view").wait_for(
        state="detached"
    )


def _act_after_density(page: Any, stand: Stand) -> None:
    stand.run_chain(chain_steps(stand.sample))
    # The page reads the file again at the end of a snap: a redraw of the map with
    # no Refresh, the case of #297 (a redraw made while the figure is out of view is
    # no longer possible, since neither figure is ever hidden, but the picture is still
    # read for the whole plate in view and for plain tick labels, FM-174). Then the
    # Results screen, whose density row says it is done: the second of its state lines that
    # start ``Done <date>`` (``cells`` is the first), which the screen draws when it swaps in
    # and the page reads the run document again (the checklist's ``✓ density`` is in the
    # expert view only now).
    page.get_by_role("button", name="Snap").click()
    _step_button(page, 5, "Results").click()
    page.locator("pre").filter(has_text=DONE_ROW).nth(1).wait_for()


def _act_with_route(page: Any, stand: Stand) -> None:
    stand.run_chain([ROUTE_STEP])
    # Refresh is in the map's header row, always in view.
    page.get_by_role("button", name="Refresh").click()


def _act_results_all(page: Any, stand: Stand) -> None:
    """*5. Results*, then *Run all that are left*, and the wait for the strip's own ``Run all that are left: done`` (m5 §17.11.4).

    After ``with-route`` the run document holds a real ``cells``, ``density`` and ``route``,
    so on this dry-run page the chain runs what is left, ``report`` and ``nis-export``: a run
    that moves nothing (measured). The button is the screen's own and not a tool's *Run*, which
    this script never clicks. Each wait is for the text the server draws, never for a delay
    (FM-162): the density row's ``Done`` before the click, so that the click is on the redrawn
    screen, and the outcome line after it. A chain in motion, with a step running and the others
    waiting, needs a stage that moves: the one-off session the skill describes.
    """
    _step_button(page, 5, "Results").click()
    page.locator("pre").filter(has_text=DONE_ROW).nth(1).wait_for()
    page.get_by_role("button", name=RUN_ALL, exact=True).click()
    page.locator("pre").filter(has_text="Run all that are left: done").first.wait_for()


def _act_turned(page: Any, stand: Stand) -> None:
    """The plate declared turned 180° on the *Plate lies* select (m5 §16.4).

    The chain registered the plate, so the switch is a run of ``plate-orientation``:
    the state waits for its outcome line on the strip, never for a delay (FM-162).
    Compared by eye with ``with-route``: the same cross, other names. The option is the
    select's **second**, whatever its words: the usual pose is first on every stand and the
    choices are A1's corner alone (``A1 at the back left``, ``A1 at the front right``, m5 §26
    D3, D4), so the word *Turned* this state used to look for is gone. A select that offers
    fewer than two options fails the state, naming the select.
    """
    _step_button(page, 2, "Plate").click()
    select = page.get_by_label("Plate lies", exact=True)
    # The click is answered by the server, which swaps the screen: the select is not
    # there yet, and `all_inner_texts` does not wait (an empty read gave the default
    # label, and a timeout on `select_option`).
    select.wait_for()
    labels = [text.strip() for text in select.locator("option").all_inner_texts()]
    options = [text for text in labels if text]
    if len(options) < 2:
        raise ChainFailedError(
            f'the "Plate lies" select offers {len(options)} option(s), not two: '
            "there is no second pose to turn the plate to"
        )
    select.select_option(label=options[1])
    page.locator("pre").filter(has_text="Plate orientation done").first.wait_for()


def _short_page(page: Any) -> None:
    """The page at 1280 x 620, the height of the owner's walk (m5 §17.2 D12): the width stays the run's."""
    size = page.viewport_size
    width = size["width"] if isinstance(size, dict) else VIEWPORT_WIDTH_PX
    page.set_viewport_size({"width": width, "height": SHORT_VIEWPORT_HEIGHT_PX})


def _after_short(page: Any, stand: Stand) -> None:
    """The run's viewport again after a short-page photograph, so that the next state starts as the others did."""
    width, height = stand.viewport
    page.set_viewport_size({"width": width, "height": height})


def _open_screen(page: Any, number: int, title: str, heading: str) -> None:
    """Connect, forget the last outcome, shrink the page, open the screen of step ``number`` and wait until its title is drawn.

    D12 measures the screen under the header with its outcome lines empty: the states
    before this one leave a ``snap:`` line under the strip, and *Refresh* (always in view,
    in the map's header row) is what forgets it (m5 §8.8.3), as an operator would. The
    shrink comes before the screen is opened, so that it is laid out at the short height
    the state is about, never resized under a photograph. The wait is for the screen's own
    title text, which the server draws when it swaps the screen (FM-162).
    """
    _connect(page)
    page.get_by_role("button", name="Refresh").click()
    _short_page(page)
    _step_button(page, number, title).click()
    page.locator("pre").filter(has_text=heading).first.wait_for()


def _seed_calibration(stand: Stand) -> list[tuple[str, str]]:
    """A real ``camera-calibration`` beside the page, so that the Stand screen has numbers to say (#658).

    The page is in dry run and cannot measure, so the run is the chain's kind: on the
    simulated stage, into the run document, which the *Refresh* of ``_open_screen`` makes the
    page read again. Only where the camera images a sample: on the plain demo the same run
    fails, so nothing is seeded and the summary says so, with the numbers pane ``not on the
    page``. Returns the one reading the summary says (``seed_facts``).
    """
    if not stand.images_sample:
        return [(SEED_LABEL, NOT_SEEDED)]
    stand.run_chain([CALIBRATION_STEP])
    return [(SEED_LABEL, "seeded by a real camera-calibration on the simulated stage")]


def _act_stand_620(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """*1. Stand* after a seeded calibration and Connect, at 1280 x 620 (m5 §17.8, §23.2): its title and *Load* are inside the page, and the numbers pane is drawn.

    The wait for the pane's first line is for the text the server draws once it has read the
    run document again (FM-162), and only when a calibration was seeded.
    """
    seeds = _seed_calibration(stand)
    _open_screen(page, 1, "Stand", SCREEN_TITLE_OF["stand-620"])
    if stand.images_sample:
        page.locator("pre").filter(has_text=CALIBRATION_NUMBERS).first.wait_for()
    return seeds


def _act_stand_failed_620(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """*1. Stand* after a calibration that failed, at 1280 x 620 (m5 §22.2 D1, #625): the line of what it said is drawn.

    The seed is a ``camera-calibration`` that must fail (``FAILING_CALIBRATION_STEP``): its
    record ends ``failed`` with the tool's words, and the line under *Calibrate the camera*
    says them. The state waits for that text (FM-162). Returns the tool's own sentence, which the
    summary says beside the page's.
    """
    failure = stand.run_failing(FAILING_CALIBRATION_STEP)
    _open_screen(page, 1, "Stand", SCREEN_TITLE_OF["stand-failed-620"])
    page.locator("pre").filter(has_text=CALIBRATION_FAILED).first.wait_for()
    return [(FAILING_SEED_LABEL, failure)]


def _act_plate_620(page: Any, stand: Stand) -> None:
    """*2. Plate* at 1280 x 620 (m5 §17.8): its title and first *Go to* are inside the page."""
    _open_screen(page, 2, "Plate", SCREEN_TITLE_OF["plate-620"])


def _declare_upright(page: Any) -> None:
    """The *Plate lies* select back to its first option, when ``turned`` left it on the second.

    The sample's centres are A1 at the corner it prints: registering them with the plate
    declared turned 180° is refused (``the fit turns the plate by 0.0°: it lies turned 180°
    from the declared orientation``), and the ``turned`` state, which runs earlier on the same
    page, leaves it so. The first option is the usual pose on every stand (m5 §26 D4: on the
    demo sample, ``+Y``/``+X``, it is ``A1 at the back left``, the plate as it is not turned),
    and the word *Turned*, which this once told the options apart by, is no longer in them
    (D3). On a registered plate the switch is a run of ``plate-orientation``, and the state
    waits for its outcome line (FM-162); a select already on it is left alone, so that
    ``--no-results`` runs, which never turn it, wait for nothing.
    """
    select = page.get_by_label("Plate lies", exact=True)
    select.wait_for()
    labels = [text.strip() for text in select.locator("option").all_inner_texts()]
    upright = next((t for t in labels if t), None)
    current = str(select.evaluate("el => el.options[el.selectedIndex].text")).strip()
    if upright is None or current == upright:
        return
    select.select_option(label=upright)
    page.locator("pre").filter(has_text="Plate orientation done").first.wait_for()


def _act_wells_laid_out(page: Any, stand: Stand) -> None:
    """The guided path to a plan, by the screens' own buttons: Connect, *Register the plate*, the two wells, *Lay out the fields* (m5 §17.10.4).

    Served in dry run, so nothing moves: the registration runs from the sample's references
    and the plan is computed, both legal in a dry run. These are the page's own buttons and
    not a tool's *Run*, which this script never clicks. Each wait is for the text the server
    draws when its run ends, never for a delay (FM-162): the strip's outcome line for the
    registration, and the known block's count for the plan (a plan of the chain is stale after
    the registration, so the count is the new one's). ``Fields: <n> in 2 wells`` is the line.
    The plate is declared upright first (``_declare_upright``): ``turned`` leaves it turned.
    """
    _connect(page)
    _step_button(page, 2, "Plate").click()
    _declare_upright(page)
    page.get_by_role("button", name="Register the plate").click()
    page.locator("pre").filter(has_text="Registration done").first.wait_for()
    _step_button(page, 3, "Wells").click()
    box = page.get_by_label("Wells", exact=True)
    box.fill(stand.sample.wells_text)
    box.press("Enter")
    page.get_by_role("button", name="Lay out the fields").click()
    page.locator("pre").filter(has_text="Field layout done").first.wait_for()
    page.locator("pre").filter(
        has_text=re.compile(r"Fields: \d+ in 2 wells")
    ).first.wait_for()


def _time_line(page: Any) -> str:
    """The Wells screen's ``Time`` line as the page shows it now, or ``not on the page`` (m5 §17.12.12 D42).

    The known block is one pane of several lines (the objective, the fields, the time, the
    assumptions), so the line is picked out of it by its start. A page that has none is said so
    and never guessed.
    """
    text = str(page.locator("pre").filter(has_text=TIME_LINE).first.inner_text())
    return next(
        (line.strip() for line in text.splitlines() if line.startswith("Time:")),
        "not on the page",
    )


def _act_wells_timed(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """What the Wells screen's ``Time`` line says under the scan's three autofocus modes, after a real ``timing`` (m5 §17.12.12 D42).

    It goes on from ``wells-laid-out``, on the Wells screen with the plate registered and the
    two wells typed. ``timing`` runs beside the dry-run page, on the simulated stage, **before**
    anything is clicked (it refuses a dry run, so it is no click of the page); *Refresh* (in the
    map's header row) makes the page read the run document again, and *Lay out the fields* once
    more makes a plan that reads the new timings (the plan before it read none, so it is out of
    date). The wait is for ``Time: about``, which only the new plan says, and the block before
    it says ``Time: not known`` or that the plan is out of date. Then the line is read with the
    ``autofocus`` field left empty, typed ``off`` and typed ``required``, Enter each time and a
    wait for the line to change (never a delay, FM-162), and the field is put back before the
    photograph. Returns the three reads, which the summary says: a page cannot hand them to
    ``state_facts`` through its texts, since the photograph shows the field back as it was.
    """
    stand.run_chain([TIMING_STEP])
    page.get_by_role("button", name="Refresh").click()
    page.get_by_role("button", name="Lay out the fields").click()
    page.locator("pre").filter(has_text=TIME_LINE).first.wait_for()
    box = page.get_by_label(AUTOFOCUS_FIELD, exact=True)
    first_name = TIME_READS[0][0]
    readings = [(first_name, _time_line(page))]
    try:
        for name, typed in TIME_READS[1:]:
            previous = readings[-1][1]
            box.fill(typed)
            box.press("Enter")
            # The line that is not the last one read: the redrawn block, never the old one.
            page.locator("pre").filter(has_text=TIME_LINE).filter(
                has_not_text=previous
            ).first.wait_for()
            readings.append((name, _time_line(page)))
    finally:
        # Whatever failed, the field goes back: a state that is named as not reached must not
        # leave ``required`` in it, which the next state (``scanned``) would meet as the
        # page's own ``autofocus=required, and the autofocus is off`` (review of #592).
        box.fill(TIME_READS[0][1])
        box.press("Enter")
    page.locator("pre").filter(has_text=readings[0][1]).first.wait_for()
    return readings


def _act_scanned(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """*4. Scan*, then *Start the scan*, and the wait for the run's own outcome line (m5 §17.10.4); what it read of the check.

    A dry-run page walks the fields and takes no frame, so the scan ends at once with
    ``Scan done in 0.0 s``: the bar, its lines and the result line are what the PNG shows, and
    a scan in motion is the one-off session on a stand that moves (the skill says so). The
    outcome text starts ``scan done``: ``scan-plan done`` does not contain it.

    It hands back two readings for ``summary.txt`` (m5 §27.6): the check *Count the cells as the
    scan goes* (checked or not, enabled or not: a dry run disables it) and whether *Start the
    scan* is still wholly inside the page, with the check under it.
    """
    _step_button(page, 4, "Scan").click()
    button = page.get_by_role("button", name="Start the scan")
    button.click()
    page.locator("pre").filter(has_text="Scan done").first.wait_for()
    found = page.evaluate(_FIND_CHECKBOX, COUNT_CELLS_LABEL)
    if (
        isinstance(found, list)
        and len(found) == 2
        and all(isinstance(flag, bool) for flag in found)
    ):
        checked, disabled = found
        state = (
            f"{'checked' if checked else 'unchecked'}, "
            f"{'disabled' if disabled else 'enabled'}"
        )
    else:
        state = "not on the page"
    return [
        (COUNT_CELLS_CHECK, state),
        (START_THE_SCAN_BOX, _inside_the_page(page, button)),
    ]


#: ``[checked, disabled]`` of the checkbox whose label is the argument, or ``null``. Bokeh draws a
#: checkbox's input and its label's text as siblings in the widget's shadow root, with no name a
#: role query reads (measured on Panel 1.10: ``get_by_role("checkbox", name=...)`` found none,
#: and the input has no parent element), so the roots are walked and the text compared.
_FIND_CHECKBOX = """
(label) => {
  const walk = (root) => {
    for (const el of root.querySelectorAll('*')) {
      if (el.shadowRoot) {
        const found = walk(el.shadowRoot);
        if (found) return found;
      }
      if (el.tagName === 'INPUT' && el.type === 'checkbox'
          && (el.getRootNode().textContent || '').includes(label)) {
        return [el.checked, el.disabled];
      }
    }
    return null;
  };
  return walk(document);
}
"""


def _inside_the_page(page: Any, locator: Any) -> str:
    """Whether ``locator``'s box is wholly inside the viewport's height, said with its rows; ``not drawn`` without a box."""
    box = locator.bounding_box()
    size = page.viewport_size
    height = size.get("height", 0) if isinstance(size, dict) else 0
    if not isinstance(box, dict):
        # Playwright's ``None`` for an element with no box (hidden, detached).
        return "not drawn"
    top, bottom = float(box["y"]), float(box["y"]) + float(box["height"])
    inside = top >= 0 and bottom <= height
    return (
        f"{'wholly inside' if inside else 'NOT wholly inside'} the page "
        f"(y {top:.0f} to {bottom:.0f} of {height})"
    )


def _act_scan_focus_map(page: Any, stand: Stand) -> None:
    """*4. Scan* with ``map`` typed in the scan's ``cell_focus`` field, Enter, and the wait for the focus map lines (m5 §25 D2, D3, #634).

    The Scan screen is opened first (the step button is idempotent: ``scanned`` leaves the page on
    it, and a ``scanned`` that failed leaves another). Served in dry run no scan was kept as a map,
    so the pane says ``FOCUS_MAP_NONE`` and the anchor line follows; the photograph shows where the
    two lines and the field sit above *Start the scan*, and ``summary.txt`` says the pane's text. The
    wait is for the pane's own words, never a delay (FM-162). The field is left as it is: this is
    the last state that scans, and the failed-calibration state after it goes to the Stand screen.
    """
    _step_button(page, 4, "Scan").click()
    box = page.get_by_label(CELL_FOCUS_FIELD, exact=True)
    box.fill("map")
    box.press("Enter")
    page.locator("pre").filter(has_text=FOCUS_MAP_LINE).first.wait_for()


def first_frame(run_doc: Path) -> ScannedFrame:
    """The chain's scan's first frame and its well's outline, read with ``smc.data`` (m5 §24.6).

    Imported here, not at the script's import (it imports nothing of smc there). A document
    with no usable scan is the state's failure, named: ``ChainFailedError`` with the
    loader's own sentence.
    """
    from smc.data import DatasetError, load_scan
    from smc.ui.plate_drawing import MapWell

    try:
        scan = load_scan(run_doc)
    except DatasetError as exc:
        raise ChainFailedError(f"no scan to frame a well of: {exc}") from exc
    if not scan.result.frames:
        raise ChainFailedError("no scan to frame a well of: the scan has no frame")
    frame = scan.result.frames[0]
    geometry = scan.geometry[frame.well]
    well = MapWell(
        frame.well,
        geometry.center_um,
        geometry.size_um,
        geometry.circular,
        geometry.rotation_deg,
    )
    return ScannedFrame(frame.well, frame.name, frame.x_um, frame.y_um, well.outline())


#: Reads the map's ranges, the page point of a stage point and the image's title through BokehJS
#: (m5 §24.5: the figures are named, the plot's view is ``Bokeh.index``'s, and the frame's scales
#: turn a stage point into canvas pixels). One probe for the three, so that each read is one
#: evaluation; a part it cannot find is left out of the answer, never guessed.
_MAP_PROBE_JS = """([mapName, imageName, x, y]) => {
  const find = (name) => {
    for (const doc of Bokeh.documents) {
      const model = doc.get_model_by_name(name);
      if (model) return model;
    }
    return null;
  };
  const out = {};
  const map = find(mapName);
  if (map) {
    out.x0 = map.x_range.start; out.x1 = map.x_range.end;
    out.y0 = map.y_range.start; out.y1 = map.y_range.end;
    try {
      const view = Bokeh.index.get_one(map);
      const rect = view.canvas_view.el.getBoundingClientRect();
      out.px = rect.left + view.frame.x_scale.compute(x);
      out.py = rect.top + view.frame.y_scale.compute(y);
    } catch (error) {}
  }
  const image = find(imageName);
  if (image) out.title = image.title.text;
  return out;
}"""

#: Waits until the map's x range is narrower (or, with ``wider``, wider) than ``width`` µm.
_MAP_WIDTH_JS = """([mapName, width, wider]) => {
  for (const doc of Bokeh.documents) {
    const map = doc.get_model_by_name(mapName);
    if (map) {
      const now = map.x_range.end - map.x_range.start;
      return wider ? now > width : now < width;
    }
  }
  return false;
}"""

#: Waits until the image figure's title names ``name``.
_IMAGE_TITLE_JS = """([imageName, name]) => {
  for (const doc of Bokeh.documents) {
    const image = doc.get_model_by_name(imageName);
    if (image) return image.title.text.includes(name);
  }
  return false;
}"""


def _probe(page: Any, x_um: float, y_um: float) -> dict[str, Any]:
    """The map's ranges, the page point of ``(x_um, y_um)`` and the image's title; ``{}`` when the page gave nothing it could read."""
    found = page.evaluate(
        _MAP_PROBE_JS, [MAP_FIGURE_NAME, IMAGE_FIGURE_NAME, x_um, y_um]
    )
    return found if isinstance(found, dict) else {}


def _number(value: Any) -> float | None:
    """A finite number the browser gave, as a float; ``None`` for anything else (a fake page, a part not found)."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _ranges(found: Mapping[str, Any]) -> tuple[float, float, float, float] | None:
    """The four ends of the map's ranges as floats, or ``None`` when one is missing."""
    x0, x1, y0, y1 = (_number(found.get(key)) for key in ("x0", "x1", "y0", "y1"))
    if x0 is None or x1 is None or y0 is None or y1 is None:
        return None
    return (x0, x1, y0, y1)


def _ranges_text(ranges: tuple[float, float, float, float] | None) -> str:
    if ranges is None:
        return "?"
    x0, x1, y0, y1 = ranges
    return f"x {x0:.0f} to {x1:.0f}, y {y0:.0f} to {y1:.0f}"


def _point(page: Any, x_um: float, y_um: float) -> tuple[float, float]:
    """Where a stage point is on the page, or the state's failure: a click must land on the point."""
    found = _probe(page, x_um, y_um)
    px, py = _number(found.get("px")), _number(found.get("py"))
    if px is None or py is None:
        raise ChainFailedError(
            "the map's figure was not found through BokehJS: no point to click"
        )
    return px, py


def _act_well_framed(page: Any, stand: Stand) -> None:
    """A double-click on the well of the chain's first frame, at its readback, and the wait for the map to narrow (m5 §24.6).

    The point is placed through BokehJS (``_MAP_PROBE_JS``), so that the click lands on the
    stage point and not on a pixel guessed from the layout. The ranges before are kept on
    ``stand`` for ``_after_well_framed``; the wait is for the map's x range to be narrower than
    half of them, never a delay (FM-162).
    """
    frame = stand.first_frame()
    stand.scanned_frame = frame
    stand.map_ranges = _ranges(_probe(page, frame.x_um, frame.y_um))
    px, py = _point(page, frame.x_um, frame.y_um)
    page.mouse.dblclick(px, py)
    before = stand.map_ranges
    width = math.inf if before is None else (before[1] - before[0]) / 2
    page.wait_for_function(_MAP_WIDTH_JS, arg=[MAP_FIGURE_NAME, width, False])


def _holds(
    ranges: tuple[float, float, float, float] | None,
    outline: tuple[float, float, float, float],
) -> str:
    """``yes`` when the ranges hold the well's outline ``(x0, y0, x1, y1)``, ``NO`` when not, ``?`` unread."""
    if ranges is None:
        return "?"
    x0, x1, y0, y1 = ranges
    inside = (
        x0 <= outline[0] and outline[2] <= x1 and y0 <= outline[1] and outline[3] <= y1
    )
    return "yes" if inside else "NO"


def _same_ranges(
    first: tuple[float, float, float, float] | None,
    second: tuple[float, float, float, float] | None,
) -> str:
    """``yes`` when two readings of the ranges agree to ``SAME_RANGES_UM``, ``NO`` when not, ``?`` unread."""
    if first is None or second is None:
        return "?"
    same = all(abs(a - b) <= SAME_RANGES_UM for a, b in zip(first, second, strict=True))
    return "yes" if same else "NO"


def _after_well_framed(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """The ranges framed, a click on the field (its frame in the image), then *Whole plate* (m5 §24.6).

    Read after the photograph: the ranges and whether they hold the well's outline; then a click
    at the same stage point, placed again through BokehJS since the map has zoomed, and the wait
    for the image's title to name the frame; then *Whole plate* and the wait for the map to widen
    back, and the ranges against the ones before (``same ranges as before``). Words only.
    """
    frame = stand.scanned_frame
    if frame is None:
        return []
    framed = _ranges(_probe(page, frame.x_um, frame.y_um))
    px, py = _point(page, frame.x_um, frame.y_um)
    page.mouse.click(px, py)
    page.wait_for_function(_IMAGE_TITLE_JS, arg=[IMAGE_FIGURE_NAME, frame.name])
    title = _probe(page, frame.x_um, frame.y_um).get("title")
    page.get_by_role("button", name=WHOLE_PLATE_LABEL, exact=True).click()
    width = math.inf if framed is None else (framed[1] - framed[0]) * 1.5
    if framed is not None:
        page.wait_for_function(_MAP_WIDTH_JS, arg=[MAP_FIGURE_NAME, width, True])
    page.wait_for_timeout(SETTLE_MS)
    after = _ranges(_probe(page, frame.x_um, frame.y_um))
    return [
        (
            "frame clicked",
            f"{frame.well} {frame.name} at ({frame.x_um:.1f}, {frame.y_um:.1f})",
        ),
        ("map before", _ranges_text(stand.map_ranges)),
        (
            "map framed",
            f"{_ranges_text(framed)}; holds the well: {_holds(framed, frame.outline)}",
        ),
        ("image title after the click", title if isinstance(title, str) else "?"),
        (
            "map after Whole plate",
            f"{_ranges_text(after)}; same ranges as before: "
            f"{_same_ranges(stand.map_ranges, after)}",
        ),
    ]


def _whole_plate_if_framed(page: Any) -> None:
    """Press *Whole plate*, so that a ``well-framed`` that failed leaves ``turned`` the plate it expects."""
    button = page.get_by_role("button", name=WHOLE_PLATE_LABEL, exact=True)
    if button.count():
        button.click()


def well_framed_facts(readings: Sequence[tuple[str, str]]) -> list[str]:
    """What ``well-framed`` is about, as ``<label>: <what>``: the frame clicked, the map's ranges before, framed and after *Whole plate*, and the image's title (m5 §24.6)."""
    return [f"{label}: {text}" for label, text in readings]


#: How the browser's select is read: the text of the option it shows (Panel keeps the options'
#: values apart from their texts, and the texts are what the operator reads).
_SELECTED_OPTION_JS = (
    "el => el.selectedOptions.length ? el.selectedOptions[0].textContent : ''"
)


def _select_state(select: Any) -> str:
    """What a native ``<select>`` shows and offers, as ``shows 'a' of a, b, c``; ``not on the page``, ``not drawn`` (hidden) or ``?`` (the browser refuses the read), never a guess."""
    try:
        if select.count() == 0:
            return "not on the page"
        found = select.first
        if not found.is_visible():
            return "not drawn"
        options = [
            text.strip()
            for text in found.locator("option").all_inner_texts()
            if text.strip()
        ]
        shown = str(found.evaluate(_SELECTED_OPTION_JS)).strip()
    except Exception:
        return "?"
    return f"shows {shown!r} of {', '.join(options)}"


def _after_snap(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """What the bench's condenser select shows and offers (m5 §31 D12): the row in the Drive bar, found by its label, drawn on a stand that has a condenser and not on one that has none."""
    return [
        (
            "condenser row",
            _select_state(page.get_by_label(BENCH_CONDENSER_LABEL, exact=True)),
        )
    ]


ACTIONS = {
    "empty": _act_empty,
    "wells-selected": _act_wells_selected,
    "snap": _act_snap,
    "enlarged": _act_enlarged,
    "expert": _act_expert,
    "after-density": _act_after_density,
    "with-route": _act_with_route,
    "results-all": _act_results_all,
    "well-framed": _act_well_framed,
    "turned": _act_turned,
    "stand-620": _act_stand_620,
    "plate-620": _act_plate_620,
    "wells-laid-out": _act_wells_laid_out,
    "wells-timed": _act_wells_timed,
    "scanned": _act_scanned,
    "scan-focus-map": _act_scan_focus_map,
    "stand-failed-620": _act_stand_failed_620,
}

#: What a state does after its photograph: ``snap`` reads the bench's condenser select (it hands
#: back what it read, m5 §31 D12), ``enlarged`` reads the enlarged canvas and presses
#: *Reduce* (it hands back what it read), ``expert`` puts its switch off, ``well-framed`` clicks
#: the frame and presses *Whole plate* (it hands back what it read), and the short-page states
#: put the viewport back.
AFTER_ACTIONS = {
    "snap": _after_snap,
    "enlarged": _after_enlarged,
    "expert": _after_expert,
    "well-framed": _after_well_framed,
    "stand-620": _after_short,
    "plate-620": _after_short,
    "stand-failed-620": _after_short,
}


def _frame_parts(page: Any) -> list[tuple[str, Any]]:
    """The parts of the page that must be in view without a scroll (m5 §17.3), by name.

    The strip with STOP, the step bar, both figures and the last control of the drive
    bar: the page is read for them at the viewport's size (1280 x 800 by default), which
    is the floor the layout is designed for.
    """
    return [
        ("STOP", page.get_by_role("button", name="STOP")),
        ("step bar", _step_button(page, 1, "Stand")),
        ("map", page.locator(".bk-Figure").first),
        ("image", page.locator(".bk-Figure").last),
        ("drive bar", page.get_by_role("button", name=_DRIVE_TOGGLE)),
    ]


def _short_parts(page: Any, state: str) -> list[tuple[str, Any]]:
    """The parts that must be in view on a short page (m5 §17.2 D12), by name: the strip, the step bar, and the screen's title and first action.

    Not the figures and the drive bar: at 620 px they are below the fold by design, and
    the screen's own fields are read by eye in the PNG. The first action of *Stand* is
    the preset's *Load*, and of *Plate* the first row's *Go to*. The two Stand states add
    the calibration pane they are about, by its first line (``FIRST_LINE_PARTS``).
    """
    on_stand = state != "plate-620"
    first = (
        page.get_by_role("button", name="Load", exact=True)
        if on_stand
        else page.get_by_role("button", name=re.compile(r"^Go to "))
    )
    parts = [
        ("STOP", page.get_by_role("button", name="STOP")),
        ("step bar", _step_button(page, 1, "Stand")),
        ("title", page.locator("pre").filter(has_text=SCREEN_TITLE_OF[state])),
        ("first action", first),
    ]
    # The Stand screen's calibration panes (#658): the numbers after a seeded calibration, the
    # failed line after a failed one, each read by its first line.
    if state == "stand-620":
        pane = page.locator("pre").filter(has_text=CALIBRATION_NUMBERS)
        parts.append((NUMBERS_PART, pane))
    elif state == "stand-failed-620":
        pane = page.locator("pre").filter(has_text=CALIBRATION_FAILED)
        parts.append((FAILED_PART, pane))
    return parts


def _guided_parts(
    page: Any, state: str, sample: StandSample = DEMO_SAMPLE
) -> list[tuple[str, Any]]:
    """The frame's parts and the guided screen's own: its title and its first action (m5 §17.10.4), by name.

    The page is at the run's 1280 x 800: the Wells screen is taller than the Stand's, so the
    summary says whether its title and its first action, *Lay out the fields* or *Start the
    scan*, are inside the page, and the figures and the drive bar as for any other state.
    """
    # The Wells screen's first action is *Lay out the fields*, for both states that stay on it;
    # the two states on the Scan screen name *Start the scan*, which the focus block now sits above.
    on_scan = state in ("scanned", "scan-focus-map")
    action = "Start the scan" if on_scan else "Lay out the fields"
    title = sample.scan_title if on_scan else SCREEN_TITLE_OF[state]
    return [
        *_frame_parts(page),
        ("title", page.locator("pre").filter(has_text=title)),
        ("first action", page.get_by_role("button", name=action)),
    ]


def _enlarged_parts(page: Any) -> list[tuple[str, Any]]:
    """The parts of the enlarged view that must be in the window (m5 §24.6), by name.

    The strip's STOP is under the overlay and is not the one to look for: the bar's own
    STOP is the **last** button of that name in the DOM (the strip is in the header, the
    overlay's bar after it), and while the view is not enlarged it is hidden and not counted.
    The image is the figure's box, and the last control of the drive bar must still be in
    reach: the arrows and Z work while enlarged.
    """
    return [
        ("second STOP", page.get_by_role("button", name="STOP").last),
        ("image", page.locator(".bk-Figure").last),
        ("drive bar", page.get_by_role("button", name=_DRIVE_TOGGLE)),
    ]


def _results_parts(page: Any) -> list[tuple[str, Any]]:
    """The frame's parts and the Results screen's own: its title and *Run all that are left* (m5 §17.11.4), by name.

    The page is at the run's 1280 x 800: the summary says whether the title, which names the
    screen, and the chain's button, which is the first action, are inside the page. What is
    below the fold is the PNG's to say (``results-all-full.png``): the five rows are taller
    than the page, and the screen's own panel scrolls.
    """
    return [
        *_frame_parts(page),
        ("title", page.locator("pre").filter(has_text=re.compile(r"^Results$"))),
        ("first action", page.get_by_role("button", name=RUN_ALL, exact=True)),
    ]


#: Finds the sticky header (the strip, the outcome line and the step bar) wherever Panel put it,
#: through the shadow roots, and says its height in pixels; ``null`` when there is none.
_HEADER_HEIGHT_JS = """() => {
  const found = [];
  const walk = (root) => {
    for (const el of root.querySelectorAll('*')) {
      if (getComputedStyle(el).position === 'sticky') found.push(el);
      if (el.shadowRoot) walk(el.shadowRoot);
    }
  };
  walk(document);
  return found.length ? found[0].getBoundingClientRect().height : null;
}"""


def _header_height_px(page: Any) -> float | None:
    """The height of the sticky header in pixels, or ``None`` when the browser says none (m5 §17.12 D15).

    What the owner's walk measured as 180 px of a 623 px page. ``None`` for a page that cannot
    answer (a fake), so that nothing is guessed.
    """
    try:
        height = page.evaluate(_HEADER_HEIGHT_JS)
    except Exception:
        return None
    if isinstance(height, bool) or not isinstance(height, int | float):
        return None
    return float(height)


#: Finds the first character that is not a space in an element's text and says where it is
#: drawn: the first line of a pane that wraps, which the box of the whole pane cannot say.
_FIRST_LINE_JS = """el => {
  const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const at = node.data.search(/\\S/);
    if (at < 0) continue;
    const range = document.createRange();
    range.setStart(node, at);
    range.setEnd(node, at + 1);
    const rect = range.getClientRects()[0];
    if (rect) return {x: rect.x, y: rect.y, width: rect.width, height: rect.height};
  }
  return null;
}"""


class _UnreadError(Exception):
    """The browser did not answer a read: the line says ``?`` and nothing is guessed."""


def _first_line_box(element: Any) -> dict[str, float] | None:
    """Where the first line of ``element``'s text is drawn, or ``None`` when no text is.

    One ``evaluate`` on the element (a Range over its first visible character), so that it
    pierces the shadow roots the pane is in. A browser that refuses, or an answer that is
    not a box, is ``_UnreadError``: the summary says ``?``, never the box of the whole pane in
    its place (#658).
    """
    try:
        box = element.evaluate(_FIRST_LINE_JS)
    except Exception as exc:
        raise _UnreadError from exc
    if box is None:
        return None
    keys = ("x", "y", "width", "height")
    if not isinstance(box, dict) or not all(
        isinstance(box.get(k), int | float) and not isinstance(box.get(k), bool)
        for k in keys
    ):
        raise _UnreadError
    return {k: float(box[k]) for k in keys}


def _offsets_block_line(page: Any) -> str:
    """Whether the offsets block is shown: ``offsets block: shown``, ``hidden``, ``not on this screen`` or ``?`` (m5 §18.6 D23).

    Looked for by its *Measure the offsets* button, **including the hidden ones**
    (``include_hidden``): the default role query counts 0 for a button inside a hidden block and
    could not tell *hidden* from *not on this screen* (Panel draws only the screen shown), which
    was the friction of #501's report (measured on Chromium 1255, m5 §18.6.1). None counted is
    *not on this screen*, one counted that is not visible is *hidden* (the page does not offer
    the block: the plate was not registered from its walls), and visible is *shown*. A browser
    that refuses the read is ``?``, never a guess. Never an assertion: ``SKILL.md`` says to read
    it.
    """
    try:
        found = page.get_by_role(
            "button", name=OFFSETS_MEASURE, exact=True, include_hidden=True
        )
        if found.count() == 0:
            return "offsets block: not on this screen"
        return (
            "offsets block: shown"
            if found.first.is_visible()
            else "offsets block: hidden"
        )
    except Exception:
        return "offsets block: ?"


def _on_screen(
    page: Any, state: str | None = None, sample: StandSample = DEMO_SAMPLE
) -> list[str]:
    """One line for each part of ``_frame_parts`` (``_short_parts`` for a short-page state, ``_guided_parts`` for a guided one, ``_results_parts`` for ``results-all``): whether it is wholly in the viewport, and where; then the sticky header's height (the bench's: a tool state has none) and whether the offsets block is shown.

    A part that is not drawn, or whose box the browser does not give, says so and is
    never guessed to be in view. A page with no viewport size (a fake) gives nothing. The last
    line is ``_offsets_block_line``'s, for every state (m5 §18.6 D23).
    """
    if not isinstance(page.viewport_size, dict):
        return []
    if state in SHORT_PAGE_STATES:
        parts = _short_parts(page, state)
    elif state in GUIDED_STATES:
        parts = _guided_parts(page, state, sample)
    elif state == "results-all":
        parts = _results_parts(page)
    elif state == "enlarged":
        parts = _enlarged_parts(page)
    elif state in TOOL_STATES:
        parts = _tool_parts(page, state)
    else:
        parts = _frame_parts(page)
    lines = _part_lines(page, parts)
    # The tool has no sticky header, so this read ``0 px`` on its states: they say ``header
    # row:`` among the facts of the look instead (``_look_readings``).
    header = None if state in TOOL_STATES else _header_height_px(page)
    if header is not None:
        lines.append(f"header: {header:.0f} px")
    lines.append(_offsets_block_line(page))
    return lines


def _part_lines(page: Any, parts: Sequence[tuple[str, Any]]) -> list[str]:
    """One line for each named part: whether it is wholly in the viewport the page has now, and where; a part that is not on the page, not drawn or unreadable says so (``_on_screen``'s lines, and the 620 px reading of ``tool-going-scan``)."""
    viewport = page.viewport_size
    if not isinstance(viewport, dict):
        return []
    lines: list[str] = []
    for name, locator in parts:
        if locator.count() == 0:
            lines.append(f"{name}: not on the page")
            continue
        try:
            box = (
                _first_line_box(locator.first)
                if name in FIRST_LINE_PARTS
                else locator.first.bounding_box()
            )
        except _UnreadError:
            lines.append(f"{name}: ?")
            continue
        if box is None:
            lines.append(f"{name}: not drawn")
            continue
        top, bottom = box["y"], box["y"] + box["height"]
        left, right = box["x"], box["x"] + box["width"]
        inside = (
            top >= 0
            and left >= 0
            and bottom <= viewport["height"]
            and right <= viewport["width"]
        )
        lines.append(
            f"{name}: {'yes' if inside else 'NO'} (y {top:.0f} to {bottom:.0f} of "
            f"{viewport['height']}, x {left:.0f} to {right:.0f} of {viewport['width']})"
        )
    return lines


def _read_page(
    page: Any, state: str | None = None, sample: StandSample = DEMO_SAMPLE
) -> tuple[str | None, str | None, list[str], list[str]]:
    """The step shown, the Wells box, the text panes and what is on screen, as the page shows them.

    ``inner_text("body")`` of a Panel page is empty (shadow DOM); the panes' own
    ``pre`` elements are not. The step is the button of the class ``smc-step-shown``
    (m5 §17.6, measured on Panel 1.10.0 and 1.9.4); with the expert view on none is,
    and it says so.
    """
    shown = page.locator(".smc-step-shown button")
    if shown.count():
        step: str | None = shown.first.inner_text().strip()
    elif state in TOOL_STATES:
        step = "(the tool's page has no step bar)"
    elif page.locator("button.bk-active").filter(has_text="Expert view").count():
        step = "(the expert view)"
    else:
        step = None
    box = page.get_by_label("Wells", exact=True)
    wells = box.input_value() if box.count() == 1 else None
    texts = [t.strip() for t in page.locator("pre").all_inner_texts() if t.strip()]
    return step, wells, texts, _on_screen(page, state, sample)


def scan_facts(
    texts: Sequence[str], readings: Sequence[tuple[str, str]] = ()
) -> list[str]:
    """What the ``scanned`` state is about, read from the page's texts: the progress lines, the result line and the check that counts the cells (m5 §17.10.4, §27.6).

    The progress block's text starts ``Field <n> of <m>`` and the result line ``Scanned``; the
    first pane of each, its lines joined by `` | ``. ``count cells:`` says the check as
    ``_act_scanned`` read it, the line under it (``COUNT_CELLS_NOTE_STARTS``) and whether *Start
    the scan* is wholly inside the page; readings of other labels are not this state's. A pane
    the page did not draw is said as ``not on the page``, a reading not made as ``not read``,
    and neither is guessed: a state that reached no scan says so here.
    """

    def first(prefix: str | tuple[str, ...]) -> str:
        found = next((t for t in texts if t.startswith(prefix)), None)
        return "not on the page" if found is None else " | ".join(found.splitlines())

    read = dict(readings)
    check = read.get(COUNT_CELLS_CHECK, "not read")
    box = read.get(START_THE_SCAN_BOX, "not read")
    return [
        f"progress: {first('Field ')}",
        f"result: {first('Scanned')}",
        f"count cells: {check}; {first(COUNT_CELLS_NOTE_STARTS)}; Start the scan {box}",
    ]


def results_facts(texts: Sequence[str]) -> list[str]:
    """What ``results-all`` is about, read from the page's texts: the five rows' state lines, the chain's line and the files (m5 §17.11.4).

    The page lists a row's bold name and then its state line, so a row's state is the pane after
    its name; the chain's line is the first pane that starts ``Running``, ``Done:`` or
    ``Stopped``, and the files are the pane after the block's heading, its lines joined by
    `` | ``. A pane the page did not draw is said as ``not on the page`` and never guessed: a
    state that reached no chain says so here.
    """
    missing = "not on the page"
    lines: list[str] = []
    for name in RESULT_ROWS:
        at = next((i for i, text in enumerate(texts) if text == name), None)
        state = (
            missing
            if at is None or at + 1 >= len(texts)
            else " | ".join(texts[at + 1].splitlines())
        )
        lines.append(f"row {name}: {state}")
    chain = next(
        (t for t in texts if t.startswith(("Running ", "Done:", "Stopped "))), None
    )
    lines.append(
        f"chain: {missing if chain is None else ' | '.join(chain.splitlines())}"
    )
    heading = next((i for i, text in enumerate(texts) if text == FILES_HEADING), None)
    files = (
        missing
        if heading is None or heading + 1 >= len(texts)
        else " | ".join(texts[heading + 1].splitlines())
    )
    lines.append(f"files: {files}")
    return lines


def focus_map_facts(texts: Sequence[str]) -> list[str]:
    """What ``scan-focus-map`` is about, read from the page's texts: the focus map pane, its lines joined by `` | `` (m5 §25 D3).

    The pane starts with one of ``FOCUS_MAP_STARTS`` (the kept map, a typed one, none kept, a file
    that cannot be read) and holds the anchor line after it. A pane the page did not draw is said
    as ``not on the page`` and never guessed.
    """
    found = next((t for t in texts if t.startswith(FOCUS_MAP_STARTS)), None)
    text = "not on the page" if found is None else " | ".join(found.splitlines())
    return [f"focus map: {text}"]


def time_facts(readings: Sequence[tuple[str, str]]) -> list[str]:
    """What ``wells-timed`` is about: the ``Time`` line under each autofocus mode it read, as ``time (autofocus <mode>): <line>`` (m5 §17.12.12 D42)."""
    return [f"time (autofocus {mode}): {line}" for mode, line in readings]


def seed_facts(readings: Sequence[tuple[str, str]]) -> list[str]:
    """What a Stand state's seed was, as ``<label>: <what>``: the calibration ``stand-620`` made (or why it made none) and the sentence the failing one ended with (#658)."""
    return [f"{label}: {text}" for label, text in readings]


def enlarged_facts(readings: Sequence[tuple[str, str]]) -> list[str]:
    """What ``enlarged`` is about, as ``<label>: <what>``: the image's canvas before *Enlarge*, enlarged (and whether it spans the page and is tall enough) and after *Reduce* against the first (m5 §24.6)."""
    return [f"{label}: {text}" for label, text in readings]


def state_facts(
    name: str,
    texts: Sequence[str],
    readings: Sequence[tuple[str, str]] = (),
) -> list[str]:
    """The facts a state is about, by name: ``scanned`` the scan's, ``scan-focus-map`` the focus map pane's, ``results-all`` the chain's, ``wells-timed`` the three ``Time`` lines its action read (``readings``), the two Stand states their seed (``readings``), ``enlarged`` its canvas's three boxes (``readings``), ``well-framed`` the map's ranges and the image's title (``readings``); none for the others."""
    if name in ("stand-620", "stand-failed-620"):
        return seed_facts(readings)
    if name == "scanned":
        return scan_facts(texts, readings)
    if name == "scan-focus-map":
        return focus_map_facts(texts)
    if name == "results-all":
        return results_facts(texts)
    if name == "wells-timed":
        return time_facts(readings)
    if name == "enlarged":
        return enlarged_facts(readings)
    if name == "well-framed":
        return well_framed_facts(readings)
    if name == "snap":
        return [f"{label}: {text}" for label, text in readings]
    if name in TOOL_STATES:
        return tool_facts(readings)
    return []


def _outputs(out: Path, name: str) -> list[Path]:
    return [out / f"{name}.png", out / f"{name}-full.png", out / f"{name}-FAILED.png"]


def _remove(path: Path) -> None:
    """Delete a stale output. A file that Windows will not release (a viewer has it
    open, an orphaned server holds the log) is a note and the run goes on: the
    state that needs that name then fails by itself, named (FM-24)."""
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        _say(f"note: could not remove {path} ({exc})")


def clear_outputs(out: Path) -> None:
    """Remove what an earlier run left, so that nothing in ``out`` is stale."""
    for name in STATE_NAMES:
        for path in _outputs(out, name):
            _remove(path)
    for name in (
        "summary.txt",
        PROGRESS_LOG,
        "server.log",
        TOOL_SERVER_LOG,
        TOOL_DRY_SERVER_LOG,
        TOOL_LAPSE_SERVER_LOG,
        "chain.log",
    ):
        _remove(out / name)
    progress = out / PROGRESS_LOG
    if progress.exists():
        # Held open on Windows, so not removed: emptied, or the ``ui-check: exit 0``
        # of the earlier run ends a wait that starts now.
        try:
            progress.write_text("", encoding="utf-8")
        except OSError as exc:
            _say(f"note: could not empty {progress} ({exc})")


def drive(
    pw: Any,
    context: Any,
    *,
    port: int,
    plans: Sequence[StatePlan],
    stand_name: str,
    results: bool,
    stand: Stand,
    out: Path,
) -> tuple[list[StateRecord], list[str], Counter[str]]:
    """Walk the page through the states; return what was read, the browser's errors
    and its warnings by kind. A state that fails is named and the next goes on."""
    page = context.new_page()
    page.set_default_timeout(DEFAULT_TIMEOUT_MS)
    errors: list[str] = []
    warnings: Counter[str] = Counter()

    def on_console(message: Any) -> None:
        if message.type == "error":
            errors.append(f"console: {_first_line(message.text)}")
        elif message.type == "warning":
            warnings[warning_kind(message.text)] += 1

    page.on("pageerror", lambda exc: errors.append(f"page: {_first_line(str(exc))}"))
    page.on("console", on_console)
    try:
        # The bench, the expert's page; the operator's tool is at ``/`` (m5 §30 D2, #859).
        page.goto(f"http://localhost:{port}/bench")
        page.get_by_role("button", name="STOP").wait_for(state="visible")
        page.wait_for_load_state("networkidle")
    except pw.Error as exc:
        raise PageNotReadyError(_first_line(str(exc))) from exc

    records: list[StateRecord] = []
    # The tool's states are walked on their own server (``drive_tool``), never on the bench's.
    remaining = [p for p in plans if p.name not in TOOL_STATES]
    while remaining:
        plan = remaining.pop(0)
        if not plan.reachable:
            records.append(_noted(out, StateRecord(plan.name, False, plan.reason)))
            continue
        try:
            # An action may hand back what it read and the photograph cannot show
            # (``wells-timed``: three reads of one line, with the field put back).
            readings = ACTIONS[plan.name](page, stand) or []
            page.wait_for_timeout(SETTLE_MS)
            page.screenshot(path=str(out / f"{plan.name}.png"))
            page.screenshot(path=str(out / f"{plan.name}-full.png"), full_page=True)
            step, wells, texts, on_screen = _read_page(page, plan.name, stand.sample)
            after = AFTER_ACTIONS.get(plan.name)
            if after is not None:
                # An after-action may hand back what it read once the page is put back
                # (``enlarged``: the canvas after *Reduce* against the one before).
                readings = [*readings, *(after(page, stand) or [])]
        except (pw.Error, ChainFailedError) as exc:
            reason = (
                exc.args[0]
                if isinstance(exc, ChainFailedError)
                else _first_line(str(exc))
            )
            for stale in _outputs(out, plan.name)[:2]:
                _remove(stale)
            # A page that is gone has no picture: the reason is what there is to say.
            with contextlib.suppress(pw.Error):
                page.screenshot(path=str(out / f"{plan.name}-FAILED.png"))
            # A short-page state that failed after it shrank the page (a wait that timed out)
            # must not leave the next states, the guided ones among them, at 620 px (#658).
            if plan.name in SHORT_PAGE_STATES:
                with contextlib.suppress(pw.Error):
                    _after_short(page, stand)
            # The same for a view left enlarged: it covers the window, and every state after
            # it would read a page it is not about.
            if plan.name == "enlarged":
                with contextlib.suppress(pw.Error):
                    _reduce_if_enlarged(page)
            # A well left framed: ``turned`` is read against the whole plate.
            if plan.name == "well-framed":
                with contextlib.suppress(pw.Error):
                    _whole_plate_if_framed(page)
            records.append(_noted(out, StateRecord(plan.name, False, reason)))
            if isinstance(exc, ChainFailedError) and plan.name == "after-density":
                later = plan_states(stand_name, results=results, chain_failure=reason)
                # The names still to walk, not the rest of ``later`` by position: with
                # ``--states`` the walk is a part of it. ``remaining`` holds no tool state.
                left = {p.name for p in remaining}
                remaining = [p for p in later if p.name in left]
            continue
        records.append(
            _noted(
                out,
                StateRecord(
                    plan.name,
                    True,
                    None,
                    step,
                    wells,
                    texts,
                    on_screen,
                    state_facts(plan.name, texts, readings),
                ),
            )
        )
    return records, errors, warnings


# --- the operator's tool (m5 §30.8 D22) --------------------------------------

#: The page points of the named wells on a named map, through BokehJS: the wells' source is the
#: one with an ``outline`` column, and the frame's scales turn a stage point into canvas pixels.
#: A well it cannot find is left out of the answer, never guessed.
_TOOL_WELLS_JS = """([mapName, wells]) => {
  const out = {};
  for (const doc of Bokeh.documents) {
    const map = doc.get_model_by_name(mapName);
    if (!map) continue;
    let view = null;
    try { view = Bokeh.index.get_one(map); } catch (error) { return out; }
    const rect = view.canvas_view.el.getBoundingClientRect();
    for (const renderer of map.renderers) {
      const source = renderer.data_source;
      if (!source || !source.get_column) continue;
      const names = source.get_column("name");
      const outline = source.get_column("outline");
      if (!names || !outline) continue;
      const xs = source.get_column("x");
      const ys = source.get_column("y");
      for (let i = 0; i < names.length; i++) {
        if (wells.includes(names[i])) {
          out[names[i]] = [
            rect.left + view.frame.x_scale.compute(xs[i]),
            rect.top + view.frame.y_scale.compute(ys[i]),
          ];
        }
      }
      return out;
    }
  }
  return out;
}"""

#: The image figure as the browser draws it: its title, its ranges, the canvas's box, the frame's
#: inner width in screen pixels, and the frame sent (its width in pixels and ``dw``, its width in
#: the figure's units). A part it cannot read is left out, never guessed.
_TOOL_IMAGE_JS = """([imageName]) => {
  const out = {};
  for (const doc of Bokeh.documents) {
    const image = doc.get_model_by_name(imageName);
    if (!image) continue;
    out.title = image.title.text;
    out.x0 = image.x_range.start; out.x1 = image.x_range.end;
    out.y0 = image.y_range.start; out.y1 = image.y_range.end;
    try {
      const view = Bokeh.index.get_one(image);
      const rect = view.canvas_view.el.getBoundingClientRect();
      out.left = rect.left; out.top = rect.top;
      out.width = rect.width; out.height = rect.height;
      out.inner_width = view.frame.bbox.width;
      out.inner_height = view.frame.bbox.height;
    } catch (error) {}
    for (const renderer of image.renderers) {
      const source = renderer.data_source;
      if (!source || !source.get_column) continue;
      const frames = source.get_column("image");
      const dws = source.get_column("dw");
      if (!frames || !dws || !frames.length) continue;
      const frame = frames[0];
      if (frame && frame.shape) out.sent_width = frame.shape[frame.shape.length - 1];
      out.dw = dws[0];
      const dhs = source.get_column("dh");
      if (dhs && dhs.length) out.dh = dhs[0];
      break;
    }
    return out;
  }
  return out;
}"""

#: Waits until the image figure's title is not ``title`` (a new frame, whose summary is its title).
_IMAGE_TITLE_NOT_JS = """([imageName, title]) => {
  for (const doc of Bokeh.documents) {
    const image = doc.get_model_by_name(imageName);
    if (image) return image.title.text !== "" && image.title.text !== title;
  }
  return false;
}"""


def screen_px_per_camera_px(found: Mapping[str, Any]) -> float | None:
    """Screen pixels per pixel of the frame sent, from ``_TOOL_IMAGE_JS``'s answer (m5 §30.8 D22).

    The canvas's inner width over the x range's width in the sent frame's pixels: the range
    is in the figure's units (µm, or pixels when the size is unknown), and the frame sent is
    ``sent_width`` pixels over ``dw`` of them. Unstrided (the tool sends Live whole while
    enlarged, D20), a sent pixel is a camera pixel. ``None`` when a part is missing or makes
    no sense, never a guess.
    """
    inner = _number(found.get("inner_width"))
    x0, x1 = _number(found.get("x0")), _number(found.get("x1"))
    sent = _number(found.get("sent_width"))
    dw = _number(found.get("dw"))
    if inner is None or x0 is None or x1 is None or sent is None or dw is None:
        return None
    span = abs(x1 - x0)
    if span <= 0.0 or sent <= 0.0 or dw <= 0.0 or inner <= 0.0:
        return None
    return inner / (span * sent / dw)


def picture_in_view(found: Mapping[str, Any]) -> str:
    """Whether the image's ranges hold the whole picture sent, from ``_TOOL_IMAGE_JS``'s answer (m5 §30.11 D45, #927).

    ``yes (x 0 to 6528 of 6528, y 0 to 6528 of 6528)`` when both ranges hold ``0`` to ``dw`` and
    ``0`` to ``dh`` (the figure keeps its aspect, so one of them is wider than the picture),
    ``NO (...)`` with what was read when not, ``?`` when a part is missing. A zoom of the frames
    kept over the well's picture is the ``NO`` it exists for: the figure showed that picture's
    top left corner, dark grey.
    """
    x0, x1 = _number(found.get("x0")), _number(found.get("x1"))
    y0, y1 = _number(found.get("y0")), _number(found.get("y1"))
    dw, dh = _number(found.get("dw")), _number(found.get("dh"))
    if x0 is None or x1 is None or y0 is None or y1 is None or dw is None or dh is None:
        return "?"
    low_x, high_x = min(x0, x1), max(x0, x1)
    low_y, high_y = min(y0, y1), max(y0, y1)
    holds = (
        low_x <= SAME_RANGES_UM
        and high_x >= dw - SAME_RANGES_UM
        and low_y <= SAME_RANGES_UM
        and high_y >= dh - SAME_RANGES_UM
    )
    return (
        f"{'yes' if holds else 'NO'} "
        f"(x {low_x:.0f} to {high_x:.0f} of {dw:.0f}, y {low_y:.0f} to {high_y:.0f} of {dh:.0f})"
    )


def drawn_size(found: Mapping[str, Any]) -> tuple[float, float] | None:
    """The picture's width and height as drawn, in screen pixels, from ``_TOOL_IMAGE_JS``'s answer (m5 §34 D13).

    The picture is ``dw`` by ``dh`` in the figure's units and the ranges are what the inner frame
    shows: the screen pixels per unit are the inner width over the x range's span, and the inner
    height over the y range's. ``None`` when a part is missing or makes no sense, never a guess.
    """
    inner_w, inner_h = (
        _number(found.get("inner_width")),
        _number(found.get("inner_height")),
    )
    x0, x1 = _number(found.get("x0")), _number(found.get("x1"))
    y0, y1 = _number(found.get("y0")), _number(found.get("y1"))
    dw, dh = _number(found.get("dw")), _number(found.get("dh"))
    if (
        inner_w is None
        or inner_h is None
        or x0 is None
        or x1 is None
        or y0 is None
        or y1 is None
        or dw is None
        or dh is None
    ):
        return None
    span_x, span_y = abs(x1 - x0), abs(y1 - y0)
    if min(span_x, span_y, inner_w, inner_h, dw, dh) <= 0.0:
        return None
    return dw * inner_w / span_x, dh * inner_h / span_y


def picture_fills_height(found: Mapping[str, Any]) -> str:
    """``yes (drawn 612 x 612 px in an inner frame 780 x 612 px)`` when the drawn picture's height is the inner height within ``TOOL_FILL_PX`` and it keeps its proportions, ``NO (...)`` with the same numbers when not (a stretched picture says so), ``?`` when it cannot be said (m5 §34 D9, D13).

    The picture is square or a rectangle at the well's own aspect: what D9 asks is that it uses
    the free height, which the figure's frame (its inner height) is, so the height is the
    comparison, never the width (a figure wider than the picture leaves room at its sides).
    """
    size = drawn_size(found)
    inner_w = _number(found.get("inner_width"))
    inner_h = _number(found.get("inner_height"))
    dw, dh = _number(found.get("dw")), _number(found.get("dh"))
    if size is None or inner_w is None or inner_h is None or dw is None or dh is None:
        return "?"
    width, height = size
    # The picture keeps its own proportions: a padding on one range alone drew a round well
    # 564 px wide and 620 px high (found by this state's second run).
    kept = abs(width * dh - height * dw) <= TOOL_ASPECT_TOLERANCE * height * dw
    holds = abs(height - inner_h) <= TOOL_FILL_PX
    verdict = "yes" if holds and kept else "NO"
    return (
        f"{verdict} (drawn {width:.0f} x {height:.0f} px in an inner "
        f"frame {inner_w:.0f} x {inner_h:.0f} px"
        f"{'' if kept else ', the picture is stretched'})"
    )


def _ppc_text(found: Mapping[str, Any]) -> str:
    """``2.03 (x 120 to 380 of a frame 512 px wide)``, or ``?`` when it cannot be said."""
    ppc = screen_px_per_camera_px(found)
    if ppc is None:
        return "?"
    x0, x1 = _number(found.get("x0")), _number(found.get("x1"))
    sent = _number(found.get("sent_width"))
    return f"{ppc:.2f} (x {x0:.1f} to {x1:.1f} of a frame sent {sent:.0f} px wide)"


def tool_facts(readings: Sequence[tuple[str, str]]) -> list[str]:
    """What a tool state is about, as ``<label>: <what>`` (m5 §30.8 D22): for ``tool-focus-enlarged`` the canvas's box, the Z row and the lock in view, the screen pixels per camera pixel before and after two new frames; for ``tool-going-scan`` the note, the image's title and the zoom's ranges."""
    return [f"{label}: {text}" for label, text in readings]


_PAGE_WIDTH_JS = "() => [document.documentElement.scrollWidth, window.innerWidth]"


def _page_width(page: Any) -> str:
    """``<scrollWidth> of <innerWidth>``: a page wider than its window scrolls sideways (m5 §38 D1.5, #1072's F1).

    The boxes of the other facts are read against the window and said ``NO`` when a part
    lies past it, but they never said that the *page* was wider: at ``c10a5f5`` the tool was
    1360 px wide in 1280 and only the parts' x showed it. ``?`` when the page does not answer.
    """
    found = page.evaluate(_PAGE_WIDTH_JS)
    if not isinstance(found, (list, tuple)) or len(found) != 2:
        return "?"
    return f"{found[0]} of {found[1]}"


def _rail_words(page: Any) -> str:
    """What the header's rail says now, or ``not on the page`` (m5 §38 D2).

    The words are in an element inside the pane's shadow root, as the chip's are: the host's
    own ``inner_text`` reads nothing of them.
    """
    rail = page.locator(f".{TOOL_RAIL_CLASS}")
    if rail.count() == 0:
        return "not on the page"
    words = rail.first.locator(f".{TOOL_RAIL_WORDS_CLASS}")
    if words.count() == 0:
        return "no words"
    return " ".join(words.first.inner_text().split())


def _rail_time(page: Any) -> str:
    """What the rail says of the time left, ``none`` where it says nothing (the done screen), or ``not on the page`` without a rail (m5 §40 D4).

    Read as ``_rail_words`` reads the words, through the pane's shadow root.
    """
    rail = page.locator(f".{TOOL_RAIL_CLASS}")
    if rail.count() == 0:
        return "not on the page"
    words = rail.first.locator(f".{TOOL_RAIL_TIME_CLASS}")
    if words.count() == 0:
        return "none"
    return " ".join(words.first.inner_text().split())


def _tab_title(page: Any) -> str:
    """The browser tab's title, or ``?`` where the page gives none (m5 §40 D7)."""
    title = page.title()
    return title if isinstance(title, str) else "?"


def _header_row(page: Any) -> str:
    """The header row's height, to a tenth of a pixel, or ``not on the page`` / ``not drawn`` (#1179).

    A tenth, and not a rounded pixel: a header that grew by one pixel moved every screen down,
    and the rows below it showed only as a map that no longer fitted.
    """
    row = page.locator(f".{TOOL_HEADER_CLASS}")
    if row.count() == 0:
        return "not on the page"
    box = row.first.bounding_box()
    if box is None:
        return "not drawn"
    return f"{box['height']:.1f} px"


def _look_readings(page: Any) -> list[tuple[str, str]]:
    """The facts of every tool state (m5 §38.4, §40.4): ``page width``, ``rail``, ``rail time``, ``tab title`` and ``header row``, each ``?`` when its reading fails."""
    readings: list[tuple[str, str]] = []
    for label, read in (
        ("page width", _page_width),
        ("rail", _rail_words),
        ("rail time", _rail_time),
        ("tab title", _tab_title),
        ("header row", _header_row),
    ):
        try:
            readings.append((label, read(page)))
        except Exception as exc:
            readings.append((label, f"? ({_first_line(str(exc))})"))
    return readings


def _tool_image(page: Any) -> dict[str, Any]:
    found = page.evaluate(_TOOL_IMAGE_JS, [IMAGE_FIGURE_NAME])
    return found if isinstance(found, dict) else {}


def _tool_timeout_ms() -> float:
    return TOOL_SCAN_TIMEOUT_S * 1000.0


def _dry_timeout_ms() -> float:
    """The bound of a wait of the dry-run states: the stage does not move, so nothing there takes the scan states' minutes."""
    return TOOL_DRY_TIMEOUT_S * 1000.0


def _tool_button(page: Any, name: str) -> Any:
    return page.get_by_role("button", name=name, exact=True)


def _tool_tap_wells(page: Any, wells: Sequence[str] = TOOL_WELLS) -> None:
    """Tap ``wells`` (``TOOL_WELLS``) on the large map, each at its page point read through BokehJS, and wait for the wells line to name it.

    The taps are a settle apart and each point is read again before its tap: two taps in
    quick succession are a double-tap to Bokeh, which frames the well (``PlateMap``), and the
    next point would then be read on a map that zoomed (measured, the first run of D22).
    """
    for well in wells:
        page.wait_for_timeout(SETTLE_MS)
        points = page.evaluate(_TOOL_WELLS_JS, [TOOL_BIG_MAP_NAME, [well]])
        point = points.get(well) if isinstance(points, dict) else None
        if not isinstance(point, list) or len(point) != 2:
            raise ChainFailedError(
                f"well {well} was not found on the tool's map through BokehJS"
            )
        px, py = _number(point[0]), _number(point[1])
        if px is None or py is None:
            raise ChainFailedError(f"well {well} has no page point on the tool's map")
        page.mouse.click(px, py)
        page.locator("pre").filter(
            has_text=re.compile(rf"Wells chosen:.*\b{well}\b")
        ).first.wait_for()


def _wait_new_frame(page: Any, title: str, timeout_ms: float | None = None) -> str:
    """Wait for a frame whose title is not ``title``, within ``timeout_ms`` (the scan states' bound by default); return the new title."""
    page.wait_for_function(
        _IMAGE_TITLE_NOT_JS,
        arg=[IMAGE_FIGURE_NAME, title],
        timeout=_tool_timeout_ms() if timeout_ms is None else timeout_ms,
    )
    found = _tool_image(page).get("title")
    return found if isinstance(found, str) else "?"


def _in_view(page: Any, locator: Any) -> str:
    """``yes`` when the control is wholly inside the viewport, ``NO`` when not, ``not on the page`` or ``?``."""
    viewport = page.viewport_size
    try:
        if locator.count() == 0:
            return "not on the page"
        box = _as_box(locator.first.bounding_box())
    except Exception:
        return "?"
    if box is None or not isinstance(viewport, dict):
        return "?"
    inside = (
        box["x"] >= 0
        and box["y"] >= 0
        and box["x"] + box["width"] <= viewport["width"]
        and box["y"] + box["height"] <= viewport["height"]
    )
    return f"{'yes' if inside else 'NO'} ({_box_text(box)})"


def _act_tool_focus_enlarged(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """The tool walked by its own controls to the focus at the map objective, Live, *Enlarge* and a wheel zoom (m5 §30.8 D22).

    *Connect the stand*, ``96-well`` in the list, B2 and B3 tapped on the large map, *The plate
    is on: go on*, *Live*, a frame, *Enlarge*, the wheel over the frame's middle. Each wait is
    for what the server draws (FM-162), bounded by ``TOOL_SCAN_TIMEOUT_S`` where the stand
    moves. Returns the facts read before the photograph: the canvas's box and the screen
    pixels per camera pixel; ``_after_tool_focus_enlarged`` reads the rest.
    """
    _tool_button(page, TOOL_CONNECT).click()
    _tool_button(page, TOOL_PLATE_ON).wait_for(timeout=_tool_timeout_ms())
    page.get_by_label(TOOL_PLATE_LABEL, exact=True).select_option(
        label=stand.sample.plate
    )
    page.wait_for_timeout(SETTLE_MS)
    _tool_tap_wells(page)
    _tool_button(page, TOOL_PLATE_ON).click()
    _tool_button(page, TOOL_FOCUSED).wait_for(timeout=_tool_timeout_ms())
    _tool_button(page, "Live").click()
    _wait_new_frame(page, TOOL_NO_FRAME_YET)
    _tool_button(page, ENLARGE_LABEL).click()
    page.locator("button.bk-active").filter(has_text=REDUCE_LABEL).wait_for()
    page.wait_for_timeout(SETTLE_MS)
    found = _tool_image(page)
    left, top = _number(found.get("left")), _number(found.get("top"))
    width, height = _number(found.get("width")), _number(found.get("height"))
    if left is None or top is None or width is None or height is None:
        raise ChainFailedError("the tool's image was not found through BokehJS")
    page.mouse.move(left + width / 2.0, top + height / 2.0)
    page.mouse.wheel(0, TOOL_WHEEL_DELTA)
    page.wait_for_timeout(SETTLE_MS)
    zoomed = _tool_image(page)
    canvas = {"x": left, "y": top, "width": width, "height": height}
    stand.tool_image = zoomed
    return [
        ("canvas enlarged", _box_text(canvas)),
        ("screen px per camera px after the wheel", _ppc_text(zoomed)),
    ]


def _after_tool_focus_enlarged(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """After the photograph: the Z row and the lock in view, two new frames and whether the wheel's zoom was kept; then *Reduce*, the lock, *In focus: go on* and the wait for B3's plane question, which is **not** answered here (``tool-ask-plane`` photographs it first, m5 §30.15 D108)."""
    z_row = _in_view(page, _tool_button(page, TOOL_Z_UP_1))
    lock = _in_view(page, _tool_button(page, TOOL_LOCK))
    before = stand.tool_image or {}
    title = before.get("title")
    title = _wait_new_frame(page, title if isinstance(title, str) else "")
    _wait_new_frame(page, title)
    after = _tool_image(page)
    kept = _same_ranges(
        _ranges(before) if before else None, _ranges(after) if after else None
    )
    _tool_button(page, REDUCE_LABEL).click()
    page.locator("button.bk-active").filter(has_text=REDUCE_LABEL).wait_for(
        state="detached"
    )
    # On a stand whose first lock does not come, ``tool-lock-refused`` presses the first one.
    if not stand.first_lock_refused:
        _lock_and_go_on(page, stand)
    return [
        ("Z +1 in the window", z_row),
        ("Lock the autofocus in the window", lock),
        ("screen px per camera px after two new frames", _ppc_text(after)),
        ("wheel zoom kept across two new frames", kept),
    ]


def _lock_and_go_on(page: Any, stand: Stand, *, press_again: bool = True) -> None:
    """*Lock the autofocus*, the wait for the lock, *In focus: go on* and the wait for B3's plane question, which is **not** answered here (``tool-ask-plane`` photographs it first)."""
    _tool_button(page, TOOL_LOCK).click()
    # Live runs here, so the lock is handed to the live worker and the button is not disabled
    # meanwhile: a press of *go on* before the worker took the engage ends Live and drops it
    # (#1045's review), and the recipe then refuses the answer. Wait for the lock.
    _wait_for_the_lock(page, stand, press_again=press_again)
    _tool_button(page, TOOL_FOCUSED).click(timeout=_tool_timeout_ms())
    _wait_for_the_plane(page)


def _wait_for_the_warning(page: Any, begins: str) -> str:
    """The warning line that begins ``begins``, once the page says it; a poll of the page's own texts, bounded by ``TOOL_SCAN_TIMEOUT_S``, never a fixed delay (FM-162)."""
    deadline = time.monotonic() + TOOL_SCAN_TIMEOUT_S
    while True:
        for text in _panes(page)[1:]:
            if text.startswith(begins):
                return text
        if time.monotonic() >= deadline:
            raise ChainFailedError(
                f"no warning line beginning {begins!r} within {TOOL_SCAN_TIMEOUT_S} s "
                "(the panes: " + _ended_words(_panes(page)) + ")"
            )
        page.wait_for_timeout(TOOL_DRY_POLL_MS)


def _act_tool_lock_refused(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """*Lock the autofocus* refused at the focus question, and the row under the frame read at both heights (#1169).

    The rough stand's first lock does not come (``FIRST_LOCK_REFUSED_STANDS``): the walk waits
    for the warning line the tool says of it, and reads whether *Live*, *Z +1* and *Lock the
    autofocus* are wholly inside the window at the run's height and at the stand's 620 px,
    which is photographed. The page's strip says the refused STOP, three lines at 1280 px, so
    the warning line is the height the row had to give. Live goes, as ``tool-focus-enlarged``
    left it.
    """
    _tool_button(page, TOOL_LOCK).click()
    readings = [("warning line", _wait_for_the_warning(page, TOOL_LOCK_REFUSED_LINE))]
    width = stand.viewport[0]
    for height in (stand.viewport[1], SHORT_VIEWPORT_HEIGHT_PX):
        page.set_viewport_size({"width": width, "height": height})
        page.wait_for_timeout(TOOL_SHORT_SETTLE_MS)
        for label in ("Live", TOOL_Z_UP_1, TOOL_LOCK):
            readings.append(
                (
                    f"{label} in the window at {width} x {height}",
                    _in_view(page, _tool_button(page, label)),
                )
            )
    return readings


def _after_tool_lock_refused(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """The viewport back, then the second press of *Lock the autofocus*, which takes, and *In focus: go on* (as ``tool-focus-enlarged`` does on a stand whose first lock comes)."""
    _after_short(page, stand)
    _lock_and_go_on(page, stand, press_again=False)
    return []


def _wait_for_the_lock(page: Any, stand: Stand, *, press_again: bool = True) -> None:
    """Wait until the press of *Lock the autofocus* was run: the strip reads ``autofocus locked`` (``describe_autofocus``).

    A stand whose autofocus holds focus one shot at a time (``ONE_SHOT_STANDS``) never reads
    locked: its press is refused at once, before the next press reaches the server (measured on
    ``demo-zeiss``, 2026-12-17: the strip read ``autofocus off`` for the whole bound). The walk
    goes on there, and the recipe ends at the focus map as before (``tool-going-scan`` says it in
    the ended screen's words). A poll of the page's own texts, bounded by
    ``TOOL_SCAN_TIMEOUT_S``, never a fixed delay (FM-162).

    On a stand in ``FIRST_LOCK_REFUSED_STANDS`` the first press does not lock (m1 §8 D12, #1070):
    the layer waits ``lock_timeout_s``, switches the autofocus off and the tool says so on its
    warning line (#1134). That line is the refusal: the walk presses *Lock the autofocus* once
    more, as the operator does, and never a third time. ``press_again=False`` when the first
    press is already made and said (``tool-lock-refused``): the line left of it is not a new
    refusal.
    """
    if not stand.holds_a_lock:
        return
    deadline = time.monotonic() + TOOL_SCAN_TIMEOUT_S
    pressed_again = not (press_again and stand.first_lock_refused)
    while True:
        panes = _panes(page)
        strip = panes[0] if panes else ""
        if TOOL_LOCKED in strip:
            return
        if _is_visible(page, TOOL_TRY_AGAIN):
            return
        if time.monotonic() >= deadline:
            raise ChainFailedError(
                f"the strip did not read {TOOL_LOCKED!r} within {TOOL_SCAN_TIMEOUT_S} s "
                f"after {TOOL_LOCK} (the strip: {strip!r})"
            )
        if not pressed_again and any(
            text.startswith(TOOL_LOCK_REFUSED_LINE) for text in panes[1:]
        ):
            _tool_button(page, TOOL_LOCK).click(timeout=_tool_timeout_ms())
            pressed_again = True
        page.wait_for_timeout(TOOL_DRY_POLL_MS)


def _wait_for_the_plane(page: Any) -> bool:
    """Wait for well-planes' question in the second well, drawn as the card's headline; ``False`` when the recipe ended first (#926, m5 §30.15 D108).

    The press before registered the plate and measured B3's plane at B2's offset, which takes as
    long as the walls; the recipe then asks the operator to confirm it, on the focus screen. A
    recipe that ended before (``demo-zeiss``: the focus map's lock is refused) draws *Try again*:
    nothing is pressed and ``False`` is returned, for the caller to say why. A poll of the page's
    own texts, bounded by ``TOOL_SCAN_TIMEOUT_S``, never a fixed delay (FM-162).
    """
    deadline = time.monotonic() + TOOL_SCAN_TIMEOUT_S
    while not any(t.startswith(TOOL_PLANE_ASKED) for t in _panes(page)):
        if _is_visible(page, TOOL_TRY_AGAIN):
            return False
        if time.monotonic() >= deadline:
            raise ChainFailedError(
                f"the question of B3's plane did not appear within {TOOL_SCAN_TIMEOUT_S} s "
                "(the panes: " + _ended_words(_panes(page)) + ")"
            )
        page.wait_for_timeout(TOOL_DRY_POLL_MS)
    return True


def _confirm_the_plane(page: Any) -> None:
    """Wait for well-planes' question in the second well and confirm it with *In focus: go on*: the map's scan follows (#926); nothing is pressed when the recipe ended first (the walk then says why where it waits next)."""
    if _wait_for_the_plane(page):
        _tool_button(page, TOOL_FOCUSED).click(timeout=_tool_timeout_ms())


def _card_lines(page: Any) -> list[str]:
    """The request card or the working panel as the page draws it now, line by line: the panes inside the state panel that is shown (m5 §30.15 D99, D103)."""
    panel = page.locator(f".{TOOL_STATE_PANEL_CLASS}:visible")
    if panel.count() == 0:
        return []
    return [
        text.strip()
        for text in panel.first.locator("pre").all_inner_texts()
        if text.strip()
    ]


def _chip_words(page: Any) -> str:
    """What the header's state chip says now: its text, or ``not on the page``.

    The words are in the ``pre`` inside the pane's shadow root: ``inner_text`` of the pane's
    host element reads nothing of it (the first ``/ui-check`` of #1042 printed ``chip:`` empty).
    """
    chip = page.locator(f".{TOOL_MODE_CHIP_CLASS}")
    if chip.count() == 0:
        return "not on the page"
    return " ".join(
        text.strip()
        for text in chip.first.locator("pre").all_inner_texts()
        if text.strip()
    )


def _act_tool_ask_plane(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """B3's plane question at 1280 x 620, before it is confirmed: the card, both buttons and the two maps, read as the stand's window draws them (m5 §30.15 D108, #1042).

    ``_after_tool_focus_enlarged`` waited for the question and answered nothing. The viewport
    shrinks to the stand's height and the card must lie in it with its two buttons and the maps
    (D107); *Focus B2 again* is drawn because it is another well's question (§30.13.8 D89). A
    recipe that ended before (``demo-zeiss``: the focus map's lock is refused) draws *Try again*:
    the state is not reached and says so with the ended screen's words. A failure after the
    question was seen confirms it all the same, so that the next state finds the scan going.
    """
    if not _wait_for_the_plane(page):
        raise ChainFailedError(
            "the tool's recipe ended on its ended screen before B3's plane question: "
            + _ended_words(_panes(page))
        )
    try:
        _short_page(page)
        page.wait_for_timeout(TOOL_SHORT_SETTLE_MS)
        _mouse_away(page)
        return [
            ("chip", _chip_words(page)),
            ("card", " | ".join(_card_lines(page))),
            (TOOL_FOCUSED, _tool_button_state(page, TOOL_FOCUSED)),
            (TOOL_FOCUS_AGAIN, _tool_button_state(page, TOOL_FOCUS_AGAIN)),
        ]
    except BaseException:
        with contextlib.suppress(Exception):
            _after_short(page, stand)
            _tool_button(page, TOOL_FOCUSED).click(timeout=_tool_timeout_ms())
        raise


def _after_tool_ask_plane(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """The viewport back, then *In focus: go on*: B3's plane is confirmed and the map's scan follows (``tool-going-scan``)."""
    _after_short(page, stand)
    _tool_button(page, TOOL_FOCUSED).click(timeout=_tool_timeout_ms())
    return []


def _act_tool_going_scan(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """Wait, on the going screen, until the working panel's words read ``n of 72: ...`` with ``n`` at least ``TOOL_MIN_FIELDS`` and the image's title begins with ``scan`` (D22, m5 §30.15 D103).

    A poll of the page's own texts, bounded by ``TOOL_SCAN_TIMEOUT_S`` (the map step took 64 s
    at the demo's speed, the walls included), never a fixed delay (FM-162).
    """
    deadline = time.monotonic() + TOOL_SCAN_TIMEOUT_S
    note = ""
    title = ""
    while True:
        texts = [t.strip() for t in page.locator("pre").all_inner_texts()]
        note = next((t for t in texts if TOOL_SCAN_NOTE.search(t)), "")
        found = TOOL_SCAN_NOTE.search(note)
        title_found = _tool_image(page).get("title")
        title = title_found if isinstance(title_found, str) else ""
        if (
            found is not None
            and int(found.group(1)) >= TOOL_MIN_FIELDS
            and title.startswith("scan")
        ):
            break
        if _is_visible(page, TOOL_TRY_AGAIN):
            # The recipe ended before the scan went (``demo-zeiss``: the focus map's lock is
            # refused): its ended screen says why, and nothing more will be drawn.
            raise ChainFailedError(
                "the tool's recipe ended on its ended screen while the page waited for the "
                "map's scan: " + _ended_words(_panes(page))
            )
        if time.monotonic() >= deadline:
            raise ChainFailedError(
                f"the map's scan did not reach {TOOL_MIN_FIELDS} fields with a frame "
                f"drawn within {TOOL_SCAN_TIMEOUT_S} s (note {note!r}, image {title!r})"
            )
        page.wait_for_timeout(500)
    # The note and the zoom's reframing come from the same tick of the server (the zoom is on the
    # well the stage crossed on its way until the scan's first field, #911), and the browser
    # applies a reframing after it has drawn the note: the ranges are read once it has settled
    # (a short rest: the scan goes on, and the photograph must still be of it).
    page.wait_for_timeout(TOOL_SHORT_SETTLE_MS)
    zoom = page.evaluate(_MAP_PROBE_JS, [TOOL_WELL_MAP_NAME, IMAGE_FIGURE_NAME, 0, 0])
    ranges = _ranges(zoom) if isinstance(zoom, dict) else None
    return [
        ("note", " | ".join(note.splitlines())),
        ("image title", title),
        ("zoom map ranges", _ranges_text(ranges)),
    ]


def _after_tool_going_scan(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """The going screen's parts at 1280 x 620, read while the scan still goes, the viewport back, then the tool's STOP (#911).

    The map's scan lasts about seven seconds on the demo and two photographs of it cannot be
    taken in that time, so the screen at the stand's height is **read**, not photographed: the
    same parts as ``tool-going-scan``'s, each wholly in the window or not, and the note the page
    drew at that moment (a scan that had ended says so: the readings are then of the next
    screen, which holds the same parts). The STOP (the header's, the first of that name) is
    pressed in any case, so that the server is stopped on a halted stand.
    """
    readings: list[tuple[str, str]] = [
        ("Whole plate buttons", _whole_plate_drawn(page))
    ]
    try:
        _short_page(page)
        page.wait_for_timeout(TOOL_SHORT_SETTLE_MS)
        note = next((t for t in _panes(page) if TOOL_SCAN_NOTE.search(t)), "")
        readings.append(
            (
                "at 1280 x 620 the note",
                " | ".join(note.splitlines()) if note else "none (the scan had ended)",
            )
        )
        readings += [
            ("at 1280 x 620", line)
            for line in _part_lines(page, _tool_parts(page, "tool-going-scan"))
        ]
    finally:
        # The STOP is pressed whatever the reading did: a scan left going would end the run
        # with the server killed, which the summary reports as an unclean stop.
        try:
            _after_short(page, stand)
        finally:
            page.get_by_role("button", name="STOP").first.click()
            page.wait_for_timeout(SETTLE_MS)
    return readings


def _right_view(page: Any) -> str:
    """What the *Frames* / *Well* radio has chosen now: its active button's text, or ``""`` when the page draws none or the browser refuses the read."""
    active = page.locator(f".{TOOL_RIGHT_VIEW_CLASS} button.bk-active")
    try:
        if active.count() == 0:
            return ""
        return str(active.first.inner_text()).strip()
    except Exception:
        return ""


def _well_options(page: Any) -> str:
    """The well select's options as the page draws them, joined by ``, ``; ``none`` when it draws none, ``?`` when the browser refuses the read."""
    try:
        options = page.locator(f".{TOOL_MOSAIC_WELL_CLASS} option").all_inner_texts()
    except Exception:
        return "?"
    names = [text.strip() for text in options if text.strip()]
    return ", ".join(names) if names else "none"


def _act_tool_well_mosaic(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """*Resume* and *Try again* on the ended screen the first STOP left, then a poll until *In focus: go on* is drawn and the radio reads ``Well`` (m5 §30.11 D49, §30.14 D77, #927).

    The map's scan that ``tool-going-scan`` stopped is continued from its checkpoint and ends
    ``done``: the page then switches its right half to the well once, and the recipe turns to the
    scan objective and asks its focus (version 9's ``focus-scan``, #988): the well is on the
    right half beside the focus screen, as it was before version 7. The wait is a poll of what
    the page draws, bounded by ``TOOL_SCAN_TIMEOUT_S`` (never a fixed delay, FM-162); the ended
    screen again is a failure said with its words. ``tool-choice`` presses the button.
    Returns what the right half says before the photograph: the radio, the well select's options,
    the image's title, the width of the picture sent and whether the figure's ranges hold the
    whole picture (the zoom of ``tool-focus-enlarged`` is still on the figure: it must not stay).
    """
    _tool_button(page, TOOL_RESUME).click()
    _tool_button(page, TOOL_RESUME).wait_for(state="hidden", timeout=_tool_timeout_ms())
    _tool_button(page, TOOL_TRY_AGAIN).click()
    _tool_button(page, TOOL_TRY_AGAIN).wait_for(
        state="hidden", timeout=_tool_timeout_ms()
    )
    deadline = time.monotonic() + TOOL_SCAN_TIMEOUT_S
    while True:
        view = _right_view(page)
        if _is_visible(page, TOOL_FOCUSED) and view == TOOL_WELL_VIEW:
            break
        if _is_visible(page, TOOL_TRY_AGAIN):
            raise ChainFailedError(
                "the tool's recipe ended on its ended screen while the page waited for the "
                "resumed map scan's well: " + _ended_words(_panes(page))
            )
        if time.monotonic() >= deadline:
            raise ChainFailedError(
                f"the well did not appear on the right half within {TOOL_SCAN_TIMEOUT_S} s "
                f"(the radio reads {view!r}, {TOOL_FOCUSED!r} is "
                f"{'drawn' if _is_visible(page, TOOL_FOCUSED) else 'not drawn'})"
            )
        page.wait_for_timeout(500)
    # The picture is drawn by the same tick that switched the radio, and the browser applies it
    # after: the readings are taken once it has settled.
    page.wait_for_timeout(TOOL_SHORT_SETTLE_MS)
    found = _tool_image(page)
    title = found.get("title")
    sent = _number(found.get("sent_width"))
    return [
        ("right view", view),
        ("well select", _well_options(page)),
        ("image title", title if isinstance(title, str) else "?"),
        ("picture sent", "?" if sent is None else f"{sent:.0f} px wide"),
        ("picture in view", picture_in_view(found)),
    ]


def _after_tool_well_mosaic(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """A click on the well's picture until one opens a field's frame whole, then *Back to the well* (m5 §30.11 D49).

    The clicks are ``TOOL_TAP_OFFSETS`` from the image's middle, a settle apart (two quick
    clicks are a double tap to Bokeh), and each answer is the image's title: a field's frame
    whole (``TOOL_FIELD_TITLE_PART``) or ``TOOL_NO_FIELD_PART``. A click that opened nothing is
    said, and *Back to the well* is pressed only when a frame is open. No STOP: the recipe goes
    on to the choice of the fields, which ``tool-choice`` photographs after it answered the
    question at the scan objective, and the drive presses the STOP once the last state of the
    server has been read (``_stop_the_tool``).
    """
    readings: list[tuple[str, str]] = []
    found = _tool_image(page)
    left, top = _number(found.get("left")), _number(found.get("top"))
    width, height = _number(found.get("width")), _number(found.get("height"))
    if left is None or top is None or width is None or height is None:
        raise ChainFailedError("the tool's image was not found through BokehJS")
    opened = ""
    last = ""
    clicks = 0
    for dx, dy in TOOL_TAP_OFFSETS:
        page.mouse.click(left + width * (0.5 + dx), top + height * (0.5 + dy))
        clicks += 1
        page.wait_for_timeout(SETTLE_MS)
        title = _tool_image(page).get("title")
        last = title if isinstance(title, str) else "?"
        if TOOL_FIELD_TITLE_PART in last:
            opened = last
            break
    if opened:
        readings.append((f"click {clicks} opened", opened))
        page.wait_for_timeout(TOOL_SHORT_SETTLE_MS)
        readings.append(
            ("the field's frame in view", picture_in_view(_tool_image(page)))
        )
        _tool_button(page, TOOL_MOSAIC_BACK).click()
        back = _wait_new_frame(page, opened, _tool_timeout_ms())
        readings.append((f"after {TOOL_MOSAIC_BACK}", back))
        page.wait_for_timeout(TOOL_SHORT_SETTLE_MS)
        readings.append(
            (
                f"the well in view after {TOOL_MOSAIC_BACK}",
                picture_in_view(_tool_image(page)),
            )
        )
    else:
        readings.append(
            (f"no field opened by {clicks} clicks", f"the last title was {last!r}")
        )
    return readings


def _wait_for_the_marks(page: Any) -> None:
    """Wait until the marks screen draws its button, with ``TOOL_MARKED``'s label or not: the map's scan has ended and the recipe asks the marks question (timelapse D30).

    The press that follows a mark is what ``TOOL_MARKED`` labels; before one the same button is
    disabled with the screen's own label, so the poll reads the right half's well select instead:
    it is drawn once the scan's mosaics exist. The ended screen (*Try again*) is a failure said
    with its words. Bounded by ``TOOL_SCAN_TIMEOUT_S``, never a fixed delay (FM-162).
    """
    deadline = time.monotonic() + TOOL_SCAN_TIMEOUT_S
    while True:
        if _is_visible(page, TOOL_TRY_AGAIN):
            raise ChainFailedError(
                "the tool's recipe ended on its ended screen while the page waited for the "
                "marks question: " + _ended_words(_panes(page))
            )
        if _well_options(page) not in ("none", "?") and any(
            t.startswith(TOOL_MARKS_ASKED) for t in _panes(page)
        ):
            return
        if time.monotonic() >= deadline:
            raise ChainFailedError(
                f"the marks question did not appear within {TOOL_SCAN_TIMEOUT_S} s "
                "(the panes: " + _ended_words(_panes(page)) + ")"
            )
        page.wait_for_timeout(500)


def _mark_a_well(
    page: Any, well: str, taps: dict[str, tuple[float, float]] | None = None
) -> str:
    """Show ``well``'s mosaic and click it until a mark is placed: the status line then reads ``<well>_1 marked at ...`` (timelapse D26, D27, §4.6 D69); the line.

    The clicks are ``TOOL_TAP_OFFSETS`` from the picture's middle, a settle apart (two quick
    clicks are a double tap to Bokeh): a field is not under every point (the map's coverage).
    The offset that placed the mark is kept in ``taps[well]`` when ``taps`` is given: the state
    that drives to the mark clicks the same point again (timelapse §4.3 D44).
    """
    page.locator(f".{TOOL_MOSAIC_WELL_CLASS} select").select_option(label=well)
    page.wait_for_timeout(TOOL_SHORT_SETTLE_MS)
    found = _tool_image(page)
    left, top = _number(found.get("left")), _number(found.get("top"))
    width, height = _number(found.get("width")), _number(found.get("height"))
    if left is None or top is None or width is None or height is None:
        raise ChainFailedError("the tool's image was not found through BokehJS")
    wanted = re.compile(rf"^{re.escape(well)}_\d+ marked at")
    for dx, dy in TOOL_TAP_OFFSETS:
        page.mouse.click(left + width * (0.5 + dx), top + height * (0.5 + dy))
        page.wait_for_timeout(SETTLE_MS)
        line = next((t for t in _panes(page) if wanted.search(t)), None)
        if line is not None:
            if taps is not None:
                taps[well] = (dx, dy)
            return line
    raise ChainFailedError(f"no click on {well}'s mosaic placed a mark")


def _the_sheet(page: Any) -> Any:
    """The sheet's cards, as the browser draws them (timelapse §4.4 D53): a locator."""
    return page.locator(f".{TOOL_SHEET_CLASS} .{TOOL_CARD_CLASS}")


def _cards_of(page: Any, well: str) -> Any:
    """The sheet's cards of ``well``, found by the words of their checkbox (``<name>: image it``): a locator.

    Measured on Panel 1.12 (probe, #1068): a checkbox's label is no ``<label>`` Playwright
    finds (``get_by_label`` and ``get_by_role`` with a name matched none), and a card's
    ``inner_text`` is empty because the widget is drawn in a shadow root; the text engine
    (``has_text``) reads through it. The box itself is the card's ``input``.
    """
    return _the_sheet(page).filter(
        has_text=re.compile(rf"{re.escape(well)}_\d+:{TOOL_CARD_TICK}")
    )


def _wait_for_the_proposals(page: Any) -> int:
    """Poll until the sheet holds a card of each well, and the number of cards (timelapse §4.4 D47, D53).

    The proposals are written when the run of ``well-objects`` ends and the marks question is
    asked after it, so the sheet is drawn at the first tick that finds them. Bounded by
    ``TOOL_SCAN_TIMEOUT_S``, never a fixed delay (FM-162).
    """
    deadline = time.monotonic() + TOOL_SCAN_TIMEOUT_S
    while True:
        counts = {well: _cards_of(page, well).count() for well in TOOL_WELLS}
        if all(counts.values()):
            return sum(counts.values())
        if time.monotonic() >= deadline:
            raise ChainFailedError(
                f"the sheet held no card of {' and '.join(TOOL_WELLS)} within "
                f"{TOOL_SCAN_TIMEOUT_S} s: the proposals were not found or not drawn "
                f"({counts}; the panes: " + _ended_words(_panes(page)) + ")"
            )
        page.wait_for_timeout(500)


def _ticked_line(page: Any) -> str:
    """The line over the sheet (``TOOL_TICKED_LINE``), or ``none``."""
    return next((t for t in _panes(page) if TOOL_TICKED_LINE.search(t)), "none")


def _show_the_plate(page: Any, stand: Stand) -> None:
    """Answer ``find-plate``, where the recipe asks it, with the page's own arrows, as an operator does (timelapse §4.5 D62, m1 §8 D24).

    Only on a stand in ``FINDS_PLATE_STANDS``: the others skip the step. The arrows are waited
    for, the longest step chosen, then each of ``TOOL_ARROW_JOGS`` pressed with
    ``TOOL_ARROW_REST_MS`` after it, and the question answered.
    """
    if not stand.finds_plate:
        return
    _tool_button(page, TOOL_ARROW_JOGS[-1][0]).wait_for(timeout=_tool_timeout_ms())
    page.locator(f".{TOOL_ARROW_STEP_CLASS} select").select_option(
        label=TOOL_ARROW_STEP
    )
    page.wait_for_timeout(SETTLE_MS)
    for name, presses in TOOL_ARROW_JOGS:
        for _ in range(presses):
            _tool_button(page, name).click(timeout=_tool_timeout_ms())
            page.wait_for_timeout(TOOL_ARROW_REST_MS)
    _tool_button(page, TOOL_PLATE_SHOWN).click(timeout=_tool_timeout_ms())


def _open_the_lapse(page: Any) -> None:
    """The time-lapse recipe chosen, *Connect the stand*, and the wait for the plate's question; nothing when the page is there already (``tool-lapse-plate`` went before)."""
    if _is_visible(page, TOOL_PLATE_ON):
        return
    _choose_the_recipe(page, TOOL_RECIPE_LAPSE)
    _tool_button(page, TOOL_CONNECT).click()
    _tool_button(page, TOOL_PLATE_ON).wait_for(timeout=_tool_timeout_ms())


def _act_tool_lapse_plate(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """The plate's question at 1280 x 620 while the frame of Z is in doubt: the card asks for the turn first (timelapse §4.9 D83, #1233).

    On a stand of ``Z_IN_DOUBT_STANDS`` only. The card is two steps taller than ``tool-wells``',
    and its button must lie in the stand's window all the same. The wait is for the card's
    headline (FM-162): the page reads the frame once the stand is open.
    """
    _open_the_lapse(page)
    _short_page(page)
    _wait_dry(
        page,
        f"the card that asks for the turn ({TOOL_TURN_FIRST!r})",
        lambda panes: any(t.startswith(TOOL_TURN_FIRST) for t in panes),
    )
    page.wait_for_timeout(TOOL_SHORT_SETTLE_MS)
    _mouse_away(page)
    return [("card", " | ".join(_card_lines(page)))]


def _after_tool_lapse_plate(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """Where the button lies in the short window, then the run's viewport again; the next state answers the question."""
    button = _tool_button(page, TOOL_PLATE_ON)
    readings = [
        (TOOL_PLATE_ON, _tool_button_state(page, TOOL_PLATE_ON)),
        (f"{TOOL_PLATE_ON} in the window", _in_view(page, button)),
    ]
    _after_short(page, stand)
    return readings


def _act_tool_lapse_focus(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """The time-lapse recipe chosen, then walked by its own controls to its focus question, photographed as it opens (timelapse D36, #861, §4.6 D72, #1144).

    *Connect the stand* after the choice, the plate, B2 and B3 tapped, *The plate is on: go on*.
    On a stand in ``FINDS_PLATE_STANDS`` the recipe asks for one well first, which the walk
    brings with the arrows (``_show_the_plate``). Each wait is for what the server draws
    (FM-162), bounded by ``TOOL_SCAN_TIMEOUT_S`` where the stand moves. Returns the card and
    the button the question has.
    """
    _open_the_lapse(page)
    page.get_by_label(TOOL_PLATE_LABEL, exact=True).select_option(
        label=stand.sample.plate
    )
    page.wait_for_timeout(SETTLE_MS)
    _tool_tap_wells(page)
    _tool_button(page, TOOL_PLATE_ON).click()
    _show_the_plate(page, stand)
    _tool_button(page, TOOL_FOCUSED).wait_for(timeout=_tool_timeout_ms())
    return [
        ("card", " | ".join(_card_lines(page))),
        (TOOL_FOCUSED, _tool_button_state(page, TOOL_FOCUSED)),
    ]


def _after_tool_lapse_focus(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """The focus question's button after the photograph; the next state answers it."""
    return [(TOOL_FOCUSED, _tool_button_state(page, TOOL_FOCUSED))]


def _marks_asked(page: Any) -> bool:
    """Whether the page draws the marks question and the well select of its mosaics now."""
    return _well_options(page) not in ("none", "?") and any(
        t.startswith(TOOL_MARKS_ASKED) for t in _panes(page)
    )


def _wait_for_the_scan(page: Any) -> list[tuple[str, str]]:
    """Poll the going screen until a progress line and a ``scan`` frame are drawn; the note and the image's title (timelapse §4.6 D72).

    The scan is short on the demo (14 s on ``demo-zeiss``): when the marks question is up first,
    that is said (``TOOL_SCAN_ENDED_FIRST``) and the state is not a failure, its photograph
    then being the marks screen's. Bounded by ``TOOL_SCAN_TIMEOUT_S``, never a fixed delay
    (FM-162).
    """
    deadline = time.monotonic() + TOOL_SCAN_TIMEOUT_S
    note = ""
    title = ""
    while True:
        if _marks_asked(page):
            return [("note", TOOL_SCAN_ENDED_FIRST)]
        if _is_visible(page, TOOL_TRY_AGAIN):
            raise ChainFailedError(
                "the tool's recipe ended on its ended screen while the page waited for the "
                "wells' scan: " + _ended_words(_panes(page))
            )
        note = next((t for t in _panes(page) if TOOL_SCAN_NOTE.search(t)), "")
        found = _tool_image(page).get("title")
        title = found if isinstance(found, str) else ""
        if note and title.startswith("scan"):
            return [("note", " | ".join(note.splitlines())), ("image title", title)]
        if time.monotonic() >= deadline:
            raise ChainFailedError(
                f"the wells' scan was not seen going within {TOOL_SCAN_TIMEOUT_S} s "
                f"(note {note!r}, image {title!r})"
            )
        page.wait_for_timeout(250)


def _act_tool_lapse_going(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """The focus question answered, and the wells' scan photographed while it goes (timelapse §4.6 D72, #1144).

    Where the autofocus holds focus, the lock and *In focus: go on*, B3's plane confirmed; on a
    stand in ``ONE_SHOT_STANDS`` (timelapse §4.3 D44, #1067) the focus is the operator's, by
    eye, so the walk presses no *Lock the autofocus* and confirms no plane, only *In focus: go
    on* once, and the two wells' scan follows.
    """
    if stand.holds_a_lock:
        _tool_button(page, TOOL_LOCK).click()
        # No Live here, so the lock is an activity of its own; the button is disabled only once
        # the server drew the press, and a click in between is refused (`<activity> is running`):
        # wait.
        _wait_for_the_lock(page, stand)
        _tool_button(page, TOOL_FOCUSED).click(timeout=_tool_timeout_ms())
        _confirm_the_plane(page)
    else:
        # The focus by eye is the answer: nothing is locked and no second plane is measured,
        # and the press runs the registration and the wells' scan.
        _tool_button(page, TOOL_FOCUSED).click(timeout=_tool_timeout_ms())
    return _wait_for_the_scan(page)


def _after_tool_lapse_going(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """The going screen's words again after the photograph: what the photograph held."""
    note = next((t for t in _panes(page) if TOOL_SCAN_NOTE.search(t)), "")
    return [("note after", " | ".join(note.splitlines()) if note else "none")]


def _warning_line(page: Any) -> str:
    """The tool's warning line, as the page draws it now, its lines joined by `` | ``, or ``""``."""
    line = page.locator(f".{TOOL_WARNING_CLASS}:visible pre")
    return " | ".join(text.strip() for text in line.all_inner_texts() if text.strip())


def _act_tool_halted(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """STOP pressed during the wells' scan, and the ended screen with its card (m5 §45 D3, D4, #1204).

    Goes on from ``tool-lapse-going``, at once: the scan lasts 13 s on ``demo-zeiss`` and 26 s
    for two wells on ``demo-sample-rough``, so the STOP lands in the first well. The card is
    read once the ended screen draws *Try again*, which is drawn with it, so nothing waits on a
    time; a scan that ended first is said (``TOOL_SCAN_ENDED_FIRST``) and the walk goes on from
    the marks, which is what ``tool-marks`` then finds. Bounded by ``TOOL_SCAN_TIMEOUT_S``
    (FM-162).
    """
    if _marks_asked(page):
        return [("halted card", TOOL_SCAN_ENDED_FIRST)]
    page.get_by_role("button", name="STOP").first.click()
    deadline = time.monotonic() + TOOL_SCAN_TIMEOUT_S
    while not _is_visible(page, TOOL_TRY_AGAIN):
        if _marks_asked(page):
            return [("halted card", TOOL_SCAN_ENDED_FIRST)]
        if time.monotonic() >= deadline:
            raise ChainFailedError(
                f"the ended screen did not come within {TOOL_SCAN_TIMEOUT_S} s of STOP "
                "(the panes: " + _ended_words(_panes(page)) + ")"
            )
        page.wait_for_timeout(250)
    lines = [" ".join(line.split()) for line in _card_lines(page)]
    return [("halted card", " | ".join(lines) if lines else "none")]


def _after_tool_halted(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """*Resume* and *Try again*: the chip, the scan's note and the warning line, which must read ``none`` (m5 §45 D3).

    The continued scan takes again the well it was in, so its count is not above the one before.
    Bounded by ``TOOL_SCAN_TIMEOUT_S`` (FM-162); a scan that ended first leaves the marks screen.
    """
    if not _is_visible(page, TOOL_TRY_AGAIN):
        return []
    _tool_button(page, TOOL_RESUME).click()
    _wait_hidden(page, TOOL_RESUME)
    _tool_button(page, TOOL_TRY_AGAIN).click()
    _wait_hidden(page, TOOL_TRY_AGAIN)
    scan = dict(_wait_for_the_scan(page))
    warning = _warning_line(page)
    return [
        ("after try again", f"{_chip_words(page)}; {scan.get('note', 'none')}"),
        ("warning line", warning or "none"),
    ]


def _wait_hidden(page: Any, name: str) -> None:
    """Wait until the tool draws no button named ``name``, so that the press that hides it was served (FM-162)."""
    _tool_button(page, name).wait_for(state="hidden", timeout=_tool_timeout_ms())


def _act_tool_marks(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """The marks screen once the wells' scan ended: on ``demo-zeiss`` the proposals as found, on ``demo-sample`` a mark in each of B2 and B3 (timelapse D36, #861, §4.4 D54, #1068).

    Goes on from ``tool-lapse-going``. The well select shows B2 and a click on its mosaic marks
    an object, then the same on B3. Returns the status lines read before the photograph.

    On a stand in ``ONE_SHOT_STANDS`` the wells hold embryos (``demo-zeiss``, §4.4 D50): the
    recipe proposes them, and the state is the screen as the operator first sees it, the
    objects circled on the mosaic and shown as the sheet, none of them ticked, so that the
    button waits (``tool-mark-visited`` ticks and visits). No click is made: a click on a
    circle would remove it.
    """
    _wait_for_the_marks(page)
    page.wait_for_timeout(TOOL_SHORT_SETTLE_MS)
    if not stand.holds_a_lock:
        cards = _wait_for_the_proposals(page)
        page.wait_for_timeout(TOOL_SHORT_SETTLE_MS)
        return [
            ("proposals (cards in the sheet)", str(cards)),
            ("line over the sheet", _ticked_line(page)),
        ]
    first = _mark_a_well(page, TOOL_WELLS[0], stand.mark_taps)
    second = _mark_a_well(page, TOOL_WELLS[1], stand.mark_taps)
    page.wait_for_timeout(TOOL_SHORT_SETTLE_MS)
    return [
        (f"marks of {TOOL_WELLS[0]}", first),
        (f"marks of {TOOL_WELLS[1]}", second),
    ]


def _after_tool_marks(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """The marks screen's button, what its right half says (the radio and the well select's options), the cards and the size of the mosaic's figure."""
    return [
        (TOOL_MARKED, _tool_button_state(page, TOOL_MARKED)),
        ("right view", _right_view(page)),
        ("well select", _well_options(page)),
        ("cards in the sheet", str(_the_sheet(page).count())),
        ("line over the sheet", _ticked_line(page)),
        ("image figure inner", _inner_text(_tool_image(page))),
    ]


def _reload_the_marks(page: Any) -> None:
    """Load the page again and wait for the marks screen and its sheet, so that the picture is drawn for the window the browser has now (timelapse §4.6 D72)."""
    page.reload()
    page.wait_for_load_state("networkidle")
    _wait_for_the_marks(page)
    _the_sheet(page).first.wait_for(timeout=_tool_timeout_ms())
    page.wait_for_timeout(SETTLE_MS)


def _act_tool_marks_620(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """The marks screen at 1280 x 620, the height of the stand's window: the page loaded again, so that the picture is drawn for that height (timelapse §4.6 D72).

    ``_after_tool_marks_620`` puts the viewport back and loads the page again; a failure here
    does it at once, so that the next state starts as the others did.
    """
    try:
        _short_page(page)
        _reload_the_marks(page)
    except BaseException:
        with contextlib.suppress(Exception):
            _after_short(page, stand)
            _reload_the_marks(page)
        raise
    return []


def _after_tool_marks_620(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """The readings of the marks screen at 620 px, then the run's viewport and the page loaded again."""
    try:
        return _after_tool_marks(page, stand)
    finally:
        _after_short(page, stand)
        _reload_the_marks(page)


def _tick_the_first_card_of(page: Any, well: str) -> bool:
    """Tick the first card of ``well`` in the sheet when its box is not ticked yet; whether it pressed one (timelapse §4.4 D53).

    The card is found by its checkbox's words (``<name>: image it``): the first whose name is
    one of ``well``'s. The page ticks on the server and draws the sheet again, so the wait is for
    the line over the sheet to change (FM-162), bounded by ``TOOL_SCAN_TIMEOUT_S``.
    """
    cards = _cards_of(page, well)
    if not cards.count():
        raise ChainFailedError(f"the sheet has no card of {well}")
    first = cards.first.locator("input[type=checkbox]")
    if first.is_checked():
        return False
    before = _ticked_line(page)
    first.check()
    deadline = time.monotonic() + TOOL_SCAN_TIMEOUT_S
    while _ticked_line(page) == before:
        if time.monotonic() >= deadline:
            raise ChainFailedError(
                f"the line over the sheet did not change within {TOOL_SCAN_TIMEOUT_S} s of a "
                f"tick on {well}'s first card (it reads {before!r})"
            )
        page.wait_for_timeout(250)
    return True


def _visit_line(panes: Sequence[str]) -> tuple[str, str] | None:
    """The mark a visit went to and the line that says so: where the stage is (``TOOL_MARK_AT``) or that it was not reached (``TOOL_NOT_REACHED``, #1096), or ``None``."""
    for pane in panes:
        found = TOOL_MARK_AT.search(pane) or TOOL_NOT_REACHED.search(pane)
        if found is not None:
            return found.group(1), pane
    return None


def _wait_for_the_visit(page: Any, *, other_than: str | None = None) -> str:
    """Poll until the page says where a visit ended (``_visit_line``), for another mark than ``other_than``: that line; a failure with the page's words when it did not get there (timelapse §4.4 D52).

    Bounded by ``TOOL_SCAN_TIMEOUT_S``, never a fixed delay (FM-162). A visit that did not
    arrive (``<name> was not reached: ...``, or the tool's ``TOOL_VISIT_FAILED``) is a state not
    reached, at once: counted as reached, the walk read green on a stand that never went to the
    mark (#1173).
    """
    deadline = time.monotonic() + TOOL_SCAN_TIMEOUT_S
    while True:
        panes = _panes(page)
        failed = next((t for t in panes if t.startswith(TOOL_VISIT_FAILED)), None)
        found = _visit_line(panes)
        if failed is None and found is not None and found[0] != other_than:
            if not TOOL_NOT_REACHED.search(found[1]):
                return found[1]
            failed = found[1]
        if failed is not None:
            raise ChainFailedError(
                "the visit did not get to the mark: " + " / ".join(failed.splitlines())
            )
        if time.monotonic() >= deadline:
            raise ChainFailedError(
                f"the page did not say where the stage is within {TOOL_SCAN_TIMEOUT_S} s of "
                f"{TOOL_NEXT} (the panes: "
                + " | ".join(" / ".join(t.splitlines()) for t in panes)
                + ")"
            )
        page.wait_for_timeout(500)


def _act_tool_mark_visited(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """A tick on the first card of each well (where it is not ticked yet) and *Next* pressed once: the stage goes to the first object and the page says where it is (timelapse §4.4 D52, D53, #1068).

    Goes on from ``tool-marks``. On ``demo-zeiss`` the proposals are not ticked, so the walk
    ticks one in each well, as the operator would after looking at the sheet; on
    ``demo-sample`` the two marks the click placed are ticked already and no box is pressed.
    The well select follows the visit and the current object is in brackets on the mosaic.
    Returns the lines read before the photograph.
    """
    pressed = [_tick_the_first_card_of(page, well) for well in TOOL_WELLS]
    _tool_button(page, TOOL_NEXT).click()
    at = _wait_for_the_visit(page)
    page.wait_for_timeout(TOOL_SHORT_SETTLE_MS)
    return [
        ("boxes ticked by the walk", str(sum(pressed))),
        ("line of the visit", at),
        ("line over the sheet", _ticked_line(page)),
    ]


def _after_tool_mark_visited(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """The visit's readings again after the photograph, and the stage's cross label the strip says: the same lines and the well the select shows (timelapse §4.4 D52)."""
    panes = _panes(page)
    found = _visit_line(panes)
    at = "none" if found is None else found[1]
    return [
        ("line of the visit", at),
        ("line over the sheet", _ticked_line(page)),
        ("well select", _well_options(page)),
        ("strip", " | ".join(panes[0].splitlines()) if panes else "none"),
        (TOOL_NEXT, _tool_button_state(page, TOOL_NEXT)),
    ]


def _focus_a_card(page: Any) -> None:
    """The first card's checkbox has the focus: a key pressed there is a key of smc's (timelapse §4.6 D68)."""
    _the_sheet(page).first.locator("input[type=checkbox]").focus()


def _wait_for_the_words(page: Any, words: str) -> str:
    """Poll until a line of the page reads ``words``; the line. Bounded by ``TOOL_SCAN_TIMEOUT_S`` (FM-162)."""
    deadline = time.monotonic() + TOOL_SCAN_TIMEOUT_S
    while True:
        panes = _panes(page)
        if words in panes:
            return words
        if time.monotonic() >= deadline:
            raise ChainFailedError(
                f"the page did not say {words!r} within {TOOL_SCAN_TIMEOUT_S} s (the panes: "
                + " | ".join(" / ".join(t.splitlines()) for t in panes)
                + ")"
            )
        page.wait_for_timeout(250)


def _act_tool_mark_keys(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """``N``, ``K`` and ``D`` pressed with a card's checkbox focused, each waited for on the status line (timelapse §4.6 D66, D68, D72, #1144).

    Goes on from ``tool-mark-visited``, so that the stage is at a mark and ``N`` goes to
    another. The sheet is drawn again after each press, so the box is focused before each one.
    """
    before = _visit_line(_panes(page))
    _focus_a_card(page)
    page.keyboard.press("n")
    at = _wait_for_the_visit(page, other_than=None if before is None else before[0])
    found = _visit_line([at])
    name = "" if found is None else found[0]
    _focus_a_card(page)
    page.keyboard.press("k")
    kept = _wait_for_the_words(page, TOOL_KEPT.format(name=name))
    _focus_a_card(page)
    page.keyboard.press("d")
    dropped = _wait_for_the_words(page, TOOL_DROPPED.format(name=name))
    page.wait_for_timeout(TOOL_SHORT_SETTLE_MS)
    return [
        ("line after N", at),
        ("line after K", kept),
        ("line after D", dropped),
    ]


def _current_card_in_view(page: Any) -> str:
    """Where the current card stands in the sheet and the window: ``in view (...)`` when wholly inside both, else ``OUT of view (...)``, with the rows (timelapse §4.8 D80, #1185).

    The sheet's box scrolls on its own, so that a card can be in the window and out of the box.
    A card a pixel off is in view (assumed: the browser's sub-pixel positions).
    """
    card = page.locator(f".{TOOL_CARD_CLASS}.{TOOL_CURRENT_CARD_CLASS}")
    if not card.count():
        return "OUT of view (no card is current)"
    rows = card.first.bounding_box()
    sheet = page.locator(f".{TOOL_SHEET_BOX_CLASS}").first.bounding_box()
    if rows is None or sheet is None:
        return "OUT of view (the card or the sheet is not drawn)"
    window = page.viewport_size["height"]
    top = max(sheet["y"], 0.0)
    bottom = min(sheet["y"] + sheet["height"], window)
    card_top, card_bottom = rows["y"], rows["y"] + rows["height"]
    inside = card_top >= top - 1.0 and card_bottom <= bottom + 1.0
    return (
        f"{'in view' if inside else 'OUT of view'} (card y {card_top:.0f} to "
        f"{card_bottom:.0f}, sheet {top:.0f} to {bottom:.0f} in a window of {window})"
    )


def _selected_well(page: Any) -> str:
    """The well the well select shows now (its selected option's words), ``none`` when it draws none."""
    option = page.locator(f".{TOOL_MOSAIC_WELL_CLASS} option:checked")
    if not option.count():
        return "none"
    return str(option.first.inner_text()).strip()


def _walk_the_current_card(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """Where the current card stands after the last card's *Go to*, ``N`` at the end with the sheet scrolled away, a new load of the page and ``P`` at 1280 x 620 (timelapse §4.8 D80, D82, #1185).

    A card's box is focused before each key, which also scrolls the sheet to the first card: the
    press is what brings the current card back. The viewport is the run's again and the page
    loaded anew at the end, so that ``tool-mark-driven`` starts as before.
    """
    _the_sheet(page).last.locator("button").click()
    found = _visit_line([_wait_for_the_visit(page)])
    name = "" if found is None else found[0]
    _focus_a_card(page)
    page.keyboard.press("n")
    _wait_for_the_words(page, TOOL_LAST_MARK.format(name=name))
    page.wait_for_timeout(TOOL_SHORT_SETTLE_MS)
    readings = [("card after N at the end", _current_card_in_view(page))]
    _reload_the_marks(page)
    readings.append(("card after a new load", _current_card_in_view(page)))
    readings.append(("well shown after a new load", _selected_well(page)))
    try:
        _short_page(page)
        _focus_a_card(page)
        page.keyboard.press("p")
        _wait_for_the_visit(page, other_than=name)
        page.wait_for_timeout(TOOL_SHORT_SETTLE_MS)
        readings.append(("card after P at 620 px", _current_card_in_view(page)))
    finally:
        _after_short(page, stand)
        _reload_the_marks(page)
    return readings


def _after_tool_mark_keys(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """The sheet's count and the well the select shows after the keys, then where the current card stands as the walk goes on (timelapse §4.8, #1185)."""
    return [
        ("line over the sheet", _ticked_line(page)),
        ("well select", _well_options(page)),
        *_walk_the_current_card(page, stand),
    ]


def _drive_armed(page: Any) -> bool:
    """Whether the marks screen's *Drive* toggle reads on now: Bokeh marks an active toggle ``bk-active``."""
    return bool(page.locator("button.bk-active").filter(has_text=TOOL_DRIVE).count())


def _wait_for_the_drive(page: Any) -> str:
    """Poll until the page says how the drive to the mark ended and *Drive* is disarmed; that line (timelapse §4.3 D44, §4.6 D69).

    The page says ``Going to <name>`` while the stage goes and, at the first tick that finds the
    run over, where the stage is (``<name>: 1 of 6, to image``); a drive that failed or was
    stopped says ``<name> was not reached: ...``, and is a failure of the state said with its
    words. A click that missed every mark leaves the line ``Drive is on: ...`` and nothing
    goes, and a click that reached the server before *Drive* did removes the mark it was on
    (``<name> removed``, measured on this state's first run, which then waited out the bound):
    both are a failure at once, not after the timeout. Bounded by ``TOOL_SCAN_TIMEOUT_S``,
    never a fixed delay (FM-162). The caller left the review first (``Escape``), so that the line
    of the stage is the driven mark's and not a current mark's from before.
    """
    deadline = time.monotonic() + TOOL_SCAN_TIMEOUT_S
    while True:
        panes = _panes(page)
        found = _visit_line(panes)
        if found is not None and not _drive_armed(page):
            line = found[1]
            if TOOL_NOT_REACHED.search(line):
                raise ChainFailedError(
                    "the drive to the mark did not end done: "
                    + " / ".join(line.splitlines())
                )
            return " | ".join(line.splitlines())
        if any(t.startswith(TOOL_DRIVE_ON) for t in panes):
            raise ChainFailedError(
                "the click did not land on a mark: the page still waits for one "
                f"({TOOL_DRIVE_ON})"
            )
        removed = next((t for t in panes if TOOL_MARK_REMOVED.fullmatch(t)), None)
        if removed is not None:
            raise ChainFailedError(
                f"the click removed a mark instead of driving to it ({removed}): "
                "Drive was not on at the server when the click reached it"
            )
        if time.monotonic() >= deadline:
            started = any(t.startswith(TOOL_GOING_TO_MARK) for t in panes)
            raise ChainFailedError(
                f"the drive to the mark did not end within {TOOL_SCAN_TIMEOUT_S} s "
                f"({'it started' if started else 'it never started'}; the panes: "
                + " | ".join(" / ".join(t.splitlines()) for t in panes)
                + ")"
            )
        page.wait_for_timeout(500)


def _act_tool_mark_driven(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """*Drive* pressed on the marks screen and a click on the first well's mark: the stage goes to it and the page says so (timelapse §4.3 D44, #1067).

    Goes on from ``tool-marks``, whose click for each well is ``Stand.mark_taps``: ``Escape``
    first, so that no mark is current (timelapse §4.6 D66, D72); then the well select goes back
    to B2, *Drive* is pressed and read armed, and the click lands at the point that placed B2's
    mark (the picture is the same, so is the point). The wait is for what the screen draws once
    the drive ended (``_wait_for_the_drive``). Returns the toggle's value before and after and
    the page's line, read before the photograph.
    """
    well = TOOL_WELLS[0]
    tap = stand.mark_taps.get(well)
    # From a card's box, which keeps no key: a focused select would keep ``Escape`` (D68).
    _focus_a_card(page)
    page.keyboard.press("Escape")
    _wait_for_the_words(page, TOOL_FIRST_STEP)
    page.locator(f".{TOOL_MOSAIC_WELL_CLASS} select").select_option(label=well)
    page.wait_for_timeout(TOOL_SHORT_SETTLE_MS)
    if tap is None:
        # The proposals are not a click's: the first circle on the mosaic is clicked where
        # BokehJS draws it (``_TOOL_SPOTS_JS``).
        tap = _first_spot_offset(page)
    _tool_button(page, TOOL_DRIVE).click()
    page.locator("button.bk-active").filter(has_text=TOOL_DRIVE).wait_for()
    armed = _drive_armed(page)
    # The page says nothing when Drive is armed (only a click off every mark says it is on), so
    # there is no line to wait for: a rest for the server to take the toggle, as the recipe
    # select's. A click that follows at once can reach the server first, and then it marks or
    # unmarks as with Drive off (measured: ``B2_1 removed``, this state's first run).
    page.wait_for_timeout(SETTLE_MS)
    found = _tool_image(page)
    left, top = _number(found.get("left")), _number(found.get("top"))
    width, height = _number(found.get("width")), _number(found.get("height"))
    if left is None or top is None or width is None or height is None:
        raise ChainFailedError("the tool's image was not found through BokehJS")
    page.mouse.click(left + width * (0.5 + tap[0]), top + height * (0.5 + tap[1]))
    line = _wait_for_the_drive(page)
    page.wait_for_timeout(TOOL_SHORT_SETTLE_MS)
    return [
        ("Drive after the press", "armed" if armed else "NOT armed"),
        ("Drive after the click", "armed" if _drive_armed(page) else "disarmed"),
        (f"line after the click on {well}'s mark", line),
    ]


#: The circles of the marks on the image figure and where the figure draws its plot area, in
#: screen pixels and in data (timelapse §4.4 D54): the first circle's point for a click.
_TOOL_SPOTS_JS = """([imageName]) => {
  for (const doc of Bokeh.documents) {
    const image = doc.get_model_by_name(imageName);
    if (!image) continue;
    const out = {spots: []};
    try {
      const view = Bokeh.index.get_one(image);
      const rect = view.canvas_view.el.getBoundingClientRect();
      out.left = rect.left; out.top = rect.top;
      out.canvas_width = rect.width; out.canvas_height = rect.height;
      const box = view.frame.bbox;
      out.frame_x = box.x; out.frame_y = box.y;
      out.frame_width = box.width; out.frame_height = box.height;
    } catch (error) {}
    out.x0 = image.x_range.start; out.x1 = image.x_range.end;
    out.y0 = image.y_range.start; out.y1 = image.y_range.end;
    for (const renderer of image.renderers) {
      const source = renderer.data_source;
      if (!source || !source.get_column) continue;
      const texts = source.get_column("text");
      const xs = source.get_column("x");
      const ys = source.get_column("y");
      if (!texts || !xs || !ys || !texts.length || xs.length !== texts.length) continue;
      if (source.get_column("colour") === null || source.get_column("colour") === undefined) continue;
      for (let k = 0; k < texts.length; k++) {
        out.spots.push({text: texts[k], x: xs[k], y: ys[k]});
      }
      break;
    }
    return out;
  }
  return {spots: []};
}"""


def spot_offset(found: Mapping[str, Any], index: int = 0) -> tuple[float, float] | None:
    """Where the circle ``index`` is drawn, as the fractions of the canvas from its middle that ``TOOL_TAP_OFFSETS`` are, from ``_TOOL_SPOTS_JS``'s answer (timelapse §4.4 D54).

    The plot area is the frame's box inside the canvas; a data point is placed in it by the
    ranges, whichever way the y range runs (its start is the bottom edge). ``None`` when a part
    is missing, a range is empty or the circle is not in the plot area, never a guess.
    """
    spots = found.get("spots")
    if not isinstance(spots, list) or not 0 <= index < len(spots):
        return None
    spot = spots[index]
    numbers = [
        _number(found.get(key))
        for key in (
            "frame_x",
            "frame_y",
            "frame_width",
            "frame_height",
            "x0",
            "x1",
            "y0",
            "y1",
        )
    ]
    x, y = (
        (_number(spot.get("x")), _number(spot.get("y")))
        if isinstance(spot, dict)
        else (None, None)
    )
    if None in numbers or x is None or y is None:
        return None
    frame_x, frame_y, frame_w, frame_h, x0, x1, y0, y1 = (n or 0.0 for n in numbers)
    if x1 == x0 or y1 == y0 or frame_w <= 0 or frame_h <= 0:
        return None
    across = (x - x0) / (x1 - x0)
    down = 1.0 - (y - y0) / (y1 - y0)
    if not (0.0 <= across <= 1.0 and 0.0 <= down <= 1.0):
        return None
    width = _number(found.get("canvas_width"))
    height = _number(found.get("canvas_height"))
    if width is None or height is None or width <= 0 or height <= 0:
        return None
    return (
        (frame_x + across * frame_w) / width - 0.5,
        (frame_y + down * frame_h) / height - 0.5,
    )


def _first_spot_offset(page: Any) -> tuple[float, float]:
    """The offset of the first circle of the image figure, for a click at ``left + width * (0.5 + dx)``; a failure of the state when none is drawn."""
    found = page.evaluate(_TOOL_SPOTS_JS, [IMAGE_FIGURE_NAME])
    offset = spot_offset(found if isinstance(found, dict) else {})
    if offset is None:
        raise ChainFailedError(
            "the mosaic draws no circle to drive to (or BokehJS gave no place for it)"
        )
    return offset


def _after_tool_mark_driven(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """The marks screen's button and the well select after the drive: the same readings as ``tool-marks``'."""
    return _after_tool_marks(page, stand)


def _lapse_note(panes: Sequence[str]) -> str:
    """The pane that holds the time-lapse's progress, its lines joined by `` | ``; ``""`` when none does."""
    note = next((t for t in panes if TOOL_LAPSE_NOTE.search(t)), "")
    return " | ".join(note.splitlines())


def _wait_for_the_imaging(page: Any) -> list[tuple[str, str]]:
    """Poll after *Chosen: go on* until a pane holds the time-lapse's progress; the line (timelapse §4.10 D96).

    The time-lapse lasts a few seconds on the demo: where the done screen is up first, that is
    said (``TOOL_LAPSE_ENDED_FIRST``) and the state is no failure, its photograph then being
    the done screen's. The ended screen is a failure said with the page's words. Bounded by
    ``TOOL_SCAN_TIMEOUT_S``, never a fixed delay (FM-162).
    """
    deadline = time.monotonic() + TOOL_SCAN_TIMEOUT_S
    while True:
        panes = _panes(page)
        note = _lapse_note(panes)
        if note:
            return [("note", note)]
        if _is_visible(page, TOOL_TRY_AGAIN):
            raise ChainFailedError(
                "the tool's recipe ended on its ended screen while the page waited for the "
                "time-lapse: " + _ended_words(panes)
            )
        if _is_visible(page, TOOL_NEW_PLATE):
            return [("note", TOOL_LAPSE_ENDED_FIRST)]
        if time.monotonic() >= deadline:
            raise ChainFailedError(
                f"the time-lapse was not seen running within {TOOL_SCAN_TIMEOUT_S} s (the "
                f"panes: {_ended_words(panes)})"
            )
        page.wait_for_timeout(250)


def _act_tool_lapse_imaging(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """*Chosen: go on* on the objects ticked, and the time-lapse photographed while it runs (timelapse §4.10 D96, #1073).

    Goes on from ``tool-mark-visited``, which ticked an object in each well. Not planned where
    Z is in doubt, since no time-lapse starts there; ``tool-lapse-end`` then presses.
    """
    _tool_button(page, TOOL_MARKED).click(timeout=_tool_timeout_ms())
    return _wait_for_the_imaging(page)


def _after_tool_lapse_imaging(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """The progress line again after the photograph, or that the time-lapse is over by then."""
    if _is_visible(page, TOOL_NEW_PLATE):
        return [("note after", TOOL_LAPSE_ENDED_AFTER)]
    return [("note after", _lapse_note(_panes(page)) or "none")]


def _wait_for_the_lapse(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """Poll until the press of *Chosen: go on* ended as it must on this stand: the done screen, or the refusal's line where Z is in doubt (timelapse §4.9 D84, #1233).

    Any other end is a failure of the state, said at once with the page's words: the ended
    screen, a done screen on a stand in doubt (what #1233 was: every visit refused and the page
    green), a refusal on a stand whose Z is set. Bounded by ``TOOL_SCAN_TIMEOUT_S``, never a
    fixed delay (FM-162).
    """
    deadline = time.monotonic() + TOOL_SCAN_TIMEOUT_S
    while True:
        panes = _panes(page)
        refused = next((t for t in panes if TOOL_Z_NOT_SET in t), None)
        done = _is_visible(page, TOOL_NEW_PLATE)
        if refused is not None and stand.z_in_doubt:
            return [("refusal", " / ".join(refused.splitlines()))]
        if done and not stand.z_in_doubt:
            return [("chip", _chip_words(page))]
        if refused is not None or done or _is_visible(page, TOOL_TRY_AGAIN):
            raise ChainFailedError(
                "the time-lapse did not end as it does on this stand: "
                + _ended_words(panes)
            )
        if time.monotonic() >= deadline:
            raise ChainFailedError(
                f"the time-lapse did not end within {TOOL_SCAN_TIMEOUT_S} s (the panes: "
                + _ended_words(panes)
                + ")"
            )
        page.wait_for_timeout(500)


def _act_tool_lapse_end(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """*Chosen: go on* on the objects ticked, and how it ended (timelapse §4.9, #1233): the simulated stand images them, or refuses at the marks while Z is in doubt.

    Last on its server. Goes on from ``tool-mark-visited``, which ticked an object in each
    well. The button is pressed only while it is still drawn: after ``tool-lapse-imaging``
    pressed it, the screen is the time-lapse's or the done one.
    """
    if _is_visible(page, TOOL_MARKED):
        _tool_button(page, TOOL_MARKED).click(timeout=_tool_timeout_ms())
    readings = _wait_for_the_lapse(page, stand)
    page.wait_for_timeout(TOOL_SHORT_SETTLE_MS)
    _mouse_away(page)
    return readings


def _after_tool_lapse_end(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """What the page says after the press, every pane past the strip, and whether the marks' button is still there (it is after a refusal)."""
    return [
        ("said", _ended_words(_panes(page))),
        (TOOL_MARKED, _tool_button_state(page, TOOL_MARKED)),
        (TOOL_NEW_PLATE, _tool_button_state(page, TOOL_NEW_PLATE)),
    ]


def _stop_the_tool(page: Any) -> None:
    """The tool's STOP (the header's, the first of that name), so that the server is stopped on a halted stand and never in the middle of an activity (the scan server's last act)."""
    page.get_by_role("button", name="STOP").first.click()
    page.wait_for_timeout(SETTLE_MS)


def _choice_readings(page: Any) -> list[tuple[str, str]]:
    """What the choice screen says and draws now (m5 §34 D13): the counts, the band in use, the well select's options and the layers, the figure's title, its inner frame, the picture's drawn size against the inner height, the band's input and the shift's line.

    The lines are found by what each begins with (``TOOL_COUNTS_LINE``, ``TOOL_BAND_LINE``,
    ``TOOL_SHIFT_LINE``). The drawn size and the figure's inner frame come from BokehJS
    (``_TOOL_IMAGE_JS``), after a rest for the browser to apply the picture the tick drew.
    """
    page.wait_for_timeout(TOOL_SHORT_SETTLE_MS)
    panes = _panes(page)

    def line(pattern: re.Pattern[str]) -> str:
        found = next((t for t in panes if pattern.search(t)), "")
        return " | ".join(found.splitlines()) if found else "none"

    found = _tool_image(page)
    title = found.get("title")
    band = page.locator(f".{TOOL_BAND_CLASS} input")
    typed = band.first.input_value() if band.count() else "none"
    try:
        wells = page.locator(f".{TOOL_CHOICE_WELL_CLASS} option").all_inner_texts()
    except Exception:
        wells = []
    names = ", ".join(text.strip() for text in wells if text.strip())
    return [
        ("counts", line(TOOL_COUNTS_LINE)),
        ("band in use", line(TOOL_BAND_LINE)),
        ("band typed", typed),
        ("well select", names or "none"),
        ("figure title", title if isinstance(title, str) else "?"),
        ("figure inner", _inner_text(found)),
        ("picture fills the inner height", picture_fills_height(found)),
        ("shift", line(TOOL_SHIFT_LINE)),
    ]


def _inner_text(found: Mapping[str, Any]) -> str:
    """``780 x 612 px``: the figure's inner frame, or ``?`` when BokehJS gave none."""
    width, height = (
        _number(found.get("inner_width")),
        _number(found.get("inner_height")),
    )
    if width is None or height is None:
        return "?"
    return f"{width:.0f} x {height:.0f} px"


def _wait_for_the_choice(page: Any, *, band: int | None) -> None:
    """Poll until the choice screen is drawn and its counts line is at ``band`` um (any band when ``None``): *Save the list for NIS-Elements* is on the page and no choice goes (m5 §34 D13).

    Bounded by ``TOOL_SCAN_TIMEOUT_S`` (the recipe's steps after the map take a minute or two at
    the demo's own speed; never a fixed delay, FM-162). The ended screen is a failure said with
    its words, and so is a screen that says no field was chosen: the picture then has no fields
    to photograph.
    """
    deadline = time.monotonic() + TOOL_SCAN_TIMEOUT_S
    while True:
        panes = _panes(page)
        counts = next((m for t in panes if (m := TOOL_COUNTS_LINE.search(t))), None)
        saveable = _is_visible(page, TOOL_SAVE_LIST) and not _is_disabled(
            page, TOOL_SAVE_LIST
        )
        if (
            saveable
            and counts is not None
            and (band is None or float(counts.group(1)) == band)
        ):
            return
        if _is_visible(page, TOOL_TRY_AGAIN):
            raise ChainFailedError(
                "the tool's recipe ended on its ended screen while the page waited for the "
                "choice of the fields: " + _ended_words(panes)
            )
        if time.monotonic() >= deadline:
            raise ChainFailedError(
                f"the choice of the fields did not appear within {TOOL_SCAN_TIMEOUT_S} s "
                f"(the panes: {_ended_words(panes)})"
            )
        page.wait_for_timeout(500)


def _is_disabled(page: Any, label: str) -> bool:
    """Whether the tool's button named ``label`` is drawn disabled now (the choice's *Save* waits while a choice is made or none is usable)."""
    return not _tool_button(page, label).first.is_enabled()


def _focus_the_forty(page: Any, stand: Stand) -> None:
    """At the question of the scan objective's focus, on a stand in ``FORTY_SHALLOW_STANDS``, press *Z +1* ``FORTY_FOCUS_PRESSES`` times, as the operator focuses the 40x (m1 §8 D23).

    The lock at the map objective ends ``below_um`` under the cells' plane, and the 40x of such a
    stand shows that plane over a few um only: unfocused, the check of the 40x's kept
    calibration that follows the answer reads a field with nothing in it.
    """
    if not stand.focuses_the_forty:
        return
    for _ in range(FORTY_FOCUS_PRESSES):
        _tool_button(page, TOOL_Z_UP_1).click(timeout=_tool_timeout_ms())
        page.wait_for_timeout(SETTLE_MS)


def _act_tool_going_offline(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """Press *In focus: go on* at the question of the scan objective's focus and wait for the going screen of the ``fields`` step, while ``route`` runs, to say the stand does not move (m5 §30.15 D103, D108).

    The recipe waits at ``focus-scan`` (version 9, #988) where ``tool-well-mosaic`` left it: the
    press answers it, and the recipe goes on by itself. ``cells`` and ``route`` never drive the
    stand: the working panel then says so, draws a bar and the time it has run. The wait is a
    poll of the page's own texts for the still line **and** the step's title (``route`` takes
    about 11 s on the demo, so the photograph, a rest later, is of it), bounded by
    ``TOOL_SCAN_TIMEOUT_S`` and never a fixed delay (FM-162); the ended screen is a failure said
    with its words. Returns the chip and the panel's lines as the page drew them.
    """
    _focus_the_forty(page, stand)
    _tool_button(page, TOOL_FOCUSED).click(timeout=_tool_timeout_ms())
    deadline = time.monotonic() + TOOL_SCAN_TIMEOUT_S
    while True:
        panes = _panes(page)
        if TOOL_STILL_LINE in panes and any(TOOL_FIELDS_TITLE_PART in t for t in panes):
            break
        if _is_visible(page, TOOL_TRY_AGAIN):
            raise ChainFailedError(
                "the tool's recipe ended on its ended screen while the page waited for the "
                "fields' going screen: " + _ended_words(panes)
            )
        if time.monotonic() >= deadline:
            raise ChainFailedError(
                f"the going screen of the fields' step did not say {TOOL_STILL_LINE!r} "
                f"within {TOOL_SCAN_TIMEOUT_S} s (the panes: {_ended_words(panes)})"
            )
        page.wait_for_timeout(TOOL_DRY_POLL_MS)
    return [("chip", _chip_words(page)), ("panel", " | ".join(_card_lines(page)))]


def _after_tool_going_offline(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """The panel's lines again, a tick later: the words change at every tick, which is what shows that smc works, or the step ended meanwhile and the line says so (m5 §30.15 D103)."""
    page.wait_for_timeout(SETTLE_MS)
    return [("panel a tick later", " | ".join(_card_lines(page)) or "none")]


def _act_tool_choice(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """Wait for the question of the fields to be drawn, then read it (m5 §34 D13, §30.14 D77).

    The recipe went on by itself since ``tool-going-offline`` answered the scan objective's focus
    question: the 40x's calibration checked, the shift measured, the objects found and the
    fields chosen (a minute or two on the demo). A page that still shows the question (that
    state did not run) is answered here. The state is the screen as the operator first sees it,
    at the stand's band.
    """
    if _is_visible(page, TOOL_FOCUSED):
        _focus_the_forty(page, stand)
        _tool_button(page, TOOL_FOCUSED).click(timeout=_tool_timeout_ms())
    _wait_for_the_choice(page, band=None)
    return _choice_readings(page)


def _act_tool_choice_band(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """Type a band of ``TOOL_BAND_UM`` um as an operator does, press *Choose again*, wait for the choice to end and read it (m5 §34 D13).

    The number is typed with no Enter, and the button is pressed with the mouse the way a hand
    does: down, a rest (``TOOL_PRESS_MS``), up. Panel commits a typed number on Enter or on
    blur, so it is the press itself that commits it (the input loses its focus at the
    mouse-down): the click lands only if the button is drawn enabled at that moment. This
    state's first run met the page drawing it disabled for the band in use, and the press
    committed the number and started nothing (the page now answers such a press on its warning
    line instead). A click that Playwright makes after waiting for an enabled button never
    meets that race (FM-161), so the wait that follows says what the page held when a press
    did nothing.
    """
    page.locator(f".{TOOL_BAND_CLASS} input").first.fill(str(TOOL_BAND_UM))
    box = page.get_by_role("button", name=TOOL_CHOOSE_AGAIN).bounding_box()
    if box is None:
        raise ChainFailedError(f"the page draws no {TOOL_CHOOSE_AGAIN!r} button")
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.mouse.down()
    page.wait_for_timeout(TOOL_PRESS_MS)
    page.mouse.up()
    _wait_for_the_choice(page, band=TOOL_BAND_UM)
    return _choice_readings(page)


def _after_tool_choice(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """Nothing: the screen is left as it is for ``tool-choice-band`` and the shift's states."""
    return []


def _group_button(page: Any, css: str, label: str) -> Any:
    """The button named ``label`` of the radio group whose class is ``css``."""
    return page.locator(f".{css}").get_by_role("button", name=label, exact=True)


def _group_state(page: Any, css: str) -> str:
    """A radio group as the page draws it, ``shows 'The shift' of The fields, The shift``; ``not on the page``, ``not drawn`` (hidden) or ``?`` (the browser refuses the read), never a guess."""
    group = page.locator(f".{css}")
    try:
        if group.count() == 0:
            return "not on the page"
        if not group.first.is_visible():
            return "not drawn"
        buttons = [
            text.strip()
            for text in page.locator(f".{css} button").all_inner_texts()
            if text.strip()
        ]
        active = page.locator(f".{css} button.bk-active")
        shown = active.first.inner_text().strip() if active.count() else ""
    except Exception:
        return "?"
    return f"shows {shown!r} of {', '.join(buttons)}"


def _pane_line(panes: Sequence[str], pattern: re.Pattern[str]) -> str:
    """The first pane that ``pattern`` finds, its lines joined by `` | ``; ``none`` when the page draws no such pane."""
    found = next((text for text in panes if pattern.search(text)), "")
    return " | ".join(found.splitlines()) if found else "none"


def _press_the_shift(page: Any) -> None:
    """Press *The shift* on the choice screen unless the switch already shows it (m5 §37 D1): the view the next reading is about.

    The switch is drawn with the screen when the record the recipe measured has a shift from the
    texture and an edge; one that is not drawn within ``TOOL_DRY_TIMEOUT_S`` is a failure said with
    the screen's own shift line, never a state photographed on the fields' view.
    """
    deadline = time.monotonic() + TOOL_DRY_TIMEOUT_S
    switch = _group_button(page, TOOL_SHIFT_SWITCH_CLASS, TOOL_THE_SHIFT)
    while not switch.first.is_visible():
        if time.monotonic() >= deadline:
            raise ChainFailedError(
                "the choice screen offers no second view within "
                f"{TOOL_DRY_TIMEOUT_S} s (the switch is not drawn: the recipe measured no shift "
                f"from the texture); the page's shift line: {_pane_line(_panes(page), TOOL_SHIFT_LINE)}"
            )
        page.wait_for_timeout(TOOL_DRY_POLL_MS)
    if "'The shift'" not in _group_state(page, TOOL_SHIFT_SWITCH_CLASS):
        switch.first.click()


def _wait_for_the_shift_picture(page: Any, *, applied: bool, edge: str = "") -> None:
    """Poll until the figure's title is the shift picture's, with the shift applied or without it, of ``edge`` when one is named (m5 §37 D2, D3).

    Never a fixed delay (FM-162): the server draws the picture on the press, and the browser
    shows it a moment later. A picture that is not drawn (``nothing to overlay``: the frames of the
    edge could not be read) is a failure said with the edge's words. ``edge`` is what the title
    begins with (``B2, -Y wall:``), so that the picture of the edge picked before is not taken
    for it.
    """
    wanted = " um applied" if applied else "no shift applied"
    deadline = time.monotonic() + TOOL_DRY_TIMEOUT_S
    while True:
        title = _tool_image(page).get("title")
        if (
            isinstance(title, str)
            and title.startswith(edge)
            and "(magenta)" in title
            and wanted in title
        ):
            return
        if isinstance(title, str) and "nothing to overlay" in title:
            raise ChainFailedError(
                f"the shift view drew no picture ({title}): "
                + _pane_line(_panes(page), re.compile(r"^This (edge|run|record)|^The "))
            )
        if time.monotonic() >= deadline:
            raise ChainFailedError(
                f"the shift view's picture did not appear within {TOOL_DRY_TIMEOUT_S} s "
                f"(the figure's title: {title!r})"
            )
        page.wait_for_timeout(TOOL_DRY_POLL_MS)


def _shift_readings(page: Any) -> list[tuple[str, str]]:
    """What the shift view says and draws now (m5 §37 D9): the switch, the edge select and the toggle as drawn, the figure's title and inner frame, the legend, the edge's words, the hint, the picture's drawn size and whether it fills the inner height, and the list's shift line.

    The lines are found by what each says (``TOOL_SHIFT_LEGEND``, ``TOOL_SHIFT_WORDS``,
    ``TOOL_SHIFT_HINT``, ``TOOL_SHIFT_LINE``), the size and the frame from BokehJS after a rest for
    the browser to apply the picture the tick drew.
    """
    page.wait_for_timeout(TOOL_SHORT_SETTLE_MS)
    panes = _panes(page)
    found = _tool_image(page)
    title = found.get("title")
    size = drawn_size(found)
    return [
        ("switch", _group_state(page, TOOL_SHIFT_SWITCH_CLASS)),
        (
            "edge select",
            _select_state(page.locator(f".{TOOL_SHIFT_EDGE_CLASS} select")),
        ),
        ("toggle", _group_state(page, TOOL_SHIFT_APPLIED_CLASS)),
        ("figure title", title if isinstance(title, str) else "?"),
        ("legend", _pane_line(panes, TOOL_SHIFT_LEGEND)),
        ("edge words", _pane_line(panes, TOOL_SHIFT_WORDS)),
        ("hint", _pane_line(panes, TOOL_SHIFT_HINT)),
        (
            "picture drawn",
            "?" if size is None else f"{size[0]:.0f} x {size[1]:.0f} px",
        ),
        ("picture fills the inner height", picture_fills_height(found)),
        ("figure inner", _inner_text(found)),
        ("shift", _pane_line(panes, TOOL_SHIFT_LINE)),
    ]


def _edge_of(option: str) -> str | None:
    """What the picture's title begins with for the edge ``option`` offers; ``None`` for one with no shift."""
    found = TOOL_SHIFT_OPTION.search(option)
    return None if found is None else f"{found[1]}, {found[2]} wall:"


def _pick_another_edge(page: Any) -> list[tuple[str, str]]:
    """Pick another edge with a shift in the edge select, read its picture, then the first again (m5 §37 D1).

    The select is the only way to the other edges of a well. What the page draws for the edge
    picked is read, and the view is left on the edge it opened on, so that the photograph and
    ``tool-shift-620`` are of the same one.
    """
    select = page.locator(f".{TOOL_SHIFT_EDGE_CLASS} select").first
    shown = str(select.evaluate(_SELECTED_OPTION_JS)).strip()
    other = next(
        (
            text
            for text in (t.strip() for t in select.locator("option").all_inner_texts())
            if text != shown and _edge_of(text) is not None
        ),
        None,
    )
    first = _edge_of(shown)
    if other is None or first is None:
        raise ChainFailedError(
            f"the edge select offers no other edge with a shift (it shows {shown!r})"
        )
    select.select_option(label=other)
    _wait_for_the_shift_picture(page, applied=True, edge=str(_edge_of(other)))
    page.wait_for_timeout(TOOL_SHORT_SETTLE_MS)
    title = _tool_image(page).get("title")
    words = _pane_line(_panes(page), TOOL_SHIFT_WORDS)
    select.select_option(label=shown)
    _wait_for_the_shift_picture(page, applied=True, edge=first)
    return [
        ("another edge", other),
        ("its title", title if isinstance(title, str) else "?"),
        ("its words", words),
    ]


def _act_tool_shift(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """Press *The shift* on the choice screen, pick another edge and come back, and read the first edge's two frames overlaid, its shift applied (m5 §37 D9, #1056).

    The switch is the first control of the image's bar; the page opens the view on the first edge
    that has a shift, with *With the shift* chosen. The state is the screen as the operator first
    sees the view, at 1280 x 800.
    """
    _press_the_shift(page)
    _wait_for_the_shift_picture(page, applied=True)
    another = _pick_another_edge(page)
    return [*_shift_readings(page), *another]


def _act_tool_shift_620(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """*Without the shift* at 1280 x 620, the stand's window: every control and line of the view must lie inside it (m5 §37 D9).

    The viewport shrinks first, so that the view is laid out at the short height and never resized
    under the photograph; *The shift* is pressed again when ``tool-shift`` did not leave it
    pressed. A failure puts the viewport back at once (``drive_tool`` does as well).
    """
    _press_the_shift(page)
    try:
        _short_page(page)
        page.wait_for_timeout(TOOL_SHORT_SETTLE_MS)
        _group_button(page, TOOL_SHIFT_APPLIED_CLASS, TOOL_WITHOUT_THE_SHIFT).click()
        _wait_for_the_shift_picture(page, applied=False)
        _mouse_away(page)
        return _shift_readings(page)
    except BaseException:
        with contextlib.suppress(Exception):
            _after_short(page, stand)
        raise


def _after_tool_shift_620(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """The viewport back at the run's size, as after the other short states."""
    _after_short(page, stand)
    return []


#: The screen point of a point of the image figure, in its units, through BokehJS: what a click at
#: that point of the frame hands the page (the canvas's box plus the frame's scales).
_IMAGE_POINT_JS = """([imageName, x, y]) => {
  for (const doc of Bokeh.documents) {
    const image = doc.get_model_by_name(imageName);
    if (!image) continue;
    const view = Bokeh.index.get_one(image);
    const rect = view.canvas_view.el.getBoundingClientRect();
    return [rect.left + view.frame.x_scale.compute(x), rect.top + view.frame.y_scale.compute(y)];
  }
  return null;
}"""


#: The boxes drawn over the image figure, as BokehJS holds them: ``[left, right, top, bottom, text]``
#: of the one source that has edges and texts, in the figure's units.
_IMAGE_BOXES_JS = """([imageName]) => {
  for (const doc of Bokeh.documents) {
    const image = doc.get_model_by_name(imageName);
    if (!image) continue;
    for (const renderer of image.renderers) {
      const source = renderer.data_source;
      if (!source || !source.get_column) continue;
      const left = source.get_column("left");
      const text = source.get_column("text");
      if (!left || !text) continue;
      const right = source.get_column("right");
      const top = source.get_column("top");
      const bottom = source.get_column("bottom");
      return Array.from(left, (_, i) => [left[i], right[i], top[i], bottom[i], String(text[i])]);
    }
  }
  return [];
}"""


def _edit_title(page: Any) -> str:
    """The image figure's title now, ``?`` when BokehJS gives none."""
    title = _tool_image(page).get("title")
    return title if isinstance(title, str) else "?"


def _wait_for_the_edit_title(
    page: Any, accept: Callable[[str], bool], what: str
) -> str:
    """Poll until the 40x frame's title is one ``accept`` takes; return it (m5 §36 D10).

    Bounded by ``TOOL_DRY_TIMEOUT_S`` (a field is a move and a frame: 2 s is the target, D13) and
    polled every ``TOOL_EDIT_POLL_MS``, never a fixed delay (FM-162): the poll is the resolution of
    the key to image D15 asks for. A frame that never comes is a failure said with the panes'
    words (the warning line says why the page did nothing).
    """
    deadline = time.monotonic() + TOOL_DRY_TIMEOUT_S
    while True:
        title = _edit_title(page)
        if TOOL_EDIT_TITLE.search(title) and accept(title):
            return title
        if time.monotonic() >= deadline:
            raise ChainFailedError(
                f"the editor's frame did not show {what} within {TOOL_DRY_TIMEOUT_S} s "
                f"(the figure's title: {title!r}; the panes: {_ended_words(_panes(page))})"
            )
        page.wait_for_timeout(TOOL_EDIT_POLL_MS)


def _edit_press(page: Any, key: str) -> tuple[str, float]:
    """Press ``key`` as a hand does and wait for the frame's title to change; return it and the seconds from the press to the title (m5 §36 D15).

    The page drops a key while a field still goes (D9): a rest of ``TOOL_SHORT_SETTLE_MS`` first
    lets the last visit's activity end, so that the press is not the one dropped.
    """
    page.wait_for_timeout(TOOL_SHORT_SETTLE_MS)
    before = _edit_title(page)
    started = time.monotonic()
    page.keyboard.press(key)
    title = _wait_for_the_edit_title(
        page, lambda title: title != before, f"a new title after {key!r}"
    )
    return title, time.monotonic() - started


def _require_the_step(title: str, step_um: float) -> None:
    """The frame's title says a move of ``step_um``: a step the page did not take would move by the default, heard and said all the same (FM-161)."""
    found = TOOL_EDIT_BY.search(title)
    by = None if found is None else math.hypot(float(found[1]), float(found[2]))
    if by is None or abs(by - step_um) > TOOL_EDIT_BY_TOLERANCE_UM:
        raise ChainFailedError(
            f"the arrow after the step {step_um:g} um did not move the field by it "
            f"(the figure's title: {title!r})"
        )


def _walk_key(title: str) -> str:
    """``n`` while the field shown is not the list's last, ``p`` once it is: a press that changes the field either way."""
    found = TOOL_EDIT_TITLE.search(title)
    if found is None:
        return "n"
    return "n" if int(found.group(2)) < int(found.group(3)) else "p"


def key_to_image_text(times_s: Sequence[float]) -> str:
    """D15's figure: ``first 0.84 s (cold), then a median of 0.61 s over 5 (warm)``; ``none`` with no press timed."""
    if not times_s:
        return "none"
    first = f"first {times_s[0]:.2f} s (cold)"
    warm = sorted(times_s[1:])
    if not warm:
        return first
    middle = len(warm) // 2
    median = warm[middle] if len(warm) % 2 else (warm[middle - 1] + warm[middle]) / 2.0
    return f"{first}, then a median of {median:.2f} s over {len(warm)} (warm)"


def _edit_card(panes: Sequence[str]) -> str:
    """The editor's card as the page draws it: the headline, the keys and the press, joined by `` | `` (``none`` when the headline is not on the page)."""
    at = next(
        (i for i, text in enumerate(panes) if text.startswith(TOOL_EDIT_CARD_HEADLINE)),
        None,
    )
    if at is None:
        return "none"
    drawn = panes[at : at + TOOL_EDIT_CARD_PANES]
    return " | ".join(" / ".join(text.splitlines()) for text in drawn)


def _edit_readings(page: Any) -> list[tuple[str, str]]:
    """What the editor says now (m5 §36 D15, §38 D3.4, §41 D10): the frame's title, the card, the field's line, the problems' line, the time line, the light line, the focus line and the cells line, each found by what it begins with."""
    page.wait_for_timeout(TOOL_SHORT_SETTLE_MS)
    panes = _panes(page)
    return [
        ("frame title", _edit_title(page)),
        ("card", _edit_card(panes)),
        ("field line", _pane_line(panes, TOOL_EDIT_FIELD_LINE)),
        ("problems line", _pane_line(panes, TOOL_EDIT_PROBLEMS)),
        ("time line", _pane_line(panes, TOOL_EDIT_TIME)),
        ("light line", _pane_line(panes, TOOL_EDIT_LIGHT)),
        ("focus line", _pane_line(panes, TOOL_EDIT_FOCUS)),
        ("cells line", _pane_line(panes, TOOL_EDIT_CELLS_LINE)),
    ]


def _frame_extent(page: Any) -> tuple[float, float, float]:
    """The editor's frame as BokehJS holds it: its width and height in the figure's units, and the width sent in pixels."""
    found = _tool_image(page)
    dw, dh = _number(found.get("dw")), _number(found.get("dh"))
    sent = _number(found.get("sent_width"))
    if dw is None or dh is None or sent is None or sent <= 0.0:
        raise ChainFailedError(
            f"the editor's frame has no extent through BokehJS ({found!r})"
        )
    return dw, dh, sent


def _click_on_the_frame(page: Any, x: float, y: float) -> None:
    """Click the 40x frame at ``(x, y)`` in the figure's units, where BokehJS draws it on the screen (``_IMAGE_POINT_JS``)."""
    point = page.evaluate(_IMAGE_POINT_JS, [IMAGE_FIGURE_NAME, x, y])
    if not isinstance(point, list) or len(point) != 2:
        raise ChainFailedError("the editor's frame has no screen point through BokehJS")
    px, py = _number(point[0]), _number(point[1])
    if px is None or py is None:
        raise ChainFailedError("the editor's frame gave a point that is not a number")
    page.mouse.click(px, py)


def _edit_boxes(page: Any) -> list[tuple[float, float, float, float, str]]:
    """The boxes over the 40x frame now, ``(left, right, top, bottom, text)`` in the figure's units."""
    found = page.evaluate(_IMAGE_BOXES_JS, [IMAGE_FIGURE_NAME])
    boxes: list[tuple[float, float, float, float, str]] = []
    for row in found if isinstance(found, list) else []:
        if isinstance(row, list) and len(row) == 5:
            left, right, top, bottom = (_number(v) for v in row[:4])
            if None not in (left, right, top, bottom):
                boxes.append((left, right, top, bottom, str(row[4])))
    return boxes


def _off_every_box(
    boxes: Sequence[tuple[float, float, float, float, str]], dw: float, dh: float
) -> tuple[float, float]:
    """A point of the frame clear of every box by ``TOOL_EDIT_CLEARANCE`` of its width; a failure when there is none."""
    clear = TOOL_EDIT_CLEARANCE * dw
    sides = TOOL_EDIT_POINTS_A_SIDE + 1
    for row in range(1, sides):
        for col in range(1, sides):
            x, y = dw * col / sides, dh * row / sides
            if not any(
                left - clear <= x <= right + clear
                and min(top, bottom) - clear <= y <= max(top, bottom) + clear
                for left, right, top, bottom, _text in boxes
            ):
                return x, y
    raise ChainFailedError("every point of the editor's frame lies on a box")


def _walk_to_the_cells(
    page: Any,
) -> tuple[str, float, list[tuple[float, float, float, float, str]]]:
    """``N`` (``P`` at the last field) until the 40x frame has boxes: its title, the seconds from the image to the boxes, and the boxes (m5 §41 D11).

    A field may hold no cell the detector finds, and ``TOOL_EDIT_CELLS_TRIES`` fields are tried.
    The clock starts when the title names the field (``_edit_press`` polls it every
    ``TOOL_EDIT_POLL_MS``, which is the figure's resolution). A model that gives no classes is a
    failure said with the line's words, never a wait.
    """
    for _ in range(TOOL_EDIT_CELLS_TRIES):
        title, _took = _edit_press(page, _walk_key(_edit_title(page)))
        seen = time.monotonic()
        while True:
            boxes = _edit_boxes(page)
            if boxes:
                return title, time.monotonic() - seen, boxes
            line = _pane_line(_panes(page), TOOL_EDIT_CELLS_LINE)
            if line.startswith(TOOL_EDIT_NO_CLASSES):
                raise ChainFailedError(f"the editor gave no classes: {line}")
            if line[:1].isdigit():
                break  # the model's answer, with no cell on this field
            if time.monotonic() - seen >= TOOL_DRY_TIMEOUT_S:
                raise ChainFailedError(
                    f"the classes did not come within {TOOL_DRY_TIMEOUT_S} s "
                    f"(the line: {line!r}; the panes: {_ended_words(_panes(page))})"
                )
            page.wait_for_timeout(TOOL_EDIT_POLL_MS)
    raise ChainFailedError(f"no cell was found on {TOOL_EDIT_CELLS_TRIES} fields")


def _wait_for_a_line(
    page: Any,
    name: str,
    pattern: re.Pattern[str],
    accept: Callable[[str], bool],
    what: str,
) -> str:
    """Poll until the line ``pattern`` finds is one ``accept`` takes, within ``TOOL_DRY_TIMEOUT_S``; return it (FM-162)."""
    deadline = time.monotonic() + TOOL_DRY_TIMEOUT_S
    while True:
        line = _pane_line(_panes(page), pattern)
        if accept(line):
            return line
        if time.monotonic() >= deadline:
            raise ChainFailedError(
                f"{name} did not say {what} within {TOOL_DRY_TIMEOUT_S} s "
                f"(the line: {line!r}; the panes: {_ended_words(_panes(page))})"
            )
        page.wait_for_timeout(TOOL_EDIT_POLL_MS)


def _wait_for_the_cells_line(
    page: Any, accept: Callable[[str], bool], what: str
) -> str:
    """``_wait_for_a_line`` on the line of the cell classes."""
    return _wait_for_a_line(page, "the cells line", TOOL_EDIT_CELLS_LINE, accept, what)


def _live_and_back(page: Any) -> list[tuple[str, str]]:
    """``L``, the frame and the light line it changes, ``L`` again, then ``T``: Live as the way to focus the 40x (m5 §36 D11, D12).

    The light line is read while Live goes: a lamp that stays on must not be said to open for
    each frame only.
    """
    page.wait_for_timeout(TOOL_SHORT_SETTLE_MS)
    page.keyboard.press("l")
    title = _wait_for_the_edit_title(
        page, lambda title: TOOL_EDIT_LIVE in title, "Live's frame"
    )
    light = _wait_for_a_line(
        page,
        "the light line",
        TOOL_EDIT_LIGHT,
        lambda line: line.startswith(TOOL_EDIT_LIGHT_LIVE),
        "that Live takes one frame after another",
    )
    page.wait_for_timeout(TOOL_SHORT_SETTLE_MS)
    page.keyboard.press("l")
    ended = _wait_for_the_edit_title(
        page, lambda title: TOOL_EDIT_LIVE_ENDED in title, "Live ended"
    )
    page.wait_for_timeout(TOOL_SHORT_SETTLE_MS)
    page.keyboard.press("t")
    taken = _wait_for_the_edit_title(
        page, lambda title: "; Live" not in title, "the field's frame again"
    )
    return [
        ("L: Live", title),
        ("light line under Live", light),
        ("L: Live ended", ended),
        ("T: the field's frame", taken),
    ]


#: The well picture's screen centre and its x range's width, through BokehJS.
_EDIT_MAP_JS = """([mapName]) => {
  for (const doc of Bokeh.documents) {
    const map = doc.get_model_by_name(mapName);
    if (!map) continue;
    const rect = Bokeh.index.get_one(map).canvas_view.el.getBoundingClientRect();
    return [rect.left + rect.width / 2, rect.top + rect.height / 2,
            map.x_range.end - map.x_range.start];
  }
  return null;
}"""


def _well_picture(page: Any) -> tuple[float, float, float]:
    """The editor's picture of the well: its screen centre and its x range's width, um."""
    found = page.evaluate(_EDIT_MAP_JS, [TOOL_EDIT_MAP_NAME])
    if isinstance(found, list) and len(found) == 3:
        x, y, width = (_number(v) for v in found)
        if x is not None and y is not None and width is not None and width > 0:
            return x, y, width
    raise ChainFailedError(
        f"the well's picture was not found through BokehJS: {found!r}"
    )


def _wheel_the_well_picture(page: Any) -> list[tuple[str, str]]:
    """A wheel notch in and one out over the well's picture: its toolbar is hidden, the wheel must still zoom (m5 §38 D3.4)."""
    x, y, before = _well_picture(page)
    page.mouse.move(x, y)
    page.mouse.wheel(0, TOOL_MAP_WHEEL_DELTA)
    page.wait_for_function(
        _MAP_WIDTH_JS, arg=[TOOL_EDIT_MAP_NAME, before * 0.99, False]
    )
    zoomed = _well_picture(page)[2]
    page.mouse.wheel(0, -TOOL_MAP_WHEEL_DELTA)
    page.wait_for_function(_MAP_WIDTH_JS, arg=[TOOL_EDIT_MAP_NAME, zoomed * 1.01, True])
    after = _well_picture(page)[2]
    return [
        (
            "wheel over the well's picture, x range",
            f"{before:.0f} um, then {zoomed:.0f} um in, {after:.0f} um out",
        )
    ]


def _act_tool_edit_cells(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """The classes of a 40x frame, then ``C``, a click on a box, a click off every box and ``V`` (m5 §41 D11).

    The model is the fake server of ``ui_snap_dark.py``. The frame's title is read before the
    clicks and after ``V``: in the cells mode no click may move the field. The mode is left off,
    so that ``tool-edit-moved``'s click recentres as before.
    """
    walked, took, boxes = _walk_to_the_cells(page)
    drawn = _wait_for_the_cells_line(
        page, lambda line: line[:1].isdigit(), "the model's counts"
    )
    title = _edit_title(page)
    page.wait_for_timeout(TOOL_SHORT_SETTLE_MS)
    page.keyboard.press("c")
    on = _wait_for_the_cells_line(
        page, lambda line: TOOL_EDIT_CELLS_HINT in line, "the hint of the cells mode"
    )
    left, right, top, bottom, _text = boxes[0]
    page.wait_for_timeout(TOOL_SHORT_SETTLE_MS)
    _click_on_the_frame(page, (left + right) / 2.0, (top + bottom) / 2.0)
    changed = _wait_for_the_cells_line(
        page, lambda line: "; 1 changed by you" in line, "one change"
    )
    dw, dh, _sent = _frame_extent(page)
    page.wait_for_timeout(TOOL_SHORT_SETTLE_MS)
    _click_on_the_frame(page, *_off_every_box(boxes, dw, dh))
    added = _wait_for_the_cells_line(
        page, lambda line: "; 2 changed by you" in line, "a cell added"
    )
    page.wait_for_timeout(TOOL_SHORT_SETTLE_MS)
    page.keyboard.press("v")
    accepted = _wait_for_the_cells_line(
        page,
        lambda line: TOOL_EDIT_CHECKED.search(line) is not None,
        "checked",
    )
    after = _edit_title(page)
    if after != title:
        raise ChainFailedError(
            f"a click or V in the cells mode moved the field: {title!r}, then {after!r}"
        )
    page.wait_for_timeout(TOOL_SHORT_SETTLE_MS)
    texts = ", ".join(box[4] for box in _edit_boxes(page))
    page.keyboard.press("c")
    off = _wait_for_the_cells_line(
        page, lambda line: TOOL_EDIT_CELLS_HINT not in line, "the mode off"
    )
    _mouse_away(page)
    return [
        ("field walked to", walked),
        ("image to boxes in the browser", f"{took:.2f} s"),
        ("the model's", drawn),
        ("in the mode", on),
        ("after a click on a box", changed),
        ("after a click off every box", added),
        ("after V", accepted),
        ("mode off", off),
        ("boxes", texts),
        ("title after the clicks", f"unchanged: {after}"),
        *_edit_readings(page),
    ]


def _act_tool_edit(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """Press *Look at the fields at the 40x*, wait for the first field's frame, time ``N`` in the browser cold and warm (m5 §36 D15), then Live and the wheel.

    Then ``L``, ``L`` again and ``T`` (``_live_and_back``), and a wheel notch over the well's
    picture and back (``_wheel_the_well_picture``): what a person focusing the 40x presses, which
    no other state does.

    The choice's own view first (*The fields*) when the shift's states left the second one up.
    The key to image is Playwright's ``keyboard.press`` to the frame's title naming the next
    field: the first press (cold), then ``TOOL_EDIT_WARM_PRESSES`` more, whose median is the
    warm figure; ``P`` at the list's last field, so that every press changes the field.
    """
    fields = _group_button(page, TOOL_SHIFT_SWITCH_CLASS, TOOL_THE_FIELDS)
    if fields.count() and fields.first.is_visible():
        fields.first.click()
        page.wait_for_timeout(TOOL_SHORT_SETTLE_MS)
    started = time.monotonic()
    _tool_button(page, TOOL_WALK).click()
    first = _wait_for_the_edit_title(page, lambda title: True, "a field's frame")
    walked_s = time.monotonic() - started
    times: list[float] = []
    title = first
    for _ in range(1 + TOOL_EDIT_WARM_PRESSES):
        title, took = _edit_press(page, _walk_key(title))
        times.append(took)
    live = _live_and_back(page)
    wheel = _wheel_the_well_picture(page)
    _mouse_away(page)
    return [
        ("first field", f"{first} ({walked_s:.2f} s from the press)"),
        ("key to image in the browser", key_to_image_text(times)),
        ("each press", ", ".join(f"{t:.2f}" for t in times) + " s"),
        *live,
        *wheel,
        *_edit_readings(page),
    ]


def _act_tool_edit_moved(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """``N``, a click ``TOOL_EDIT_CLICK_PX`` camera pixels right of the frame's centre, ``D``, ``A``, then the well's first field again (m5 §36 D15), then an arrow after another step is picked (m5 §39 D5).

    The click is put on the frame through BokehJS (``_IMAGE_POINT_JS``): the frame's centre in the
    figure's units plus the offset, a camera pixel being ``dw`` over the width sent (the visit's
    frame is sent whole). ``A`` adds a field where the stage is, which ``D`` took to the next
    field: an overlap the picture draws in red. ``P`` then walks back until the title names field
    1, bounded by the list's length.

    Last, the step's button ``50 um`` is clicked and ``ArrowRight`` pressed while it has the focus:
    the one thing the unit tests cannot see, since a focused select swallowed the arrows and only a
    browser has a focus (FM-161). ``Z`` and ``10 um`` then put the field and the step back.
    """
    steps: list[tuple[str, str]] = []
    title, _took = _edit_press(page, _walk_key(_edit_title(page)))
    steps.append(("N", title))
    page.wait_for_timeout(TOOL_SHORT_SETTLE_MS)
    dw, dh, sent = _frame_extent(page)
    _click_on_the_frame(page, dw / 2.0 + TOOL_EDIT_CLICK_PX * dw / sent, dh / 2.0)
    title = _wait_for_the_edit_title(
        page, lambda title: TOOL_EDIT_MOVED in title, "the field moved by the click"
    )
    steps.append(("click", title))
    title, _took = _edit_press(page, "d")
    steps.append(("D", title))
    page.wait_for_timeout(TOOL_SHORT_SETTLE_MS)
    page.keyboard.press("a")
    title = _wait_for_the_edit_title(
        page, lambda title: TOOL_EDIT_ADDED in title, "the field added"
    )
    steps.append(("A", title))
    shown = TOOL_EDIT_TITLE.search(title)
    bound = int(shown.group(3)) if shown is not None else 0
    for _ in range(bound):
        if shown is not None and shown.group(2) == "1":
            break
        title, _took = _edit_press(page, "p")
        shown = TOOL_EDIT_TITLE.search(title)
    steps.append(("P to the first", title))
    _tool_button(page, TOOL_EDIT_BIG_STEP).click()
    title, _took = _edit_press(page, "ArrowRight")
    steps.append(("arrow after the step", title))
    _require_the_step(title, float(TOOL_EDIT_BIG_STEP.split()[0]))
    _edit_press(page, "z")
    _tool_button(page, TOOL_EDIT_DEFAULT_STEP).click()
    _mouse_away(page)
    return [*steps, *_edit_readings(page)]


def _act_tool_edit_620(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """The editor at 1280 x 620, the stand's window: every button, the step, the problems' line and Save lie in it (m5 §39), the time line a scroll away (m5 §36 D15).

    The viewport shrinks and the page is read as it is; a failure puts the viewport back at once
    (``drive_tool`` does as well).
    """
    try:
        _short_page(page)
        page.wait_for_timeout(TOOL_SHORT_SETTLE_MS)
        _mouse_away(page)
        return _edit_readings(page)
    except BaseException:
        with contextlib.suppress(Exception):
            _after_short(page, stand)
        raise


def _panes(page: Any) -> list[str]:
    """The page's text panes that say something, as the page draws them (the tool's lines are ``pre`` elements), the header's state chip left out.

    The chip is a pane before the strip (m5 §30.15 D98), and the walks read the strip as the
    first pane (``_wait_for_the_lock``) and the recipe's own words as those after it
    (``_ended_words``): with the chip in the list the lock was waited for 240 s in the chip's
    words (this state's first run under #1042).
    """
    return [
        text
        for text in (t.strip() for t in page.locator("pre").all_inner_texts())
        if text and text not in TOOL_CHIP_WORDS
    ]


def _is_visible(page: Any, label: str) -> bool:
    """Whether the tool's button named ``label`` is drawn now: no wait, and ``False`` for a button that is not on the page."""
    return bool(_tool_button(page, label).first.is_visible())


def _ended_words(panes: Sequence[str]) -> str:
    """What the page's panes say once the recipe ended, after the header's strip: each pane's lines joined by `` / ``, the panes by `` | ``."""
    return " | ".join(" / ".join(t.splitlines()) for t in panes[1:])


def _wait_dry(page: Any, what: str, found: Callable[[list[str]], bool]) -> list[str]:
    """Poll the page until ``found(panes)``, within ``TOOL_DRY_TIMEOUT_S``; return the panes that satisfied it (#859).

    A page that went to its ended screen (the one button *Try again*) is a failure said at once
    with the panes it draws, which hold the recipe's own words (a calibration that was not kept,
    a profile with no objectives), never a wait of the whole bound for a text that will not
    come. The bound's own failure says what the panes held. Never a fixed delay (FM-162).
    """
    deadline = time.monotonic() + TOOL_DRY_TIMEOUT_S
    while True:
        panes = _panes(page)
        if found(panes):
            return panes
        if _is_visible(page, TOOL_TRY_AGAIN):
            raise ChainFailedError(
                f"the tool's recipe ended on its ended screen while the page waited for {what}: "
                + _ended_words(panes)
            )
        if time.monotonic() >= deadline:
            raise ChainFailedError(
                f"{what} did not appear within {TOOL_DRY_TIMEOUT_S} s (the panes: "
                + _ended_words(panes)
                + ")"
            )
        page.wait_for_timeout(TOOL_DRY_POLL_MS)


def _mouse_away(page: Any) -> None:
    """Rest the mouse by the viewport's bottom-right corner, no click: a hover tooltip (``C5``, measured over the last tap) hides a well's ring otherwise."""
    size = page.viewport_size
    width = size["width"] if isinstance(size, dict) else VIEWPORT_WIDTH_PX
    height = size["height"] if isinstance(size, dict) else VIEWPORT_HEIGHT_PX
    page.mouse.move(width - TOOL_MOUSE_MARGIN_PX, height - TOOL_MOUSE_MARGIN_PX)


def _tool_button_line(page: Any) -> str:
    """The tool's one button as the page draws it: ``<label> (enabled)``, ``<label> (disabled)``, ``none`` for a screen with no button, or ``?`` when the browser refuses the read (#859).

    The done screen's *Start a new plate* is read too, and said to be the screen's own button
    (``TOOL_DONE_BUTTON_NOTE``): it makes the next plate's document and is not a step of the
    recipe, so ``none`` for a done screen that draws it would be false (#910).
    """
    try:
        for label in TOOL_BUTTON_LABELS:
            button = _tool_button(page, label).first
            if button.is_visible():
                line = f"{label} ({'enabled' if button.is_enabled() else 'disabled'})"
                return (
                    f"{line}, {TOOL_DONE_BUTTON_NOTE}"
                    if label == TOOL_NEW_PLATE
                    else line
                )
    except Exception:
        return "?"
    return "none"


def _act_tool_closed(page: Any, stand: Stand) -> None:
    """The tool as it opens, the stand closed (m5 §30.2 D11): nothing to do, ``drive_tool`` loaded the page."""


def _act_tool_closed_short(page: Any, stand: Stand) -> None:
    """The same page at 1280 x 620, the height of the owner's walk (m5 §17.2 D12): its lead, its button and the top of its map."""
    _short_page(page)


def _recipe_shown(page: Any) -> str:
    """The label the plate screen's recipe select shows, read through Playwright's locator (the widget lives in a shadow root, which ``document.querySelector`` does not enter)."""
    shown = page.locator(f".{TOOL_RECIPE_CLASS} select").evaluate(
        "s => s.selectedOptions[0].label"
    )
    return shown if isinstance(shown, str) else "?"


def _choose_the_recipe(page: Any, title: str) -> None:
    """Choose ``title`` in the plate screen's recipe select, rest for the server to take it, and say so when the select shows another recipe (timelapse D35).

    A choice the server refuses puts the select back to the recipe the page holds
    (``ToolView._sync_recipe``), so a read after the rest shows what the server holds, not what
    the browser was told.
    """
    page.locator(f".{TOOL_RECIPE_CLASS} select").select_option(label=title)
    page.wait_for_timeout(SETTLE_MS)
    shown = _recipe_shown(page)
    if shown != title:
        raise ChainFailedError(
            f"the recipe select shows {shown!r} after {title!r} was chosen in it"
        )


def _act_tool_recipe(page: Any, stand: Stand) -> None:
    """The closed plate screen with the time-lapse recipe chosen in its select (timelapse D35, D36); ``_after_tool_recipe`` chooses the first recipe again, so that the next state goes on as it did."""
    _choose_the_recipe(page, TOOL_RECIPE_LAPSE)
    _mouse_away(page)


def _after_tool_recipe(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """The select's options and the one it shows, then the first recipe chosen again, so that ``tool-wells`` goes on as it did."""
    options = page.locator(f".{TOOL_RECIPE_CLASS} option").all_inner_texts()
    readings = [
        ("recipe options", ", ".join(t.strip() for t in options)),
        ("recipe shown", _recipe_shown(page)),
        *_after_tool_dry(page, stand),
    ]
    _choose_the_recipe(page, TOOL_RECIPE_NIS)
    return readings


def _is_lacks_headline(text: str) -> bool:
    """Whether a pane is the card's headline, ``<title> cannot run on this stand``, and not the press's outcome line, which says the same words and a colon after them (``Run the recipe: ...``)."""
    return text.strip().endswith(TOOL_LACKS_PART)


def _lacks_headline(page: Any) -> Any:
    """The card's headline pane, found by what ends it (``_is_lacks_headline``): the outcome line of a refused press holds the same words in the middle."""
    return page.locator("pre").filter(
        has_text=re.compile(rf"{re.escape(TOOL_LACKS_PART)}\s*$")
    )


def _act_tool_lacks(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """The tool of a stand whose recipe is refused (m5 §35 D6, #868): the card that names what the stand lacks, and no button.

    The plain demo's profile lacks what the recipe reads, so its page opened on the card and
    there is nothing to press. On a stand that lacks only what its devices say (``demo-zeiss``'s
    one-shot autofocus), the page offers *Connect the stand*, whose press opens the stand and
    judges the recipe on it; the card then follows on the next refresh. The wait is for the
    card's own headline (FM-162), bounded by ``TOOL_DRY_TIMEOUT_S``; the ended screen is a
    failure said with its words. Returns the card's lines: the headline, each lack, the closing
    step when the stand can run another recipe (``Choose "..." in the Recipe list``, m5 §38 D3.5)
    and the why.
    """
    if _is_visible(page, TOOL_CONNECT):
        _tool_button(page, TOOL_CONNECT).click()
    panes = _wait_dry(
        page,
        f"the card that says what the stand lacks ({TOOL_LACKS_PART!r})",
        lambda found: any(_is_lacks_headline(text) for text in found),
    )
    at = next(i for i, text in enumerate(panes) if _is_lacks_headline(text))
    # The card ends with its why; the closing step, when there is one, is between the lacks and it.
    end = next(
        (i for i in range(at, len(panes)) if panes[i].startswith(TOOL_WHY_START)),
        at + 2,
    )
    _mouse_away(page)
    return [
        (
            "lacks card",
            " | ".join(" / ".join(text.splitlines()) for text in panes[at : end + 1]),
        )
    ]


def _after_tool_lacks(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """After the card's photograph: the buttons the page drew (none: nothing could change what the stand lacks) and whether the recipe select still offers choosing (the run document holds no stamp)."""
    return [
        *_after_tool_dry(page, stand),
        (
            "recipe select",
            _tool_widget_state(page, f".{TOOL_RECIPE_CLASS}"),
        ),
    ]


def _tool_widget_state(page: Any, selector: str) -> str:
    """``shown``, ``hidden`` or ``not on the page`` for the first element ``selector`` finds."""
    try:
        found = page.locator(selector)
        if found.count() == 0:
            return "not on the page"
        return "shown" if found.first.is_visible() else "hidden"
    except Exception:
        return "?"


def _act_tool_wells(page: Any, stand: Stand) -> None:
    """*Connect the stand*, ``96-well`` in the list, ``TOOL_DRY_WELLS`` tapped on the large map, the mouse moved off it (D11).

    The plate screen with two wells chosen: the button waits for the wells and says so. Each wait
    is for what the server draws (FM-162), bounded by ``TOOL_DRY_TIMEOUT_S``: the stand does not
    move in a dry run.
    """
    _tool_button(page, TOOL_CONNECT).click()
    _tool_button(page, TOOL_PLATE_ON).wait_for(timeout=_dry_timeout_ms())
    page.get_by_label(TOOL_PLATE_LABEL, exact=True).select_option(
        label=stand.sample.plate
    )
    page.wait_for_timeout(SETTLE_MS)
    _tool_tap_wells(page, TOOL_DRY_WELLS)
    _mouse_away(page)


def _type_the_folder(page: Any, folder: Path) -> None:
    """Type ``folder`` in the plate screen's row and press *Use this folder*, with no Enter (m5 §33 D13).

    ``fill`` sends the input's own event for the text and nothing else: no Enter, and the press
    that follows is the first thing that takes the focus from the box. What the server reads is
    then ``value_input`` (the text as typed), not ``value`` (which follows on blur or Enter): a
    page that read the wrong one would say *Type the folder this plate is written to* here.
    Playwright's click waits for the button to be enabled, which the server does on the typing.
    """
    page.locator(f".{TOOL_FOLDER_CLASS} input").first.fill(str(folder))
    _tool_button(page, TOOL_USE_FOLDER).click()


def _wait_for_file(page: Any, path: Path) -> None:
    """Poll for ``path`` within ``TOOL_DRY_TIMEOUT_S``: the plate's question is stamped on the new document by a worker, a moment after the page says where the files go (FM-162)."""
    deadline = time.monotonic() + TOOL_DRY_TIMEOUT_S
    while not path.is_file():
        if time.monotonic() >= deadline:
            raise ChainFailedError(
                f"{path} was not written within {TOOL_DRY_TIMEOUT_S} s of the folder being used"
            )
        page.wait_for_timeout(TOOL_DRY_POLL_MS)


def _act_tool_folder_refused(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """The folder of the stand's own data typed and used: the red line, the folder it suggests, and nothing made (m5 §33 D13).

    That folder holds the calibration the seed kept, so the check refuses it for holding files;
    the line is waited for by what every such refusal says. The document in use does not change:
    no ``run.json`` appears in the folder typed, which the readings say.
    """
    kept = Path(stand.env[_STAND_DATA_ENV])
    _type_the_folder(page, kept)
    panes = _wait_dry(
        page,
        "the refusal of a folder that holds files",
        lambda found: any(TOOL_FOLDER_REFUSED_PART in text for text in found),
    )
    line = next(text for text in panes if TOOL_FOLDER_REFUSED_PART in text)
    _mouse_away(page)
    return [
        ("typed", str(kept)),
        ("folder line", " | ".join(line.splitlines())),
        ("run.json made in it", "yes" if (kept / "run.json").exists() else "no"),
    ]


def _is_used_line(text: str, folder: Path) -> bool:
    """Whether ``text`` is the line of ``folder`` used: the suggestion's own line, left by the state before, is another folder's (m5 §38 D3.3)."""
    return text.startswith(TOOL_FOLDER_USED_START) and folder.name in text


def _act_tool_folder_used(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """A new folder inside the run folder typed and used: the line with the free space, the row showing the folder, the plate's question stamped there (m5 §33 D13).

    The wells chosen by ``tool-wells`` stay chosen (D5), so ``tool-focus`` goes on from here in
    the new folder.
    """
    folder = stand.run_doc.parent / TOOL_FOLDER_NEW
    _type_the_folder(page, folder)
    panes = _wait_dry(
        page,
        "the line of a folder used",
        lambda found: any(_is_used_line(text, folder) for text in found),
    )
    line = next(text for text in panes if _is_used_line(text, folder))
    _wait_for_file(page, folder / "run.json")
    _mouse_away(page)
    return [
        ("typed", str(folder)),
        ("folder line", " | ".join(line.splitlines())),
        ("run.json made in it", "yes"),
    ]


def _act_tool_focus(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """*The plate is on: go on*, the focus screen, *Live* and a frame (D11); the view stays reduced and Live goes.

    A dry run's frame is noise (measured: ``512x512 uint16 ... min 654, max 947``): it shows that a
    frame is drawn, not what the cells look like. Returns the frame's title.
    """
    _tool_button(page, TOOL_PLATE_ON).click()
    _wait_dry(
        page,
        f"the button {TOOL_FOCUSED!r}",
        lambda panes: _is_visible(page, TOOL_FOCUSED),
    )
    _tool_button(page, "Live").click()
    title = _wait_new_frame(page, TOOL_NO_FRAME_YET, _dry_timeout_ms())
    _mouse_away(page)
    return [("image title", title)]


def _act_tool_dry_end(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """*In focus: go on* with Live going (the tool ends Live itself, m5 §30 D6), then the done screen of the dry run (D11).

    The recipe runs every step that a dry run can make and ends after ``map`` (about 1.5 s,
    measured). The wait is for the recipe's own line (``TOOL_DRY_END``); the ended screen is a
    failure said with its words. Returns the done line.
    """
    _tool_button(page, TOOL_FOCUSED).click()
    panes = _wait_dry(
        page,
        "the dry run's end",
        lambda found: any(t.startswith(TOOL_DRY_END) for t in found),
    )
    line = next(t for t in panes if t.startswith(TOOL_DRY_END))
    return [("done line", " | ".join(line.splitlines()))]


def _act_tool_focus_short(page: Any, stand: Stand) -> None:
    """The focus screen of ``tool-focus`` at 1280 x 620, the stand's height (#911): Live still goes."""
    _short_page(page)


def _whole_plate_drawn(page: Any) -> str:
    """How many *Whole plate* buttons the page draws now (a hidden one is not in the accessibility tree): a screen has one (#911), or ``?``."""
    try:
        return str(_tool_button(page, WHOLE_PLATE_LABEL).count())
    except Exception:
        return "?"


def _after_tool_dry(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """After a dry-run state's photograph: which of the tool's buttons the page drew and whether it was enabled."""
    return [("button", _tool_button_line(page))]


def _suggestion_label(page: Any) -> str | None:
    """The suggestion button's words while it is drawn, else ``None`` (m5 §38 D3.3)."""
    found = page.locator(f".{TOOL_SUGGESTION_CLASS} button")
    if found.count() == 0 or not found.first.is_visible():
        return None
    return " ".join(found.first.inner_text().split())


def _suggestion_state(page: Any) -> str:
    """The suggestion button as the page draws it: its label, or ``not on the page`` (``?`` when the page does not answer)."""
    try:
        label = _suggestion_label(page)
    except Exception:
        return "?"
    return "not on the page" if label is None else label


def _after_tool_folder(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """The plate button read, and what the folder row holds after the press: the text, as the browser shows it (m5 §33 D13)."""
    box = page.locator(f".{TOOL_FOLDER_CLASS} input")
    shown = box.first.input_value() if box.count() else "not on the page"
    return [
        *_after_tool_dry(page, stand),
        ("folder row", shown),
        (
            f"{TOOL_USE_FOLDER} button",
            _tool_button_state(page, TOOL_USE_FOLDER),
        ),
        ("suggestion button", _suggestion_state(page)),
    ]


def _after_tool_folder_refused(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """The folder facts, then the suggestion button pressed as an operator presses it (m5 §38 D3.3, #1072's F4).

    The press is proved through the browser too (FM-161): a handler that works on a direct call
    and fails in a session passes every unit test. It types the suggested folder and runs *Use
    this folder*'s own check, so the line of a folder used names the suggestion, and the plate's
    question is stamped in it (the next state waits for the file, as ``tool-folder-used`` does).
    A refusal that offers no button is a state not reached: the walk cannot press what is not there.
    """
    readings = _after_tool_folder(page, stand)
    label = _suggestion_label(page)
    if label is None or not label.startswith(TOOL_SUGGESTION_VERB):
        raise ChainFailedError(
            f"the refusal of a folder that holds files offered no suggestion button (read: {label!r})"
        )
    name = label.removeprefix(TOOL_SUGGESTION_VERB)
    page.locator(f".{TOOL_SUGGESTION_CLASS} button").first.click()
    _wait_dry(
        page,
        "the line of the suggested folder used",
        lambda found: any(
            text.startswith(TOOL_FOLDER_USED_START) and name in text for text in found
        ),
    )
    kept = Path(stand.env[_STAND_DATA_ENV])
    _wait_for_file(page, kept / name / "run.json")
    _mouse_away(page)
    return [
        *readings,
        ("suggestion pressed", f"{name} is in use, and its run.json is made"),
        ("suggestion button after", _suggestion_state(page)),
    ]


def _tool_button_state(page: Any, label: str) -> str:
    """``enabled``, ``disabled`` or ``not on the page`` for the tool's button named ``label``."""
    try:
        button = _tool_button(page, label).first
        if not button.is_visible():
            return "not on the page"
        return "enabled" if button.is_enabled() else "disabled"
    except Exception:
        return "?"


def _after_tool_dry_end(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """The button read, and the done screen's line of where the plate was written, whole (m5 §33 D13)."""
    panes = _panes(page)
    written = next((t for t in panes if t.startswith(TOOL_WRITTEN_TO)), None)
    return [
        *_after_tool_dry(page, stand),
        (
            "written line",
            "not on the page" if written is None else " | ".join(written.splitlines()),
        ),
    ]


def _after_tool_focus(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """The button read, and how many *Whole plate* buttons the focus screen draws (one, #911)."""
    return [
        *_after_tool_dry(page, stand),
        ("Whole plate buttons", _whole_plate_drawn(page)),
    ]


def _after_tool_focus_short(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """``_after_tool_focus`` at the short height, then the run's viewport again, so that ``tool-dry-end`` starts as the others did."""
    readings = _after_tool_focus(page, stand)
    _after_short(page, stand)
    return readings


def _after_tool_closed_short(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """The button read at the short height, then the run's viewport again, so that ``tool-wells`` starts as the others did."""
    readings = _after_tool_dry(page, stand)
    _after_short(page, stand)
    return readings


#: The strip's condenser part (m5 §31 D1): between two of the strip's own ``|``, so that the
#: line of the condenser's outcome (``condenser set: ...``), which has none before it, is not it.
_STRIP_CONDENSER = re.compile(r" \| (condenser [^|]+?) \| ")


def strip_condenser_part(panes: Sequence[str]) -> str | None:
    """The strip's ``condenser <label>`` part, from the first pane that holds one; ``None`` when no pane does (a stand with no condenser, or a read that failed)."""
    for pane in panes:
        found = _STRIP_CONDENSER.search(pane)
        if found is not None:
            return found.group(1)
    return None


def strip_condenser_fact(before: str | None, after: str | None) -> str:
    """The strip's condenser part before and after a press, and whether it is the same: ``yes`` or ``no`` only when both were read, else ``?``, and a part not drawn is ``none``, never a guess."""
    same = (
        "?" if before is None or after is None else ("yes" if before == after else "no")
    )
    return f"{before or 'none'} before, {after or 'none'} after; unchanged: {same}"


def _act_tool_focus_condenser(page: Any, stand: Stand) -> list[tuple[str, str]]:
    """At 1280 x 620: pick a position other than the one the condenser select shows, press *Set condenser* and wait for the line a dry run gives (m5 §31 D12).

    The row, the button, the line and the two maps must lie in the stand's window together: the
    line takes its 20 px only once it holds a text, so the photograph is the state's point. A dry
    run sets nothing, so the strip's condenser part must not change and the select keeps the pick
    (the reading did not change, m5 §31 D3). The wait is for the line's own words (FM-162),
    bounded by ``TOOL_DRY_TIMEOUT_S``; the ended screen is a failure said with its words.
    """
    _short_page(page)
    select = page.locator(f".{TOOL_CONDENSER_CLASS} select")
    if select.count() == 0 or not select.first.is_visible():
        raise ChainFailedError(
            "the focus screen draws no condenser select: the stand reads no condenser, "
            "or the row is not shown"
        )
    options = [
        text.strip()
        for text in select.first.locator("option").all_inner_texts()
        if text.strip()
    ]
    shown = str(select.first.evaluate(_SELECTED_OPTION_JS)).strip()
    others = [option for option in options if option != shown]
    if not others:
        raise ChainFailedError(
            f"the condenser select offers no position but the one it shows ({shown!r})"
        )
    chosen = others[0]
    before = strip_condenser_part(_panes(page))
    select.first.select_option(label=chosen)
    _tool_button(page, TOOL_SET_CONDENSER).click()
    expected = (
        f"{TOOL_CONDENSER_OUTCOME}[dry-run] would set the condenser to {chosen!r}"
    )
    panes = _wait_dry(
        page,
        f"the line {expected!r}",
        lambda found: any(pane.startswith(expected) for pane in found),
    )
    line = next(pane for pane in panes if pane.startswith(expected))
    still = str(select.first.evaluate(_SELECTED_OPTION_JS)).strip()
    return [
        (
            "condenser pick",
            f"{chosen!r} over {shown!r}; the select shows {still!r} after",
        ),
        ("condenser line", " | ".join(line.splitlines())),
        ("strip condenser", strip_condenser_fact(before, strip_condenser_part(panes))),
    ]


TOOL_ACTIONS = {
    "tool-focus-enlarged": _act_tool_focus_enlarged,
    "tool-lock-refused": _act_tool_lock_refused,
    "tool-ask-plane": _act_tool_ask_plane,
    "tool-going-scan": _act_tool_going_scan,
    "tool-well-mosaic": _act_tool_well_mosaic,
    "tool-going-offline": _act_tool_going_offline,
    "tool-choice": _act_tool_choice,
    "tool-choice-band": _act_tool_choice_band,
    "tool-shift": _act_tool_shift,
    "tool-shift-620": _act_tool_shift_620,
    "tool-edit": _act_tool_edit,
    "tool-edit-cells": _act_tool_edit_cells,
    "tool-edit-moved": _act_tool_edit_moved,
    "tool-edit-620": _act_tool_edit_620,
    "tool-closed": _act_tool_closed,
    "tool-closed-short": _act_tool_closed_short,
    "tool-recipe": _act_tool_recipe,
    "tool-lacks": _act_tool_lacks,
    "tool-wells": _act_tool_wells,
    "tool-folder-refused": _act_tool_folder_refused,
    "tool-folder-used": _act_tool_folder_used,
    "tool-focus": _act_tool_focus,
    "tool-focus-short": _act_tool_focus_short,
    "tool-focus-condenser": _act_tool_focus_condenser,
    "tool-dry-end": _act_tool_dry_end,
    "tool-lapse-plate": _act_tool_lapse_plate,
    "tool-lapse-focus": _act_tool_lapse_focus,
    "tool-lapse-going": _act_tool_lapse_going,
    "tool-halted": _act_tool_halted,
    "tool-marks": _act_tool_marks,
    "tool-marks-620": _act_tool_marks_620,
    "tool-mark-visited": _act_tool_mark_visited,
    "tool-mark-keys": _act_tool_mark_keys,
    "tool-mark-driven": _act_tool_mark_driven,
    "tool-lapse-imaging": _act_tool_lapse_imaging,
    "tool-lapse-end": _act_tool_lapse_end,
}
#: What a tool state does after its photograph. ``tool-focus-enlarged`` and ``tool-going-scan`` end
#: their walk (the second reads the screen at 620 px first); the dry-run states say which button the
#: page drew (``tool-focus`` and ``tool-focus-short`` the *Whole plate* buttons too); the two short
#: ones put the viewport back.
TOOL_AFTER_ACTIONS = {
    "tool-focus-enlarged": _after_tool_focus_enlarged,
    "tool-lock-refused": _after_tool_lock_refused,
    "tool-ask-plane": _after_tool_ask_plane,
    "tool-going-scan": _after_tool_going_scan,
    "tool-well-mosaic": _after_tool_well_mosaic,
    "tool-going-offline": _after_tool_going_offline,
    "tool-choice": _after_tool_choice,
    "tool-choice-band": _after_tool_choice,
    "tool-shift": _after_tool_choice,
    "tool-shift-620": _after_tool_shift_620,
    "tool-edit": _after_tool_choice,
    "tool-edit-cells": _after_tool_choice,
    "tool-edit-moved": _after_tool_choice,
    "tool-edit-620": _after_tool_shift_620,
    "tool-closed": _after_tool_dry,
    "tool-closed-short": _after_tool_closed_short,
    "tool-recipe": _after_tool_recipe,
    "tool-lacks": _after_tool_lacks,
    "tool-wells": _after_tool_dry,
    "tool-folder-refused": _after_tool_folder_refused,
    "tool-folder-used": _after_tool_folder,
    "tool-focus": _after_tool_focus,
    "tool-focus-short": _after_tool_focus_short,
    "tool-focus-condenser": _after_tool_focus_short,
    "tool-dry-end": _after_tool_dry_end,
    "tool-lapse-plate": _after_tool_lapse_plate,
    "tool-lapse-focus": _after_tool_lapse_focus,
    "tool-lapse-going": _after_tool_lapse_going,
    "tool-halted": _after_tool_halted,
    "tool-marks": _after_tool_marks,
    "tool-marks-620": _after_tool_marks_620,
    "tool-mark-visited": _after_tool_mark_visited,
    "tool-mark-keys": _after_tool_mark_keys,
    "tool-mark-driven": _after_tool_mark_driven,
    "tool-lapse-imaging": _after_tool_lapse_imaging,
    "tool-lapse-end": _after_tool_lapse_end,
}


def _tool_parts(page: Any, state: str) -> list[tuple[str, Any]]:
    """The tool's parts that must be in the window, by name: the header's STOP and, by the screen, the button, the figures, the Z row, the lock or the done line.

    The figures are the ones **drawn** (``.bk-Figure:visible``): the page holds the plate
    screen's big map hidden on the other screens, and the first figure of the page is then it,
    which has no box (measured: four figures, three visible, on the focus screen). On the focus
    screen the three are the whole plate, the zoom and the frame, in that order.
    """
    stop = ("STOP", page.get_by_role("button", name="STOP"))
    figures = page.locator(".bk-Figure:visible")
    if state == "tool-focus-enlarged":
        return [
            stop,
            ("image", page.locator(".bk-Figure").last),
            ("Z +1", _tool_button(page, TOOL_Z_UP_1)),
            ("Lock the autofocus", _tool_button(page, TOOL_LOCK)),
        ]
    chip = ("state chip", page.locator(f".{TOOL_MODE_CHIP_CLASS}").first)
    panel = ("state panel", page.locator(f".{TOOL_STATE_PANEL_CLASS}:visible").first)
    if state == "tool-ask-plane":
        # The chip and the card above the two buttons and the two maps, and the Z row and the
        # lock beside the frame: all of it in the stand's 620 px window, no scroll (m5 §30.15 D107).
        return [
            stop,
            chip,
            panel,
            (TOOL_FOCUSED, _tool_button(page, TOOL_FOCUSED)),
            (TOOL_FOCUS_AGAIN, _tool_button(page, TOOL_FOCUS_AGAIN)),
            ("whole plate", figures.nth(0)),
            ("zoom", figures.nth(1)),
            ("image", figures.nth(2)),
            ("Z +1", _tool_button(page, TOOL_Z_UP_1)),
            ("Lock the autofocus", _tool_button(page, TOOL_LOCK)),
        ]
    if state == "tool-going-offline":
        # The working panel: the recipe's line, the still line, the bar and the words.
        return [
            stop,
            chip,
            panel,
            ("whole plate", figures.nth(0)),
            ("zoom", figures.nth(1)),
            ("image", figures.nth(2)),
        ]
    if state == "tool-going-scan":
        return [
            stop,
            chip,
            panel,
            ("Whole plate button", _tool_button(page, WHOLE_PLATE_LABEL)),
            (ENLARGE_LABEL, _tool_button(page, ENLARGE_LABEL)),
            ("whole plate", figures.nth(0)),
            ("zoom", figures.nth(1)),
            ("image", figures.nth(2)),
        ]
    if state in TOOL_SHIFT_STATES:
        # The left column as the choice's, the image's bar (the switch, the edge's select and the
        # toggle), the picture and the three lines under it, all in the window (m5 §37 D9).
        return [
            stop,
            (TOOL_SAVE_LIST, _tool_button(page, TOOL_SAVE_LIST)),
            ("band input", page.locator(f".{TOOL_BAND_CLASS}").first),
            (TOOL_CHOOSE_AGAIN, _tool_button(page, TOOL_CHOOSE_AGAIN)),
            ("shift switch", page.locator(f".{TOOL_SHIFT_SWITCH_CLASS}").first),
            ("edge select", page.locator(f".{TOOL_SHIFT_EDGE_CLASS}").first),
            ("shift toggle", page.locator(f".{TOOL_SHIFT_APPLIED_CLASS}").first),
            ("picture", figures.last),
            ("legend", page.locator("pre").filter(has_text=TOOL_SHIFT_LEGEND)),
            ("edge words", page.locator("pre").filter(has_text=TOOL_SHIFT_WORDS)),
            ("hint", page.locator("pre").filter(has_text=TOOL_SHIFT_HINT)),
        ]
    if state in TOOL_EDIT_STATES:
        # The editor's column: the well's picture, every button, the step, the lines under
        # them, Save and the way back, and the 40x frame on the right (m5 §36 D1, D15, §39).
        lines = page.locator("pre")
        return [
            stop,
            ("card", lines.filter(has_text=TOOL_EDIT_CARD_HEADLINE)),
            ("well picture", page.locator(".bk-Figure:visible").first),
            *(
                (label, _tool_button(page, label))
                for label in (*TOOL_EDIT_BUTTONS, TOOL_SAVE_LIST, TOOL_EDIT_BACK)
            ),
            ("step's words", page.get_by_text(TOOL_EDIT_STEP, exact=True)),
            # The buttons end lower than the words beside them: one of them is read too.
            (
                f"step's {TOOL_EDIT_BIG_STEP} button",
                _tool_button(page, TOOL_EDIT_BIG_STEP),
            ),
            ("problems line", lines.filter(has_text=TOOL_EDIT_PROBLEMS)),
            ("time line", lines.filter(has_text=TOOL_EDIT_TIME)),
            ("light line", lines.filter(has_text=TOOL_EDIT_LIGHT)),
            ("40x frame", figures.last),
            # The row under the frame: the cells mode, the acceptance and the line (m5 §41 D10).
            (TOOL_EDIT_CELLS_BUTTON, _tool_button(page, TOOL_EDIT_CELLS_BUTTON)),
            (TOOL_EDIT_ACCEPT_BUTTON, _tool_button(page, TOOL_EDIT_ACCEPT_BUTTON)),
            ("cells line", lines.filter(has_text=TOOL_EDIT_CELLS_LINE)),
        ]
    if state in TOOL_CHOICE_STATES:
        # The question's button, the band's input and *Choose again* in the narrow left
        # column, the well select over the picture and the picture itself (m5 §34 D9).
        return [
            stop,
            (TOOL_SAVE_LIST, _tool_button(page, TOOL_SAVE_LIST)),
            ("band input", page.locator(f".{TOOL_BAND_CLASS}").first),
            (TOOL_CHOOSE_AGAIN, _tool_button(page, TOOL_CHOOSE_AGAIN)),
            ("well select", page.locator(f".{TOOL_CHOICE_WELL_CLASS}").first),
            ("picture", figures.last),
        ]
    if state == "tool-well-mosaic":
        return [
            stop,
            ("Frames / Well", page.locator(f".{TOOL_RIGHT_VIEW_CLASS}")),
            ("well select", page.locator(f".{TOOL_MOSAIC_WELL_CLASS}")),
            ("whole plate", figures.nth(0)),
            ("zoom", figures.nth(1)),
            ("image", figures.nth(2)),
        ]
    if state == "tool-recipe":
        return [
            stop,
            ("recipe select", page.locator(f".{TOOL_RECIPE_CLASS}").first),
            (TOOL_CONNECT, _tool_button(page, TOOL_CONNECT)),
            ("map", figures.first),
        ]
    if state == "tool-lapse-plate":
        # The card with the turn first, and the question's button under it, in the stand's
        # 620 px window (timelapse §4.9 D83).
        return [
            stop,
            chip,
            panel,
            (TOOL_PLATE_ON, _tool_button(page, TOOL_PLATE_ON)),
            ("map", figures.first),
        ]
    if state == "tool-lapse-end":
        # The done screen or, after a refusal, the marks screen it stays on: what both have.
        return [stop, chip]
    if state == "tool-lapse-focus":
        # The focus question as it opens: its card, its button and the frame the operator
        # focuses on (timelapse §4.6 D72).
        return [
            stop,
            chip,
            panel,
            (TOOL_FOCUSED, _tool_button(page, TOOL_FOCUSED)),
            ("image", figures.last),
        ]
    if state in ("tool-lapse-going", "tool-lapse-imaging"):
        return [stop, chip, panel, ("image", figures.last)]
    if state == "tool-halted":
        # The ended screen after a STOP: the card above the button that does the step again.
        return [
            stop,
            chip,
            panel,
            (TOOL_TRY_AGAIN, _tool_button(page, TOOL_TRY_AGAIN)),
        ]
    if state in ("tool-marks", "tool-marks-620"):
        # The button, the well select over the mosaic, the whole plate with both wells' marks,
        # the picture itself (timelapse D27, D28) and the sheet's first card, which stands in
        # the left column over the maps (§4.6 D64): the box of a sheet is not a part, its bottom
        # is past the window's by design.
        return [
            stop,
            (TOOL_MARKED, _tool_button(page, TOOL_MARKED)),
            ("well select", page.locator(f".{TOOL_MOSAIC_WELL_CLASS}").first),
            ("whole plate", figures.nth(0)),
            ("picture", figures.last),
            ("first card", _the_sheet(page).first),
        ]
    if state in ("tool-mark-visited", "tool-mark-keys"):
        # The marks screen after a tick and a visit, or after the keys: the Next button of the
        # row, the well select (which follows the visit), the whole plate, the picture and the
        # sheet's first card (timelapse §4.4 D52, D53, §4.6 D64).
        return [
            stop,
            (TOOL_NEXT, page.locator(f".{TOOL_NEXT_CLASS}")),
            ("well select", page.locator(f".{TOOL_MOSAIC_WELL_CLASS}").first),
            ("whole plate", figures.nth(0)),
            ("picture", figures.last),
            ("first card", _the_sheet(page).first),
        ]
    if state == "tool-mark-driven":
        # The marks screen after a click on a mark with Drive armed: the Drive toggle (disarmed
        # again), the well select over the mosaic, the whole plate and the picture (timelapse
        # §4.3 D44).
        return [
            stop,
            (TOOL_DRIVE, _tool_button(page, TOOL_DRIVE)),
            ("well select", page.locator(f".{TOOL_MOSAIC_WELL_CLASS}").first),
            ("whole plate", figures.nth(0)),
            ("picture", figures.last),
        ]
    if state == "tool-lacks":
        # The card's headline over the recipe select and the plate's map: there is no button to
        # find (m5 §35 D6).
        return [
            stop,
            chip,
            panel,
            ("lacks headline", _lacks_headline(page)),
            ("recipe select", page.locator(f".{TOOL_RECIPE_CLASS}").first),
            ("map", figures.first),
        ]
    if state in TOOL_CLOSED_STATES:
        return [
            stop,
            chip,
            panel,
            (TOOL_CONNECT, _tool_button(page, TOOL_CONNECT)),
            ("map", figures.first),
        ]
    if state == "tool-wells":
        return [
            stop,
            chip,
            panel,
            (TOOL_PLATE_ON, _tool_button(page, TOOL_PLATE_ON)),
            ("map", figures.first),
        ]
    if state in ("tool-folder-refused", "tool-folder-used"):
        # The row, its button and its line over the plate screen's button and map (m5 §33 D13).
        return [
            stop,
            ("folder row", page.locator(f".{TOOL_FOLDER_CLASS}").first),
            (TOOL_USE_FOLDER, _tool_button(page, TOOL_USE_FOLDER)),
            ("folder line", page.locator(f".{TOOL_FOLDER_LINE_CLASS}").first),
            (TOOL_PLATE_ON, _tool_button(page, TOOL_PLATE_ON)),
            ("map", figures.first),
        ]
    if state == "tool-focus-condenser":
        # The row, the button, the line a press makes and the left column's two maps: the
        # line takes its height only once it holds a text (m5 §31 D6).
        return [
            stop,
            chip,
            panel,
            ("condenser select", page.locator(f".{TOOL_CONDENSER_CLASS}").first),
            (TOOL_SET_CONDENSER, _tool_button(page, TOOL_SET_CONDENSER)),
            (
                "condenser line",
                page.locator("pre").filter(
                    has_text=re.compile(rf"^{re.escape(TOOL_CONDENSER_OUTCOME)}")
                ),
            ),
            ("whole plate", figures.nth(0)),
            ("zoom", figures.nth(1)),
        ]
    if state in ("tool-focus", "tool-focus-short"):
        return [
            stop,
            chip,
            panel,
            (TOOL_FOCUSED, _tool_button(page, TOOL_FOCUSED)),
            ("Whole plate button", _tool_button(page, WHOLE_PLATE_LABEL)),
            ("condenser select", page.locator(f".{TOOL_CONDENSER_CLASS}").first),
            (TOOL_SET_CONDENSER, _tool_button(page, TOOL_SET_CONDENSER)),
            (ENLARGE_LABEL, _tool_button(page, ENLARGE_LABEL)),
            ("whole plate", figures.nth(0)),
            ("zoom", figures.nth(1)),
            ("image", figures.nth(2)),
            ("Z +1", _tool_button(page, TOOL_Z_UP_1)),
            ("Lock the autofocus", _tool_button(page, TOOL_LOCK)),
        ]
    return [
        stop,
        ("done line", page.locator("pre").filter(has_text=TOOL_DRY_END)),
        ("written line", page.locator("pre").filter(has_text=TOOL_WRITTEN_TO)),
        (TOOL_NEW_PLATE, _tool_button(page, TOOL_NEW_PLATE)),
    ]


def drive_tool(
    pw: Any,
    context: Any,
    *,
    port: int,
    plans: Sequence[StatePlan],
    stand: Stand,
    out: Path,
) -> tuple[list[StateRecord], list[str], Counter[str]]:
    """Walk the operator's tool at ``/`` through the states of one server (D22, D11): the scan states, or the dry-run ones.

    A state that goes on from another (``TOOL_NEEDS``) is not reached when that one was not; the
    others are independent, so that a failed ``tool-closed-short`` does not stop ``tool-wells``.
    The browser's warnings are returned by kind (``warning_kind``).
    """
    page = context.new_page()
    page.set_default_timeout(DEFAULT_TIMEOUT_MS)
    errors: list[str] = []
    warnings: Counter[str] = Counter()

    def on_console(message: Any) -> None:
        if message.type == "error":
            errors.append(f"console: {_first_line(message.text)}")
        elif message.type == "warning":
            warnings[warning_kind(message.text)] += 1

    page.on("pageerror", lambda exc: errors.append(f"page: {_first_line(str(exc))}"))
    page.on("console", on_console)
    try:
        page.goto(f"http://localhost:{port}/")
        # The page opens on *Connect the stand*, or, on a stand whose profile lacks what the
        # recipe reads, on the card that says so and has no button (m5 §35 D6).
        ready = _tool_button(page, TOOL_CONNECT).or_(_lacks_headline(page))
        ready.first.wait_for(state="visible")
        page.wait_for_load_state("networkidle")
    except pw.Error as exc:
        raise PageNotReadyError(_first_line(str(exc))) from exc

    records: list[StateRecord] = []
    reached: set[str] = set()
    for plan in plans:
        if not plan.reachable:
            records.append(_noted(out, StateRecord(plan.name, False, plan.reason)))
            continue
        needs = TOOL_NEEDS.get(plan.name)
        if needs is not None and needs not in reached:
            records.append(_noted(out, StateRecord(plan.name, False, f"needs {needs}")))
            continue
        try:
            readings = list(TOOL_ACTIONS[plan.name](page, stand) or [])
            page.wait_for_timeout(SETTLE_MS)
            page.screenshot(path=str(out / f"{plan.name}.png"))
            page.screenshot(path=str(out / f"{plan.name}-full.png"), full_page=True)
            step, wells, texts, on_screen = _read_page(page, plan.name, stand.sample)
            # Read where the state was photographed, before an after-hook goes on from it.
            readings += _look_readings(page)
            after = TOOL_AFTER_ACTIONS.get(plan.name)
            if after is not None:
                readings += list(after(page, stand) or [])
        except (pw.Error, ChainFailedError) as exc:
            reason = (
                exc.args[0]
                if isinstance(exc, ChainFailedError)
                else _first_line(str(exc))
            )
            for stale in _outputs(out, plan.name)[:2]:
                _remove(stale)
            with contextlib.suppress(pw.Error):
                page.screenshot(path=str(out / f"{plan.name}-FAILED.png"))
            # A short-page state that failed after it shrank the page must not leave the next
            # state at 620 px (as the bench's, #658).
            if plan.name in TOOL_SHORT_STATES:
                with contextlib.suppress(pw.Error):
                    _after_short(page, stand)
            records.append(_noted(out, StateRecord(plan.name, False, reason)))
            continue
        reached.add(plan.name)
        records.append(
            _noted(
                out,
                StateRecord(
                    plan.name,
                    True,
                    None,
                    step,
                    wells,
                    texts,
                    on_screen,
                    state_facts(plan.name, texts, readings),
                ),
            )
        )
    # The scan server's last act: the recipe goes on after the map by itself, so a STOP stands
    # for the activity a state that did not end may have left going, and the server is stopped
    # on a halted stand (the states that stopped it themselves, ``tool-going-scan``, are before).
    if any(plan.reachable and plan.name in TOOL_SCAN_STATES for plan in plans):
        with contextlib.suppress(pw.Error):
            _stop_the_tool(page)
    return records, errors, warnings


# --- the script ------------------------------------------------------------


def load_playwright() -> Any:
    """``playwright.sync_api``, or exit 1 saying how to install it."""
    try:
        import playwright.sync_api as sync_api
    except ImportError:
        print(
            "error: the playwright package is not installed; "
            'run: pip install -e ".[dev]"',
            file=sys.stderr,
        )
        raise SystemExit(1) from None
    return sync_api


def _states_option(text: str) -> tuple[str, ...]:
    """``--states``: state names separated by commas; an unknown name, or none, is a usage error (exit 2) that lists the states."""
    names = tuple(part.strip() for part in text.split(",") if part.strip())
    unknown = [name for name in names if name not in STATE_NAMES]
    if not names or unknown:
        what = (
            f"unknown state(s): {', '.join(unknown)}" if unknown else "no state named"
        )
        raise argparse.ArgumentTypeError(
            f"{what}; the states are: {', '.join(STATE_NAMES)}"
        )
    return names


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--stand",
        choices=ALLOWED_STANDS,
        default="demo-sample",
        help="the demo stand to serve (default: demo-sample, whose camera images a "
        "synthetic 96-well plate; demo-zeiss images a 24-well one over the Zeiss's own "
        "devices; demo-sample-rough and demo-zeiss-rough are the same two over fakes that "
        "misbehave as the stands did; demo's camera images no sample)",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_OUT,
        help=f"where the PNGs and summary.txt go (default: {DEFAULT_OUT})",
    )
    parser.add_argument(
        "--width",
        type=int,
        default=VIEWPORT_WIDTH_PX,
        help="viewport width, px (default: the 1280 the layout is designed for)",
    )
    parser.add_argument(
        "--height",
        type=int,
        default=VIEWPORT_HEIGHT_PX,
        help="viewport height, px (default: the 800 the layout is designed for)",
    )
    parser.add_argument(
        "--no-results",
        action="store_true",
        help="do not run the chain of tools: after-density, with-route, results-all "
        "and turned are not reached",
    )
    parser.add_argument(
        "--keep-work",
        action="store_true",
        help="keep the temporary run document and scan frames, and print where",
    )
    parser.add_argument(
        "--states",
        type=_states_option,
        metavar="NAME[,NAME...]",
        help="walk these states only, with every state they go on from: for the looks in "
        "between and the run after a fix, never for the run a report cites (in PowerShell, "
        "quote the list)",
    )
    return parser


def _say(text: str = "") -> None:
    print(text, flush=True)


def _progress(out: Path, text: str) -> None:
    """Say ``text`` on stdout and keep it in ``<out>/progress.log``, as one line.

    A file that will not take the line (Windows holds it for a viewer, FM-24) is a note and
    the run goes on: the state is read from ``summary.txt``, and the wait from the last line.
    """
    line = " ".join(text.splitlines())
    _say(line)
    try:
        with (out / PROGRESS_LOG).open("a", encoding="utf-8") as log:
            log.write(line + "\n")
    except OSError as exc:
        _say(f"note: could not write {out / PROGRESS_LOG} ({exc})")


def _noted(out: Path, record: StateRecord) -> StateRecord:
    """``record``, said as a line of progress where its state ends, so that a wait sees it."""
    said = "reached" if record.reached else f"not reached: {record.reason}"
    _progress(out, f"{record.name}: {said}")
    return record


def _remove_work(work: Path, keep: bool) -> None:
    if keep:
        _say(f"kept the run document and the scan frames: {work}")
        return
    try:
        shutil.rmtree(work)
    except OSError as exc:
        _say(f"note: could not remove {work} ({exc}); remove it by hand")


def _session(
    args: argparse.Namespace, pw: Any, profile: Path, out: Path, work: Path
) -> int:
    with pw.sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch()
        except pw.Error as exc:
            message = str(exc)
            print(
                f"error: the browser did not start: {_first_line(message)}",
                file=sys.stderr,
            )
            hint = browser_hint(message)
            if hint:
                print(hint, file=sys.stderr)
            return 1
        try:
            return _serve_and_drive(args, pw, browser, profile, out, work)
        finally:
            browser.close()


def _serve_and_drive(
    args: argparse.Namespace,
    pw: Any,
    browser: Any,
    profile: Path,
    out: Path,
    work: Path,
) -> int:
    port = free_port()
    env = child_env(os.environ, work / "stand-data")
    stand = Stand(
        sys.executable,
        profile,
        work / "run.json",
        out / "chain.log",
        env,
        (args.width, args.height),
        images_sample=args.stand in SAMPLES,
        sample=SAMPLES.get(args.stand, DEMO_SAMPLE),
        holds_a_lock=args.stand not in ONE_SHOT_STANDS,
        first_lock_refused=args.stand in FIRST_LOCK_REFUSED_STANDS,
        focuses_the_forty=args.stand in FORTY_SHALLOW_STANDS,
        finds_plate=args.stand in FINDS_PLATE_STANDS,
        z_in_doubt=args.stand in Z_IN_DOUBT_STANDS,
    )
    all_plans = plan_states(args.stand, results=not args.no_results)
    # ``--states``: the walk is these states and what they go on from; a server of the tool with
    # none of them is not started (``_serve_tool``), the bench's always is.
    chosen = None if args.states is None else with_needs(args.states, args.stand)
    if chosen is not None:
        all_plans = [p for p in all_plans if p.name in chosen]
    # The bench's states on the dry-run server; the tool's on servers of their own after it: the
    # scan states on one that is not in dry run, the dry-run states on a third (#859).
    plans = [p for p in all_plans if p.name not in TOOL_STATES]
    scan_plans = [p for p in all_plans if p.name in TOOL_SCAN_STATES]
    dry_plans = [p for p in all_plans if p.name in TOOL_DRY_STATES]
    lapse_plans = [p for p in all_plans if p.name in TOOL_LAPSE_STATES]
    log = out / "server.log"
    records: list[StateRecord] = []
    browser_errors: list[str] = []
    warnings: Counter[str] = Counter()
    failure: str | None = None
    with log.open("wb") as logfile:
        server = subprocess.Popen(
            server_command(sys.executable, profile, stand.run_doc, port),
            cwd=ROOT,
            stdin=subprocess.DEVNULL,
            stdout=logfile,
            stderr=subprocess.STDOUT,
            env=env,
            creationflags=_NO_WINDOW,
        )
        outcome: StopOutcome | None = None
        try:
            failure = wait_for_serving(server, log)
            if failure is None:
                context = browser.new_context(
                    viewport={"width": args.width, "height": args.height}
                )
                try:
                    records, browser_errors, warnings = drive(
                        pw,
                        context,
                        port=port,
                        plans=plans,
                        stand_name=args.stand,
                        results=not args.no_results,
                        stand=stand,
                        out=out,
                    )
                except PageNotReadyError as exc:
                    failure = f"the page did not come up: {exc}"
                finally:
                    context.close()
        finally:
            outcome = stop_server(server)
    server_log = _read_log(log)
    if failure is not None:
        _progress(out, f"ui-check: {_first_line(failure)}")
        print(f"error: {failure}", file=sys.stderr)
        print(f"server: {outcome.text}", file=sys.stderr)
        return 1
    errors = server_errors(server_log)
    # One after the other, in the order of ``STATE_NAMES``: each stops before the next starts.
    for tool_plans, dry_run, lapse, prefix, tool_log, label in (
        (scan_plans, False, False, "tool", TOOL_SERVER_LOG, "the tool's server"),
        (
            dry_plans,
            True,
            False,
            "tool dry run",
            TOOL_DRY_SERVER_LOG,
            "the tool's dry-run server",
        ),
        (
            lapse_plans,
            False,
            True,
            "tool time-lapse",
            TOOL_LAPSE_SERVER_LOG,
            "the tool's time-lapse server",
        ),
    ):
        tool_records, tool_browser, tool_warnings, tool_outcome = _serve_tool(
            args,
            pw,
            browser,
            profile,
            out,
            work,
            tool_plans,
            dry_run=dry_run,
            lapse=lapse,
        )
        records = [*records, *tool_records]
        browser_errors = [*browser_errors, *(f"{prefix}: {e}" for e in tool_browser)]
        warnings.update(tool_warnings)
        errors += [
            f"{prefix}: {line}" for line in server_errors(_read_log(out / tool_log))
        ]
        if tool_outcome is not None:
            outcome = StopOutcome(
                outcome.how,
                outcome.returncode,
                outcome.seconds,
                f"{outcome.text}; {label}: {tool_outcome.text}",
                outcome.clean and tool_outcome.clean,
            )
    summary = out / "summary.txt"
    text = format_summary(
        records,
        server=outcome.text,
        server_errors=errors,
        browser_errors=browser_errors,
        browser_warnings=warnings,
    )
    if chosen is not None:
        # Before the first ``== name ==``, which ``ui_compare.py`` skips: a chosen set must
        # not read as a whole walk.
        text = f"chosen states (not a whole walk): {', '.join(chosen)}\n{text}"
    summary.write_text(text, encoding="utf-8")
    code = exit_code(records, outcome, errors, browser_errors)
    for name in STATE_NAMES:
        for path in _outputs(out, name):
            if path.is_file():
                _say(str(path))
    for path in (
        summary,
        log,
        out / TOOL_SERVER_LOG,
        out / TOOL_DRY_SERVER_LOG,
        out / TOOL_LAPSE_SERVER_LOG,
        out / "chain.log",
    ):
        if path.is_file():
            _say(str(path))
    reached = sum(1 for record in records if record.reached)
    part = "" if chosen is None else " (chosen states, not a whole walk)"
    _progress(
        out,
        f"ui-check: {reached} of {len(records)} states reached{part}; server: {outcome.text}; "
        f"{len(errors)} server error line(s); {len(browser_errors)} browser error(s); "
        + ("nothing to read" if code == 0 else "read summary.txt and the PNGs"),
    )
    return code


def _not_reached(
    plans: Sequence[StatePlan], reason: str, out: Path
) -> list[StateRecord]:
    """Each plan as a record not reached: its own reason when it was not reachable, else ``reason``."""
    return [
        _noted(out, StateRecord(p.name, False, p.reason if not p.reachable else reason))
        for p in plans
    ]


def _serve_tool(
    args: argparse.Namespace,
    pw: Any,
    browser: Any,
    profile: Path,
    out: Path,
    work: Path,
    plans: Sequence[StatePlan],
    *,
    dry_run: bool = False,
    lapse: bool = False,
) -> tuple[list[StateRecord], list[str], Counter[str], StopOutcome | None]:
    """The operator's tool's states on a server of their own: the scan states **not** in dry run (m5 §30.8 D22), those of ``TOOL_DRY_STATES`` in dry run (§30.2 D11, #859), and ``TOOL_LAPSE_STATES``, also not in dry run, on a run document of the time-lapse recipe (#861).

    After the bench's server has stopped, so that ``stand-failed-620``'s record touches nothing
    of it: its own run document and stand data under ``<work>/tool/`` or ``<work>/tool-dry/``
    (``child_env``: never the developer's store), a camera calibration seeded there first where
    the camera images a sample (the demo opens at the 10x, the map objective, and the recipe
    needs it kept: without it a dry run too ends on the ended screen at *The camera at ...*,
    measured), the guarded profile (``stand_profile``), so the stage that moves is the
    simulator's. A seed or a server that fails makes the states *not reached*, named; it never
    ends the run.
    """
    if not any(p.reachable for p in plans):
        return _not_reached(plans, "", out), [], Counter(), None
    tool_work = work / ("tool-dry" if dry_run else "tool-lapse" if lapse else "tool")
    tool_work.mkdir(parents=True, exist_ok=True)
    env = child_env(os.environ, tool_work / "stand-data")
    sample = args.stand in SAMPLES
    # The scan server of a stand of ``DARK_STANDS`` serves a copy of the profile with its cells dark and
    # over the glass the survey reads as smooth, and keeps the calibrations at both objectives
    # (m5 §34 D13): the recipe then reaches the choice of the fields. The Zeiss demos have no scan
    # server: their recipe is refused before its first step (``NEEDS_REFUSED``, #868).
    dark = not dry_run and not lapse and args.stand in DARK_STANDS
    try:
        profile = tool_profile(
            profile,
            tool_work,
            dark=dark,
            embryos=lapse and args.stand in ONE_SHOT_STANDS,
        )
    except ChainFailedError as exc:
        return _not_reached(plans, exc.args[0], out), [], Counter(), None
    stand = Stand(
        sys.executable,
        profile,
        tool_work / "run.json",
        out / "chain.log",
        env,
        (args.width, args.height),
        images_sample=sample,
        sample=SAMPLES.get(args.stand, DEMO_SAMPLE),
        holds_a_lock=args.stand not in ONE_SHOT_STANDS,
        first_lock_refused=args.stand in FIRST_LOCK_REFUSED_STANDS,
        focuses_the_forty=args.stand in FORTY_SHALLOW_STANDS,
        finds_plate=args.stand in FINDS_PLATE_STANDS,
        z_in_doubt=args.stand in Z_IN_DOUBT_STANDS,
    )
    if sample:
        try:
            keep_tool_calibrations(stand, tool_work / "scratch.json", dark=dark)
        except ChainFailedError as exc:
            reason = f"the tool's calibration seed failed: {exc.args[0]}"
            return _not_reached(plans, reason, out), [], Counter(), None
    port = free_port()
    log = out / (
        TOOL_DRY_SERVER_LOG
        if dry_run
        else TOOL_LAPSE_SERVER_LOG
        if lapse
        else TOOL_SERVER_LOG
    )
    records: list[StateRecord] = []
    errors: list[str] = []
    warnings: Counter[str] = Counter()
    failure: str | None = None
    with log.open("wb") as logfile:
        server = subprocess.Popen(
            server_command(
                sys.executable,
                profile,
                stand.run_doc,
                port,
                dry_run=dry_run,
                dark=dark,
            ),
            cwd=ROOT,
            stdin=subprocess.DEVNULL,
            stdout=logfile,
            stderr=subprocess.STDOUT,
            env=env,
            creationflags=_NO_WINDOW,
        )
        try:
            failure = wait_for_serving(server, log)
            if failure is None:
                context = browser.new_context(
                    viewport={"width": args.width, "height": args.height}
                )
                try:
                    records, errors, warnings = drive_tool(
                        pw, context, port=port, plans=plans, stand=stand, out=out
                    )
                except PageNotReadyError as exc:
                    failure = f"the tool's page did not come up: {exc}"
                finally:
                    context.close()
        finally:
            outcome = stop_server(server)
    if failure is not None:
        records = _not_reached(plans, _first_line(failure), out)
        return records, errors, warnings, outcome
    return records, errors, warnings, outcome


def main(argv: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(errors="replace")  # a redirected stream may be cp1252 (FM-20)
    args = build_parser().parse_args(argv)
    # A job started in the background of a non-interactive shell hands its children
    # SIGINT as ignored, and Python then installs no handler: the server would not
    # stop on Ctrl-C (measured, FM-160). A handler set here is the default again
    # in each child.
    signal.signal(signal.SIGINT, signal.default_int_handler)
    try:
        profile = stand_profile(args.stand)
    except RefusedStandError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    except ImportError as exc:
        print(
            f"error: smc is not importable ({exc}); run this script with the "
            "checkout's own .venv",
            file=sys.stderr,
        )
        return 1
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    clear_outputs(out)
    code = 1  # what an error that nothing catches ends the script with
    work: Path | None = None
    try:
        pw = load_playwright()
        work = Path(tempfile.mkdtemp(prefix="smc-ui-check-"))
        code = _session(args, pw, profile, out, work)
    except KeyboardInterrupt:
        print("interrupted: the server was stopped", file=sys.stderr)
        code = 130
    finally:
        if work is not None:
            _remove_work(work, args.keep_work)
        _progress(out, END_LINE.format(code=code))
    return code


if __name__ == "__main__":
    sys.exit(main())
