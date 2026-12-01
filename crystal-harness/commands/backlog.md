---
description: Add something the spec does not cover — a requirement you thought of after planning — or decide on the gaps agents proposed. Nothing reaches spec.md without your say.
argument-hint: "[what the product should also do]"
allowed-tools: Read, Write, Bash, Glob, Grep
---

A spec is written once, before any code exists. This command is how something it
does not cover gets in afterwards: a requirement the human thinks of while the run
is under way or after it is done, or a gap an agent ran into while building or
grading. Both are kept in `.harness/backlog.jsonl` by a script, and both reach the
product the same way — the planner writes them into `spec.md` before the next
sprint is contracted, and the sprint loop builds them like anything else the spec
says.

Read the `crystal-harness:harness-protocol` skill. Require `.harness/state.json`;
without it, say so and point at `/crystal-harness:init`.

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

- `phase` is `done` → `/crystal-harness:build` will write it into the spec and
  build it as a new sprint, then assess the whole product again.
- a sprint is in progress → it goes into the spec when this sprint ends, and a
  later sprint builds it. The sprint under way is not changed: its contract was
  accepted before this item existed.
- anything else → it goes into the spec before the next sprint is contracted.

## Without an argument — decide on what was proposed

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/backlog.py" list
```

Print its output verbatim. If nothing is waiting for approval, stop there.

Otherwise, for each item under "Waiting for approval", show the human the whole
of it — the text, who raised it and in which sprint or round, the evidence
(`why`), and what the agent did meanwhile (`meanwhile`) — and ask which to
approve and which to reject. **Wait for the answer.** Then record exactly that:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/backlog.py" decide --approve BL-2 BL-5 --reject BL-3
```

If they gave a reason, write it to `.harness/artifacts/backlog-note.txt` with the
Write tool and add `--note-file .harness/artifacts/backlog-note.txt` — their words
do not go on the command line either.

- **You propose nothing and decide nothing.** Do not recommend approval because a
  proposal reads as sensible, and never approve on your own: an agent that can add
  to its own spec is setting its own target, which is the thing this harness is
  built to prevent. If the human asks what you think, say what the proposal would
  add to the scope and stop there.
- An item the human leaves undecided stays waiting. That is a valid answer.
- If they want a proposal with different wording, reject it and `add` an item in
  their words. The log then shows whose requirement it is.
- A decision cannot remove an item that is already in `spec.md`; the script
  refuses. Changing the spec is done by adding an item that says what should
  change.

Append one line per decision to `journal.md`, and tell the human what happens to
the approved ones, as above.

Never edit `.harness/backlog.jsonl` by hand.
