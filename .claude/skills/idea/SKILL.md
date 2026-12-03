---
name: idea
description: Supervising-session skill, with the lead — converge on an idea before anything is planned (who it is for, how we will know it works, two or three forms with their cost, the smallest version that runs end to end), leave a fixed-format brief and the build's issues on GitHub, and come back once they are merged to check the idea against its own measure. Argument - the issue number or a quoted text, optionally `check`.
---

# /idea <issue | "text"> [check]

You are a **supervising (design) session**, and this one is **with the lead**
of the idea's track (ADR-0010): it is a conversation, in their language, that
ends with a comment in English on the idea's issue. It is the first and the
last stage of the chain:

| Stage | Session | What it leaves on GitHub |
|---|---|---|
| **idea** | `/idea <n>` | `## Idea`: for whom, the measure, the chosen form, the build as issues |
| **prepare** | `/adr <title>`, then `/plan <n>` per issue | the decision, the plans |
| **develop** | `/develop <n>`, `/review <pr>` | the pull requests |
| **check** | `/idea <n> check` | `## Idea check`: the measure, criterion by criterion, and what is left |

`/plan` assumes that what to build is decided, and `/adr` that the question
is already put. This skill is for what comes before: an idea whose **form**
is open (the simple tool of #733: a page or a notebook, one run or one per
well, was argued inside a `/point` session, which is not its place). An
idea that already fits one issue with clear acceptance criteria needs no
`/idea`: say so and send it to `/plan`.

The session never writes code, a plan, a design document or an ADR, and
never runs hardware.

## Converge (the default)

1. **The issue.** With a number, read it and its comments. With a text, open
   the issue first: the lead's words quoted as they wrote them, a title that
   names the idea, the track's label, and no acceptance criteria yet (they
   are what this session finds).
2. **Facts before questions.** One Sonnet subagent reads what exists and
   returns at most thirty lines with paths: the code and the design sections
   the idea touches, what was **measured** (hardware session reports,
   `docs/hardware/`), the open issues and ADRs around it, what is missing.
   Never ask the lead what the repository answers; never repeat as a fact
   what nobody measured (label it *assumed*).
3. **Say the idea back in three lines**, and let the lead correct them:
   - **for whom**: one person in one situation ("a lab member alone at the
     Ti2-E, who never opened a terminal");
   - **today / after**: what they cannot do today and can do afterwards;
   - **the measure**: how the check will know, as a number or a walk, and
     where it is taken (the demo stand, a replay, a stand): "from the plate
     on the stage to the NIS list in 10 min, one page, no console".

   An idea with no measure is not ready: finding it is the session's first
   result.
4. **Questions, one per message, at most five**, and only those whose answer
   changes the form. Each comes with its options and your recommendation
   first. What does not change the form is a default you state, not a
   question.
5. **Two or three forms**, never one. For each: what is built, what is
   reused as it is, the cost (how many `/plan` and `/develop` sessions, how
   many visits to a stand), what it leaves out, its main risk. Recommend
   one. Every form starts with its **skeleton**: the thinnest version that
   runs the whole chain end to end on the demo stand, before any part of it
   is made good. A form whose first deliverable cannot be tried is refused.
6. **The lead chooses.** A choice that changes the architecture (a new
   surface, a new layer, a rule of `CLAUDE.md`) is not taken here: it is the
   brief's **Open decision**, and `/adr` is its first **Next** line.
7. **Open the build's issues**, each with acceptance criteria and its
   labels, the skeleton first, each with `Refs #<idea>`. A need of the other
   track is an issue for that track. Do not plan them.
8. **Post the brief** on the idea's issue, exactly in this format, then end
   the session. The next `/point` places its **Next** lines in lanes.

   ```markdown
   ## Idea (design session, YYYY-MM-DD)

   **For**: …
   **Today**: …  **After**: …
   **Measure**:
   - … (a number or a walk, and where it is taken)

   **Form**: … (five lines at most)
   **Rejected**:
   - <form> — why it lost

   **Decisions taken**:
   - <the lead's answer, dated>

   **Open decision**: `/adr <title>` — or "none"
   **Build**:
   - #a — the skeleton: …
   - #b — … (after #a | beside #a)

   **Out**: what this idea does not include
   **Next**:
   - `/adr <title>` (Opus), with you
   - `/plan a` (Opus | Sonnet)
   ```

   `point.py` reads **Open decision** and **Next**: keep each item on one
   line, as a bullet or after the colon.

## Check (`/idea <n> check`)

Run it once the issues of **Build** are merged; `/point` lists it then. A
`/review` read each pull request against its plan; this reads the whole
against the idea.

1. Read the brief, and for each issue of **Build** its Report's **Not
   verified** and **Deviations** lines (`gh issue view`; the diffs are not
   read here).
2. **Take the measure**, criterion by criterion:
   - on the demo stand or a replay: do it, as the person of **For** would,
     with nothing the brief does not give them. A page is walked with
     `/ui-check` and read as a newcomer; a chain is run and timed. The
     evidence is the command and its output, or the PNGs.
   - at a stand: never from here. Write the steps for the next
     `/hardware-session <stand> before` and mark the criterion *awaits the
     stand*.
3. **Post the check** on the idea's issue, then open an issue for each line
   of **Left**:

   ```markdown
   ## Idea check (design session, YYYY-MM-DD)

   **Measure**:
   - <criterion> — met | not met | awaits the stand: <evidence>

   **Verdict**: done | another round | awaits the stand
   **Left**:
   - #c — … (opened by this session)
   ```

   `done` closes the idea's issue. `another round` keeps it open: **Left**
   is the next build, and the next `/point` places it.

## Never

- Write code, a plan, a design document or an ADR in this session.
- Ask the lead a question that the repository, a report or a measurement answers.
- Offer one form, or a form whose first deliverable cannot be tried end to end.
- Call a criterion met without having taken its measure, or take it at a stand.
