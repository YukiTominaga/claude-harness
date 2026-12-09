# crystal-harness

English | [日本語](README.ja.md)

A Claude Code plugin that packages a multi-agent harness for long-running application
development. It separates the agent that builds from the agent that grades, replaces
"is this good?" with a thresholded rubric, resets context through files instead of
compacting it, makes each sprint an agreement rather than a guess, and never lets a
run finish without an independent assessment of the whole product.

Modeled on Anthropic's
[Harness Design for Long-Running Application Development](https://www.anthropic.com/engineering/harness-design-long-running-apps).

## The failure modes it addresses

| Failure | What it looks like | What the harness does |
| --- | --- | --- |
| **Loss of coherence / context anxiety** | As the window fills, the agent cuts scope and wraps up prematurely. | Context **reset**, not compaction. At every phase boundary the run writes `handoff.md` and a *fresh* agent picks it up. Nothing depends on conversation history. |
| **Self-evaluation leniency** | Asked to grade its own output, an agent confidently praises mediocre work. | Generation and evaluation are different agents with different prompts, different tools, and no shared context. A hook makes the boundary structural, not advisory. |
| **Poor QA judgment** | It finds a real issue, talks itself into deciding it isn't a big deal, and approves. It tests superficially and misses edges. | Six thresholded dimensions with behavioral anchors, 20 calibration examples, and explicit anti-sycophancy rules — a criterion not exercised is `not_verified`, never `pass`. |
| **Display-only depth** | Every surface renders; nothing can be manipulated. | **Product depth** is its own graded dimension with a threshold of 4. A control that opens a menu whose selection does nothing scores 2. |
| **Under-scoping** | A one-line prompt produces a thin three-feature app. | A planner writes a scope-complete spec before any code exists — ambitious on scope, deliberately silent on implementation. |
| **Passing sprints, failing product** | Ten sprints pass; the app doesn't hold together. | A **final assessment** graded against `spec.md` with criteria nobody negotiated. The run is not finished until it passes. |
| **A grader with the author's priors** | Generation and evaluation are separate agents, but still the same model family reading a diff that family wrote. | An optional independent review of each diff by a non-Claude model (the `codex` plugin), recorded as evidence the evaluator must confirm against the code — never as a gate. |
| **QA too slow to run** | Browser verification dominates the cost of a round, so it gets skipped informally and nobody records that it was. | Browser verification is a config flag with **three recorded modes**. A round that skipped it says so in the verdict, and a round that wanted it and did not get it can never pass. |
| **Tests that vouch for themselves** | The evaluator leans on the project's test suite, and the generator wrote it. A failing test deleted or skipped never shows up as a red suite. | A script reports what each round did to the tests before the evaluator runs. If the suite was weakened, no earlier pass may be carried on its strength, and the verdict validator enforces that. |
| **The same defect, again** | Every evaluator starts a round knowing nothing about the rounds before it, so a kind of defect it missed once it can miss again. | An issue log that outlives the verdicts, and **project rules** drawn from it: concrete checks with a trigger readable from a diff, approved by a human, handed to the evaluator whenever a round's diff hits the trigger. The validator rejects a verdict that leaves one out. |
| **Findings that vanish** | A round's verdict is overwritten by the next one, and a non-blocking issue nobody picked up is never mentioned again. After the run, nobody can say what was found or what became of it. | The issue log keeps every issue with the sprint or final assessment that raised it, and a line for every round. A script — not anyone's memory — says which issues are **open**, which a later round re-checked and found **resolved**, and which were simply not reported again. The next sprint's contract is handed every unresolved one and has to say whether it takes it or leaves it. |
| **A fix that was a guess** | A blocking issue comes back after it was "fixed", and the next attempt is a smaller version of the last. | Optionally, a returning issue is **diagnosed** before anyone touches the code again: evidence, three competing hypotheses argued apart, a refutation of each, then the experiments that decide. |
| **A spec frozen at the start** | A requirement you think of mid-run or after it, or a gap in the spec an agent runs into while building or grading, has nowhere to go: a contract cannot change once it is accepted, sprints are cut only from the spec, and the final assessment grades only the spec. | A **backlog**. You add an item at any time; an agent leaves a proposal and carries on with its contract, and the proposal goes nowhere until you approve it. The planner writes approved items into `spec.md` at a sprint boundary, a script refuses to count one the spec does not name, and from there sprints build them and the product is assessed again — after a run is done, too. |
| **A defect only its user sees** | You use the product and something the spec promises does not work. No evaluator caught it, and there is nowhere to say so: the backlog would rewrite a spec that is already right. Or you say it in passing, and it is "fixed" on the generator's word. | `/crystal-harness:issue` records the **report** in your words. It rides along with the next build, and that round's verdict has to answer for it — fixed, still present (a blocking issue, and the round fails) or returned to you — or a script rejects the verdict. Only an evaluator's observation resolves a report, and after a run is done a report reopens the assessment that passed. |

## Install

```bash
git clone <this repo>
claude
```

Then, inside Claude Code:

```
/plugin marketplace add YukiTominaga/claude-harness
/plugin install crystal-harness@crystal-harness
```

For local development against an uncommitted checkout, add the marketplace from the local
path instead:

```
/plugin marketplace add /absolute/path/to/claude-harness
/plugin install crystal-harness@crystal-harness
```

Restart Claude Code. Or, for a throwaway trial without installing:

```bash
claude --plugin-dir /absolute/path/to/claude-harness/crystal-harness
```

Verify — the inventory should show 4 agents, 1 MCP server, 3 hooks, and 14 skills (the
nine commands are counted as skills alongside the five reference skills), plus the
`evaluate` and `diagnose` workflows:

```bash
claude plugin details crystal-harness
```

Requires `python3` (the ownership hook and the helper scripts) and `node`/`npx`
(Playwright MCP, fetched on first use — only needed when you turn browser
verification on).

Optional: install [`openai/codex-plugin-cc`](https://github.com/openai/codex-plugin-cc)
and each round's diff also gets an independent review from a non-Claude model.

```
/plugin marketplace add openai/codex-plugin-cc
/plugin install codex@openai-codex
/codex:setup
```

The harness detects it by finding its `codex-companion.mjs` and asking it whether
it is ready — installed but unauthenticated counts as absent, because it cannot
review anything. Nothing breaks without it; see "Independent review" below.

### Updating

```bash
claude plugin marketplace update crystal-harness
claude plugin update crystal-harness@crystal-harness
claude plugin list --json | grep -A1 crystal-harness   # confirm "enabled": true
```

`plugin update` has been seen once (Claude Code 2.1.226) to install the new version
and leave it **disabled**. The symptom is every `/crystal-harness:*` command coming
back `Unknown command` in the next session. If `enabled` is false, run
`claude plugin enable crystal-harness`. Then restart.

**0.16.0 renamed the generator's notes from `report.md` to `build-notes.md`**, and a
builder's report from `reports/<name>.md` to `reports/builder-<name>.md`. A run
started on an older version keeps working after the update: whoever reads a
round's notes reads `build-notes.md`, falls back to the legacy `report.md` only when
`build-notes.md` is absent, and ignores the legacy file when both exist. See
"[`build-notes.md`, formerly `report.md`](#build-notesmd-formerly-reportmd)".

**0.19.0 removed the no-sprint mode, the sprint cap and the budget caps.** Every run
is now the sprint loop followed by the final assessment, and
`/crystal-harness:build` takes no argument. `useSprints`, `maxSprints`,
`maxRunTokens`, `maxRunCostUsd` and `costPerMTokUsd` in an existing `config.json`
are ignored. A run that was built without sprints (`useSprints: false`) on an
older version is not put through a sprint loop after the update: it continues
with its final assessment, and one whose single build was interrupted stops and
asks you. See "A run started before 0.19.0" in
[`commands/build.md`](commands/build.md).

**0.20.0 added the backlog, and nothing in an existing run needs migrating.**
The plan's `backlog.jsonl` is created the first time an item is recorded. Two things
read differently after the update. A run whose spec grew from the backlog is
assessed a second time, and that assessment's issues are named `final-2/…` in the
issue log, apart from the first's `final/…`. And `/crystal-harness:plan` no longer
re-plans a run that has started building: it stops and points at
`/crystal-harness:backlog`. See "[The backlog](#the-backlog)".

**0.21.0 added `/crystal-harness:issue`, and nothing in an existing run needs
migrating.** The plan's `reported-issues.jsonl` is created the first time you report
a defect. One thing reads differently after the update: `/crystal-harness:build`
on a run that is `done` no longer looks at the backlog alone. If you have reported
a defect since, it reopens the assessment that passed — one fix and one re-check,
no new sprint. See "[Issues you report](#issues-you-report)".

**0.22.0 cut the cost of growing a spec, and nothing in an existing run needs
migrating.** Three things behave differently after the update:

- **A final assessment that passes ends the run.** It no longer takes approved
  backlog items straight back into new sprints and a new assessment. They wait
  until you run `/crystal-harness:build` again.
- **Approving a proposal is no longer one answer.** `/crystal-harness:backlog`
  asks whether to build it, hold it, or only record it — write what the build
  already does into the spec, with no sprint and no evaluation. An approval
  recorded before the update means build, as it did then.
- **Only a run's first assessment grades from scratch.** An assessment after
  backlog sprints starts as a re-check against the final round that passed.

See "[The backlog](#the-backlog)".

**0.23.0 divides development into plans.** After a plan is `done`, running
`/crystal-harness:plan <idea>` again in the same repository starts the next
feature as a new plan. Each plan has its own `.harness/plans/NN-<slug>/` with its
spec, sprints, final assessment, backlog, issue logs and cost ledger. What changes
after the update:

- **A newly initialized project has no `state.json` or `spec.md` directly in
  `.harness/`.** Init writes `config.json` and an empty `plans.json`;
  `/crystal-harness:plan` creates each plan's directory.
- **A run started before 0.23.0 keeps working as it is.** Its one plan is taken to
  live directly in `.harness/`, and it is never moved mid-run. Once it is `done`,
  `/crystal-harness:plan` first moves it, unchanged, into
  `.harness/plans/01-<slug>/` — in a commit of its own — and then starts plan 02.
- **`/crystal-harness:backlog` and `/crystal-harness:issue` record into the current
  plan.** Nothing is added to a finished plan's backlog. `BL-n` and `H-n` ids
  start again at 1 in each plan.
- **`/crystal-harness:status` prints the list of plans first.**
  `/crystal-harness:status <plan-id>` shows a finished one.

See "[Plans: the unit of development](#plans-the-unit-of-development)".

**0.24.0 adds `/crystal-harness:loop`. Nothing to migrate.** It builds GitHub
issues you label `harness:approved`, one at a time, each as a plan on its own
branch with a draft pull request at the end. Nothing changes for a project that
does not run it. It needs the GitHub CLI; `harness.issueLoop` in `config.json`
is optional. See "[The issue loop](#the-issue-loop)".

**0.25.0 makes the issue loop parallel.** `/crystal-harness:loop` now builds
several issues at once, each in a git worktree and a headless Claude Code session
of its own, in the order GitHub's issue dependencies give. What changes for a
project that ran the 0.24.0 loop:

- **`harness.issueLoop.workerPermissionMode` has to be set**, in `config.json` on
  the base branch, before the loop starts anything. It has no default; the first
  `/crystal-harness:loop` asks.
- **The loop no longer waits for a merge before taking the next issue.** Issues
  that should be built in order have to say so with GitHub's "blocked by".
  `maxParallel: 1` builds one at a time but still does not wait for your merge.
- **A blocked issue no longer ends the loop.** It stops itself and what depends
  on it.
- **An issue that was in progress under 0.24.0** is picked up as it is: the next
  turn makes a worktree from its branch and gives it a worker.

**0.26.0 makes a sprint shorter. Nothing has to be migrated**, and a run in
progress carries on. What changes after the update:

- **Contract work runs at a lower effort by default.** A generator drafting or
  revising a sprint contract is spawned at `high` instead of its definition's
  `xhigh`, and the evaluator reviewing one at `medium` instead of `high`.
  Builds, revisions and QA are spawned as before. `harness.agentOptions` changes
  any of it, per step.
- **The orchestrator does the bookkeeping around a QA round in two commands.**
  `round.py before-qa` gathers the codex review, the test-changes report and
  the rule match at the same time; `round.py after-qa` validates the verdict,
  records it, updates `state.json` and prints the round's report with the
  stopping rules that hold. The scripts they wrap are unchanged.
- **Three settings are new, all off until you set them**: `browserVerification:
  "final"` (the browser in the final assessment only), `contractReview: false`
  (no evaluator review of contracts), and `agentOptions` (effort and model per
  step). Each gives something up; see "[Making a sprint shorter](#making-a-sprint-shorter)".
- **`ledger.py report` says where the time went**: a table by step, slowest
  first, and how much of the elapsed time was spent between agents.

## Quickstart

```
/crystal-harness:init
/crystal-harness:plan a pomodoro timer with session history
/crystal-harness:build
```

`/crystal-harness:init` is run once per project; it shows you the detected config and waits. `/crystal-harness:plan`
shows you the spec and waits. `/crystal-harness:build` then runs the loop — sprints, then
the final assessment — and only stops when it needs a decision from you.

At any point:

```
/crystal-harness:status [plan-id]      # the plans, where the run is, what it has cost, what became of each issue, what you reported, the backlog
/crystal-harness:qa [n|final]          # grade the current tree, standalone
/crystal-harness:resume                # after a crash, /clear, or a new session
/crystal-harness:rules                 # turn defects that came back into approved project rules
/crystal-harness:backlog [text]        # add something the spec does not cover, or decide on what agents proposed
/crystal-harness:issue [text]          # report something that is broken, or see what became of your reports
/crystal-harness:loop [interval|once|status|stop]  # build the GitHub issues you labelled approved — each a plan in its own worktree and session, then a draft pull request
```

After a plan is `done`, the next feature is started with
`/crystal-harness:plan <idea>` again. It becomes a plan of its own, with its own
directory and a spec you review first — see
"[Plans: the unit of development](#plans-the-unit-of-development)".

`/crystal-harness:backlog` is how anything gets into the current plan's spec after
planning, including after the run is done: the next `/crystal-harness:build` then builds it
and assesses the product again. `/crystal-harness:issue` is for the opposite case,
the product not doing what the spec already says: the spec stays as it is, the
next build is handed the report, and the verdict after it has to say whether it
is fixed.

> Plugin commands are namespaced: the real invocation is
> `/crystal-harness:init`, not `/init`.

## The `.harness/` artifact contract

Every agent-to-agent handoff is a file. No agent may depend on having seen another
agent's conversation.

```
.harness/
├── config.json          # harness configuration (the project's)
├── plans.json           # which plans exist and which is current (only scripts/plans.py writes it)
├── rules.json           # project rules the human approved (the project's)
├── artifacts/           # Playwright scratch output, browser mode only (gitignored)
├── captures/            # final responses that handed back a file the agent could not write
└── plans/
    ├── 01-pomodoro-timer/   # a finished plan: a read-only record
    └── 02-csv-export/       # the current plan
        ├── spec.md              # planner output: what this plan adds or changes
        ├── state.json           # the state of this plan's run
        ├── ledger.jsonl         # cost ledger, appended by a hook from agent transcripts
        ├── issues.jsonl         # every issue every validated verdict raised, and every round
        ├── backlog.jsonl        # what this plan should also do, found after its spec was written
        ├── reported-issues.jsonl # defects you reported, and what each verdict said became of them
        ├── handoff.md           # rolling context-reset handoff artifact
        ├── journal.md           # append-only human-readable log
        ├── sprints/01/          # sprint numbers start at 01 in every plan
        │   ├── backlog-items.json # approved backlog items the planner writes into spec.md before this sprint
        │   ├── known-issues.json # earlier issues nobody has shown fixed, handed to this sprint's contract
        │   ├── reported-issues.json # your open reports, handed to this sprint's build and its evaluator
        │   ├── contract.md      # generator proposes, evaluator accepts
        │   ├── build-notes.md   # generator's notes: complete / partial / not attempted + self-check
        │   ├── codex-review.md  # independent review of the diff (when codex is installed)
        │   ├── test-changes.json # what the round did to the tests, from a script
        │   ├── rules-to-check.json # the project rules this round's diff triggers
        │   ├── proposals/       # gaps in the spec an agent ran into: generator.json, evaluator.json, evaluator-<lens>.json
        │   ├── diagnosis/       # diagnose workflow only: evidence, hypotheses, the diagnosis
        │   ├── lenses/          # parallel evaluation only: one verdict per lens
        │   ├── qa.md            # the round's verdict, human-readable
        │   ├── verdict.json     # the round's verdict, machine-readable
        │   └── screenshots/
        └── final/01/            # the end-of-plan assessment, one directory per round
            ├── qa.md
            ├── verdict.json
            ├── build-notes.md
            ├── codex-review.md
            ├── test-changes.json
            ├── reported-issues.json
            ├── proposals/
            ├── lenses/
            └── screenshots/
```

### Plans: the unit of development

A project is built in **plans**, one after another. A plan is one idea taken from
a spec to a passing final assessment, and it has a directory of its own,
`.harness/plans/NN-<slug>/`, holding its `spec.md`, its sprints numbered from 01,
its final assessment, its backlog, its issue logs, its cost ledger, its handoff
and its journal. Once a plan is `done`, the next feature is a new plan rather than
more of the old one — so what was asked for, built and found can be read one unit
of work at a time.

```
/crystal-harness:plan a pomodoro timer with session history    # → .harness/plans/01-pomodoro-timer/
/crystal-harness:build                                         # … done
/crystal-harness:plan export the session history to CSV       # → .harness/plans/02-csv-export/
/crystal-harness:build
```

- **One plan is current, and it is the only one anything writes to.**
  `/crystal-harness:build`, `:backlog`, `:issue` and `:qa` act on it. A finished
  plan is a record: the guard denies every agent a write under any plan's
  directory but the current one.
- **A new plan starts only when the current one is `done`.** While a plan is
  partly built, `/crystal-harness:plan` stops and points at that plan's backlog.
  Before starting, it shows the backlog items and open reports the finished plan
  still has and asks what to do with them — they stay with that plan, and no
  build of the new one picks them up.
- **A later plan's `spec.md` says only what that plan adds or changes.** The
  planner reads the earlier plans' specs and names them under "Builds on"; it does
  not restate what exists.
- **A later plan's final assessment grades that plan's spec.** What earlier plans
  built is held by the project's test suite, run in full every round: a test that
  passed at the plan's `baseCommit` and fails now is a blocking issue, whichever
  plan wrote the code. An existing feature no test covers is not re-verified, and
  the report of a pass says so.
- **`rules.json` and `config.json` are the project's** and hold across plans.
- **To read a finished plan**, use `/crystal-harness:status <plan-id>`. Among the
  scripts, `backlog.py list`, `reported_issues.py list`, `rules.py issues`,
  `rules.py candidates` and `ledger.py report` take `--plan <id>`, and
  `plans.py list` shows every plan and where it stands.

Backlog or plan: a small addition that belongs with the current plan's work goes
through `/crystal-harness:backlog`; a feature in its own right, whose spec you want
to read and approve before it is built, is a `/crystal-harness:plan`.

Every `spec.md`, `state.json`, `backlog.jsonl` and the like named below, and
`sprints/` and `final/`, live in the current plan's directory.

Full definitions, both JSON Schemas, and the `handoff.md` template live in the
`crystal-harness:harness-protocol` skill.

### `build-notes.md`, formerly `report.md`

Until 0.16.0 the generator was told to write `report.md`. Claude Code's `Write`
tool refuses a subagent's write to any `.md` file whose name matches
`/^(REPORT|SUMMARY|FINDINGS|ANALYSIS).*\.md$/i` ("Subagents should return findings
as text, not write report files"), and it checks that while validating the tool
input — before permission rules and `PreToolUse` hooks — so no allow rule, hook or
permission mode lets the write through (confirmed on Claude Code 2.1.332). Every
generator write of its notes was refused. The prompt's fallback, writing the same
content through a Bash heredoc, was in turn stopped by auto mode as undermining
oversight, and the loop halted.

- **The name.** `build-notes.md` contains none of the four words anywhere, not
  just at the start, so a rule that widened from "starts with" to "contains" would
  not catch it either; it says what the file is (the build's own account, not a
  verdict), and it cannot be mistaken for `handoff.md`, `journal.md` or `qa.md`.
  A builder's report is `reports/builder-<name>.md`, so a builder may be called
  `report-ui` or `summary` and still write its own report.
- **Older runs.** A plugin update can land mid-run, so a round directory may still
  hold the legacy `report.md`. The evaluator, `commands/build.md` (through
  `scripts/returned_files.py notes-path`) and `team_build.py` read `build-notes.md`,
  and the legacy name only when `build-notes.md` is absent; with both present the
  legacy file is ignored. A builder's legacy `reports/<name>.md` is read the same
  way. The guard protects both names alike: the evaluator may only read them, and
  only the generator may write them.
- **When a `Write` is refused anyway.** No prompt tells an agent to route around a
  refusal any more — not through Bash, not under another name. An agent whose
  `Write` is refused by a rule from outside the plugin ends its final response with
  a `Write rejected:` line and the file between
  `<!-- crystal-harness:begin <name> -->` and `<!-- crystal-harness:end <name> -->`,
  and stops. A `SubagentStop` hook keeps that response verbatim in
  `.harness/captures/`; the orchestrator runs `returned_files.py place`, which
  writes each block byte for byte — only a file that agent's role owns — journals
  where it came from, and otherwise writes nothing and the run stops for the human.
  The orchestrator never retypes the content: the notes are the generator's
  testimony, and a copy it made would be its own words. There is no human approval
  on the mechanical path, because it decides nothing; the human is told in the
  journal and the round's report.
- `scripts/test_subagent_filenames.py` collects every `.md` name in `agents/`,
  `skills/`, `commands/` and `workflows/`, including templated ones, and fails on
  any Claude Code would refuse — so the same mistake cannot ship again unnoticed.

`handoff.md` is the load-bearing artifact. It must be sufficient for a completely
fresh agent with zero prior context to continue: current goal, what is done *and
verified*, exactly where work stopped, known-broken things, decisions not to be
relitigated, **approaches already tried and rejected**, the files that matter, and
**one** next action. A handoff whose phase disagrees with `state.json` is a hard error
— `/crystal-harness:resume` refuses to continue until a human resolves it.

### The cost ledger

The plan's `ledger.jsonl` is an append-only record of what every agent cost: the
agent, phase, sprint and round, wall time, and tokens split into input, cache
write, cache read and output.

No model writes it. A `SubagentStop` hook runs `scripts/ledger.py` each time an
agent finishes — a subagent, a workflow agent or an agent-team teammate — and sums
the usage of **every API request in that agent's transcript**. That is a
deliberate change from recording the `subagent_tokens` figure the Agent tool
returns, which turned out to be the size of the agent's *final* request rather
than its run: measured on Claude Code 2.1.329, an agent that processed 64,685
tokens over three requests reported 21,689. For a long generator session the gap is
orders of magnitude, and the earlier ledger understated every run by it. (The
hook also has to wait a moment: Claude Code writes an agent's last response to the
transcript about 100 ms after `SubagentStop` fires, so the hook holds until that
message appears rather than summing a transcript that is one request short.)

This exists because the most important recurring judgement in this design is *is this
component still worth its cost*, and that cannot be answered from prose.
`/crystal-harness:status` prints `ledger.py report`: a per-agent and a per-round table, and the
evaluator's share of the run. It also says where the elapsed time went: a table
by step (phase and agent, slowest first), and a "Wall clock" line that splits the
run's elapsed time into time inside agents — agents that ran side by side
counted once — and time between them, which is the orchestrating session's own
turns and the scripts it runs. A gap of more than thirty minutes is counted as a
pause (a block, a session that ended) and left out.

Without this, the "what to strip" section below would be an opinion. With it, "the
evaluator found nothing in the last four sprints and cost 38% of the run" is a fact.

What it does not cover: the orchestrating session's own usage, and a codex
review's tokens (its wall time is recorded; its cost is not reported back). If a
transcript cannot be read the entry is written with `tokens: null` and the report
says how many calls are missing — a hole is reported, never estimated.

### Ownership, enforced

`hooks/hooks.json` registers one `PreToolUse` hook. It exists because each of the two
things it blocks silently destroys the design:

- `harness-generator` writing `qa.md`, `verdict.json`, or `screenshots/` under
  `sprints/NN/` or `final/NN/` — if the generator can write the verdict, every pass is
  self-awarded.
- `harness-evaluator` writing anything outside `.harness/` — if the evaluator can fix
  what it grades, it is the author of what it judges.
- **Either of them** writing `codex-review.md` or `test-changes.json` — the files
  both are blocked from. Each is evidence about the generator's diff, commissioned
  before the evaluator exists. A generator that can write one manufactures its own
  second opinion, or its own report on the tests it deleted; an evaluator that can
  write one edits the evidence it is about to cite.
- `harness-generator` writing anything under a round's `lenses/` — in parallel
  evaluation those files are the verdicts.
- **Either of them** writing `rules.json`, `issues.jsonl`, a round's
  `rules-to-check.json` or a sprint's `known-issues.json` — a generator that can
  edit the rules can delete the one that would catch it, and one that can edit the
  list of known issues can drop the one it would rather not account for.
- **Either of them** writing `backlog.jsonl` or a sprint's `backlog-items.json`,
  or anything under a round's `proposals/` but its own file — `generator.json`
  for the generator, `evaluator.json` or `evaluator-<lens>.json` for the
  evaluator. An agent that can write the backlog can approve its own proposal;
  one that can edit the list handed to the planner can put an item into the spec
  nobody approved; one that can write another's proposals file speaks in its name.
- **Either of them** writing `reported-issues.jsonl` or a round's
  `reported-issues.json` — both read the list a round was handed, and neither
  writes it. A generator that can write the log can mark its own fix as verified;
  an agent that can edit the handed list can drop the report it would rather not
  answer for.
- `harness-investigator` writing anywhere but a round's `diagnosis/` directory —
  it diagnoses, and a diagnosis made on a tree it altered is of a different tree.
- Anyone but the generator writing its notes — `build-notes.md`, or the legacy
  `report.md` of an older run, guarded alike — and any builder writing a report
  other than its own `reports/builder-<name>.md`. The notes are the generator's
  testimony; the evaluator reads them and never edits them.
- **Any agent** writing `.harness/captures/` — the final responses the orchestrator
  places handed-back files from. A forged capture would put words in another
  agent's mouth.

The same hook keeps both of them out of the orchestrator's files — `state.json`,
`handoff.md`, `journal.md`, `config.json`, `spec.md` — and out of `ledger.jsonl`:
an agent that can edit the ledger can make itself look cheap.

Everything else passes through untouched. There is no formatting hook and no
general logging hook; neither prevents a named failure, and scaffolding that
prevents nothing is the overhead this whole design argues against. The two other
hooks each answer one: `SessionStart` says a run already exists here, and
`SubagentStop` records the cost ledger above, because an entry a model has to
remember to write is an entry that goes missing — and keeps the final response of
an agent that handed a file back, so that the file is placed from what the agent
wrote rather than from what the orchestrator copied.

How it behaves at the edges, and why:

- **It matches the agent by the last segment of `agent_type`.** Claude Code hands
  a plugin's agent to hooks as `crystal-harness:harness-generator`, not the bare
  name. Until 0.10.0 the guard compared the raw value against the bare names,
  matched nothing, and allowed every write — on every installed copy, with no
  symptom, while its own test suite (which used the bare names) passed. The tests
  now lead with the namespaced form.
- **It fails closed.** If the event cannot be parsed, or `python3` is missing, the
  guard exits 2 and the call is blocked with an explanation. A guard that waves
  through what it could not inspect is worse than no guard.
- **Paths are resolved with `realpath` and compared case-folded**, so neither
  `.harness/../src/App.tsx`, nor a symlink planted inside `.harness/`, nor
  `.HARNESS/sprints/01/VERDICT.JSON` on a case-insensitive filesystem gets past.
- **Bash coverage is deliberately asymmetric.** The generator is blocked from naming a
  verdict artifact in a shell command at all. The evaluator's Bash is *not* policed:
  it runs the project's install, build, test, dev, `curl` and `sqlite3` commands, and
  any redirection sniffer there would break more runs than it would catch. That
  residual gap is why the agent prompts state the rule as well.

The policy is in `scripts/guard_harness_artifacts.py`, invoked directly via `python3`
from `hooks/hooks.json` (python3 is assumed to be present).

## Configuration reference

`.harness/config.json`, written by `/crystal-harness:init` after you confirm it.

```jsonc
{
  "commands": {
    "install": "npm install",
    "dev": "npm run dev",
    "build": "npm run build",
    "test": "npm test",
    "backendDev": "uvicorn app.main:app --reload"   // null if there is no backend
  },
  "urls": {
    "app": "http://localhost:5173",
    "api": "http://localhost:8000"                  // null if there is no backend
  },
  "database": {                       // null if there is no backend
    "kind": "sqlite",
    "file": "./app.db",               // the evaluator reads this directly
    "url": null
  },
  "harness": {
    "useEvaluator": true,
    "contextReset": true,             // false → keep one agent across phases
    "browserVerification": false,     // true → drive the UI with Playwright; "final" → in the final assessment only
    "contractReview": true,           // false → a contract is checked by validate_contract.py and reviewed by nobody
    "codexReview": "auto",            // "auto" | true | false
    "teamBuild": false,               // true → first build split across builder teammates
    "maxBuilders": 3,                 // team build only: upper bound on builders
    "diagnoseRecurringIssues": false, // true → diagnose a blocking issue that came back
    "parallelEvaluation": false,      // true → one evaluator per lens, merged by a script
    "reproduceBlockingIssues": true,  // parallel evaluation only: re-try each blocking issue
    "maxRevisionsPerSprint": 5,
    "maxAcceptanceCriteria": 20,      // cap per sprint contract, enforced by validate_contract.py
    "maxFinalQaRounds": 5,
    "agentOptions": {                 // optional: the effort and model a step's agent is spawned with
      "contract":       { "effort": "high" },    // these two are the defaults;
      "contractReview": { "effort": "medium" },  // a step left out runs as its agent's definition says
      "build":          { "effort": "high" },    // e.g. — the definition says xhigh
      "sprintQa":       { "model": "sonnet" }    // e.g. — the steps: contract, contractReview, build, revision, sprintQa, finalQa
    },
    "issueLoop": {                    // optional; only /crystal-harness:loop reads it
      "workerPermissionMode": "auto", // REQUIRED to start workers, no default: "auto" | "acceptEdits" | "dontAsk" | "bypassPermissions"
      "maxParallel": 5,               // worker sessions running at once, 1–10
      "labelPrefix": "harness",       // the labels are <prefix>:approved, :in-progress, :review, :blocked
      "repo": null,                   // "owner/name"; null → read from the origin remote
      "baseBranch": null,             // null → the repository's default branch
      "worktreeDir": null             // null → <repository>-worktrees/ beside the repository
    }
  }
}
```

On an existing repository, `/crystal-harness:init` detects `commands`, `urls` and `database`
from `package.json` scripts, the lockfile, framework configs, `pyproject.toml` and ORM
settings, then shows you each value annotated with where it came from. The defaults
apply only to a greenfield directory. **It never invents a dev command** — ambiguous
detection is a question, not a guess.

Nothing caps the number of sprints or what a run may spend: the spec's feature
ordering decides how many sprints there are, and the loop stops only on its
stopping rules — revisions exhausted (`maxRevisionsPerSprint`), an issue that
keeps coming back, a final assessment that does not converge
(`maxFinalQaRounds`, default 5).

`browserVerification` defaults to `false`, and this is the change that makes a QA
round cheap. Driving the app through Playwright is the most expensive thing the
evaluator does by a wide margin, and most of what it catches is *visual*: the API,
the datastore and the project's own test suite already catch the defects that make
a build wrong. With it off the evaluator runs in `headless` mode and can still
return a pass — see "Verification modes" below for exactly what that pass covers
and what it does not. Turn it on for a run whose value is in the interface, and for
the final assessment of anything you intend to ship.

`browserVerification: "final"` sits between the two: sprint QA is graded headless
and the final assessment drives the interface. `contractReview` and
`agentOptions` are the other two settings that decide how long a sprint takes.
All three are described, with what each gives up, under
"[Making a sprint shorter](#making-a-sprint-shorter)".

`codexReview` defaults to `"auto"`. See "Independent review".

`database` matters more than it looks: the evaluator confirms every write by reading
the datastore directly, so a run without it returns `persistenceVerified: false` on
everything that writes — and in headless mode, a project with neither a backend nor
a runnable test suite cannot reach a pass at all, because nothing would have been
executed.

Every `harness.*` flag can be turned off independently. That is deliberate; see
"What to strip".

### Which model each agent runs

Set in the agent frontmatter — this is the first thing to revisit when a new
model lands. `harness.agentOptions` in `config.json` overrides the effort or the
model for one step of a run without touching the definitions:

| Agent | Model | Effort | Why |
| --- | --- | --- | --- |
| `harness-planner` | `claude-opus-5-5` | `high` | Structured expansion of an idea into a spec |
| `harness-generator` | `claude-opus-5-5` | `xhigh` | Long-horizon coherence and hard implementation |
| `harness-evaluator` | `claude-opus-5-5` | `high` | Design and depth judgement, not just criterion matching |
| `harness-investigator` | `claude-opus-5-5` | `high` | Finding a cause the generator already missed once |

**Effort is the cost lever, not model tier.** All three agents run Opus 5.5; dropping
the generator from `xhigh` to `medium` moves cost far more than switching an agent to
a cheaper model such as Sonnet 5. Sweep effort against your own output before
reaching for a cheaper model.

Two steps are spawned below their definition by default: a generator drafting or
revising a sprint contract at `high`, and an evaluator reviewing one at `medium`.
Contract work is short, structured writing against a spec that already exists,
and at the generator's own effort it was costing every sprint the time of a
build step.

### Making a sprint shorter

A sprint is five agents one after another — contract, contract review, build,
(codex review,) QA — and one more build and QA for every round that fails.
`ledger.py report` shows which of them your sprints spend their time in: its
"By step" table lists each phase and agent, slowest first, and its "Wall clock"
line says how much of the elapsed time went between agents rather than in them.
Read it before changing anything below.

What 0.26.0 does without being asked, and gives nothing up for:

- **The evidence before QA is gathered at the same time.** The codex review used
  to be waited for before the test-changes report and the rule match were even
  started. `round.py before-qa` runs the three together.
- **The orchestrator takes far fewer turns per round.** Validating a verdict,
  recording its issues, its answers for your reports and the proposals beside
  it, copying its scores into `state.json`, counting how often each blocking
  issue has come back, and looking the round up in the ledger were a turn each,
  and every turn re-reads the whole conversation. `round.py after-qa` does them
  in one, and prints the stopping rules that hold rather than leaving the
  arithmetic to a model.
- **Contract drafting and contract review run at a lower effort** (above).

What you can turn on, and what each costs:

| Setting | What it saves | What it gives up |
| --- | --- | --- |
| `"browserVerification": "final"` | The browser in every sprint's QA — the largest single part of a round. Sprint QA is graded `headless`; the final assessment is graded in `browser` mode. | Until the final assessment, nobody has checked a browser-only criterion or graded design, originality or craft. A control wired to nothing is found at the end, not in the sprint that built it, so the final assessment takes more rounds. |
| `"agentOptions": {"sprintQa": {"model": "sonnet"}}` | A faster, cheaper evaluator in sprint QA. Measured on API defect detection, Sonnet 5.5 matched Opus 5.5 (38 of 39 over three runs against 13 of 13 over one) at a third to two-fifths of the cost. | That measurement says nothing about judging an interface or a long build. It is evidence for `headless` sprint QA — which is what `"final"` gives you — and not for `finalQa`. |
| `"agentOptions": {"build": {"effort": "high"}}` | Time in the longest step of a sprint. | Some of what `xhigh` buys on a hard implementation. Watch `revisions` per sprint in `/crystal-harness:status`: if it rises, the time went into revision rounds instead. |
| `"contractReview": false` | One agent per sprint, and up to two more when a review asks for changes. | The check that every criterion is testable and covers depth rather than presence. `validate_contract.py` still enforces the cap, the scope size and the known issues. A vague criterion then surfaces in QA, as a `not_verified` or as a dispute, which costs more than the review did. |

`"final"` and a Sonnet `sprintQa` are meant to go together: the first makes
sprint QA the kind of check the second was measured on.

What these do not change: the generator and the evaluator stay separate agents
with separate contexts, a verdict is still validated by a script, and a run
still ends only when a final assessment passes — in `browser` mode, if you
asked for a browser at all.

## How the loop works

Per sprint:

1. **Backlog.** Before the sprint is contracted, a script hands over the backlog
   items you have approved that are not in the spec yet — never one you held.
   Usually there are none, and the sprint goes straight to its contract. Otherwise
   a fresh planner writes them into `spec.md` — an item to build as new
   feature-ordering entries, an item to record without one — a script checks
   that the spec names every one, and the run carries on without stopping for
   another approval. An item approved while a sprint is under way waits for this step;
   that sprint's contract does not change. See "The backlog".
2. **Contract.** A fresh generator cuts the next sprint from the spec's feature
   ordering and writes `contract.md`: scope, out-of-scope, **pinned interfaces** (the
   routes, tables and testids the evaluator needs in order to test), and one or more
   acceptance criteria per item. A sprint aims for 10–15 criteria under a hard cap of
   `maxAcceptanceCriteria` (default 20, enforced by `validate_contract.py`), each
   naming a starting state, an action, and an observable result — in the browser,
   against the API, or in the datastore. Over the cap, scope moves to the next sprint.
3. **Review.** A fresh evaluator checks five things: is every criterion testable, does
   the sprint advance the spec, do the criteria cover *depth* rather than presence,
   is anything pinned that should have been left to the generator, and can criteria
   merge. Wording fixes are amendments the evaluator writes itself
   (`accepted-with-amendments`); only four kinds of finding send the contract back,
   and a revision edits just what they name. At most two rounds, then it escalates.
   With `contractReview: false` this step is skipped: the contract is checked by
   `validate_contract.py` and reviewed by nobody.
4. **Implement.** A fresh generator builds, commits at every checkpoint, runs the
   project's own build/typecheck/tests, fixes its own failures, and writes
   `build-notes.md` stating what is complete, what is partial, and what it did not attempt.
   Defects you reported that are still open are handed to it beside the contract,
   as work the sprint has to do, and the sprint's evaluator has to answer for
   each. See "Issues you report".
5. **Independent review.** If the `codex` plugin is available, the sprint's diff is
   reviewed by a non-Claude model and the result is written to `codex-review.md`,
   before the evaluator exists. Absent or unauthenticated codex → one line and the
   round carries on.
6. **Context reset.** `state.json` and `handoff.md` are written, then the evaluator is
   spawned as a new agent with no shared context. It is told file paths, never what
   the generator claims works.
7. **Evaluate.** The evaluator picks its verification mode from
   `browserVerification`. In `browser` mode it drives the app through Playwright —
   clicking, typing, dragging, resizing, tabbing, triggering empty and error states,
   reading console and network. In every mode it **confirms every write outside the
   UI** with `curl` and a direct datastore read, runs the project's test suite,
   exercises the API's failure paths, and reads the code — including
   `codex-review.md` — to locate the cause of each failure. It writes `qa.md`,
   `verdict.json`, and screenshots.
8. **Branch.** Pass → commit, next sprint. Fail → a fresh generator revises against
   the **blocking issues only**.
9. **Stop rather than loop.** The run halts and asks you when revisions are exhausted,
   when the same blocking issue recurs three times, or when the evaluator runs
   degraded twice.
10. **Final assessment.** When the feature ordering is exhausted and the backlog
    has nothing approved to add to it, a fresh evaluator grades the whole product
    against `spec.md` with `SPEC-n` criteria it derives itself. Every final round
    is handed your open reports as well. Fail → a build round
    against the blocking issues, then re-assess, for at most `maxFinalQaRounds`
    rounds (default 5) before the run stops and asks you. Pass → **the run is
    done.** It does not look at the backlog and does not go back to sprints on
    its own: proposals the final rounds left wait for you, and so do items you
    approved meanwhile. Run `/crystal-harness:build` again when you want them
    taken up — items to build get new sprints and the product is then assessed
    again, as a re-check against the round that passed; items to record are
    written into the spec and nothing else happens. A run that is `done`
    and has an open report from you does not go back to sprints: the next
    `/crystal-harness:build` reopens the assessment that passed, for one fix and
    one re-check.

### The rubric

Six dimensions, each 0–5 with written behavioral anchors:

| Dimension | Threshold | | Headless |
| --- | --- | --- | --- |
| **Product depth** | ≥ 4 | is the feature real, or a facade | graded |
| **Functionality** | ≥ 4 | works end to end, including edge and error paths | graded |
| **Code quality** | ≥ 3 | boundaries, duplication, error handling, real tests | graded |
| **Design quality** | ≥ 4 | coherent whole, distinct mood and identity | waived |
| **Originality** | ≥ 4 | deliberate decisions, not library defaults | waived |
| **Craft** | ≥ 3 | typography, spacing, states, contrast, responsiveness | waived |

**Any one dimension below a threshold that applies fails the sprint or the run, and
the thresholds are the weighting** — depth, design and originality sit at 4 while
craft and code quality sit at 3. There is no separate weighted score to compute or
store. The three waived in headless mode are the three that are judgements about a
rendered interface; with no browser they score `null`, which never satisfies a
threshold that does apply.

A criterion that was not exercised is `not_verified`, never `pass`, and
`not_verified` never counts toward a pass. Every blocking issue carries reproduction
steps, observed, expected, a screenshot, **and a cause** located in the code after the
failure was observed — never before. A defect you reported that the evaluator finds
still present is a blocking issue, filed to the same standard.

Calibration examples — three or more per dimension, twenty in total, including a
polished artifact that scores low, a plain one that scores high, a build whose tests
all pass and whose depth is 2, and a codebase whose apparent discipline is the defect
— are in `skills/qa-rubric/references/calibration-examples.md`.

### Verification modes

Every verdict records the mode it was produced in, and the mode decides what a
`pass` is permitted to mean.

| mode | when | what it grades | can pass |
| --- | --- | --- | --- |
| `browser` | a browser was asked for in this round, Playwright answered | all six dimensions | yes |
| `headless` | no browser was asked for in this round | product depth, functionality, code quality | yes |
| `degraded` | a browser was asked for in this round, Playwright did **not** answer | whatever it could reach | **no** |

`browserVerification: true` asks for a browser in every round and `false` in
none. `"final"` asks for one in the final assessment and not in sprint QA — so a
sprint graded `headless` under it is the configuration working, not a round that
lost coverage, and it never counts toward the two-degraded-rounds stopping rule.

The distinction between the last two is the whole design of the feature.
**Headless is verification nobody asked for; degraded is verification somebody
asked for and did not get.** A run never silently loses coverage it was configured
to have: two degraded rounds in a row stop the loop, and a headless round never
counts toward that, because nothing is broken.

In `headless` mode the evaluator does not touch Playwright. It installs, builds,
starts the app, runs the project's test suite, exercises every endpoint the round
touches including its failure paths, confirms each write in the datastore and after
a backend restart, and grades code quality by reading. Design, originality and
craft are scored `null` — not zero, and not guessed from the stylesheet — and their
thresholds are waived. Criteria that genuinely need a browser come back
`not_verified` with `browserOnly: true`, and `/crystal-harness:status` reports how
many, because that count is what tells you whether to re-run with the browser on.

Waiving half the rubric is only safe if the other half was earned, so a headless
pass additionally requires that something was actually executed (`apiVerified` or
`testsVerified`), that at least one criterion passed, and that **every**
`not_verified` criterion is a browser-only one — any other gap blocks the pass
exactly as it would in browser mode. `scripts/validate_verdict.py` enforces all of
it, along with the six thresholds themselves, and the orchestrator is told not to
interpret a rejected verdict generously.

What headless cannot catch, stated plainly: a control wired to nothing. The verb
exists, the endpoint works, the row changes — and the button that was supposed to
call it does not. That is the trade, and it is why the final assessment of anything
you intend to ship should run with `browserVerification: true`.

One thing the flag does *not* save: the plugin still registers Playwright MCP in
`.mcp.json`, so the server still starts with your session. A plugin's MCP block has
no conditionals. The saving is in the round — the evaluator's browser round-trips
are what the time goes on, not the server's startup.

### What the round did to the tests

The evaluator leans on the project's test suite twice. A failing suite is
conclusive, and on a re-check round a passing suite is what lets a criterion that
passed before be *carried* instead of verified again. But the generator writes
that suite, so it has a way to pass without being correct: delete the failing
test, skip it, or point the test command somewhere that always succeeds. None of
that turns the suite red.

Before any evaluator runs, `scripts/test_changes.py` reads the round's diff and
writes `test-changes.json` into the round directory: test files added, changed and
deleted, test cases removed, skip and `.only` markers added, a changed
`scripts.test` in `package.json`, and one flag — `weakened`. The evaluator reads it
before relying on the suite and treats an unjustified removal as a blocking issue.

The part that does not depend on anyone's judgement: when the report says
`weakened`, `validate_verdict.py --test-changes` rejects any verdict that carries a
pass from an earlier round. The whole round is verified afresh. The signal is
deliberately conservative — a legitimate refactor can trip it — because a false
alarm costs one fully verified round and a miss costs a pass nobody earned.

Like the codex review, neither agent may write the file; the guard blocks both.

### The issue log

A round's `verdict.json` is overwritten by the next round of the same sprint, so a
verdict is not where an issue's history lives. After every validated verdict —
a clean pass included — `scripts/rules.py record` appends to
The plan's `issues.jsonl`: one line per issue, blocking or not, with its repro,
expected behaviour and cause, and one line for the round itself. The round line is
what lets a round that raised nothing count as having cleared the one before it.

`rules.py issues` reads the log and says what became of each issue.
`/crystal-harness:status` prints it, and a run prints its first line when it ends:

```
4 issue(s) recorded: 1 open blocking, 1 open non-blocking, 1 unconfirmed, 1 resolved

Open — in the latest recorded round of its sprint, or of its final assessment
  sprint-02/B-1  blocking  rounds 1, 2; last at 461a708
     Cards cannot be dragged between columns
     cause: web/board.js:88 — drop handler reads the column id from the dragged card
  ...
Resolved — blocking, and gone when a later round re-checked it by its repro
  sprint-01/B-1  blocking  round 1; gone in round 2 at d035079
```

Nothing stores a status; it is derived each time, so it cannot go stale — and it
claims only what the log supports:

- **open** — the issue is in the latest recorded round of its sprint, or of its
  final assessment.
- **resolved** — it was blocking, and a later round does not have it. A re-check
  round re-verifies every earlier blocking issue by its repro, so its absence
  there is a finding. The round and the commit are given.
- **unconfirmed** — it was non-blocking, and a later round does not have it.
  Nobody is asked to re-check a non-blocking issue, so its absence is not a fix.

**An issue id belongs to one sprint, or to one final assessment.** An evaluator
reuses an id only for a defect that survived from the round before it, and it never
reads another sprint's verdict — so `B-1` in sprint 1 and `B-1` in sprint 2 are two
issues that share a label. The log's readers name an issue with where it was raised
(`sprint-02/B-1`, `final/B-api-1`) and never count one as the other coming back.
A second assessment, after backlog items were built, is a scope of its own
(`final-2/B-1`); `rules.py record` works out which assessment a final round
belongs to from the order of the log.

A sprint's issues stay as the sprint left them: a non-blocking issue in its last
verdict stays open until something re-examines it. That is the list of what the run
knew about and did not fix.

**The next contract is what re-examines it.** A revision works
blocking issues only, so without this a non-blocking issue is never looked at
again. Before each sprint is contracted, `rules.py carry` writes every issue that
is not resolved to `sprints/NN/known-issues.json`, and the contract has to say of
each one — in a `## Known issues` section — whether the sprint takes it or leaves
it:

```markdown
## Known issues
- sprint-01/N-2 — taken: AC-7
- sprint-01/N-3 — left: not in code this sprint opens
```

- **Which to take is the generator's call**, under the same criterion cap as
  everything else: what sits in code the sprint is about to open anyway, and
  anything a feature in scope depends on. Taking is not required; mentioning is.
  `validate_contract.py --known-issues` rejects a contract that leaves an issue
  out, names one it was not handed, or takes one without a criterion that exists.
- **A taken issue is closed by the evaluator, not by the generator.** The contract
  names the criteria that cover it; when all of them pass in the sprint's verdict,
  `rules.py record` notes in the log that the sprint closed it, and
  `rules.py issues` shows it as resolved, with the sprint and the criteria. If a
  later round of that sprint fails the criterion, the issue is open again.
- **A left issue is handed to the sprint after.**

An issue that is still left when the last sprint ends has no next contract to go
to: it stays in the list `rules.py issues` prints.

### Project rules

A context reset means every evaluator starts a round knowing nothing about earlier
ones. That is the point of it — and it means a kind of defect missed once can be
missed again. Project rules are the memory that survives the reset, kept as data
and applied by code.

- `/crystal-harness:rules` reads the issue log for what has **come back** — an issue seen
  in two or more rounds, a source file two or more distinct issues were traced to —
  drafts a rule for each candidate worth one, and stores only those you approve.
  One occurrence is an anecdote; a rule written from an anecdote is how a
  checklist fills with noise.
- A rule is a concrete `check` plus a **trigger that can be read from a diff**:
  path globs and keywords in added lines. A rule with no trigger is refused. Before
  each evaluation `rules.py match` writes the rules this round's diff triggers —
  usually none — to `rules-to-check.json`, so a round is asked only about what its
  own diff touches.
- The evaluator does each listed check in the product and lists the rule ids in
  the verdict. `validate_verdict.py --rules` rejects a verdict that leaves one
  out. A rule that does not hold is a blocking issue.

Rules are per project and live in `.harness/`, because a rule learned from one
codebase's mistakes is noise in another. Neither agent can edit the rules, the log,
or the list a round was handed.

### The backlog

`spec.md` is written before any code exists. Two kinds of thing turn up afterwards
that it does not cover: a requirement you think of while the run is under way or
after it is done, and a gap an agent runs into while building or grading — the
spec is silent on something the work had to decide, or contradicts itself. Neither
is a defect, so neither belongs in the issue log: an issue is the product falling
short of what the spec says, and here it is the spec that falls short. And neither
had anywhere else to go — a contract cannot change once it is accepted, a sprint
is cut from `spec.md` and nothing else, and the final assessment grades `spec.md`
and nothing else. The plan's `backlog.jsonl`, kept by `scripts/backlog.py`, holds
both.

An item gets in one of two ways:

- **You** run `/crystal-harness:backlog <text>` at any time — mid-sprint, between
  sprints, after the run is done. The item is recorded in your words, not expanded
  or tidied, and is approved by being asked for.
- **An agent** — the generator, the evaluator, or a lens evaluator — writes a
  proposal to its own file under the round's `proposals/` directory: what the spec
  should say, what it saw that shows the gap, and what it did meanwhile. A
  proposal with no evidence is refused. Then it carries on with the contract it
  has: a generator makes the smallest reasonable call and does not build the
  proposal, and an evaluator neither files it as an issue nor lowers a score for
  it. `backlog.py collect` records the file after a contract is accepted and after
  every validated verdict.

**A proposal reaches the spec only if you approve it — and approving is not one
answer.** `/crystal-harness:backlog` with no argument shows each one with its
evidence and its proposer's claim about whether the build already does it, waits,
and records exactly what you decide; one you leave undecided stays waiting.

| Answer | Meaning | What the next `/crystal-harness:build` does |
| --- | --- | --- |
| **build** | the product has to change | writes it into the spec and builds it in a sprint; a run that was done is then re-checked |
| **hold** | wanted, but not yet | nothing, until you answer *build* for it |
| **record** | what the build does today is right; the spec should say so | one planner call writes it into the spec. No sprint, no contract, no evaluation |
| **reject** | not wanted | nothing |

Most of what an evaluator proposes is of the third kind: the spec is silent on a
case, the build made a reasonable call, and all that is missing is the sentence.
Before 0.22.0 approving such a proposal cost what a feature costs — an amendment,
a contracted and graded sprint, and a whole new assessment — and that assessment
proposed the next one's work. *Record* costs one planner call. Nothing verifies a
recorded item at the time: it rests on what its proposer observed, and it is
graded, like everything else in the spec, by the next assessment that runs for
any other reason. So the choice between build and record is yours and never the
proposer's: its `built` is a claim about its own work, and the command warns when
you record an item nobody said was built. *Hold* is how several proposals become
one sprint and one assessment instead of one each. An agent that can add to
its own spec is setting its own target, which is the same reason the generator
cannot write the verdict. The orchestrator recommends nothing and approves
nothing, and the guard keeps both agents out of the log.

`backlog.py list` says where each item stands. `/crystal-harness:status` prints
it, and a run prints its first line when it ends:

```
5 backlog item(s): 1 waiting for approval, 1 approved and held, 1 approved and not yet in the spec, 1 in the spec, 1 rejected
```

As with issues, nothing stores a status. The file is an append-only log of items,
decisions and what the planner wrote in, and the status is derived from it:

- **`proposed`** — an agent raised it and no human has decided. Nothing happens
  to it.
- **`held`** — you approved it and said not yet. It is handed to nobody until
  you approve it again.
- **`approved`** — you asked for it, or approved an agent's proposal. It is not
  in `spec.md` yet. Its mode is `build` or `record`.
- **`specified`** — the planner wrote it into `spec.md`, which names it by its id
  (`BL-3`). The sprint loop and the final assessment own it from here; a decision
  can no longer remove it, and changing it is a new item.
- **`rejected`** — you said no, or withdrew an item of your own.

**An approved item reaches the product through the spec, at a sprint boundary —
and approving it and writing it in are two steps.** You approve whenever you
like. The spec is amended before each sprint of a run still in its sprint loop
is contracted, and when you run `/crystal-harness:build` on a run that is done;
never by a final assessment on its own.
`backlog.py pending` writes the approved items to `sprints/NN/backlog-items.json`
with each one's mode and whether any of them needs a sprint,
and a fresh planner — given the spec and that file — amends `spec.md`: the item's
behaviour and failure paths in the sections they belong in, and, for an item to
build, new feature-ordering entries that end with its id. An item to record gets
no entry — every entry is something a sprint is cut to build — and
`backlog.py specified` refuses one that has it. Existing entries are never
renumbered, because sprints already built are known by those numbers, and an item
is expanded only as far as it needs to be buildable and gradeable: every line
changed in a spec that is already built is a line the final assessment will hold
the product to. `backlog.py specified` then refuses to record an item as in the
spec unless `spec.md` names its id; a second miss stops the run. From there the
sprints are cut from the feature ordering as always, and the final assessment
grades the spec as it now stands. The spec stays the one statement of what the
product is — a requirement that lived only in a contract would never be assessed.

Two things this does not do, on purpose:

- **It never changes the sprint under way.** An item approved mid-sprint waits
  for the next boundary: a contract cannot change once it is accepted, and a
  sprint whose target moved cannot be graded.
- **It does not stop for approval at the boundary.** You approved the items;
  stopping again before every sprint would stall an unattended run on a decision
  already made. What you get instead is the report block of the sprint that
  follows: the items written in, the feature-ordering entries they became, any
  part of the spec the planner changed that no item touches, and how many
  proposals the round's agents left for you.

**A run that is `done` is not closed.** `done` means a final assessment passed,
not that nothing is left to build. Add an item and run `/crystal-harness:build`
again: it writes the item into the spec, runs new sprints, and assesses the whole
product again — a new assessment. Its first round is a **re-check against the
final round that passed**, not a first evaluation: the evaluator keeps that
round's `SPEC-n`, derives new ones for what the spec gained, verifies in full
whatever the diff or an amendment touches, and carries the rest on the test
suite. Grading a product that already passed from nothing costs as much as the
first assessment and finds what the diff already says. `maxFinalQaRounds`
counts the rounds of that assessment only, and its issues are a scope of their
own in the issue log (`final-2/B-1`). If every approved item is one to record,
the same command writes them into the spec and stops — no sprint, no assessment. With nothing approved — and no defect you
reported still open, see "Issues you report" — the same command says the run is
finished and does not re-run an assessment that already passed.
`/crystal-harness:plan` is no longer the way back in: it refuses to re-plan a run
that has started building, because that would send the run back to sprint 1 over
a product that is partly built.

### Issues you report

Evaluators find defects, and so does a person using the product — and that person
had no way to say so. The issue log holds what verdicts raised, and the backlog is
the wrong door: it is for what the spec does not say, and an item there changes
the spec. A defect goes the other way. The spec already says what should happen
and the product falls short of it, so `spec.md` stays as it is, nothing is planned
or contracted, and it is the product that has to change.
The plan's `reported-issues.jsonl`, kept by `scripts/reported_issues.py`, holds what
you report — a file of its own, append-only, because it is written from outside
the loop while a build may be running.

`/crystal-harness:issue <what is wrong>` records a report as `human/H-n`, at any
time. The text is kept as you wrote it: not tidied, and with no steps or cause
added — a report that says less than an evaluator's would is still your report.
The command checks one thing at the entrance. If the spec plainly says the product
should behave the way the report complains about, it quotes the sentence and asks
which you want: record it as a defect anyway, or add it with
`/crystal-harness:backlog`. It judges nothing else and does not try to reproduce
anything; that is the evaluator's work.

**A report rides along with the next build.** Before a sprint's first build and at
the start of every final round, `reported_issues.py hand` writes the open reports
to the round's `reported-issues.json`. The generator is told to fix them —
reproducing each first, since a report may come with no steps and no cause — and
the round's evaluator has to answer for every one in the verdict
(`environment.reportedIssues`), with what it did and saw:

| Result | Meaning | What it does to the report |
| --- | --- | --- |
| `fixed` | The evaluator exercised the behaviour and it is right. | `resolved` |
| `present` | It is still wrong. It is filed as one of the round's blocking issues, and the round fails. | stays `open`; the revision works it like any other blocking issue |
| `returned` | Not something a generator can fix: the behaviour is what the spec says, the evaluator cannot tell what the report describes, or it cannot be exercised in this verification mode. | `returned` to you with the reason, and not handed over again |

`validate_verdict.py --reported` rejects a verdict that leaves a handed report
out, and a pass while one is `present`. Nothing is carried from an earlier round:
a report is exercised again in every round that has it. In parallel evaluation the
lens that owns the criteria answers. In a team build the builders are not given
the list, because no split plan says whose a report is; once the team has stood
down, one generator works the reported issues before the round is evaluated.
The guard keeps both agents out of the log and out of the list a round
was handed.

**Only an evaluator's observation resolves a report** — not the generator's notes,
and not a command: there is none that marks a report fixed, on purpose.
`reported_issues.py list` says where each one stands. `/crystal-harness:issue`
with no argument and `/crystal-harness:status` print it, and a run prints its
first line when it ends:

```
4 reported issue(s): 1 open, 1 returned to you, 1 resolved, 1 withdrawn
```

As with issues and the backlog, nothing stores a status. It is derived from the
log, and the last verdict to check a report wins:

- **`open`** — nobody has shown it fixed. It is handed to the next build.
- **`returned`** — an evaluator sent it back to you, with its reason, and it is
  not handed over again. If the behaviour is what the spec says, ask for the
  change through the backlog. If the evaluator could not tell what was wrong,
  report it again with what you did and what you saw. If it could not be exercised
  in that verification mode, set `browserVerification: true` and report it again.
  Reporting it again makes a new report, which is handed over; the returned one
  stays as the record of what the evaluator said, and can be withdrawn.
- **`resolved`** — an evaluator exercised the behaviour and found it right. If a
  later round of the same sprint, which still has it on its list, finds it
  present again, it is open again; and the same defect reported once more after
  it was resolved is a new report, because it came back.
- **`withdrawn`** — you took it back. `/crystal-harness:issue` with no argument
  lists your reports and records a withdrawal, on your word only and with your
  reason if you give one. It is final, and a resolved report cannot be withdrawn.

Two things about when a report is picked up:

- **A report made mid-sprint waits for the next hand-over.** The sprint under way
  keeps the list it was given for every one of its rounds, as it keeps its
  contract. A report made during a final assessment goes to the next final round.
- **After a run is `done`, a report reopens the assessment that passed** — no
  sprint and no contract. The spec has not changed, so there is nothing to plan
  and nothing to assess afresh: the next `/crystal-harness:build` has one
  generator work the reported issues only, and one final round re-checks the
  product against the verdict that passed, in the same assessment and with the
  same `SPEC-n` ids. If the re-check fails, the usual fix and re-assess rounds
  follow, and `maxFinalQaRounds` counts the rounds since the assessment began or
  last passed. If approved backlog items to build are waiting too, the run goes
  back to sprints as it would anyway, and the report is handed to the first of
  them.

### The issue loop

`/crystal-harness:loop` builds what the project's GitHub issues ask for: each
issue you label becomes a plan of its own, built in its own git worktree by its
own Claude Code session — several at once, in the order GitHub's issue
dependencies give — and a draft pull request once its final assessment has passed.

```
/crystal-harness:loop            # at its own pace: one turn now, each turn schedules the next
/crystal-harness:loop 30m        # one turn now, then one every 30 minutes
/crystal-harness:loop once       # one turn, nothing scheduled
/crystal-harness:loop status     # what the next turn would do, and every worker — changes nothing
/crystal-harness:loop stop       # cancel the schedule; running workers finish their issue
```

The repetition is Claude Code's own `/loop`: the command checks the labels, then
hands `/loop` the interval you gave and `/crystal-harness:loop once` as the thing
to repeat. So the interval forms, the rounding, the self-pacing without an
interval, and the ways to stop are `/loop`'s, unchanged — the schedule lives only
as long as the session, a turn fires only while the session is idle, and a
recurring schedule expires after 30 days. Where `/loop` is not available
(scheduled tasks turned off, `claude -p`), the command runs one turn and says so;
`/crystal-harness:loop once` is also what you would call from a scheduler of your
own.

**The label is the approval.** A plan's spec normally waits for you to read it.
Here you approve earlier and once: putting `harness:approved` on an issue says
"build this", and the plan made from it is built without a second stop. The spec's
open questions, and the assumption the planner made for each, are in the plan's
journal and the pull request points you at the spec first. Only the issue's title
and description as they stand when the loop takes it are used; later edits and
comments are not read.

**Order is what you declare on GitHub.** An issue marked "blocked by" another is
taken only when that one is closed as completed — for an issue the loop built,
when you have merged its pull request. A chain of dependent issues is therefore
built one after another, each from a base that already holds the one before, and
issues that do not depend on each other are built at the same time. The loop
reads GitHub's issue dependencies and nothing else: it does not infer a
dependency from an issue's text, and it does not build on an unmerged branch. A
blocker closed as "not planned" releases nothing — the turn's report names it,
and the dependency or the label is yours to remove.

Where the loop stands is kept on GitHub, in labels, because a branch cannot know
what happened on another branch:

| Label | Who sets it | Means |
| --- | --- | --- |
| `harness:approved` | you — the loop has no way to add it | build this issue |
| `harness:in-progress` | the loop | taken; a worker is building its plan on `harness/issue-<n>` |
| `harness:review` | the loop | the plan passed; a draft pull request is open |
| `harness:blocked` | the loop | this issue stopped and waits for you |

There are three roles, all the same command:

| Role | Runs | Does |
| --- | --- | --- |
| **dispatcher** | in your session, each turn of the loop | runs `scripts/issue_loop.py dispatch` and reports. It builds nothing and never switches the branch you are on |
| **worker** | `claude -p "/crystal-harness:loop work <n>"`, in the issue's worktree | plans the issue, runs the whole build loop, opens the draft pull request or marks the issue blocked, and exits |
| **refresher** | `claude -p "/crystal-harness:loop refresh <n>"`, in the same worktree | when the base branch has moved under an open pull request: merges the base in, runs the project's tests, pushes or blocks |

One turn of the dispatcher, while fewer than `maxParallel` sessions (default 5)
are running, in this order: a pull request whose branch is behind the base gets a
refresher; an issue in progress whose worker is gone gets its worker back; each
approved issue with no open dependency, oldest first, gets a worktree made from
the base, is claimed, and gets a worker. Whatever the capacity, an issue whose
pull request was merged is closed and its worktree removed.

**Worktrees and sessions.** A worktree is a second checkout of the same
repository; they go in `<repository>-worktrees/issue-<n>` beside the repository
(`worktreeDir` changes that). Each has its own working tree and its own
`.harness/`, so two builds share no file. What they do share is the machine: a
build that finds the application's port taken starts its own run on another one.
A session's record and log are in `<git dir>/crystal-harness/workers/` — never
committed, and the same from every checkout; `/crystal-harness:loop status` lists
them.

**The permission mode is yours to set, once.** A worker is an unattended headless
session: whatever its mode would stop to ask about is refused there. So
`harness.issueLoop.workerPermissionMode` has no default, and the loop starts
nothing until `config.json` on the base branch says `auto`, `acceptEdits`,
`dontAsk` or `bypassPermissions`. The first `/crystal-harness:loop` asks.

**When two pull requests meet.** Every plan adds itself to `.harness/plans.json`,
so as soon as you merge one pull request the others no longer merge cleanly. The
refresher handles that: `scripts/issue_workers.py sync` merges the base into the
branch and rebuilds `plans.json` to hold every plan of both, with the branch's own
plan current — two branches each adding a plan is not a conflict. It then runs
the project's `build` and `test` commands on the merged tree. Green, and the
merge is pushed to the pull request. A conflict in any other file, or a red test,
and the issue is blocked instead, with the files or the failing output: which of
two changes gives way is not something an unattended session decides. No
evaluator runs for a refresh — what an earlier plan built is held by the
project's test suite, the same rule the harness already applies between plans —
so a project with no test command gets its merges pushed unverified, and the
refresher says so.

**A block stops one issue.** A stopping rule, a conflict, a red refresh, a pull
request you closed without merging, a worker that ended three times without
finishing: the issue gets `harness:blocked` with the reason as a comment, and
whatever is blocked by it waits. Every other issue goes on. The comment says how
to continue — work on the branch, then remove `harness:blocked` and put back the
label it names.

Neither script-less shortcut exists: no command calls `gh`, `git worktree` or
`claude` directly. `issue_loop.py` talks to GitHub with `gh api` only and refuses
what the state does not allow — an issue nobody approved, a pull request for a
plan that is not done or was started from another issue, an issue too long to be
a plan's idea (it is never cut to fit).

It needs the GitHub CLI and the `claude` CLI, both authenticated, and a base
branch that already holds `.harness/` with no plan under way —
`/crystal-harness:init` puts a project on a work branch, so merge that first. To
have something changed before you merge a pull request, use
`/crystal-harness:issue` or `/crystal-harness:backlog` and then
`/crystal-harness:build` in that issue's worktree: the plan is an ordinary plan.

What is not enforced, and what has not been measured: anyone who may label issues
in the repository can approve one, and that includes whatever acts with your own
GitHub token. An issue edited between your label and the loop's claim is built as
edited. Five sessions use tokens five times as fast, and the account's usage
limit ends a session mid-build — the next turn starts it again, three times at
most. And `teamBuild` does not apply inside a worker, which is not an interactive
session.

### Diagnosing a recurring issue

Off by default (`diagnoseRecurringIssues: false`). The loop already tells a
generator on its second attempt that a patch has failed and it must change
approach, and stops for a human on the third. This adds something between: when a
blocking issue comes back once, the plugin's `diagnose` workflow finds out why
before the code is touched again.

A patch that fails usually fails because its cause was guessed, and the first
plausible explanation tends to be the one everyone keeps. So eight
`harness-investigator` agents are kept apart on purpose:

1. **Evidence** — one reproduces the issue and records what it sees, with no
   explanations. It is the only one allowed to run the application until the end.
2. **Hypotheses** — three argue the best case for a different *kind* of cause —
   the data is wrong (`state`), the control flow is wrong (`wiring`), the report is
   wrong (`premise`) — without seeing each other's work. Each must say why every
   fix already tried would have failed, and name an experiment that could sink it.
3. **Refutation** — three more each try to break one hypothesis.
4. **Diagnosis** — one runs the experiments of what survived and writes the root
   cause, what a fix has to change, and how to tell it worked, with a confidence
   it is told never to round up.

Investigators read and run. The guard confines their writes to the round's
`diagnosis/` directory; the fix is still the generator's, which is handed the
diagnosis and nothing else. It is the most expensive single step in the harness,
and it runs only on an issue that has already cost a revision.

### Inherited defects and flaky tests

Two smaller rules, both about not being misled by where a failure appears to come
from.

`/crystal-harness:plan` records the commit a plan started from (`/crystal-harness:init` did, in a run started before 0.23.0). A defect whose cause
is unchanged since then is marked `preExisting` — inherited, not a regression. The
mark is not a discount: the issue blocks exactly when it would otherwise, which in
a final assessment means whenever the spec promises the behaviour. It changes how
the defect is read and fixed, not whether it counts.

A test that fails some of the time has a cause. The generator may not add a sleep,
a retry or a longer timeout to make it pass, and the evaluator runs the suite once
— a suite that needs a second run is failing. The test-change report lists every
sleep and retry a round added to its tests, so the evaluator sees each.

### Team build

Off by default (`teamBuild: false`). When on, the first build of a sprint is done by
up to `maxBuilders` generators working at the same time, each an agent-team
teammate named `builder-<name>`. Two generators on one working tree collide —
that is why the harness otherwise runs one at a time — so a team build happens
only under a **split plan**, and the parts of that agreement a script can check
are checked rather than asked for.

1. A generator, alone, writes `split.json`: for each builder a `scope` and the
   paths it `owns`, plus the **pinned interfaces** between them — routes and
   payload shapes, table names, exit codes — so nobody has to wait for anybody
   else's code to exist. If the work has no real seam it writes a one-builder
   plan, and the build runs as a normal single generator.
2. `scripts/team_build.py validate` rejects a plan in which two builders' paths
   overlap, a path uses a wildcard it cannot reason about, or two builders have
   nothing pinned between them.
3. The builders run. The ownership guard holds each to its own paths: a write
   anywhere else is denied, and the builder is told to ask the owner. A builder
   cannot edit the plan that bounds it.
4. Builders commit through `team_build.py commit`, which stages exactly the
   committing builder's paths under a lock. `git add`, `commit`, `stash`,
   `reset`, `checkout` and their relatives are denied to builders, because each
   acts on the whole tree while the others are mid-edit in it.
5. When they stop, `team_build.py check` lists what the plan does not allow —
   uncommitted work, a changed path nobody owns, a missing report — addressed to
   the builder who can fix it. Then `team_build.py report` joins the builders'
   own reports (`reports/builder-<name>.md`) into the `build-notes.md` the
   evaluator reads.

Fixes after a failed QA round are not split. They work a short list of blocking
issues and go to one generator, as always. Builders are never reused across
rounds, so the harness's context-reset rule holds.

One thing had to be closed for this to be safe. Hooks see a teammate under the
**name** the lead gave it, not the agent type it was spawned from, so the guard —
which recognises a role by agent type — would not see a generator started under
an arbitrary name. A second hook therefore decides who may be named what: a
`harness-generator` only `builder-<x>` for a builder `x` in the active plan, and
a `harness-evaluator` not at all. That hook matters even with `teamBuild` off,
for anyone who has agent teams enabled.

It needs agent teams (`CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1`), which are
experimental and work only in an interactive session. Without them the build
says so in one line and uses a single generator.

### Parallel evaluation

Off by default (`parallelEvaluation: false`). When on, a round is graded by one
`harness-evaluator` per **lens** instead of one evaluator doing everything:

| Lens | Does | Scores |
| --- | --- | --- |
| `tests` | builds, runs the suite, checks `test-changes.json` | — |
| `api` | drives the API and reads the datastore; owns the criteria when there is no browser | product depth, functionality |
| `screen` | drives the interface with Playwright; exists only with `browserVerification: true`, and then owns the criteria | product depth, functionality, design, originality, craft |
| `code` | reads the diff and `codex-review.md` | code quality |

The plugin's `evaluate` workflow runs them: `code` alongside `tests` → `api` →
`screen`. The lenses that run the application go one after another on purpose —
they share its ports and its datastore, and an empty-state check that fails because
another lens just created a record is a false failure. So this mode buys focus and
a second look more than wall-clock time, and it costs more agents per round.

Whichever lens owns the criteria — `screen` with the browser on, otherwise `api` —
also answers for the defects you reported; a second lens answering leaves the
round with no verdict.

No model merges the results. Each lens writes its own verdict file under the
round's `lenses/` directory, and `scripts/merge_verdicts.py` produces the round's
`verdict.json` and `qa.md` by rules that can only be stricter than the parts:

- a dimension two lenses both score takes the **lower** score;
- every blocking issue from every lens is kept;
- the round passes only if **every** lens passed its own slice;
- if a lens is missing, malformed, self-contradictory, or stamped with another
  round or commit, there is **no verdict** — the script exits 2 and writes nothing.

The last rule is the same one `degraded` mode applies to a missing browser: a round
that measured less than it was configured to must not read as a verdict.

With `reproduceBlockingIssues: true`, the workflow then hands each blocking issue
to one more fresh evaluator that gets only the reproduction steps and the expected
behaviour — not the lens's notes and not the cause — and records on the issue
whether it saw the same failure. This is an annotation, not a filter: an issue
nobody could reproduce stays blocking and the round still fails. What changes is
the stopping rule — if the generator cannot reproduce it either, that is two
independent failures to reproduce, and the loop asks a human instead of spending a
second revision on it.

It is off by default for the reason every other default here has: there is no
measurement yet of what the lenses find that a single evaluator misses. Each lens
and each reproduction is its own ledger entry, so one run with it on and one with
it off, against the same spec, is the comparison that would justify the cost.

### Independent review

When the [`codex`](https://github.com/openai/codex-plugin-cc) plugin is installed
and authenticated, the orchestrator runs a review of each round's diff after the
generator finishes and before the evaluator is spawned, writing `codex-review.md`
into the round directory.

This exists because the evaluator, for all its separation from the generator, is
still a Claude model reading a diff a Claude model wrote. A second opinion from a
different vendor's model costs one CLI call and shares none of that prior.

It is deliberately **not** a gate. The evaluator reads the file as one input to
Code quality, treats every finding as a claim to confirm against the code, and
records in `qa.md` which it confirmed and which it rejected. A finding it could not
confirm never becomes a blocking issue, and nothing in the file can establish that
a feature works — it is more reading, and reading is not verification. The verdict
stays where it was.

Detection is operational: the harness finds the plugin's `codex-companion.mjs` and
asks it whether it is ready. Installed but not logged in counts as absent. On
`"auto"` an absent codex is a one-line note and the round continues; set
`codexReview: true` if you would rather hear about it, or `false` to never run it.
Its wall time is recorded in the ledger like any other component, so it can be
judged and stripped on evidence rather than taste.

## Resuming

The run is designed to survive `/clear`, a crash, and a new machine.

```
/crystal-harness:resume
```

It reads `state.json` → `handoff.md` → `config.json` → `spec.md` → the current round's
artifacts, in that order, and refuses to continue on any inconsistency: missing
handoff, handoff phase disagreeing with state, a `lastGoodCommit` that is not an
ancestor of `HEAD`, or `phase: "blocked"`. It prints a reconstruction summary —
including whether a final assessment has passed, whether anything in the
backlog is waiting for your approval, and whether a defect you reported was
returned to you — and waits for you to choose.

`journal.md` is deliberately *not* used to reconstruct state. It is a human log and
contains superseded decisions.

## What to strip as models improve

Every component here encodes an assumption about what the model cannot do alone, and
those assumptions expire. In the source post's own v2, the sprint construct became
unnecessary once the model could sustain 2+ hour coherent sessions. This plugin
keeps sprints all the same — they are how every run is built, not something a flag
strips — so they are not on the list below. What follows is what's already
stripped, what still isn't, and the evidence for each — not a to-do list.

**Use the ledger, not your impression.** `/crystal-harness:status` gives you tokens, wall time
and per-agent share; the per-round scores tell you whether rounds still buy anything.
When a future model lands, remove one component at a time and compare the next run's
final assessment against the last.

**1. Browser verification — already off by default (`browserVerification: false`).**
This one is not a model-capability bet, it is a cost one, and it is the only entry
here where stripping *removes* coverage on purpose rather than because the
coverage stopped being needed. The browser is the most expensive instrument in the
harness and it is the only one that can catch a control wired to nothing; the API,
the datastore and the test suite catch everything that makes a build wrong rather
than wrong-looking. Off by default because most rounds are the second kind. *Signal
to turn it back on:* the product's value is in the interface, a round's failures
are clustering in surfaces rather than endpoints, or you are about to ship — the
final assessment of anything real should see the interface at least once.

**2. The evaluator on tasks the model already handles solo — `useEvaluator: false`.**
Still on by default, and the evidence from a real run against a 10-item spec says it
should stay on: the generator's own self-check pronounced its first fix correct, and
only the evaluator caught that the fix had silently caused two new regressions. That
is the exact failure this component exists to catch, and it fired on Opus 5, not just
on older models. **It is worth its cost only when the task sits beyond what the model
does reliably alone** — that run showed that boundary hasn't moved past the evaluator
yet, at least for stateful, multi-surface UIs. *Signal it has:* the ledger shows the
evaluator taking a large share while several consecutive verdicts come back `pass`
with no blocking issues, and the non-blocking issues it raises were already in the
generator's report.

**3. The planner.** Load-bearing longer than the other two, because under-scoping is
a failure of what the prompt asked for, not of model capability. There is no flag —
stop running `/crystal-harness:plan` and write `spec.md` yourself; the planner then
runs only when the backlog has approved items to write into it. *Signal:* you barely edit
the spec, and a generator given the raw one-line idea produces the same feature list
the planner would have.

**4. The final assessment — keep it longest.** It is the only check graded against
criteria the generator never helped write. Its cost is one evaluator pass per run
when the first round passes; each round that fails adds a fix and a re-assessment,
up to `maxFinalQaRounds`. A run whose spec grew from the backlog pays for a
re-check after its new sprints — not for a second assessment from scratch, and
not at all when the items were only recorded. A defect reported after the run is done does not: it costs
a fix and a re-check round of the assessment that already passed.

**A caveat on all of this: n = 1.** One spec, one run, one model. Re-run this kind of
comparison — not just re-read this section — before trusting a default this plugin
ships to change your own project's behavior.

**5. The artifact protocol — keep it.** `handoff.md`, `state.json` and the file-based
contract are not compensating for a model weakness. They are how a run survives a
crash, a `/clear`, a new session, and a different machine. That does not expire with
context length.

**Diagnosis — off, and probably the last of these to earn a default.** *Signal to
turn it on:* runs that end `blocked` on the same issue three times, where the
second and third fixes were variations of the first. *Signal it is not paying:*
its diagnoses come back `low` confidence, or name the cause the evaluator had
already written in the verdict.

**Team build — not on yet either, for the same reason.** *Signal to turn it on:*
the product has a real seam and a sprint's first build is the long pole of the run.
*Signal to turn it back off:* the ledger shows the builders together costing well
over what one generator did on a comparable spec, or the evaluator's first round
keeps finding defects at the boundary the split plan drew.

**Parallel evaluation — not on yet, and the evidence decides.** It and team build
are the components here that were added rather than waiting to be stripped, so
they ship off.
*Signal to turn it on:* a single evaluator's rounds keep missing defects that a
later round or a human finds in one specific area — the API surface, the tests,
the code. *Signal to turn it back off:* the ledger shows the lenses costing a
multiple of a single evaluator while the merged verdicts match what the single
evaluator returned on the same build.

**6. The rubric — keep it, and keep re-calibrating it.** What expires is the
calibration, not the mechanism: as baseline output quality rises, a 3 on Originality
that was defensible becomes a 2. Re-read `calibration-examples.md` against your own
recent output periodically and move the anchors.

The honest summary: the parts that compensate for model limitations should be deleted
as those limitations disappear. The parts that encode *process* — files as the unit of
memory, a grader that is not the author — should not.

## Where this deviates from the source post, and why

- **Functionality is thresholded at 4, alongside design and originality.** The post
  emphasized design quality and originality *over* craft and functionality. That
  weighting suits a pure frontend-design loop; for a full-stack build, an app that
  does not work is not gradeable on anything else. Emphasis is instead expressed by
  craft and code quality sitting at 3.
- **Six dimensions rather than four.** The post used one four-dimension rubric for
  frontend design (design quality, originality, craft, functionality) and a different
  four for full-stack (product depth, functionality, visual design, code quality).
  This harness targets full-stack builds and carries the union, because dropping
  either set loses a failure class the post explicitly reported catching.
- **Revision budget is bounded.** The post's frontend loop ran 5–15 iterations and its
  best result arrived on the tenth. This harness defaults to 5 per sprint and 5 final
  rounds, and escalates early when an issue recurs without a change of approach. That
  trades some of the post's late-iteration upside for not burning a run on a stuck
  loop — raise `maxRevisionsPerSprint` if you want the post's behaviour.

## Layout

```
../.claude-plugin/marketplace.json   # repo-root marketplace catalog, points here via "./crystal-harness"
crystal-harness/
├── .claude-plugin/plugin.json
├── agents/{harness-planner, harness-generator, harness-evaluator, harness-investigator}.md
├── commands/{init,plan,build,qa,resume,status,rules,backlog,issue,loop}.md
├── skills/
│   ├── harness-protocol/SKILL.md        # .harness/ contract, both JSON Schemas, handoff template, ledger
│   ├── evaluation-lenses/SKILL.md       # the four lenses, the lens verdict file, reproducing an issue
│   ├── team-build/SKILL.md              # the split plan, and the rules a builder teammate works under
│   ├── sprint-contract/SKILL.md         # pinned interfaces and testable acceptance criteria
│   └── qa-rubric/
│       ├── SKILL.md                     # six dimensions, anchors, thresholds, verdict.json schema
│       └── references/calibration-examples.md
├── workflows/
│   ├── evaluate.js                      # parallel evaluation: one evaluator per lens, then reproductions
│   └── diagnose.js                      # a recurring issue: evidence, three hypotheses, refutations, diagnosis
├── hooks/hooks.json
├── scripts/
│   ├── guard_harness_artifacts.py       # the ownership policy the PreToolUse hook runs
│   ├── inject_harness_context.py        # SessionStart notice when a run exists here
│   ├── ledger.py                        # cost ledger: SubagentStop hook, codex append, report (by agent, round and step; where the wall clock went)
│   ├── round.py                         # the mechanical steps around a QA round: the evidence before it, and validating and recording the verdict after it
│   ├── settings.py                      # what config.json asks of a round: which rounds use the browser, contract review, effort and model per step
│   ├── test_changes.py                  # what a round did to the tests: deleted, skipped, re-pointed
│   ├── merge_verdicts.py                # lens verdicts → one verdict.json + qa.md, or no verdict at all
│   ├── team_build.py                    # split plan: validate, activate, per-builder commit, check, naming gate
│   ├── returned_files.py                # a file an agent handed back: SubagentStop capture, place, notes-path
│   ├── rules.py                         # issue log, what became of each issue, the known issues a sprint is handed, rule candidates, approved rules, which rules a diff triggers
│   ├── backlog.py                       # what the spec does not say yet: items the human added, proposals agents left, the human's decisions, what the planner is handed, the check that spec.md names each item
│   ├── issue_loop.py                    # the issue loop's view of GitHub, through `gh api`: one turn of the dispatcher (dependencies, capacity, refreshes), claiming an approved issue, the draft pull request, blocking, the labels
│   ├── issue_workers.py                 # the issue loop's worktrees and sessions: a worktree per issue, the headless worker and its record, stop, and the merge of the base that keeps plans.json whole
│   ├── reported_issues.py               # defects the human reported: the report in their words, the open ones a round is handed, what each verdict found, withdrawals, where every report stands
│   ├── validate_verdict.py              # verdict.json schema + what a pass may mean per mode
│   ├── validate_contract.py             # contract.md criterion cap, scope size, id integrity, every known issue taken or left
│   ├── codex_review.py                  # find the codex plugin, review the diff, write codex-review.md
│   ├── plan_paths.py                    # resolving the plan directory; every other script and the guard go through it
│   ├── plans.py                         # plans: the empty index, the current plan, the list, starting a new plan, migrating a pre-0.23.0 run
│   ├── test_guard.py
│   ├── test_validate_verdict.py
│   ├── test_validate_contract.py
│   ├── test_codex_review.py
│   ├── test_ledger.py
│   ├── test_test_changes.py
│   ├── test_merge_verdicts.py
│   ├── test_team_build.py
│   ├── test_rules.py
│   ├── test_backlog.py
│   ├── test_plans.py
│   ├── test_reported_issues.py
│   ├── test_issue_loop.py
│   ├── test_returned_files.py
│   ├── test_round.py
│   └── test_subagent_filenames.py
├── .mcp.json                            # Playwright MCP
└── README.md
```

## License

MIT.

## Tests

```bash
python3 crystal-harness/scripts/test_guard.py
python3 crystal-harness/scripts/test_validate_verdict.py
python3 crystal-harness/scripts/test_validate_contract.py
python3 crystal-harness/scripts/test_codex_review.py
python3 crystal-harness/scripts/test_ledger.py
python3 crystal-harness/scripts/test_test_changes.py
python3 crystal-harness/scripts/test_merge_verdicts.py
python3 crystal-harness/scripts/test_team_build.py
python3 crystal-harness/scripts/test_rules.py
python3 crystal-harness/scripts/test_backlog.py
python3 crystal-harness/scripts/test_plans.py
python3 crystal-harness/scripts/test_reported_issues.py
python3 crystal-harness/scripts/test_issue_loop.py
python3 crystal-harness/scripts/test_returned_files.py
python3 crystal-harness/scripts/test_round.py
python3 crystal-harness/scripts/test_subagent_filenames.py
```

No framework and no dependencies.

**169 cases over the ownership guard**: the plugin-namespaced `agent_type` Claude
Code actually sends, both denial policies, the `codex-review.md`
and `test-changes.json` rows that deny both agents, the lens files, the cost ledger, a builder teammate held to its own paths and kept off tree-wide git commands, an investigator held to its findings, the project rules, the backlog log and the list handed to the planner that neither agent may write, the log of defects the human reported and the list of them handed to a round, which neither may write either, a proposals file each agent may write only under its own name, the generator's notes under both `build-notes.md` and the legacy `report.md`, a builder's report under `reports/builder-<name>.md` only, the captures no agent may write, both escape routes (`..` traversal and a symlink
planted inside `.harness/`), case-folding, the Bash path, every legitimate write,
and both fail-closed paths.

**81 cases over the verdict validator**: the schema, the rule that a weakened test
suite voids every carried pass, the rule that every triggered project rule is accounted for, the rule that every defect the human reported is answered for — once, with evidence, a report still present pointing at a blocking issue in the same verdict and never sitting under a pass — and every rule about what a
`pass` may mean in each verification mode — the three dimensions headless must
leave `null`, the conditions a headless pass has to buy that waiver with, the
thresholds themselves, and the fact that a degraded round never passes.

**14 cases over the codex review helper**, against a fake companion so they need
no Codex CLI: the exit-code contract in both directions. A run only counts as a
review when the response carries a codex block, a status of exactly 0, and actual
review content — a failed, empty, unparseable or version-skewed response writes
nothing and exits 1 — and every non-zero outcome clears a leftover file from an
earlier round before it can be read as this round's evidence.

**29 cases over the contract validator**: the criterion cap at, over and under the
default and a configured value, missing or empty sections, duplicate ids, the 3–7
scope range, fenced examples not being counted, an amendment or revision note
that references an id the contract does not have, and the known issues a sprint
was handed — one left unmentioned, one it was never handed, one taken by a
criterion that does not exist, one left with no reason.

**24 cases over the test-change report**: each way of thinning a suite (a deleted
file, a removed case, a skip, an `.only`, an `xfail`, a re-pointed or removed test
command, a test renamed out of the test tree) and each legitimate change that must
not raise the alarm.

**56 cases over the verdict merge**: the lower of two scores standing, every issue
kept, one failing lens failing the round, a reproduction result annotating but
never removing an issue, the answers for reported issues taken from the lens that
owns the criteria and from no other, `browserVerification: "final"` asking for a
screen lens in a final round and not in a sprint — and twenty-odd ways of refusing to merge at all, from a
missing lens to one that graded a different commit.

**74 cases over the round steps and the settings**: which rounds use a browser
under each value of `browserVerification`, and every value that is refused
rather than read as "no browser"; the effort and model per step, with the
defaults and each malformed entry; the evidence gathered before QA, a stale
report removed when a final round has no diff, and codex being unavailable not
failing the step; a rejected verdict — invalid, missing, or another sprint's —
leaving the issue log and `state.json` untouched; a blocking issue counted once
per verdict, dropped when it does not recur, never counted twice when the same
verdict is recorded again; and each stopping rule printed when it holds and not
before.

**60 cases over the team build**: every way two builders' paths can overlap, the
path forms a plan may not use, a commit that takes exactly one builder's files and
leaves another's untouched, the leftovers `check` reports and to whom, the notes
`report` writes (`build-notes.md`, never the legacy name), a builder's legacy report
read only when its new one is absent, and the gate that decides which agent may
carry which name.

**35 cases over handed-back files**: the hook keeping a final response verbatim
only for an agent that has a file to hand back, and exiting 0 on every malformed
input; `place` writing each block byte for byte — non-ASCII, trailing spaces, a
fenced block and a marker-lookalike inside — journalling it, and refusing,
having written nothing, a generator's verdict, an evaluator's notes, a block with
no end, twice, empty or nested, two captures it would have to guess between, and a
directory that is not a round's; and `notes-path` preferring `build-notes.md` over
the legacy `report.md`.

**29 cases over the file names agents are told to write**: every `.md` name in
`agents/`, `skills/`, `commands/` and `workflows/`, placeholders expanded, against
the rule Claude Code applies to a subagent's `Write`; every mention of the legacy
`report.md` marked as legacy; the scripts agreeing on the names; and no prompt left
telling an agent to route a refused write through Bash.

**80 cases over the issue log and the project rules**: a round recorded twice not
doubling the log, the same id in two sprints being two issues, a second final
assessment being a scope of its own — the same id there is another issue, not one
that came back, and a round recorded again stays in its assessment — what counts as
having come back, what the log may call resolved — a round that raised nothing
clearing the one before it, a non-blocking issue never being called fixed, a log
from before rounds had their own line — what the next sprint is handed, a taken
issue closing only when every criterion named for it passes and reopening when one
fails again, a rule with no trigger or a trigger that
matches everything being refused, and the matcher — including a rule's own keyword
in `.harness/rules.json` not triggering that rule the moment it is added.

**97 cases over plans**: nothing being recorded anywhere before the first plan; a
new plan starting only when the current one is `done` (re-planned in place if it
has not been built, refused if it is partly built); the backlog, the reports, the
issue log and the ledger landing in the current plan's directory, with ids
numbered afresh in each plan; a finished plan's records readable with `--plan`;
the guard applying the same rules as ever inside the current plan and denying
every agent a write into a finished plan or into `plans.json`; an unreadable
`plans.json` letting nobody write into any plan; and a run started before 0.23.0
working unchanged, and movable into `plans/01-…` — unchanged — only once it is
`done`.

**109 cases over the issue loop**, against a fake `gh` and a fake `claude`, with
real git repositories, worktrees and processes: every approved issue with no
open dependency being started, each in a worktree of its own on its own branch,
the main checkout left on its branch; an issue blocked by an open issue, by one
closed as not planned, or by one in another repository not being started, and
being started once its blocker is completed; five sessions at most, or
`maxParallel`; nothing being claimed without a permission mode; a worker that is
gone being started again, three times at most, then its issue blocked with the
end of its log; a branch that already exists, or exists nowhere, blocking rather
than being built over; a base that cannot start a plan claiming nothing and
leaving no worktree; a moved base giving an open pull request a refresher, each
move a new job; a merged pull request closing its issue and releasing its
dependent; a closed one blocking only its own issue; the merge of two branches
that each added a plan keeping every plan in `plans.json`, while a conflict in
the product's files is refused and the worktree put back; a worktree removed
when its issue is closed, never over uncommitted work; the issue's text reaching
the idea file character for character; a pull request opened, as a draft, only
for a plan that is done and was started from that issue; and no code path adding
the approved label.

**74 cases over the backlog**: an item the human adds being approved by being
asked for, its text taken from a file and recorded as written — quotes, backticks
and `$(…)` included — the same request reworded only in case or spacing adding
nothing, an agent's proposal waiting for a human and stamped with who raised it,
through which lens and in which sprint or final round, a proposals file that is
unreadable, carries no evidence, hands in its own status or bears a name nobody
writes being rejected whole while a sound file beside it is still recorded, the
last decision winning, an unknown id failing the whole call, `pending` handing
over approved items only — never an undecided proposal — `specified` refusing an
item `spec.md` does not name (`BL-20` in the spec is not `BL-2`), a decision not
undoing an item already in the spec, and a damaged log line being skipped.

**43 cases over the reported issues**: a report recorded as it was written —
quotes, backticks and `$(…)` included — and stamped with what the run was doing
at the time, the same report reworded only in case or spacing adding nothing, an
empty or over-long one being refused, `hand` writing every open report — and no
file, removing a stale one, when nothing is open — with what the last evaluator
saw of one that is still there, `record` taking each result from the verdict with
its evidence, its round and the issue it was filed as, the same verdict recorded
twice adding nothing, only what is still open being handed again — not what was
fixed, and not what went back to the human — the last result winning, so a report
found present after it was fixed is open again, a result for a report that does
not exist recording nothing at all, a resolved report that cannot be withdrawn, a
withdrawal staying final whatever a later verdict says, a resolved or withdrawn
defect reported again being a new report, and a damaged log line being skipped.

**58 cases over the cost ledger**: usage summed across every request rather than
the last, a final response that reaches the transcript after the hook has started
still being counted, a streamed response counted once, a re-stopped agent's snapshot
superseding rather than adding, the hook exiting 0 on every malformed input while
recording an unreadable transcript as `null` rather than zero, entries from a
pre-0.10.0 `state.json` kept out of token totals, and the wall clock: agents that
ran side by side counted once, short gaps counted as time between agents, a long
one kept apart as a pause.

These scripts are tested and the prompts are not, because these fail
*silently* — the last one is the exception that checks the prompts, for the one
property of a prompt that fails the same way. If an agent is told to write a file
Claude Code refuses it, the refusal arrives mid-run and the loop halts. If `place`
turns lenient, one agent's words land in another's file. If the rule matcher stops triggering a rule, the evaluator is never
asked the question the rule exists to ask. If the backlog records an item as in the spec that `spec.md` does not name, something
the human approved is never handed over again and never built. If the reported-issue log calls a report resolved that no evaluator found fixed, or stops handing over one that is still open, a defect
the human reported is dropped and the run still ends `done`. If the split-plan validator starts accepting overlapping paths, the
build still completes — with one builder's work replaced by another's. If the test-change report stops noticing a deleted test, the suite
goes back to vouching for itself. If the merge turns lenient, a round that
measured less than it claims reads as a pass. If the ledger stops recording, or double-counts, the table still
looks plausible and every strip decision is made on it. If the contract validator stops rejecting, contracts drift back past
the cap and every phase of the run gets slower and costlier. If the guard stops denying, the harness keeps running and every verdict
becomes self-awarded. If the validator stops rejecting, a round that measured
nothing reads as a pass. If the review helper lies with its exit code, a round
records a second opinion it never got, or cites one about a different diff. None
has a visible symptom; a prompt that drifts produces output somebody reads.
