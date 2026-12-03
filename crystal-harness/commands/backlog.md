---
description: Add something the current plan's spec does not cover — a requirement you thought of after planning — or decide on the gaps agents proposed — build it, hold it, record what the build already does, or reject it. Nothing reaches spec.md without your say. A separate feature after a plan is done is its own plan, with /crystal-harness:plan.
argument-hint: "[what the product should also do]"
allowed-tools: Read, Write, Bash, Glob, Grep
---

A spec is written once, before any code exists. This command is how something it
does not cover gets in afterwards: a requirement the human thinks of while the run
is under way or after it is done, or a gap an agent ran into while building or
grading. Both are kept in `<plan>/backlog.jsonl` by a script, and both reach the
product the same way — the planner writes them into `spec.md` before the next
sprint is contracted, and the sprint loop builds them like anything else the spec
says.

Read the `crystal-harness:harness-protocol` skill. Resolve the current plan first — `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/plans.py" current`
prints its directory, which is `<plan>` below.
Require `<plan>/state.json`; if `plans.py current` exits 3 there is no plan yet —
say so and point at `/crystal-harness:plan <idea>` — and if it exits 1, at
`/crystal-harness:init`.

**The backlog belongs to a plan.** Every item is recorded in the current plan's
`backlog.jsonl`, written into that plan's `spec.md`, and built by that plan's
sprints; ids (`BL-n`) start again in each plan. A finished plan's backlog is a
record — `backlog.py list --plan <id>` prints it — and nothing is added to it.

That makes this command the right tool for something that belongs with the
current plan's work, and the wrong one for a new piece of work. If the plan is
`done` and what the human describes is a feature in its own right — its own
surfaces, more than a sprint of work, something they would want to see specified
and approve before it is built — say that `/crystal-harness:plan <idea>` starts it
as its own plan, with a spec they review first, and ask which they want. Record it
here only if they say so. A small addition to what the plan built stays here.

This is for what the spec does not say. Something that is broken — the product
not doing what the spec does say — is reported with `/crystal-harness:issue`
instead, and is fixed without changing the spec.

This command never changes `phase`, never edits `spec.md`, and never starts a
build. It can be run at any time, including while a sprint is in progress in
another session: an item recorded now waits for that sprint to end.

## With an argument — add an item

`$ARGUMENTS` is what the human wants. Record it as they wrote it. Write the
argument, character for character, to `.harness/artifacts/backlog-item.txt` with
the Write tool, then:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/backlog.py" add --text-file .harness/artifacts/backlog-item.txt
```

Never put the human's text on the command line: a quote, a backtick or `$(…)` in
it would be read by the shell instead of recorded. Do not expand the text, tidy
it, or turn it into a design — the planner does the expanding, from the human's
own words. If it says "already records this", pass
that line on and stop.

An item the human adds is approved by being asked for. Append one line to
`journal.md` naming the item id and its text, then tell the human what happens
next, from `state.json`:

- `phase` is `done` → `/crystal-harness:build` will write it into this plan's spec
  and build it as a new sprint of this plan, then re-check the product against the
  assessment that passed. (If it should have been a plan of its own, withdraw it —
  `decide --reject` — and run `/crystal-harness:plan <idea>` instead.)
- a sprint is in progress → it goes into the spec when this sprint ends, and a
  later sprint builds it. The sprint under way is not changed: its contract was
  accepted before this item existed.
- a final assessment is in progress (`final-qa`, `final-building`) → it waits.
  A run does not go back to sprints on its own after an assessment; the item is
  taken up when `/crystal-harness:build` is run again after this one is done.
- anything else → it goes into the spec before the next sprint is contracted.

## Without an argument — decide on what was proposed

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/backlog.py" list
```

Print its output verbatim. If nothing is waiting for approval, stop there.

Otherwise, for each item under "Waiting for approval", show the human the whole
of it — the text, who raised it and in which sprint or round, the evidence
(`why`), what the agent did meanwhile (`meanwhile`), and the line that says
whether, according to its proposer, the build already does this. Then ask what
to do with each. There are four answers, and what each costs is part of the
question — say it:

| Answer | Meaning | What the next `/crystal-harness:build` does |
| --- | --- | --- |
| **build** (`--approve`) | the product has to change | writes it into the spec and builds it in a sprint; a run that was done is then re-checked |
| **hold** (`--hold`) | wanted, but not yet | nothing, until the human approves it again |
| **record** (`--record`) | what the build does today is right; the spec should say so | one planner call writes it into the spec. No sprint, no contract, no evaluation |
| **reject** (`--reject`) | not wanted | nothing |

**Wait for the answer.** Then record exactly that:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/backlog.py" decide --approve BL-2 --record BL-5 BL-7 --hold BL-6 --reject BL-3
```

If the script prints a `NOTE` line, pass it on verbatim: the human chose
**record** for an item whose proposer did not say the build already does it, and
nothing will build or check it. That is theirs to decide; make sure they saw it.

Held items are listed under "Held". When the human asks for them, or when they
decide on proposals and held items exist, show those too: a held item is
released by answering **build** for it.

If they gave a reason, write it to `.harness/artifacts/backlog-note.txt` with the
Write tool and add `--note-file .harness/artifacts/backlog-note.txt` — their words
do not go on the command line either.

- **You propose nothing and decide nothing.** Do not recommend approval because a
  proposal reads as sensible, and never approve on your own: an agent that can add
  to its own spec is setting its own target, which is the thing this harness is
  built to prevent. If the human asks what you think, say what the proposal would
  add to the scope and stop there.
- **Never choose between build and record for them**, and never read "approve"
  as record because the proposer said `built`. That line is an agent's claim
  about its own work. If the human says only "approve", ask which of the two
  they mean for each item whose proposer says the build already does it; for the
  others, "approve" means build.
- A human's own item (added with an argument) is approved to be built. They can
  hold it or record it afterwards with the same `decide` call.
- An item the human leaves undecided stays waiting. That is a valid answer.
- If they want a proposal with different wording, reject it and `add` an item in
  their words. The log then shows whose requirement it is.
- A decision cannot remove an item that is already in `spec.md`; the script
  refuses. Changing the spec is done by adding an item that says what should
  change.

Append one line per decision to `journal.md`, and tell the human what happens to
each, as above: an item to build or record is taken up at the next sprint
boundary of a run that is still in its sprint loop, and otherwise the next time
`/crystal-harness:build` is run — never by a final assessment that is under way.

Never edit `<plan>/backlog.jsonl` by hand.
