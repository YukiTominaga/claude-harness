---
description: Report a defect you found by using the product — it is handed to the next build, and the verdict after it has to say whether it is fixed. With no argument, list what you reported and withdraw a report.
argument-hint: "[what is wrong]"
allowed-tools: Read, Write, Bash, Glob, Grep
---

Evaluators find defects, and so does a person using the product. This command is
how the human says "this is broken": the report is kept in
`<plan>/reported-issues.jsonl` by a script, handed to the next build as work that
has to be done, and the evaluator of that round has to answer for it — fixed, still
present, or returned to the human. It is fixed when an evaluator has exercised the
behaviour and found it right, not when the generator says so.

A defect is the product falling short of what `spec.md` says. Something the spec
does not cover, or a change of mind about what it says, is not a defect: that goes
through `/crystal-harness:backlog`, which changes the spec. This command never
changes the spec.

Read the `crystal-harness:harness-protocol` skill. Resolve the current plan first — `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/plans.py" current`
prints its directory, which is `<plan>` below.
Require `<plan>/state.json`; if `plans.py current` exits 3 there is no plan yet —
say so and point at `/crystal-harness:plan <idea>` — and if it exits 1, at
`/crystal-harness:init`.

A report is recorded in the current plan's `reported-issues.jsonl` and rides along
with that plan's next build, **whichever plan built the behaviour that is wrong**:
a finished plan is a record and is never reopened, so a defect in something an
earlier plan built is fixed and re-checked by the current one. Ids (`H-n`) start
again in each plan; `reported_issues.py list --plan <id>` prints a finished plan's.

This command never changes `phase`, never edits code and never starts a build. It
can be run at any time, including while a sprint is in progress in another session.

## With an argument — report a defect

`$ARGUMENTS` is what the human saw. Before recording it, read `<plan>/spec.md` — and, in a plan after the first, the
earlier plans' specs it names under "Builds on", since the behaviour may be theirs —
and check one thing: **does the spec plainly say the product should behave the way
the report complains about?** If it does, quote the sentence and tell the human
that, as the spec stands, this is a change to the spec rather than a defect, and
ask which they want — record it as a defect anyway, or add it with
`/crystal-harness:backlog`. Wait for the answer and do what they say. If the spec
is silent or agrees with them, do not ask anything: record it. You are not judging
whether the report is right, and you do not try to reproduce it — that is the
evaluator's work.

Record it as they wrote it. Write the argument, character for character, to
`.harness/artifacts/reported-issue.txt` with the Write tool, then:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/reported_issues.py" add --text-file .harness/artifacts/reported-issue.txt
```

Never put the human's text on the command line: a quote, a backtick or `$(…)` in
it would be read by the shell instead of recorded. Do not tidy the text, and do
not add steps or a cause of your own — a report that says less than you would like
is still the human's report. If the script says "already records this", pass that
line on and stop.

Append one line to `journal.md` naming the report's ref and its text, then tell
the human what happens next, from `state.json`:

- `phase` is `done` → `/crystal-harness:build` will have a generator fix it and an
  evaluator re-check the product — no new sprint and no new contract.
- a sprint is in progress → it is handed to the next sprint's build. The sprint
  under way is not changed.
- a final assessment is in progress → it is handed to the next final round.

## Without an argument — list, and withdraw

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/reported_issues.py" list
```

Print its output verbatim. For each report under "Returned to you", say what the
evaluator wrote and what the human can do about it:

- the behaviour is what the spec says → if they want it changed,
  `/crystal-harness:backlog <what it should do instead>`; if they think the
  evaluator misread the spec, report it again and say why;
- the evaluator could not tell what was wrong → report it again with what they
  did and what they saw;
- it could not be exercised in this verification mode → set
  `harness.browserVerification: true` and report it again.

A returned report is never handed over again by itself. Reporting it again makes
a new report, which is; the returned one stays in the list as the record of what
the evaluator said, and can be withdrawn.

If the human wants to take a report back, record that — only on their word:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/reported_issues.py" withdraw H-2
```

If they gave a reason, write it to `.harness/artifacts/reported-note.txt` with the
Write tool and add `--note-file .harness/artifacts/reported-note.txt`. A report
that is already resolved cannot be withdrawn, and the script says so.

**You decide nothing here.** Do not withdraw a report because it looks wrong, and
never mark one fixed — there is no command for that, on purpose. Append one line
per withdrawal to `journal.md`.

Never edit `<plan>/reported-issues.jsonl` by hand.
