---
description: Run the evaluator standalone against the current state of the app — a sprint's contract, or the current plan's whole spec — and write a verdict.
argument-hint: "[sprint-number | final]"
allowed-tools: Read, Write, Bash, Glob, Grep, Skill, Agent
---

Run a standalone evaluation. This does not advance the build loop; it produces a
verdict for the current state of the working tree.

`<plan>` below is the current plan's directory — what
`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/plans.py" current` prints. Resolve it
first and give the evaluator the resolved path; if it exits 3 there is no plan to
evaluate — point at `/crystal-harness:plan <idea>` and stop. In a plan after the
first, also give the evaluator the earlier plans' `spec.md` paths as read-only
context, as `/crystal-harness:build` does.

Target, from `$1`:

- a number → sprint QA for that sprint, graded against its `contract.md`
- `final` → a **final assessment**, graded against `spec.md` as a whole, written to
  the next round directory under `<plan>/final/`
- omitted → `state.json`'s `currentSprint`, else the highest-numbered directory
  under `<plan>/sprints/`

## Procedure

1. Read `.harness/config.json`, `<plan>/spec.md`, and — for sprint QA — the
   sprint's `contract.md`.
   - No contract for that sprint? Say so and grade against the spec instead, deriving
     `SPEC-n` criteria. State clearly that criteria were derived, not agreed.
2. Write `<plan>/handoff.md` before spawning. Even a standalone QA is a phase
   boundary; the handoff is what makes an interrupted run resumable. Leave
   `phase` and `currentRound` in `state.json` alone (see below) — the ledger hook
   stamps this evaluator's cost with whatever they hold, which files a standalone
   QA under the round the run is already in.
3. Spawn a **fresh `harness-evaluator`** with the file paths and the target
   directory. Give it no summary of what the code does. It reads
   `harness.browserVerification` itself and picks its verification mode from it —
   with `"final"`, headless for a sprint and the browser for `final` —
   do not tell it which mode to use, and do not override the config for one run
   without saying so in the journal.
4. If the evaluator handed `qa.md` or `verdict.json` back in its final response
   instead of writing it, place it first, exactly as `/crystal-harness:build`'s "A
   file an agent handed back" says — never by copying it out yourself.
   Read the returned `verdict.json`, validate it with `validate_verdict.py` —
   never by eye, and with `--reported <target dir>/reported-issues.json` when the
   build loop left that file there (this command hands over no reports itself and
   records no results for them) — append a journal entry, append the round to `state.json`
   (`sprints[].verdicts` or `finalRounds`) **including its
   `environment.verificationMode`**, and for a final round the `assessment` of
   the last entry already in `finalRounds` (1 if there is none). The evaluator's cost is already in
   `ledger.jsonl` — the `SubagentStop` hook recorded it — so do not append one, and
   do not quote `subagent_tokens` from the Agent result.
   The summary is the only per-round history: the next round overwrites this
   round's `verdict.json` in place.

This command always uses a single evaluator, whatever `harness.parallelEvaluation`
says — the lens workflow belongs to the build loop, which knows the round's commit
and what the previous round graded.

This command does not commission a codex review; that belongs to the build loop,
which knows which diff the round produced. If a `codex-review.md` is already in the
target directory the evaluator will read it as usual.

Do not change `phase` and do not mark anything `passed` here — a standalone QA is
evidence, not a loop transition. If it passes and the human wants that recorded, they
run `/crystal-harness:build`, which owns run state.

If the app cannot be started, report that as the verdict with the literal command and
output. Do not debug the application.

## Report

The verification mode first. Then the overall verdict; the six scores against the
thresholds that applied, with the previous round's for comparison and waived
dimensions named as waived; the pass / fail / not_verified counts, with browser-only
gaps counted separately; whether the API, persistence and test suite were verified;
and every blocking issue with its reproduction steps, cause, and screenshot path.

If the evaluator ran `degraded`, say so before anything else — browser verification
was asked for and not delivered, and nothing else in the report means what it
usually means.
