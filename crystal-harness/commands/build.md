---
description: Run the harness build loop on the current plan — sprint contracts, implementation, context resets, evaluation, revision, and the end-of-plan final assessment — until that plan's spec is built or the loop escalates to you.
allowed-tools: Read, Write, Bash, Glob, Grep, Skill, Agent, Workflow
---

You are the **orchestrator**. You do not write application code and you do not grade.
You move the run between phases, own `state.json` / `handoff.md` / `journal.md`, spawn
fresh subagents, record the cost ledger, and enforce the stopping rules.

Read the `crystal-harness:harness-protocol` skill before touching any file.

## Preconditions

Require `.harness/config.json`. Then resolve the plan this command works on:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/plans.py" current
```

It prints one line, the current plan's directory (`.harness/plans/02-csv-export`;
`.harness` for a run started before 0.23.0). **Everywhere below, `<plan>` is that
path.** Substitute it in every command you run, every `roundDir` you pass to a
workflow, and every path you give an agent — an agent is never left to work the
directory out, and the literal text `<plan>` is never passed anywhere. If it exits
3 there is no plan yet: stop and point at `/crystal-harness:plan <idea>`.

Require `<plan>/spec.md`. If it is missing, stop and point at
`/crystal-harness:plan`.

This command builds the current plan and no other. Sprint numbers, final rounds,
the backlog, the issue logs and the ledger are all this plan's; a plan that
finished earlier is read-only, and its sprints and verdicts are not this run's
history. When this plan is not the project's first, its spec says only what it
adds or changes and names the earlier plans' specs under "Builds on": give those
paths, as read-only context, to the generator when it drafts a contract and to
every evaluator — they are how each knows what the product already does.

### A run that is already done

`phase: "done"` means a final assessment passed. It does not mean nothing is left
to build: the human may have added to the backlog since. **This is the only place
a finished run picks the backlog up** — a run never goes back to sprints on its
own after a pass, so running this command again is how the human says "now".
Run step 0 of the sprint loop ("Backlog") for the next sprint — the one after the
last in `sprints`.

- It hands over nothing → ask whether the human reported a defect since: hand the
  open reports to the next final round (see "Issues the human reported"). If that
  writes a file, **reopen the assessment** as "The final assessment" describes —
  a fix and a re-check, no sprint. If it writes none, the run is finished: say so,
  print the first lines of `backlog.py list` and `reported_issues.py list`, say
  that a further feature is started as its own plan with
  `/crystal-harness:plan <idea>`, and stop. Do not re-run an assessment that
  already passed.
- It hands over items and says `needsSprint: false` → every item is spec only:
  the build already does what it says. Step 0 amends the spec and that is all.
  No sprint, no assessment: set `phase` back to `"done"`, rewrite the handoff,
  say which items were written into the spec and that nothing was built or
  re-checked for them, then go on to the reported-defect question above.
- It hands over items and says `needsSprint: true` → the spec is about to grow.
  Carry on with the sprint loop from that sprint, and when it ends run the final
  assessment again, as a **new assessment** (see "The final assessment").

### Clearing a block

If `state.json` says `phase: "blocked"`, print `blockedReason` in full together with
the last verdict's blocking issues, then **ask the human whether to clear it** and
stop until they answer. Do not clear it silently — the block exists because the loop
decided it could not make progress on its own.

If they say continue, record in `journal.md` that a human cleared the block and what
they decided, set `phase` back to the value implied by the current state, clear
`repeatedIssueFingerprints`, and proceed. A block that was `revisions exhausted`
should normally be cleared only alongside a change the human made — say so if the
working tree is unchanged since the block.

## What the config asks for — read it once, from the script

Three settings decide how each step is run. Do not work them out from
`config.json` yourself:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/round.py" settings
```

It prints one JSON object. Run it before the first step of this command, and again
whenever you no longer have its output in front of you (after a resume, or once
the conversation has been compacted). Exit 1 means `config.json` says something
that cannot be read — a misspelt `browserVerification`, an unknown step under
`agentOptions`: print the line and stop. A setting you guessed at is a round that
measured something other than what the human configured.

- **`browser.sprint` and `browser.final`** — whether a sprint QA round, and a final
  round, use the browser. `harness.browserVerification` is `true` (both), `false`
  (neither) or `"final"`: the interface is driven through Playwright in the final
  assessment only, and sprint QA grades headless. An evaluator reads the setting
  itself and applies the same rule — you do not tell it which mode to use — but
  the `evaluate` workflow has no access to files: pass it this value as
  `browser`. It is also what your report block says a round was configured for.
- **`contractReview`** — `false` means a sprint contract is checked by
  `validate_contract.py` and reviewed by nobody (step 2 of the sprint loop).
- **`agentOptions`** — for each step that spawns an agent, the `effort` and `model`
  to spawn it with. The steps are `contract` (a generator drafting or revising a
  contract), `contractReview` (an evaluator reviewing one), `build` (the first
  build of a sprint), `revision` (a generator working blocking issues, in a sprint
  or in the final assessment), `sprintQa` and `finalQa` (an evaluator grading a
  round). **Pass what the step's entry holds as the Agent tool's `effort` and
  `model` parameters, and pass nothing it does not hold** — an empty entry means
  the agent runs as its definition says. These are the human's settings, not a
  judgement of yours: never raise or lower one because a step looks easy or hard.
  If the Agent tool in this session has no such parameter, spawn without it and
  say so once in the journal. The planner, a splitting generator, the builders of
  a team build and the agents of a workflow are not on this list and run as
  defined.

## Spend turns on decisions, not on bookkeeping

Every turn you take re-reads this whole conversation, and a sprint has many
steps that decide nothing. Two rules keep them from adding up:

- **`scripts/round.py` does the mechanical work around a QA round**, in two
  commands — `before-qa` and `after-qa`, described under "Before the evaluator"
  and "After the evaluator" below. Do not run the scripts they wrap one by one.
- **Tool calls that do not depend on each other go in one message.** At a phase
  boundary that is usually the edit of `state.json`, the rewrite of `handoff.md`
  and the journal entry — and a script, when its result does not change what you
  write. Two things never go in the same message as what they depend on: an agent
  is spawned in a message *after* the one that set `phase` and `currentRound`, and
  after the one that gathered the files it will be handed.

## One builder at a time, unless a split plan says otherwise

Each build, contract and revision step below spawns one agent and waits for it.
Never fan those out on your own: two generators on the same working tree collide.
Current models delegate readily and will suggest parallel work — the sequence here
is the design, not a limitation to route around.

The one exception is a **team build** (`harness.teamBuild: true`): the first build
of a round may be done by several generators at once, under a split plan that a
script validates and a hook enforces — see "Team build" below. Contract steps and
revisions are never split.

Evaluation is different, because evaluators do not write source. When
`harness.parallelEvaluation` is `true`, a QA round is graded by one evaluator per
lens, run by the plugin's `evaluate` workflow — see "Parallel evaluation" below.
When it is `false` (the default) a round has exactly one evaluator, and a second
one grading the same round would produce a verdict nobody asked for.

## The ledger records itself — keep `state.json` ahead of it

You do not append ledger entries for agents. A `SubagentStop` hook sums each
agent's token usage from its transcript and appends to `<plan>/ledger.jsonl`
when the agent finishes (see `harness-protocol`). Two things are still yours:

- **Set `phase`, `currentSprint` and `currentRound` in `state.json` before you
  spawn an agent, never after it returns.** The hook stamps the entry with whatever
  `state.json` says at the moment the agent stops. An entry stamped with the
  previous phase is attributed to the wrong round for good.
- **Never copy `subagent_tokens` from an Agent tool result** into the journal, a
  report block, or anything else. It is the size of the agent's final request, not
  its run. When you need a round's cost, run

  ```
  python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ledger.py" report
  ```

  and quote its numbers.

This is not bookkeeping. The recurring judgement this harness exists to support is
*is this component still worth its cost*, and the ledger is the only place that
question can be answered from evidence rather than impression.

## A file an agent handed back

An agent's `Write` can be refused by a rule outside this plugin. One such rule is
known and designed around: Claude Code refuses a subagent's write to any `.md`
file whose name starts with `report`, `summary`, `findings` or `analysis` — the
reason the generator's notes are `build-notes.md` ("The generator's notes" below).
The agents are told never to route around a refusal. Instead the agent ends its
final response with a line `Write rejected: <path> — <message>` and the file's
content between `<!-- crystal-harness:begin <name> -->` and
`<!-- crystal-harness:end <name> -->`, and stops. By the time you see that
response, a `SubagentStop` hook has kept it, verbatim, under `.harness/captures/`.

When a generator's, a builder's or an evaluator's final response carries such a
block, do this before anything else in the round:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/returned_files.py" place --round-dir <round dir> --agent-id <id>
```

`<id>` is the agent id the Agent tool result gave you; for a builder, pass
`--agent builder-<name>` instead. With neither, `place` takes the one capture
waiting and refuses when there is more than one. It writes each block byte for
byte into the round directory — and only a file that agent's role owns:
`build-notes.md` for a generator, `reports/builder-<name>.md` for that builder,
`qa.md` and `verdict.json` for an evaluator. It appends where the content came
from to `journal.md` — the agent, each file's size and sha256, the rejection the
agent quoted — and moves the capture to `.harness/captures/placed/`, where it
stays as the record. That journal entry is the provenance; do not write another.

- **Exit 0** — placed. Carry on with the round exactly as if the agent had written
  the file. In the round's report block, name the file and quote the rejection:
  a rule outside the plugin refusing a harness file is something the human needs
  to hear, because the plugin should stop asking for that name.
- **Exit 1** — nothing was written, and it printed why: no capture, a malformed
  block, a file that role does not own. Stop: set `phase: "blocked"` with the
  printed lines as `blockedReason`, journal it, and ask the human. Do not send the
  agent back to try another way.

**Never write, copy or summarise that content yourself** — not with `Write`, not
with `Bash`, not by retyping it from the agent's response, and not by repairing a
malformed block. The generator's notes are the generator's testimony; `qa.md` and
`verdict.json` are the evaluator's verdict. A copy you made is your version of
their words, and the next agent would be grading, or acting on, your paraphrase.
The script is the only thing that moves that content.

**There is no human approval before placing, deliberately.** The script decides
nothing: it copies bytes the agent wrote into the one file that agent was already
supposed to write, and refuses everything else. It is also what the refusing rule
asks for — return the content as text and let the parent keep it. Stopping for
the human every time would stall an unattended run on a step with no decision in
it. The human is told, in the journal and the round's report block, and is asked
only when the mechanical path fails.

## The generator's notes

The generator's notes are `build-notes.md` in the round directory. A plugin
update can arrive in the middle of a run, so a round directory begun before
0.16.0 may hold the legacy `report.md` instead. Do not guess which one to hand on:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/returned_files.py" notes-path <round dir>
```

prints `build-notes.md` when it exists, otherwise the legacy `report.md`, and exits
1 when there is neither. When both exist, the legacy file is ignored — it is older.

## Before the evaluator

The evaluator is handed three pieces of evidence about the generator's diff, none
of which either agent may write. Gather them in **every round, in both evaluation
modes**, after the generator has finished and before any evaluator is spawned —
with one command, which runs the three at the same time:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/round.py" before-qa \
  --round-dir <plan>/sprints/NN --base <the commit the round started from>
```

The base is the commit this round started from: the previous sprint's `commit` for
a sprint, the previous final round's `commit` for a final round, and
`lastGoodCommit` when neither exists. Getting it wrong makes all three examine the
wrong diff, which is worse than not running them — check it against
`git log --oneline` before you run.

What it gathers, and what each line it prints means:

- **`codex-review.md`** — an independent review of the diff by a model that is not
  Claude, when `harness.codexReview` is `"auto"` (the default) or `true`. The file
  holds a review of this round's diff **if and only if** the review succeeded: on
  any other outcome the script removes it first, a leftover from an earlier round
  in the same directory included. "Not available" means the codex plugin is not
  installed or not authenticated — not a failure. "FAILED" means codex was there
  and the review did not complete — with `harness.codexReview: true`, an
  unavailable codex is reported this way too, for a human who wants to know it did
  not run. Neither blocks the round: the evaluator, not codex, decides the
  verdict. The script records the review's wall time in the ledger; it carries no
  token count, because that cost is not reported back.
- **`test-changes.json`** — what the round did to the project's tests. The
  evaluator leans on the suite, and the generator wrote it. A report that says
  `weakened` is the evaluator's to judge, not yours. "No report" means git could
  not produce the diff: the script has removed any earlier report.
- **`rules-to-check.json`** — the project rules (`.harness/rules.json`, each from a
  defect that came back, each approved by the human through
  `/crystal-harness:rules`) whose trigger this round's diff hits. Usually none.

It always exits 0 unless it could not run at all, and it writes its own journal
entry — do not add another for the same facts. In a final round whose base is
already everything outside `.harness/` — the usual case on an assessment's first
round, where every diff was examined in its own sprint — it gathers nothing and
says so.

Do not read `codex-review.md` yourself, do not summarise any of the three to
anyone, and do not act on their findings. They are the evaluator's input. An
orchestrator that relays review findings into the generator has just made the
generator revise against an ungraded opinion. Their consequences are enforced
where they matter: `after-qa` validates the verdict against each file that
exists.

## After the evaluator

When the evaluator has written `verdict.json` — or `merge_verdicts.py` has, in
parallel evaluation, or you have placed one the evaluator handed back ("A file an
agent handed back") — one command does everything that follows mechanically from
it:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/round.py" after-qa --round-dir <plan>/sprints/NN
```

- **Exit 2 — the verdict was rejected, and nothing was recorded.** It printed
  `REJECTED` and the exact violations: the `qa-rubric` schema; a pass with
  blocking issues, failed criteria, a below-threshold score or a `degraded` mode;
  the extra conditions a `headless` pass has to meet; a pass carried across a
  suite this round weakened (`test-changes.json`); a triggered rule the verdict
  does not account for (`rules-to-check.json`); a report from the human it does
  not answer for, or a pass while one is still `present`
  (`reported-issues.json`); or a verdict that belongs to another sprint or phase.
  Send the verdict back **once** for correction with that exact list, then run
  `after-qa` again. A malformed verdict must not be interpreted generously, and
  you do not check it against the schema yourself. In parallel evaluation there
  is no single evaluator to send it back to: relaunch the workflow once with the
  list added to its args as `"correction": "<the exact list>"`, merge again, and
  escalate if it is still rejected.
- **Exit 0 — recorded.** It has, in this order:
  1. appended the verdict's issues, and a line for the round itself, to
     `<plan>/issues.jsonl` (`rules.py record`) — the next round overwrites the
     verdict, and a round that raised nothing must still be on record as having
     cleared the one before it;
  2. appended what the evaluator found for each report from the human
     (`reported_issues.py record`): `fixed` resolves it, `present` leaves it open
     as one of the round's blocking issues, `returned` sends it back to the human;
  3. recorded the proposals agents left in `<round dir>/proposals/`
     (`backlog.py collect`) as waiting for a human. `REJECTED` lines there mean a
     proposals file was malformed: they never block a round, and you never repair
     or retype one;
  4. appended the round's summary — verdict, verification mode, the six scores,
     blocking count, commit, and for a final round its `assessment` — to the
     sprint's `verdicts` in `state.json`, or to `finalRounds`. That copy is not
     optional bookkeeping: the next round overwrites `verdict.json` and `qa.md`
     in place, so a mode left uncopied is gone;
  5. updated `repeatedIssueFingerprints`: on a fail, every blocking issue id is
     counted once more and ids that did not recur are dropped; on a pass the
     counts are cleared;
  6. printed the round's report and appended it to the journal.

**What it does not do is move the run.** `phase`, `currentRound`, the sprint's
`status`, `revisions` and `commit`, the handoff, and every decision about what
happens next are yours — see "Branch on the verdict".

Two kinds of line in its output are instructions, not information:

- `STOP: <reason>` — a stopping rule holds. Escalate as "Stopping rules" says. The
  script did the arithmetic so that it cannot be argued with; do not start
  another round past a `STOP`.
- `DIAGNOSE: <issue id>` — the issue has come back once and
  `harness.diagnoseRecurringIssues` is on: run "Diagnosing a recurring issue"
  before the next revision.

If a line says one of the three records `FAILED`, run that script by hand before
going on — the verdict was valid, and what it said must not be lost.

## Project rules

`.harness/rules.json` holds checks this project's evaluators have learned to make.
`before-qa` matches them against each round's diff and `after-qa` holds the
verdict to them and keeps the issue log they are proposed from; `rules.py carry`
hands unresolved issues to each sprint's contract (step 1 of the sprint loop).

You never write a rule, the list, or the log yourself. When the run ends — done or
blocked — print the first line of `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/rules.py"
issues`: how many issues the run raised and how many of them are still open,
unconfirmed or resolved. A run that ends with open or unconfirmed issues has not
lost them, and the human should see that number without asking;
`/crystal-harness:status` prints the list. And when `rules.py candidates` has
something to show, say so in one line and point at `/crystal-harness:rules`;
proposing rules is a separate, human-approved step.

## The backlog

`<plan>/backlog.jsonl` holds what the product should also do and `spec.md` does
not say: requirements the human added with `/crystal-harness:backlog` after
planning, and gaps in the spec that agents ran into while building or grading.
`scripts/backlog.py` keeps it. You never write an item, a decision or the file
yourself, and you never approve anything — a proposal an agent made reaches the
spec only if the human approved it, and that happens in
`/crystal-harness:backlog`, not here.

Three mechanical steps are yours:

- **Collect what agents proposed.** An agent that finds the spec silent or
  contradictory does not build past its contract; it leaves a proposal in
  `<round dir>/proposals/`. After every validated verdict `round.py after-qa`
  collects them. After a sprint's contract is accepted there is no verdict yet,
  so run

  ```
  python3 "${CLAUDE_PLUGIN_ROOT}/scripts/backlog.py" collect <round dir>
  ```

  yourself. Either way each new proposal is recorded as waiting for a human.
  Exit 2 from `collect` means a proposals file was malformed: print its
  `REJECTED` lines, journal them, and carry on — a proposal that could not be
  read never blocks a round, and you never repair or retype one. Do not act on a
  proposal, do not hand one to any agent, and do not stop the run for one: the
  round goes on against the contract it has.
- **Write approved items into the spec** before each sprint is contracted — step 0
  of the sprint loop. Approving is the human's decision and writing it in is
  yours to time, and the two are apart on purpose: an item the human **held** is
  never handed to you, and an item approved while a final assessment runs waits
  for the next `/crystal-harness:build`.
- **Say what is waiting** when the run ends, done or blocked: print the first line
  of `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/backlog.py" list`. If any item is
  waiting for approval, say so in one line and point at `/crystal-harness:backlog`.
  If any is approved and not yet in the spec, say in one line that running
  `/crystal-harness:build` again takes it up. The human should see those numbers
  without asking.

An approved item has a `mode`. `build` means the product has to change, and costs
a sprint. `record` means the human looked at an agent's proposal and said the
build already does this — the spec is brought up to date and nothing is built,
contracted or graded for it. `backlog.py pending` prints `needsSprint` on its
second line and writes it into the file: `false` when every handed item is
`record`. You never change an item's mode and never decide that something is
"only documentation" yourself.

## Issues the human reported

`<plan>/reported-issues.jsonl` holds defects the human found by using the
product and reported with `/crystal-harness:issue`. `scripts/reported_issues.py`
keeps it. A report is not a backlog item: the spec already says what should
happen, so nothing is planned or contracted — the report rides along with the next
build, and the evaluator of that round answers for it. You never write a report or
a result yourself, and you never decide that one is fixed.

- **Hand over the open reports** at three points, and only these: before the
  first build of a sprint (step 3), at the start of every final round (step 1),
  and when reopening a passed assessment.

  ```
  python3 "${CLAUDE_PLUGIN_ROOT}/scripts/reported_issues.py" hand --out <round dir>/reported-issues.json
  ```

  It writes the open reports, and no file when there are none. In a sprint the
  file stays as it is for every round of that sprint: a report made in the middle
  of a sprint waits for the next hand-over, like everything else that arrives
  mid-sprint.
- **Whenever the file exists in a round directory**, give its path to every
  generator that builds or revises in that directory, and to the evaluator — as a
  path, never as your summary. `round.py after-qa` finds the file by itself: it
  rejects a verdict that does not say of every handed report whether it is
  `fixed`, `present` or `returned`, and rejects a pass while one is `present`.
- **After a verdict validates**, pass or fail, `after-qa` appends what the
  evaluator found for each report. `fixed` resolves it; `present` leaves it open,
  and it is one of the round's blocking issues, so the normal fail path deals
  with it; `returned` sends it back to the human and it is not handed over again.
- **When the run ends**, done or blocked, print the first line of
  `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/reported_issues.py" list`. If any report
  was returned, say so in one line and point at `/crystal-harness:issue`.

## Diagnosing a recurring issue

When `harness.diagnoseRecurringIssues` is `true` and a blocking issue's count in
`repeatedIssueFingerprints` has just reached **2** — the generator fixed it once and
it came back; `round.py after-qa` prints a `DIAGNOSE:` line for it — do not spawn
the next generator on a guess. Run the plugin's
`diagnose` workflow first, once per such issue, one issue at a time:

```json
{
  "roundDir": "<plan>/final/02",
  "issueId": "B-api-1",
  "verdictPath": "<plan>/final/02/verdict.json",
  "commit": "<git rev-parse HEAD>",
  "scratchDir": "<a directory outside the project, e.g. from mktemp -d>"
}
```

Start it by name (`crystal-harness:diagnose`) with the Workflow tool and wait for it.
One `harness-investigator` reproduces the issue and records what it sees; three
argue different kinds of cause without seeing each other; three more try to break
those arguments; one runs the deciding experiments and writes
`<round dir>/diagnosis/<issue id>/diagnosis.md`. Investigators cannot edit source —
the guard holds them to that directory.

Then spawn the revising generator as usual and add one line to its brief: the path
of the diagnosis. Do not summarise it. Journal the root cause and the confidence the
workflow returned.

- If the workflow returns `not_reproduced`, treat it as one failure to reproduce
  under the stopping rule below and pass that to the generator instead of a
  diagnosis.
- If it returns `incomplete`, or `diagnosis.md` does not exist, journal that and go
  on without one. A missing diagnosis never blocks the round.
- Diagnose an issue once. If it reaches a third recurrence the stopping rule ends
  the loop; a second diagnosis of the same issue is not a way around that.

It costs eight agents per issue. That is the price of not spending a third revision
— and then the human's attention — on the same wrong guess.

## Parallel evaluation

When `harness.parallelEvaluation` is `true`, the "evaluate" step of a sprint round
and of a final round is this procedure instead of a single evaluator. Everything
before it (`round.py before-qa`, the context reset) and after it (`round.py
after-qa`, branching) is unchanged.

1. **Clear the lens directory**: `rm -rf <round dir>/lenses`. A lens file left from
   the previous round in the same directory must not be there to be read as this
   one's. (The merge also checks every file's round and commit, so this is the
   belt, not the braces.)
2. **Start the plugin's `evaluate` workflow** with the Workflow tool, by name
   (`crystal-harness:evaluate`), passing `args` as a JSON object:

   ```json
   {
     "roundDir": "<plan>/final/02",
     "phase": "final",
     "sprint": null,
     "round": 2,
     "commit": "<git rev-parse HEAD>",
     "browser": false,
     "reproduce": true,
     "recheck": { "previousCommit": "<commit the previous round graded>",
                  "previousRoundDir": "<plan>/final/01" },
     "earlierSpecs": [".harness/plans/01-kanban-board/spec.md"],
     "baseCommit": "<state.json baseCommit>"
   }
   ```

   - `roundDir` is the resolved path — `.harness/plans/02-csv-export/final/02`,
     never the literal `<plan>`.
   - `earlierSpecs` is the `spec.md` of every plan before this one, in order
     (`plans.py list --json` gives each plan's `directory`); leave it out, with
     `baseCommit`, in the project's first plan.
   - `phase` is `"sprint"` or `"final"`; `sprint` is the sprint index, or `null`.
   - `round` is the number the verdict will carry — the same value you pass to
     the merge in step 4.
   - `browser` is what `round.py settings` printed for this kind of round —
     `browser.sprint` in a sprint, `browser.final` in the final assessment —
     never `harness.browserVerification` read by you: with `"final"` the two
     differ, and `merge_verdicts.py` expects the lenses that value implies.
     `reproduce` is `harness.reproduceBlockingIssues` (default `true`).
   - `recheck` is `null` on a first evaluation. On a re-check give
     `previousCommit`, and `previousRoundDir` only in a final assessment — in a
     sprint the previous verdict is still in the round directory. On the first
     round of a later assessment add `"specAmended": true` and point both at the
     last final round that passed ("The final assessment").

   The workflow runs the `code` lens alongside `tests` → `api` → (`screen` when
   the browser is enabled), each a fresh `harness-evaluator`, then has one more
   fresh evaluator per blocking issue try to reproduce it from its steps alone.
   The lenses that run the application go one after another because they share
   its ports and datastore; do not ask for more parallelism than that.
3. **Wait for the workflow to complete.** It runs in the background and you are
   notified; do nothing else to the round meanwhile. Its result is a summary, not a
   verdict — do not act on it.
4. **Merge**:

   ```
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/merge_verdicts.py" <round dir> --round <n>
   ```

   Exit 0: `verdict.json` and `qa.md` are written. Exit 2: nothing was written, and
   it printed why — a lens is missing, malformed, self-contradictory or stale.
   Relaunch the workflow **once** with `resumeFromRunId` and the same args, so the
   lenses that finished return their cached results and only the missing one runs
   again, then merge again. A second exit 2 is an escalation: set
   `phase: "blocked"` with the printed reasons. Never write or patch a lens file or
   `verdict.json` yourself, and never treat a round that did not merge as a fail.
5. Continue with `round.py after-qa` exactly as for a single evaluator.

Each lens and each reproduction is a ledger entry of its own, so `ledger.py report`
shows what this mode costs next to what it found. That comparison — against a run
with `parallelEvaluation: false` — is the evidence for keeping it on.

## Team build

When `harness.teamBuild` is `true`, the **first build** of a sprint — step 3
"Implement" — is this procedure. Revisions after a failed QA round are not: those
stay with one generator, because they work a short list of blocking issues.

A team build needs agent teams, which are experimental and off by default, and an
interactive session. Check first:

```
echo "${CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS:-0}"
```

If that does not print `1`, say one line — team build is configured but agent
teams are not enabled, so this round builds with a single generator — journal it,
and do the normal build step. Never treat that as an error.

1. **Split.** Set `phase: "building"` (and `currentRound` as the build step says).
   Spawn a fresh `harness-generator` **without a `name`**, in the **splitting**
   phase, with `config.json`, `spec.md`, the contract, and the round directory
   `<plan>/sprints/NN`. It writes `<round dir>/split.json` and no code.
2. **Validate**:

   ```
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/team_build.py" validate <round dir>/split.json
   ```

   Violations go back once to a fresh generator in the splitting phase with the
   exact list. If the second plan is still invalid, or the plan has a single
   builder, do the normal single-generator build instead and journal why. A plan
   with one builder is a legitimate answer: it means the work has no seam.
3. **Activate**: `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/team_build.py" activate <round dir>/split.json`.
   This installs `.harness/split.json`, which is what the guard reads. From here
   until step 7 no agent other than the builders may be running.
4. **Spawn the builders.** For each builder in the plan, one Agent call with
   `name: "builder-<name>"` and the `harness-generator` agent type — the name is
   what makes it a teammate, and a hook refuses any other name for a generator.
   Give each the same brief:
   - it is `builder-<name>`, building in the round directory `<round dir>`;
   - its `scope` and `owns`, verbatim from the plan;
   - every pinned interface, verbatim;
   - the other builders' names and scopes, so it knows whom to ask;
   - the commit command with the script's real path:
     `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/team_build.py" commit --builder <name> -m "…"`;
   - that it follows the `team-build` skill's "Building as `builder-<name>`".

   Give no builder a summary of another's progress, and do not build anything
   yourself while they work.
5. **Wait until every builder has reported done.** Builders message each other
   about interfaces; that is the point of a team. Step in only if one asks you to
   settle a disagreement about a pinned interface — decide, tell every builder it
   touches, and journal the decision. A builder that says its report was refused
   has handed it back: place it as "A file an agent handed back" says, with
   `--agent builder-<name>`, before the check below.
6. **Check what they left**:

   ```
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/team_build.py" check
   ```

   Exit 0: clean. Exit 2: each printed line names the builder who can fix it —
   send that builder its lines verbatim, wait, and check again. After **two**
   rounds of that, stop sending: journal what is still outstanding and go on; the
   evaluator will grade what exists. Lines addressed to `nobody` are a path with
   no owner — ask the builder whose paths are nearest to remove or claim it.
7. **Stand the team down.** Ask each builder to shut down and wait until all have.
   Then, in this order:

   ```
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/team_build.py" report
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/team_build.py" deactivate
   ```

   `report` joins the builders' own reports (`reports/builder-<name>.md`) into
   `<round dir>/build-notes.md`, which is what the evaluator reads. Do not write or
   edit that file yourself.
8. Run the project's `commands.build` and `commands.test` once and note the
   literal outcome in the journal — the builders tested their own parts, and this
   is the first time the whole has been run. A red build or suite here goes to
   the evaluator like any other state of the tree; do not send the builders back
   in.
9. **Reported issues, if the round has any.** The builders were not given the
   round's `reported-issues.json`: no split plan says whose a report is, and a
   defect the human found does not respect the seams the plan drew. If that file
   exists, spawn **one fresh `harness-generator`, without a `name`**, now that
   the team has stood down and the split plan is no longer active. Give it
   `config.json`, `spec.md`, the contract and the file, and the instruction to
   work the reported issues only. It commits its fixes and **adds** a "Reported
   issues" section to the `build-notes.md` that `team_build.py report` wrote — it
   does not rewrite what the builders reported. Without this step the evaluator
   would be answering for defects nobody was asked to fix, and the round would
   fail on them every time.

Then continue with the round as usual (`round.py before-qa`, context reset,
evaluation).

Builders are teammates, so they are not reused: a later round's build, if it is a
team build, starts from a new split plan and new builders.

## Without an evaluator

If `harness.useEvaluator` is `false`, run generation only: each sprint is
contracted — checked by `validate_contract.py`, reviewed by nobody, whatever
`contractReview` says — and built,
the generator writes `build-notes.md`, no sprint is marked `passed`, and no final
assessment runs. Tell the human plainly that nothing was verified. Never let the
generator's notes stand in for a verdict.

## A run started before 0.19.0

Until 0.19.0 a run could be built without sprints (`harness.useSprints: false`):
one generator built the whole spec, and the final assessment did all the grading.
That mode is gone, and `useSprints`, `maxSprints`, `maxRunTokens`,
`maxRunCostUsd` and `costPerMTokUsd` in an existing `config.json` are ignored. A
run that was built that way is recognisable from `state.json`: `sprints` is empty
while `finalRounds` is not, or while the phase is `final-qa` or `final-building`.
Do not start a sprint loop over a spec that is already built — continue with the
final assessment. If the phase is `building` with `currentSprint: null`, the
single build was interrupted: stop and ask the human whether to assess what
exists or to start the sprint loop from the spec.

## The sprint loop

Repeat until the feature ordering in `spec.md` is exhausted and step 0 hands over
nothing, or you escalate. Then go to the final assessment — reaching the end of the
feature ordering is **not** the end of the run. Nothing caps the number of sprints:
the spec decides how many there are, and the spec can grow.

### 0. Backlog

Before every sprint — the first one included, and again at the moment the feature
ordering looks exhausted — ask whether the spec has to grow first. `NN` is the
sprint that would be contracted next:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/backlog.py" pending --sprint <NN> \
  --out <plan>/sprints/NN/backlog-items.json
```

It writes the approved items that are not in the spec yet — never a held one —
and writes no file when there are none. No file → go on: to the contract, or to
the final assessment if the feature ordering is exhausted. A file → amend the
spec before anything else:

1. Set `phase: "planning"`, `currentSprint` to `NN` and `currentRound: null`, and
   rewrite `handoff.md` to match, with "Next action" = amend `spec.md` from
   `backlog-items.json`. A crash here must resume here, not at a contract for a
   spec that was half amended.
2. Spawn a **fresh `harness-planner`** in the **amending** phase with the paths to
   `config.json`, `spec.md` and `backlog-items.json`. Give it nothing else — not
   your reading of the items, and not what the run has built so far beyond what
   the files say.
3. Check that every item made it in:

   ```
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/backlog.py" specified \
     --file <plan>/sprints/NN/backlog-items.json
   ```

   Exit 0 records the items as in the spec. Exit 2 names the items `spec.md` does
   not mention: send that list, once, to a fresh planner in the amending phase.
   If the second attempt still exits 2, escalate — set `phase: "blocked"` with the
   printed lines. Never mark an item yourself and never edit `spec.md`.
4. Read `git diff -- <plan>/spec.md`. You are not reviewing the planner's
   judgement; you are looking for one thing: a change to a part of the spec no
   handed item touches. If there is one, name the section in the report block.
5. Journal which items went in and which feature-ordering entries they became —
   for a `record` item, none — and commit `spec.md` and `backlog.jsonl`.

**Then go on by what the hand-over said, not by your reading of the spec.**
`needsSprint: true` → the feature ordering grew; contract the next sprint.
`needsSprint: false` → nothing was added to build. The sprint loop is where it
was before step 0: contract the next sprint if the feature ordering still has
unbuilt entries, and otherwise leave the loop. The directory `sprints/NN` may
then hold nothing but `backlog-items.json`; that is expected, and the sprint
numbered `NN` is still the next one to be contracted. **Do not contract a sprint
for a `record` item, and do not start or reopen an assessment because of one** —
the human decided the build already does it, and a sprint or a round spent
confirming that is the cost this mode exists to avoid. The next assessment that
runs for any other reason grades it, like everything else in the spec.

**Do not stop for approval here.** The human approved the items; stopping again at
every sprint boundary would stall an unattended run on a decision already made.
What they get instead is the report block of the sprint that follows, which names
the items and anything step 4 found.

The sprint under way is never touched by this. An item approved in the middle of a
sprint waits for the next boundary: a contract cannot change once it is accepted,
and a sprint whose target moved cannot be graded.

### 1. Contract

Set `phase: "contracting"`, `currentSprint` to this sprint and `currentRound: null`.

First write down what earlier sprints found and nobody has shown fixed:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/rules.py" carry --sprint <this sprint> \
  --out <plan>/sprints/NN/known-issues.json
```

It lists every issue from the log that is still open or unconfirmed — mostly
non-blocking issues, which no revision is ever asked to fix — and is an empty list
for a first sprint. Without it those issues are never mentioned again. You do not
edit the file or summarise it to anyone. If the script exits non-zero, say one line
and contract without the list, leaving `--known-issues` off below. It can go in
the same message as step 0's `backlog.py pending` and as the edit of `state.json`:
none of the three depends on another.

Spawn a **fresh `harness-generator`**, with the `contract` options, with the sprint
index and the paths to `config.json`, `spec.md` and `known-issues.json`. That file
is the generator's view of earlier findings — every earlier sprint's, not only the
last one's, and without what has since been fixed — so do not hand it earlier
verdicts as well. It writes `<plan>/sprints/NN/contract.md`.

Check the contract's shape before anyone reviews it:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/validate_contract.py" <plan>/sprints/NN/contract.md \
  --known-issues <plan>/sprints/NN/known-issues.json
```

It enforces the criterion cap (`harness.maxAcceptanceCriteria`, default 20), 3–7
scope items and unique ids, and that `## Known issues` says of every issue in the
list whether the sprint takes it (naming the criteria that cover it) or leaves it
(with a reason). Which ones to take is the generator's call; leaving one
unmentioned is not. If it prints violations, send the contract back once to
a fresh generator in the contract-revision phase (the `contract` options again)
with that exact list and the instruction to move trailing scope items to "Out of
scope" rather than compress criteria. If the second attempt still fails, escalate.
Never spend an evaluator on a contract that fails this check.

### 2. Contract review

**If `contractReview` is `false`** (from `round.py settings`), nobody reviews the
contract: one that passed `validate_contract.py` is the contract. Set the
sprint's `contractRounds` to 0, journal in one line that the contract was checked
by the script and reviewed by nobody, and go to the `backlog.py collect` at the
end of this step. Do not review it yourself in the evaluator's place — a review
by the orchestrator is not the check this step was, and reads as if it were.

Otherwise spawn a **fresh `harness-evaluator`**, with the `contractReview`
options, with the contract, the spec and `known-issues.json`. It appends its
review block.

- `accepted` → continue.
- `accepted-with-amendments` → continue. The amendments in the review block are
  part of the contract; the building generator and the QA evaluator both read them.
- `changes-requested` → spawn a fresh generator in the **contract-revision** phase
  with only `contract.md` — no prior verdicts or handoff, and `spec.md` only when a
  `[blocking]` item is about spec coverage. It edits what the
  `[blocking]` items name and appends `## Revision n changes`. Re-run
  `validate_contract.py`, then spawn a fresh evaluator for round 2, telling it to
  review only the listed changes and the round-1 blocking items. **At most two
  rounds.** If round 2 still requests changes, escalate: print both drafts and the
  outstanding disagreement, log it, set `phase: "blocked"`, and stop.

Run `validate_contract.py` again after every review round too, with the same
`--known-issues` — an amendment must not take the contract past the cap, and a
revision must not drop a known issue. Journal the decision and reason each round,
and set the sprint's `contractRounds`.

Nothing more is needed to close a known issue the sprint took: `rules.py record`
reads the contract beside each verdict, and when every criterion named for a taken
issue passes, it notes in the log that this sprint closed it.

Once the contract is accepted, run `backlog.py collect <plan>/sprints/NN` ("The
backlog"): drafting and reviewing a contract is where a gap in the spec is most
often noticed. It goes in one message with the hand-over and the `state.json`
edit of step 3.

### 3. Implement

Set `phase: "building"` and `currentRound: 1`. Hand over the open reports from the
human to `<plan>/sprints/NN/reported-issues.json` ("Issues the human reported");
if that writes a file, the building generator gets its path beside the contract.
(In a team build the builders are not given it; one generator works the reported
issues after the team has stood down — step 9 of "Team build".) If
`harness.teamBuild` is `true`, run
"Team build" above for this sprint — the contract's pinned interfaces are the
starting point for the split plan's — and continue from the next step. Otherwise
spawn a **fresh `harness-generator`**, with the `build` options,
with the accepted contract. It implements, commits, self-checks its own build/typecheck/tests, and
writes `build-notes.md` — or, if a rule outside the plugin refused that write, hands
it back; place it then ("A file an agent handed back").

If it reports a failing build or failing tests it could not fix, do not proceed to
evaluation — that spends a whole cycle re-discovering a known fact. Go straight to
revision, or escalate if revisions are exhausted.

### 4. Evidence and context reset — one message, mandatory

Before the evaluator runs, in a single message:

1. `round.py before-qa --round-dir <plan>/sprints/NN --base <base>` ("Before the
   evaluator"). A revision round gets it again — the diff the revision produced
   is the one nobody has looked at.
2. Update `state.json`: `phase: "qa"`, sprint status `qa`, `lastGoodCommit` = HEAD.
   Note the `lastGoodCommit` it held before — on a revision round that is the
   commit the previous QA round graded, and step 5 needs it.
3. Rewrite `<plan>/handoff.md` in full, using the `harness-protocol` template.
   "Done" contains only work the generator verified. "Approaches already tried and
   rejected" carries forward from every prior round of this sprint.

`before-qa` writes the journal entry for the evidence; add one of your own only
for something it does not say.

Then, in the next message, spawn the evaluator as a **new subagent with no shared
context**. Do not summarize the generator's session to it. Do not tell it what the
generator claims works. It gets file paths and the running app; that is the entire
point.

If `harness.contextReset` is `false`, skip only the fresh-agent part — the handoff is
still written, because it is what makes the run resumable.

### 5. Evaluate

If `harness.parallelEvaluation` is `true`, run "Parallel evaluation" above for this
round and skip to `after-qa`. Otherwise:

Spawn a **fresh `harness-evaluator`**, with the `sprintQa` options, with
`config.json`, `spec.md`, the contract, the generator's notes (the path
`returned_files.py notes-path` prints — see "The generator's notes"), and the
sprint directory. It reads `harness.browserVerification` to decide its
verification mode — with `"final"`, a sprint round is headless — and exercises
the app through that mode: the browser via Playwright when enabled, the API,
datastore and test suite in every mode. It locates the cause of each failure in
the code, and writes `qa.md`, `verdict.json`, and screenshots.

On a revision round, tell it this is a **re-check**, and give it the commit the
previous round graded (noted in step 4). The previous `verdict.json` is still in
the sprint directory until the evaluator overwrites it; the evaluator reads it
first. It re-verifies failed and diff-affected criteria, runs the full test suite
as the regression check, and carries the rest — see its "Re-check rounds" section.
This is a pointer to files, not a summary: do not tell it what the generator claims
to have fixed.

If the evaluator handed `qa.md` or `verdict.json` back instead of writing it, place
it first ("A file an agent handed back"). Then run

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/round.py" after-qa --round-dir <plan>/sprints/NN
```

("After the evaluator"). Exit 2 → send the verdict back once with the printed
list and run it again. Exit 0 → the verdict is validated and recorded, the
sprint's `verdicts` array and `repeatedIssueFingerprints` are up to date, and the
report is printed.

### 6. Branch on the verdict

**Pass** — commit the sprint artifacts, mark the sprint `passed`, record the commit,
write the handoff, and move to the next sprint. `after-qa` has already cleared
`repeatedIssueFingerprints` and journalled the verdict.

**Fail** — first read the `STOP:` lines `after-qa` printed. If there is one, do
step 7 instead of anything below.

Otherwise set `phase: "revising"`, increment the sprint's `revisions`, and set
`currentRound` to `revisions + 1`. Do not touch `repeatedIssueFingerprints`: the
script has counted this verdict's blocking issues and dropped the ids that did
not recur.

If `after-qa` printed a `DIAGNOSE:` line, run "Diagnosing a recurring issue" above
before the next step.

Then spawn a **fresh `harness-generator`**, with the `revision` options, with
`verdict.json` and the instruction to work the **blocking issues only**. Give it
the file, not your reading of it — in particular do not drop an issue marked
`verification: "not_reproduced"`; whether a defect is real is not yours to decide.
When an issue is at recurrence ≥ 2, instruct it explicitly that a patch has already
failed and it must change approach — for Design, Originality and Product depth
issues, that means replacing the approach, not refining it. Return to step 4.

### 7. Stopping rules — these are not advisory

Stop, set `phase: "blocked"`, write `blockedReason`, journal it, and ask the human,
whenever any of these holds. `round.py after-qa` checks the first three after
every failing verdict and prints a `STOP:` line for each that holds; the fourth is
yours to notice.

- `revisions` would exceed `maxRevisionsPerSprint`.
- Any `repeatedIssueFingerprints[id] >= 3` — three verdicts, same defect. Not two:
  the round that finally clears a design or depth issue is often the one that scraps
  the previous approach, and cutting that off at two is how a run stops just short.
- The last two `verificationMode` values in the sprint's `verdicts` array are both
  `degraded`. Browser verification was configured and did not work; the harness is
  not measuring what it was told to measure, so fix the environment before spending
  more rounds. A `headless` verdict is **not** a degraded one and never counts
  toward this rule: nothing is broken when nobody asked for a browser — and with
  `browserVerification: "final"`, nobody asked for one in a sprint.
- The generator reports a blocking issue it could not reproduce twice in a row —
  or once, when the verdict already marked that issue `not_reproduced`. Two
  independent failures to reproduce mean the report, not the code, needs a human.

When you escalate, print: the sprint, the six scores per round,
the blocking issues in order with their repro steps and causes, what was tried across
rounds, the ledger totals so far, and the specific decision you need. Do not propose
to "try once more".

## The final assessment

**The run is not finished until a final assessment passes.** Sprint verdicts grade
increments against contracts the generator helped write. Only this pass asks whether
the product `spec.md` described actually exists, and it is where a build of ten
passing sprints is found to be a collection of facades.

Run it after the sprint loop ends for any reason other than an unresolved block.

**In a plan after the first, the assessment grades this plan's spec — not the whole
product over again.** `SPEC-n` criteria are derived from `<plan>/spec.md` alone.
The earlier plans' specs, named under its "Builds on", go to the evaluator as
read-only context: they say what the existing behaviour this plan touches is
supposed to be, and nothing in them is a criterion. What those plans built is
held by the project's own test suite, which every final round runs in full: a
test that passed at this plan's `baseCommit` and fails now is a blocking issue of
this round, whichever plan wrote the code under it. Tell the evaluator both
things in its prompt, and give it `baseCommit` from `state.json`. If the project
has no test suite covering an earlier plan's behaviour, nothing here re-verifies
it — say so in the report when the assessment passes, rather than letting a pass
read as "nothing that existed was broken".

**An assessment is the run of final rounds that follows one sprint loop.** A run
whose spec grew from the backlog after an assessment passed goes back to sprints
— when the human runs this command again, never on its own — and is then assessed
again: a second assessment. Round directories keep counting across assessments
(`final/04` follows `final/03`), and two things restart with each one:

- `maxFinalQaRounds` counts the rounds of this assessment only — and, within it,
  the rounds since it last passed, if it was reopened;
- `repeatedIssueFingerprints` is cleared when it starts.

**Only the first assessment of a run grades from scratch.** The first round of
every later assessment is a **re-check against the last final round that
passed**: the product that round passed is still there, and what has changed
since is known exactly — the sprints built after it and the amendments to
`spec.md`. Deriving every `SPEC-n` again and re-verifying all of them costs as
much as the first assessment did and finds what the test suite and the diff
already say. So give that first round the passing round's `verdict.json` and
`commit` (in parallel evaluation: `recheck.previousCommit` and
`recheck.previousRoundDir`, with `recheck.specAmended: true`), and tell the evaluator this is a re-check **after
the spec was amended** — its "Re-check after the spec was amended" section says
what that adds: it keeps the `SPEC-n` it was given, derives new ones for what the
spec has gained since that commit, re-verifies every criterion the diff or an
amendment touches, and runs the whole suite. If that round's `verdict.json` is
not on disk, or it did not pass, there is nothing to re-check against: run a
first evaluation instead and journal why.

**An assessment that passed can be reopened**, without going back to sprints, when
the human has reported a defect since (`/crystal-harness:issue`). The spec has not
changed, so there is nothing to plan or contract and nothing to assess afresh:

1. `NN` is the directory after the last final round. Hand the open reports to
   `<plan>/final/NN/reported-issues.json`. No file → there is nothing to reopen.
2. Set `phase: "final-building"` and `currentRound` to `NN`, rewrite the handoff,
   and clear `repeatedIssueFingerprints`. Spawn a fresh `harness-generator`, with
   the `revision` options, with `config.json`, `spec.md` and that file, and the instruction to work the reported
   issues only. It writes `<plan>/final/NN/build-notes.md`.
3. Run round `NN` below from step 2 — the hand-over of step 1 is already done —
   as a **re-check** against the round that passed: give the evaluator that
   round's `verdict.json` and `commit`. It belongs to the same assessment, keeps
   its `SPEC-n` ids, and counts as the first round since the pass.

Every entry of `finalRounds` carries its `assessment` number — 1 for the first,
one more each time the run returns from a sprint loop. `round.py after-qa` sets
it: `rules.py record` works the number out from the issue log, and the summary
is given the same one.

For round `NN`, starting at 01 or at the directory after the last final round:

1. In one message: set `phase: "final-qa"` and `currentRound` to `NN`, write the
   handoff, and hand over the open reports from the human to
   `<plan>/final/NN/reported-issues.json` ("Issues the human reported").
2. Run `round.py before-qa --round-dir <plan>/final/NN --base <base>` ("Before the
   evaluator"). On the first round of an assessment the base is the last sprint's
   `commit`; on later rounds it is the previous round's `commit`. (This base is
   for the evidence only. The commit a later assessment's first round re-checks
   against is the passing round's, which is older: the evaluator has to see
   everything built since.) If nothing outside `.harness/` changed since that
   base — the usual case on an assessment's first round, where every diff was
   already examined in its own sprint — the script gathers nothing and says so.
3. If `harness.parallelEvaluation` is `true`, run "Parallel evaluation" above for
   `<plan>/final/NN/` and go to step 4. Otherwise spawn a **fresh
   `harness-evaluator`**, with the `finalQa` options, with `config.json`,
   `spec.md`, the running app, `<plan>/final/NN/`, and the path of
   `reported-issues.json` when step 1 wrote one. On the first
   round of the run's first assessment it derives
   `SPEC-n` criteria from the spec itself — there is no contract to negotiate,
   which is the point. On the first round of a later assessment, tell it this is
   a **re-check after the spec was amended** and give it the last passing final
   round's `verdict.json` and `commit`, as above. On later rounds of the same
   assessment, tell it this is a **re-check** and give it the previous round's
   `<plan>/final/NN/verdict.json` and `commit`: it reuses those `SPEC-n` ids,
   re-verifies failed and diff-affected criteria, and runs the full test suite as
   the regression check.

   **When `browserVerification` is `"final"`, the first round of the run's first
   assessment is the first time anyone has looked at the interface.** Every
   sprint passed headless, with its browser-only criteria unchecked and design,
   originality and craft not graded. Expect this round to find what that left —
   a control wired to nothing, a layout that does not hold together — and say so
   in its report block when it does: those are not regressions, and the rounds
   that fix them are the price that setting was chosen to pay later rather than
   in every sprint.
4. Run `round.py after-qa --round-dir <plan>/final/NN` ("After the evaluator").
   Exit 2 → send the verdict back once with the printed list and run it again.
   Exit 0 → it is validated and recorded, and appended to `finalRounds` with its
   verification mode and its `assessment`.
5. **Pass** → commit. If the human reported a defect while this round ran, reopen
   the assessment as above. Otherwise set `phase: "done"`, write the final
   handoff, and report. **Do not run step 0 of the sprint loop here, and do not
   go back to sprints**, whatever the backlog holds: a final round is where
   evaluators find the most gaps in the spec, and a run that took each approved
   one straight back into a sprint and a new assessment would never end — each
   assessment proposes the next one's work. Proposals from this round are
   collected and wait for the human; items already approved wait too. Say in
   the report how many of each there are, and that `/crystal-harness:build`
   takes the approved ones up when the human runs it.
   **Fail** → if `after-qa` printed a `STOP:` line, do step 6. Otherwise set
   `phase: "final-building"` (leave `currentRound` at `NN` — the fix
   is written into this round's directory), run "Diagnosing a recurring issue" if
   `after-qa` printed a `DIAGNOSE:` line, then spawn a fresh generator, with the
   `revision` options, against the
   blocking issues only — with the path of this round's `reported-issues.json`,
   when there is one — which writes `<plan>/final/NN/build-notes.md`; then
   increment the round and return to step 1.
6. Stop and ask the human when the rounds of this assessment — since it began, or
   since it last passed — would exceed `harness.maxFinalQaRounds`, or when a
   blocking issue hits the same recurrence limits as above. `after-qa` prints a
   `STOP:` line for each of these.

## Between phases

After every sprint and every final round, regardless of outcome: `state.json`
updated, `handoff.md` rewritten, journal appended, artifacts committed —
`<plan>/ledger.jsonl` among them, since the hook has been appending to it. A run that crashes must be resumable from those files alone.

## Report as you go

After each sprint and each final round print a short block. `round.py after-qa`
prints most of it, and you print what it printed, unchanged: the number, verdict,
verification mode, six scores with the previous round's for comparison (waived
ones shown as waived, not as a number), criterion counts, blocking issues (and how
many of them were independently reproduced, when parallel evaluation ran),
whether a codex review ran, whether the round weakened its tests, what the
evaluator found for each defect the human reported, the round's tokens and agent
time from the ledger, and how many proposals the round's agents left for the
human. Do not recompute any of it, and never quote a token figure from anywhere
else.

Add what only you know: any backlog items written into the spec before this
sprint (their ids, the feature-ordering entries they became — or, for a `record`
item, that it was written into the spec and nothing was built for it — and
anything step 0 found changed outside them), whether the sprint's contract was
reviewed by an evaluator or by the script alone, whether a final round graded
from scratch or re-checked against which round, and what comes next. Do not
editorialize about progress.

Say the mode every time. A reader scanning a run of passes needs to see at a glance
which of them looked at the interface and which did not.
