---
description: Print every plan of this project and where each stands, then for the current plan — or a finished one you name — the phase, sprint and final-round tables with score trends, the cost ledger, open blocking issues, what became of every issue the run raised, the defects the human reported, and the backlog.
argument-hint: "[plan-id]"
allowed-tools: Read, Glob, Grep, Bash
---

Report the state of this harness project. Read-only: change nothing, spawn nothing.

If `.harness/` does not exist, say so and point at `/crystal-harness:init`.

**Which plan.** `$1`, when given, is the id of a plan to report on (`01-kanban-board`)
— a finished one, normally. Then `<plan>` below is `.harness/plans/$1`, and every
script call below takes `--plan $1`. Without `$1`, `<plan>` is the current plan:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/plans.py" current
```

If that exits 3 the project is initialized and has no plan yet: print the "Plans"
section, say that `/crystal-harness:plan <idea>` starts the first one, and stop.

Read `<plan>/state.json`, `.harness/config.json`, `<plan>/handoff.md`, and every
`verdict.json` under `<plan>/sprints/` and `<plan>/final/`.

Print exactly this, in this order.

## Plans

Run the plugin's reader and print its output verbatim:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/plans.py" list
```

It lists every plan — each a unit of development with its own spec, sprints,
assessment, backlog and logs — with its phase, and marks the current one. Then say
in one line which plan everything below is about, and that
`/crystal-harness:status <plan-id>` shows any of the others. If the current plan is
`done`, add that a further feature is started with `/crystal-harness:plan <idea>`.

## Run

Phase, current sprint or final round, `useEvaluator` / `contextReset` /
`browserVerification` / `codexReview`, `lastGoodCommit` (with its
subject from `git log -1 --format=%s`), and whether the working tree is clean.

If `browserVerification` is `false`, add one line: this run grades in headless
mode, so design, originality and craft are not assessed and browser-only criteria
are not checked. If it is `"final"`, add one line: sprints are graded headless and
only the final assessment looks at the interface, so until a final round has
passed, nothing a browser would show has been checked. A reader scanning a column of passes has to be able to see what
those passes covered.

If `phase` is `blocked`, print `blockedReason` in full, first, before anything else.

## Rounds

One table for sprints and one for final rounds, **one row per QA round** rather than
per sprint — the scores across rounds are the trend, so they have to be visible side
by side:

| sprint/round | mode | PD | Fn | Ds | Or | Cr | CQ | blocking | commit |

`mode` is the round's `verificationMode` from its entry in `sprints[].verdicts` or
`finalRounds` — read it there, not from `verdict.json`, which only ever holds the
latest round. A summary written before this field existed has no mode; print `?`
rather than assuming one. Mark any score below a threshold that applied in that mode (PD/Fn/Ds/Or ≥ 4, Cr/CQ ≥ 3). Render a waived
dimension as `—`, never as a number and never as a zero: a `headless` row with
three dashes and a `browser` row with three fours are not comparable, and a reader
must not be able to mistake one for the other. If `finalRounds` has more than one
`assessment` — the run went back to sprints for backlog items and was assessed
again — group the final rows by assessment and say so: the scores of two
assessments are graded against two different specs, and every assessment after
the first begins as a re-check against the round that passed before it. Say in one line whether the sequence
is improving, plateauing, or regressing — that is the signal for whether another
round is worth its cost. If the modes differ across rows, say that too, because a
trend across mixed modes is not a trend.

If there are no final rounds yet, say so plainly: **the run is not finished until a
final assessment passes**, and reaching the end of the feature ordering is not the
same thing.

## Cost

Run the plugin's aggregator and print its output verbatim — do not add up
`ledger.jsonl` yourself, and do not reformat the tables:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ledger.py" report
```

It prints tokens by category (input, cache write, cache read, output), calls and
wall time per agent and per round, the evaluator's share of total tokens, and a
line for anything it could not count: calls with no token data, entries from a pre-0.10.0
`state.json`, unparseable lines. Pass every one of those lines on. A ledger with
holes in it is still evidence; a ledger whose holes were hidden is not.

If it says the ledger is empty, say so — the strip decisions in the README are not
answerable without it.

## Open blocking issues

From the latest verdict: `overall`, the verification mode, and the criterion counts
(pass / fail / not_verified, with browser-only gaps counted separately).

If the mode is `degraded`, say so prominently with the `degradedReason`: browser
verification was configured and did not happen, so the verdict measured far less
than it appears to, and two in a row stop the loop. If the mode is `headless`, say
plainly how many criteria went unchecked — that number, not the verdict, is what
tells the human whether to re-run with `browserVerification: true`.

If `apiVerified` or `persistenceVerified` is false and the project has a backend,
say persistence was not independently confirmed.

Then every issue in `blockingIssues`, in order, with id, summary, `cause`, and
screenshot path. Flag any id whose `repeatedIssueFingerprints` count is ≥ 2 — one
more recurrence stops the loop.

## Issue history

Run the plugin's reader and print its output verbatim — do not rebuild the list
from `issues.jsonl` or from the verdicts yourself:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/rules.py" issues
```

It lists every issue any validated verdict of this plan raised, blocking or
not, under the sprint or the final assessment that raised it (`sprint-02/B-1`,
`final/B-api-1` — the same id in two sprints is two issues), and says what the log
can support about each: **open** (in the latest recorded round), **resolved** (it
was blocking, and a later round that re-checked it no longer has it — with that
round and commit — or a later sprint took it and the criteria it named for it
passed), or **unconfirmed** (it was non-blocking and was not reported
again; nobody re-checks those, so this is not a fix). Pass every line on,
including a closing note about rounds recorded by an older version.

The section above shows what blocks the run now. This one is the record of what
was found over the whole run, and it is where a non-blocking issue nobody picked
up stays visible after the run is done.

## Reported by the human

Run the plugin's reader and print its output verbatim:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/reported_issues.py" list
```

It lists every defect the human reported with `/crystal-harness:issue` and what
an evaluator found for each: open (handed to the next build), returned to the
human with the evaluator's reason, resolved, or withdrawn. If anything is open
and `phase` is `done`, say that `/crystal-harness:build` will fix it and re-check
the product without starting a sprint. If anything was returned, say that it
waits for the human, with `/crystal-harness:issue`.

## Backlog

Run the plugin's reader and print its output verbatim:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/backlog.py" list
```

It lists what the product should also do that was found after the spec was
written — requirements the human added and gaps agents proposed — and where each
stands: waiting for approval, approved and held, approved and not yet in the spec
(to be built, or spec only), in the spec, or rejected. If anything is waiting for approval, say that nothing happens to it
until the human decides, with `/crystal-harness:backlog`. If anything is approved
and not yet in the spec, say when it goes in: before the next sprint is
contracted, or — if `phase` is `done` or a final assessment is under way — the
next time `/crystal-harness:build` is run after the run is done. A final
assessment never takes the backlog up on its own. If anything is held, say that
it stays out of every build until the human approves it again.

## Next action

When reporting on a plan that is not the current one, print "This plan is finished;
nothing acts on it." and stop here.

The "Next action" line from `handoff.md`, verbatim, plus the command that performs it.
If `handoff.md`'s phase/sprint disagrees with `state.json`, say the handoff is stale
and that `/crystal-harness:resume` will refuse to continue until it is
resolved.

Add no commentary about progress or quality.
