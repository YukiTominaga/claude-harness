---
name: harness-protocol
description: The file-based contract every harness agent reads and writes — .harness/ layout, plans and the plan directory, state.json and verdict.json schemas, the handoff.md template, the cost ledger, and the journal. Use whenever reading or writing anything under .harness/, at any phase boundary, and before any context reset or resume.
---

# Harness protocol

All communication between harness agents goes through files under `.harness/` in the
target project. **No agent may depend on having seen another agent's conversation.**
If a fact is not in a file, the next agent does not know it.

This exists because the harness resets context instead of compacting it. A compacted
conversation silently loses detail and the agent that inherits it cuts scope to fit.
A fresh agent reading complete files does not.

## Plans — the unit everything else belongs to

A project is built in **plans**, one after another. A plan is one idea taken from a
spec to a passing final assessment: its own `spec.md`, its own sprints numbered from
01, its own final assessment, its own backlog, issue logs, cost ledger, handoff and
journal. When a plan is done, the next feature is a new plan rather than more of the
old one, so what was asked for, built and found in one unit of work can be read
apart from the others.

`.harness/plans.json` names the plans and which one is current:

```json
{
  "schemaVersion": 1,
  "current": "02-csv-export",
  "plans": [
    { "id": "01-kanban-board", "number": 1, "title": "A kanban board for small teams",
      "idea": "<the idea, verbatim>", "createdAt": "2026-11-02T09:00:00Z", "baseCommit": "3f2a…" },
    { "id": "02-csv-export", "number": 2, "title": "Export a board to CSV",
      "idea": "<the idea, verbatim>", "createdAt": "2026-12-03T10:12:00Z", "baseCommit": "9c1e…" }
  ]
}
```

Only `scripts/plans.py` writes it and only that script creates a plan directory.
A plan has no stored status: where it stands is its own `state.json`'s `phase`.

**`<plan>` in every command, agent and skill of this plugin means the current
plan's directory**, `.harness/plans/<current>` — for the example above,
`.harness/plans/02-csv-export`. Get it with

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/plans.py" current
```

or, for an agent without a shell, by reading `current` from `.harness/plans.json`.
An orchestrating command resolves it once, first, and gives every agent it spawns
the resolved path; `<plan>` is never written to a file or passed to a script as
that literal text.

"The run", wherever this plugin says it, is the current plan's: its sprint loop and
its final assessment. A project with three plans has had three runs.

Rules that hold across plans:

- **One plan is current, and it is the only one anything writes to.**
  `/crystal-harness:build`, `:backlog`, `:issue` and `:qa` act on it; every script
  resolves it the same way. A finished plan is a record: the guard denies every
  harness agent a write anywhere under another plan's directory.
- **A new plan starts only when the current one is `done`** (or when none exists).
  `/crystal-harness:plan <idea>` starts it. A plan whose sprints have begun is
  never re-planned; what it lacks goes through its backlog.
- **A later plan's `spec.md` says only what that plan adds or changes.** The
  earlier plans' specs stay the statement of what already exists; the planner
  reads them and does not restate them.
- **A later plan's final assessment grades that plan's spec.** What earlier plans
  built is held by the project's own test suite, which every round runs: a test
  that passed at the plan's `baseCommit` and fails now is a blocking issue,
  whichever plan the code under it came from.
- **`rules.json` is the project's**, not a plan's: a rule learned in one plan is
  checked in every later one. `config.json` likewise.
- **Reading a finished plan**: `backlog.py list`, `reported_issues.py list`,
  `rules.py issues`, `rules.py candidates` and `ledger.py report` take
  `--plan <id>`. `plans.py list` shows every plan and where it stands.

Before the first plan — between `/crystal-harness:init` and
`/crystal-harness:plan` — `current` is `null`, there is no `<plan>`, and
`plans.py current` exits 3.

**A run started before 0.23.0 has no `plans.json`: its one plan lives directly in
`.harness/`**, so `<plan>` is `.harness` itself (`plans.py current` prints exactly
that) and everything below reads the same. It keeps working where it is. Once it is
`done`, `/crystal-harness:plan` moves it into `.harness/plans/01-<slug>/` with
`plans.py migrate` before starting the next plan; it is never moved mid-run,
because a handoff and a contract would be left naming paths that are gone.

## Layout

```
.harness/
├── config.json          # harness configuration, written by /crystal-harness:init — the project's
├── plans.json           # which plans exist and which is current, written by scripts/plans.py
├── rules.json           # project rules the human approved, from defects that came back — the project's
├── split.json           # the ACTIVE split plan, only while a team build is running
├── artifacts/           # Playwright MCP scratch output, browser mode only (gitignored)
├── captures/            # final responses that handed back a file the agent could not write
└── plans/
    ├── 01-kanban-board/     # a finished plan — read-only
    └── 02-csv-export/       # the current plan: <plan>
        ├── spec.md              # planner output: what THIS plan adds to the product
        ├── state.json           # machine-readable state of this plan
        ├── ledger.jsonl         # cost ledger, appended by a hook — never by an agent
        ├── issues.jsonl         # every issue every validated verdict raised, and every round, appended by a script
        ├── backlog.jsonl        # what this plan should also do, found after its spec was written
        ├── reported-issues.jsonl # defects the human reported, and what each verdict said became of them
        ├── handoff.md           # rolling context-reset handoff artifact
        ├── journal.md           # append-only log of decisions and events
        ├── sprints/
        │   └── 01/
        │       ├── backlog-items.json # approved backlog items the planner writes into spec.md before this sprint
        │       ├── known-issues.json # earlier issues nobody has shown fixed, handed to this sprint's contract
        │       ├── reported-issues.json # the human's open reports, handed to this sprint's build and its evaluator
        │       ├── contract.md      # generator proposes, evaluator accepts
        │       ├── build-notes.md   # generator's notes: what is complete / partial + self-check
        │       ├── split.json       # team build only: the split plan the generator proposed
        │       ├── reports/         # team build only: builder-<name>.md, one per builder
        │       ├── codex-review.md  # independent review of the diff, orchestrator-owned
        │       ├── test-changes.json # what the round did to the tests, orchestrator-owned
        │       ├── rules-to-check.json # the project rules this round's diff triggers
        │       ├── proposals/       # gaps in the spec an agent ran into: generator.json, evaluator.json, evaluator-<lens>.json
        │       ├── diagnosis/       # diagnose workflow only: one directory per recurring issue
        │       ├── lenses/          # parallel evaluation only: one verdict per lens
        │       │   ├── api.json, api.md, tests.json, …
        │       │   └── verify/      # one reproduction result per blocking issue
        │       ├── qa.md            # the round's verdict, human-readable
        │       ├── verdict.json     # the round's verdict, machine-readable
        │       └── screenshots/
        └── final/
            └── 01/                  # one directory per end-of-plan QA round
                ├── qa.md
                ├── verdict.json
                ├── build-notes.md   # generator's notes for this round's fixes
                ├── codex-review.md
                ├── test-changes.json
                ├── reported-issues.json
                ├── proposals/
                ├── lenses/
                └── screenshots/
```

"Split plan" is a different thing from a plan: it is how one round of a team build
is divided among builders (the `team-build` skill). `.harness/split.json` and
`<round dir>/split.json` keep that name.

`lenses/` exists only when `harness.parallelEvaluation` is `true`. In that mode each
lens evaluator writes its own pair of files there and
`scripts/merge_verdicts.py` — not an agent — produces the round's `verdict.json`
and `qa.md` from them. The `evaluation-lenses` skill defines the lens files.

`codex-review.md` is present only when the `codex` plugin is installed and
`harness.codexReview` is not `false`; `screenshots/` only in `browser` mode. Their
absence is normal and means what it says — nobody should infer a failure from it.

**Before 0.16.0, `build-notes.md` was the now-legacy `report.md`.** Claude Code refuses a
subagent's `Write` to any `.md` file whose name starts with `report`, `summary`,
`findings` or `analysis` — before permission rules and hooks run — so the
generator could not write its own notes under the old name. A run started before
0.16.0 can still have round directories holding the legacy `report.md`. Whoever
reads the generator's notes reads `build-notes.md`, and the legacy `report.md` only
when `build-notes.md` is absent; when both exist, the legacy file is ignored.
`scripts/returned_files.py notes-path <round dir>` applies that rule. The guard
protects both names alike.

Sprint and final-round directories are zero-padded two-digit, and both start again
at `01` in every plan. `final/` holds one
directory per round of a final assessment: `final/01`, `final/02`, … A run whose
spec grew from the backlog is assessed again after its new sprints; the directories
keep counting across assessments.

A run started before 0.19.0 with `harness.useSprints: false` has an empty
`sprints/`: one generator built the whole spec and `final/01` holds that build's
notes. That mode no longer exists; `/crystal-harness:build` says how such a run
is continued.

**Every plan ends with a passing `final/NN`, or it is not finished.** Sprint verdicts
grade increments against contracts the generator helped write. Only the final
assessment asks whether what the plan's `spec.md` described actually exists.

## Ownership

| Path | Written by | Read by |
| --- | --- | --- |
| `config.json` | `/crystal-harness:init`, the human | everyone |
| `plans.json`, and the existence of a `plans/<id>/` directory | `scripts/plans.py` (`new` and `migrate`, run by `/crystal-harness:plan`) | everyone; every script and the guard, to resolve the current plan |
| anything under a plan that is not current | nobody — a finished plan is a record | everyone |
| `spec.md` | planner — at planning, and again when it writes approved backlog items in | generator, evaluator |
| `backlog.jsonl` | `scripts/backlog.py` (`add` and `decide` run by `/crystal-harness:backlog` on the human's word; `collect` and `specified` run by the orchestrating command) | `/crystal-harness:backlog`, `/crystal-harness:status` (via `backlog.py list`) |
| `sprints/NN/backlog-items.json` | the orchestrating command (via `scripts/backlog.py pending`) | planner (read-only), `backlog.py specified` |
| `reported-issues.jsonl` | `scripts/reported_issues.py` (`add` and `withdraw` run by `/crystal-harness:issue` on the human's word; `record` run by the orchestrating command) | `/crystal-harness:issue`, `/crystal-harness:status` (via `reported_issues.py list`) |
| `*/reported-issues.json` (in a round directory) | the orchestrating command (via `scripts/reported_issues.py hand`) | generator and evaluator (both read-only), `validate_verdict.py` |
| `*/proposals/generator.json` | generator, and nobody else | `backlog.py collect` |
| `*/proposals/evaluator.json`, `*/proposals/evaluator-<lens>.json` | **evaluator only** — a lens writes the file named for it | `backlog.py collect` |
| `sprints/NN/contract.md` | generator (proposal), evaluator (review block) | both |
| `sprints/NN/build-notes.md`, `final/NN/build-notes.md` (and the legacy `report.md`, read only when `build-notes.md` is absent) | generator — or, in a team build, `scripts/team_build.py report`, joining the builders' own | evaluator |
| `*/split.json` (in a round directory) | generator, in the splitting phase only | `team_build.py`, the orchestrating command |
| `*/reports/builder-<name>.md` | the builder `builder-<name>`, and nobody else | `team_build.py report` |
| `captures/<agent id>.json` | the `SubagentStop` hook (`scripts/returned_files.py capture`); `returned_files.py place` moves it to `captures/placed/` | `returned_files.py place`, run by the orchestrating command — no agent |
| `.harness/split.json` | `scripts/team_build.py activate` / `deactivate`, run by the orchestrating command | the guard, the builders (read-only) |
| `*/codex-review.md` | the orchestrating command (via `scripts/codex_review.py`) | evaluator (read-only) |
| `*/test-changes.json` | the orchestrating command (via `scripts/test_changes.py`) | evaluator (read-only), `validate_verdict.py` |
| `*/rules-to-check.json` | the orchestrating command (via `scripts/rules.py match`) | evaluator (read-only), `validate_verdict.py` |
| `sprints/NN/known-issues.json` | the orchestrating command (via `scripts/rules.py carry`) | generator and evaluator (both read-only), `validate_contract.py` |
| `issues.jsonl`, `rules.json` | `scripts/rules.py` (`record`, and `add` after the human approves) | `/crystal-harness:rules`, `/crystal-harness:status` (via `rules.py issues`), `rules.py match` |
| `*/diagnosis/<issue id>/` | **`harness-investigator` only**, in the diagnose workflow | generator (read-only) |
| `*/qa.md`, `*/verdict.json`, `*/screenshots/` | **evaluator only** — or, in parallel evaluation, `scripts/merge_verdicts.py` run by the orchestrating command | generator (read-only) |
| `*/lenses/` | **evaluator only**, one lens or one reproduction per agent | `merge_verdicts.py`; generator never |
| `state.json`, `handoff.md`, `journal.md` | the orchestrating command — which runs `scripts/round.py` for the mechanical part: a round's verdict summary and `repeatedIssueFingerprints` in `state.json`, and the journal entries for a round's evidence and its verdict | everyone |
| `ledger.jsonl` | the `SubagentStop` hook, and `scripts/ledger.py append` for codex reviews (run by `round.py before-qa`) | `/crystal-harness:status`, via `scripts/ledger.py report` |

The generator writing its own verdict is the single failure that destroys the whole
design, so this table is enforced by a `PreToolUse` hook, not just by instruction:
the generator is blocked from verdict artifacts in both `sprints/NN/` and
`final/NN/` and from the orchestrator-owned files (`state.json`, `handoff.md`,
`journal.md`, `config.json`, `plans.json`, `spec.md`) and from `ledger.jsonl`; the evaluator is blocked from everything
except its round artifacts, the contract review block, and `.harness/artifacts/`.
No agent may write `captures/`, and none may write under a plan that is not the
current one. Paths in the table are relative to `<plan>`, except `config.json`,
`plans.json`, `rules.json`, `captures/`, `artifacts/` and the active `split.json`,
which sit directly in `.harness/`.

A file in a round directory can also be put there by the orchestrating command,
when a rule outside this plugin refused the agent's own `Write`: the agent hands
the file back between marker lines in its final response, a hook keeps that
response verbatim, and `returned_files.py place` writes the block byte for byte —
only a file that agent's role owns (generator: `build-notes.md`; `builder-<name>`:
`reports/builder-<name>.md`; evaluator: `qa.md`, `verdict.json`). The content is
still the agent's; nobody retypes it. `commands/build.md` has the procedure.

In a team build the generators are agent-team teammates named `builder-<name>`.
Each is held to the generator's rules and, on top of them, to the paths the active
split plan gives it: a builder that writes outside its `owns`, into another
builder's report, or into either `split.json` is denied, and so is any git command
of its that would act on the whole working tree. Hooks see a teammate under its
name rather than its agent type, so a second hook guarantees the name means what
the guard takes it to mean: only a `harness-generator` listed in the active plan
may be named `builder-<name>`, and a `harness-evaluator` may not be named at all.

`codex-review.md`, `test-changes.json`, `rules-to-check.json`,
`known-issues.json`, `backlog-items.json` and `reported-issues.json` are blocked
for **both** of them, and so are `backlog.jsonl` and `reported-issues.jsonl`. Under `proposals/` each may write its own file and not the
other's. The first two are
evidence about the generator's diff, commissioned before the evaluator exists. A
generator that can write one manufactures its own second opinion, or its own report
on the tests it deleted; an evaluator that can write one edits the evidence it is
about to cite.

## `state.json`

JSON Schema (draft 2020-12):

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "harness state",
  "type": "object",
  "required": ["schemaVersion", "phase", "currentSprint", "currentRound", "sprints", "finalRounds", "lastGoodCommit", "updatedAt"],
  "additionalProperties": false,
  "properties": {
    "schemaVersion": { "const": 3 },
    "plan": { "type": "string", "description": "the id of the plan this state belongs to — the name of its directory under .harness/plans/. Set by scripts/plans.py and never changed. Absent in a run started before 0.23.0 that has not been migrated." },
    "phase": {
      "enum": ["init", "planning", "contracting", "building", "qa", "revising", "final-building", "final-qa", "done", "blocked"]
    },
    "currentSprint": { "type": ["integer", "null"], "minimum": 1 },
    "currentRound": {
      "type": ["integer", "null"],
      "minimum": 1,
      "description": "the round the next agent works in. In a sprint: that sprint's revisions + 1. In the final assessment: the NN of the final/NN directory the next agent writes into. null before any round exists (init, planning — including the planner amending the spec from the backlog before a sprint — and contracting). Set it in the same edit as phase — the ledger hook stamps every entry with it."
    },
    "sprints": {
      "type": "array",
      "items": {
        "type": "object",
        "required": ["index", "status"],
        "additionalProperties": false,
        "properties": {
          "index": { "type": "integer", "minimum": 1 },
          "title": { "type": "string" },
          "status": { "enum": ["contracting", "contracted", "building", "qa", "revising", "passed", "failed", "abandoned"] },
          "revisions": { "type": "integer", "minimum": 0 },
          "contractRounds": { "type": "integer", "minimum": 0 },
          "verdicts": { "$ref": "#/$defs/verdictSummaries" },
          "commit": { "type": ["string", "null"] }
        }
      }
    },
    "finalRounds": { "$ref": "#/$defs/verdictSummaries" },
    "repeatedIssueFingerprints": {
      "type": "object",
      "description": "blocking-issue id -> number of consecutive verdicts it has appeared in",
      "additionalProperties": { "type": "integer", "minimum": 1 }
    },
    "ledger": {
      "type": "array",
      "description": "DEPRECATED, schemaVersion 2 only. A run started before 0.10.0 kept its ledger here. Never append to it and never delete it: scripts/ledger.py report still reads it, as calls and wall time only."
    },
    "lastGoodCommit": { "type": ["string", "null"] },
    "baseCommit": { "type": ["string", "null"], "description": "the commit the plan started from, set once when the plan is created (scripts/plans.py new; /crystal-harness:init in a run started before 0.23.0) and never changed. A defect whose cause is unchanged since this commit predates the plan — in a later plan, that includes everything the earlier plans built. null in a repository that had no commit then." },
    "blockedReason": { "type": ["string", "null"] },
    "updatedAt": { "type": "string", "format": "date-time" }
  },
  "$defs": {
    "verdictSummaries": {
      "type": "array",
      "description": "one entry per QA round, oldest first. Used by sprints[].verdicts and by finalRounds — the six scores across rounds are the trend a human reads to decide whether another round is worth its cost. This array is the ONLY per-round history: each round overwrites its directory's verdict.json and qa.md, so anything not copied here is gone after the next round.",
      "items": {
        "type": "object",
        "required": ["round", "overall"],
        "additionalProperties": false,
        "properties": {
          "round": { "type": "integer", "minimum": 0 },
          "overall": { "enum": ["pass", "fail", null], "description": "null while the round is still building or in QA" },
          "verificationMode": { "enum": ["browser", "headless", "degraded", null], "description": "copied from that round's environment.verificationMode. Without it a score trend silently mixes modes, and the two-consecutive-degraded stopping rule has nothing to read." },
          "scores": { "type": ["object", "null"], "description": "the six dimension scores from that round's verdict.json" },
          "blockingCount": { "type": ["integer", "null"], "minimum": 0 },
          "assessment": { "type": "integer", "minimum": 1, "description": "finalRounds only: which final assessment the round belongs to. 1 for the rounds that follow the first sprint loop, one more each time the run returns from a sprint loop that built backlog items. Absent means 1. A round that reopens a passed assessment for a defect the human reported keeps that assessment's number. maxFinalQaRounds counts the rounds of one assessment since it began or last passed." },
          "commit": { "type": ["string", "null"] }
        }
      }
    }
  }
}
```

`plans.py new` writes a plan's first `state.json` — `phase: "planning"`, no sprints,
`baseCommit` and `lastGoodCommit` at `HEAD`. `init` is the phase of a run started
before 0.23.0 that was initialized and never planned; nothing writes it now.

`phase: "done"` means the plan's final assessment passed. It is what allows the
next plan to start.

`phase: "blocked"` means the loop stopped and is waiting for a human. Only a human
decision moves it — `/crystal-harness:build` asks before clearing it.

A `state.json` with `schemaVersion: 2` belongs to a run started before 0.10.0. Keep
its `ledger` array where it is, set `schemaVersion` to 3 and add `currentRound` at
the next phase transition, and carry on.

## `ledger.jsonl` — recorded by code, not by you

The most important recurring judgement in this harness is *is this component still
worth its cost*, and that question cannot be answered from prose. The ledger is what
makes "the evaluator found nothing in the last four sprints and cost 38% of the
run" a fact instead of an impression.

Nobody appends agent entries by hand. A `SubagentStop` hook runs
`scripts/ledger.py hook` every time an agent finishes — a subagent, a workflow
agent or an agent-team teammate — sums the token usage of **every API request in
that agent's transcript**, and appends one JSON line:

```json
{"ts": "2026-11-20T04:59:57Z", "agent": "harness-generator",
 "agentType": "crystal-harness:harness-generator", "agentId": "a0eca8157df0ecc2a",
 "kind": "subagent", "phase": "building", "sprint": 2, "round": 1,
 "durationMs": 3650, "requests": 2,
 "tokens": {"input": 4, "output": 763, "cacheWrite": 13355, "cacheRead": 28874},
 "models": ["claude-opus-5-5"], "source": "transcript"}
```

Three rules follow from how it is produced:

- **Do not copy `subagent_tokens` from an Agent tool result anywhere.** It is the
  size of the agent's *final* request, not its run — a three-request agent that
  processed 64,685 tokens reports 21,689. The ledger is the only token figure to
  quote in the journal or to a human.
- **Do not sum `ledger.jsonl` yourself.** An agent that stops more than once writes
  a cumulative snapshot each time, so the last line per `agentId` supersedes the
  earlier ones. Run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ledger.py" report`
  (add `--json` for a machine-readable form) and print what it prints.
- **`phase`, `sprint` and `round` are read from `state.json` at the moment the agent
  stops.** So update `phase`, `currentSprint` and `currentRound` *before* spawning
  an agent, never after it returns — an entry stamped with the previous phase is
  attributed to the wrong round for good.

`agent` is the harness role when the agent's type names one, and `other` for
anything else that ran during the run (a workflow agent with no agent type, a
teammate, an Explore call) — those cost tokens too, and a ledger that dropped them
would understate the run.

A codex review is not an agent and fires no hook. `round.py before-qa`, which
runs the review, records it with the wall time it measured, through

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ledger.py" append --agent codex-review --duration-ms <ms>
```

`append` takes the phase, sprint and round from `state.json` and refuses any agent
role, because those are the hook's to record.

`ledger.py report` also says where the run's elapsed time went. Its "By step"
table has one row per phase and agent — a generator drafting contracts, an
evaluator reviewing them, the build, the QA — slowest first, which is the table
to read when a sprint takes too long. Its "Wall clock" line splits the elapsed
time into time inside agents (agents that ran side by side counted once) and
time between them: the orchestrating session's own turns and the scripts it
runs. A gap of more than thirty minutes is a pause — a block, a session that
ended — and is left out.

If an entry has `"tokens": null`, the transcript could not be read; `report` counts
such calls and says so. That is a finding to pass on to the human, not a number to
estimate around. The orchestrating session's own usage is not in the ledger.

## `verdict.json`

Owned by the evaluator. Schema, thresholds and the six dimensions are defined in the
`qa-rubric` skill.

## `issues.jsonl` — what outlives a verdict

A round's `verdict.json` and `qa.md` are overwritten by the next round of the same
sprint, so the verdict is not where an issue's history lives. After every validated
verdict `scripts/rules.py record` appends to `<plan>/issues.jsonl`:

- one line per issue, blocking or not — its id, the phase, sprint, round and commit
  it was raised in, its summary, repro, observed and expected behaviour, and its
  cause;
- one line for the round itself (`"kind": "round"`), with the verdict's `overall`
  and its issue counts. A round that raised nothing leaves only this line, and it
  is what shows that the round cleared the issues of the one before it;
- in a sprint, one line (`"kind": "closure"`) for each known issue the sprint's
  contract took whose named criteria all pass in this verdict.

**An issue id identifies a defect within one scope: the rounds of one sprint, or the
rounds of one final assessment.** An evaluator reuses an id only for a defect that
survived from the round before it, and it never reads another sprint's verdict, so
the same id in two sprints is two issues. Outside its own verdict an issue is named
with its scope — `sprint-02/B-1`, `final/B-api-1` — and every reader of the log keys
on both. A second assessment, after backlog items were built, is a scope of its
own: its issues are `final-2/B-1`. `rules.py record` works out which assessment a
final round belongs to from the order of the log — a final round recorded after a
sprint starts a new one — and stamps it on the lines it writes.

`rules.py issues` derives what became of each issue; nothing stores a status, so
none can go stale:

| Status | Meaning |
| --- | --- |
| `open` | The issue is in the latest recorded round of its scope. |
| `resolved` | It was blocking, and a later round of its scope does not have it. A re-check round re-verifies every earlier blocking issue by its repro, so its absence there is a finding. The round and commit are given. Or: a later sprint took it, and the criteria that sprint named for it pass in that sprint's latest verdict. |
| `unconfirmed` | It was non-blocking, and a later round does not have it. Nobody is asked to re-check a non-blocking issue, so its absence is not a fix. |

A sprint's scope closes when the sprint does: a non-blocking issue in a sprint's
last verdict stays `open` until something re-examines it, and the final assessment
neither closes nor reopens a sprint's issues — it raises its own.

What re-examines it is the next sprint's contract. Before each sprint is
contracted, `rules.py carry` writes every issue that is not `resolved` and was not
raised by that sprint to `sprints/NN/known-issues.json`. The contract must say of
each whether the sprint takes it, naming the criteria that cover it, or leaves it;
`validate_contract.py --known-issues` enforces that, and the `sprint-contract`
skill has the format. An issue that is left is handed to the sprint after. One
that is still left when the last sprint ends stays in the list `rules.py issues`
prints: the record of what the run knew about and did not fix.

Lines written before 0.17.0 have no round line beside them. They are still read —
rounds are taken from the issues they raised — but a round that raised nothing left
no trace then, and `rules.py issues` says so when it meets one.

## `backlog.jsonl` — what the spec does not say yet

`spec.md` is written before any code exists. Two kinds of thing turn up afterwards
that it does not cover, and neither is a defect: a requirement the human thinks of
while the run is under way or after it is done, and a gap an agent runs into — the
spec is silent on something the work had to decide, or contradicts itself.
`<plan>/backlog.jsonl` holds both, kept by `scripts/backlog.py`:

- one line per item (`"kind": "item"`) — its id (`BL-n`), who raised it, its text,
  and for an agent's proposal the evidence (`why`), what the agent did meanwhile
  (`assumption`), and whether the build already does what the text says (`built`);
- one line per human decision (`"kind": "decision"`): `approved` with a `mode` —
  `build` or `record` — `held`, or `rejected`;
- one line (`"kind": "specified"`) each time the planner wrote items into the spec,
  naming which of them were only `recorded`.

`backlog.py list` derives where each item stands; as with issues, nothing stores a
status:

| Status | Meaning |
| --- | --- |
| `proposed` | An agent raised it and no human has decided. Nothing happens to it. |
| `held` | A human approved it and said not yet. It is handed to nobody until they approve it again. |
| `approved` | A human asked for it, or approved an agent's proposal. It is not in `spec.md` yet. Its `mode` is `build` (the product has to change) or `record` (the build already does it; the spec is brought up to date and nothing is built). |
| `specified` | The planner wrote it into `spec.md`, which names it by id. The sprint loop and the final assessment own it from here. |
| `rejected` | A human said no, or withdrew an item of their own. |

How an item gets in, by who raised it:

- **The human** runs `/crystal-harness:backlog <text>` at any time. The item is
  approved by being asked for.
- **An agent** writes `<round dir>/proposals/generator.json`,
  `proposals/evaluator.json`, or as a lens `proposals/evaluator-<lens>.json`, and
  carries on with the contract it has. The orchestrating command collects the file
  after a contract is accepted and after each validated verdict. **A proposal
  reaches the spec only if a human approves it** in `/crystal-harness:backlog`: an
  agent that could add to its own spec would be setting its own target.

**Approving an item and writing it into the spec are two steps, at two times.**
The human approves whenever they like. The spec is amended only at a sprint
boundary of a run still in its sprint loop, or when `/crystal-harness:build` is
run on a run that is `done`. A final assessment that passes ends the run; it
never takes the backlog up and goes back to sprints on its own, because a final
round is where most proposals are made and each assessment would otherwise
commission the next.

How an approved item reaches the product: `backlog.py pending` writes the approved
items — never a held one — to `sprints/NN/backlog-items.json`, each with its
`mode`, and `needsSprint`: whether any of them is to be built. The planner amends
`spec.md` from it. A `build` item becomes feature-ordering entries that name its
id; a `record` item is written into the sections it belongs in and under
`## Amendments`, and gets no feature-ordering entry, so no sprint is cut for it
and no assessment is run because of it. `backlog.py specified` checks that every
id is in the spec, and that no `record` id is under "Feature ordering", before
recording them. The next sprints are then cut from the feature ordering as
always, and the final assessment grades the spec as it now stands — as a
re-check against the last final round that passed, when there is one, rather
than from scratch. The spec stays the one statement of what the product is — a
requirement that lived only in a contract would never be assessed.

The sprint under way is never changed: a contract cannot move once it is accepted.
An item approved mid-sprint waits for the next boundary.

## `reported-issues.jsonl` — defects the human found

Evaluators are not the only ones who find defects. A person using the product
reports one with `/crystal-harness:issue <what is wrong>`, and
`<plan>/reported-issues.jsonl`, kept by `scripts/reported_issues.py`, holds it
in their words as `human/H-n`. It is a separate file from `issues.jsonl`, and
append-only, because it is written from outside the loop while a build may be
running.

A report is not a backlog item. The backlog is for what the spec does not say; a
defect is the product falling short of what it does say. So `spec.md` does not
change, and nothing is planned or contracted. **The report rides along with the
next build**: `reported_issues.py hand` writes the open reports to
`<round dir>/reported-issues.json` before a sprint's first build and at the start
of every final round, the generator is told to fix them, and the evaluator of that
round must answer for each in `environment.reportedIssues`:

| Result | Meaning | What it does to the report |
| --- | --- | --- |
| `fixed` | The evaluator exercised the behaviour and it is right. | `resolved` |
| `present` | It is still wrong. It is one of the round's blocking issues, and the round fails. | stays `open`, handed over again |
| `returned` | Not a defect a generator can fix: the behaviour is what the spec says, the report cannot be told apart from correct behaviour, or it cannot be exercised in this verification mode. | `returned` to the human, not handed over again |

`validate_verdict.py --reported` rejects a verdict that leaves a handed report
out, and a pass while one is `present`. `reported_issues.py record` appends the
results; `reported_issues.py list` derives each report's status — `open`,
`returned`, `resolved`, or `withdrawn` (the human took it back). A returned report
is not handed over again; the human reporting it again makes a new one, which is. **A report is
resolved by an evaluator's observation, never by the generator's claim, and there
is no command that marks one fixed.**

After a run is `done`, a report reopens the assessment that passed rather than
starting a sprint: one generator fixes the reported issues, and one final round
re-checks the product against the verdict that passed. A report made in the
middle of a sprint waits for the next hand-over; the sprint under way keeps the
list it was given.

## `handoff.md` — the load-bearing artifact

`handoff.md` must be sufficient for a **completely fresh agent with zero prior
context** to resume the run. Write it at every phase boundary, before any context
reset, without exception. Overwrite it in place; the history lives in `journal.md`.

A handoff whose `Phase` or `Sprint` does not match `state.json` is a **hard error**:
stop and tell the human. A stale handoff is worse than no handoff, because it reads
as authoritative.

Fixed template — use these headings verbatim:

```markdown
# Handoff

Written at: <ISO-8601 timestamp>
Phase: <phase from state.json>  Sprint: <index or ->  Round: <n or ->
Last good commit: <sha or ->

## Current goal
<One paragraph. What the run as a whole is trying to produce, and what this
sprint or round is trying to produce. No history.>

## Done
<Bullets. Completed and verified work only. Each bullet names the commit or the
artifact that proves it. Work that is merely written but unverified does NOT
belong here.>

## In progress — exactly where it stopped
<The single unit of work that was open, the file and function it was in, what
had been changed, and what the next edit was going to be. If nothing was open,
write "Nothing in progress.">

## Known broken
<Bullets. Every thing currently not working, including things deliberately left
broken. Each with a reproduction. If nothing, write "Nothing known broken.">

## Decisions already made — do not relitigate
<Bullets: decision, and the one-line reason. These were settled. A fresh agent
re-opening them wastes the run. Include rejected alternatives.>

## Approaches already tried and rejected
<Per blocking issue id: what was attempted and why it did not clear the issue.
This is what stops the third revision from repeating the first.>

## Files that matter
<Path — why it matters. Only files the next agent must read.>

## Next action
<Exactly one imperative sentence. Not a list. If the next action is "ask the
human", say what the question is.>
```

Rules that make the template work:

- **"Done" means verified.** Written-but-untested code goes in "In progress". This
  is the line that stops a resumed agent from believing the run is further along
  than it is.
- **"Next action" is one action.** A list invites the fresh agent to pick the easy
  item.
- **"Decisions already made" is not optional.** Its absence is why resumed agents
  rebuild working things a different way.
- **"Approaches already tried" is what makes revision 3 different from revision 1.**

## `journal.md`

Append-only. Never rewrite prior entries. One entry per event a human would want to
reconstruct later: phase transitions, contract accept/reject with the reason,
verdicts with scores, revisions, escalations, human decisions, and configuration
changes. Include the round's tokens and duration, taken from `ledger.py report`.
`round.py before-qa` and `round.py after-qa` write the entries for a round's
evidence and for its verdict — scores, blocking issues, ledger figures — so
those are not written a second time by hand.

```markdown
## 2026-08-09T12:34:56Z — sprint 01 — verdict: fail (weighted 2.8)
2 blocking issues. Top: "Rectangle fill tool only places tiles at the drag start
and end points instead of filling the region" (cause: fillRectangle not called on
mouseUp, LevelEditor.tsx:414). Revision 1 of 5 starting.
Evaluator: 1.84M tokens (1.71M cache read), 6m12s.
```

Escalations must be logged with the reason before control returns to the human.

## Reading order for a fresh agent

0. `.harness/plans.json` — which plan is current; `<plan>` is its directory.
1. `<plan>/state.json` — where am I.
2. `<plan>/handoff.md` — what do I do next. Cross-check phase/sprint against
   `state.json`; mismatch is a hard error.
3. `.harness/config.json` — how do I run this project.
4. `<plan>/spec.md` — what this plan builds. In a plan after the first, its
   "Builds on" section names the earlier plans' specs: read them for what already
   exists, never as work to do.
5. The current `contract.md`, then `qa.md` / `verdict.json` if revising.

Do not read `journal.md` to reconstruct state. It is for humans; `state.json` and
`handoff.md` are the machine truth.
