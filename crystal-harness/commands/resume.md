---
description: Reconstruct the current plan's harness run from its state.json and handoff.md after a crash, /clear, or a new session, and continue.
allowed-tools: Read, Write, Bash, Glob, Grep, Skill, Agent
---

Resume this harness run. Assume you know nothing about it. Anything you think you
remember about this project is not evidence — the files are.

Read the `crystal-harness:harness-protocol` skill, then reconstruct in this order.

## 1. Reconstruct

0. Which plan: `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/plans.py" current` prints
   the current plan's directory — `<plan>` below. Exit 3 means the project has no
   plan yet: there is nothing to resume; point at `/crystal-harness:plan <idea>`
   and stop. Only the current plan is ever resumed; a finished one is a record.
1. `<plan>/state.json` — phase, current sprint, sprint statuses, failure counters,
   `lastGoodCommit`.
2. `<plan>/handoff.md` — the goal, what is done, what was in progress, known
   broken, settled decisions, next action.
3. `.harness/config.json` — how to run the project.
4. `<plan>/spec.md` — what this plan builds; in a plan after the first, the
   earlier plans' specs under its "Builds on" say what already exists.
5. The current sprint's `contract.md`, and `qa.md` / `verdict.json` if the phase is
   `revising`. If the phase is `planning` and `sprints` is not empty, the planner
   was writing backlog items into the spec before sprint `currentSprint`: the
   sprint's `backlog-items.json` instead. If the phase is `final-qa` or `final-building`, the current
   `<plan>/final/NN/` round instead — there is no contract for a final assessment.

Do not read `journal.md` to reconstruct state. It is a human log and it contains
superseded decisions.

## 2. Consistency checks — a mismatch is a hard error

Stop and ask the human if any of these fail. Do not guess your way past one; a
resumed agent that guesses wrong rebuilds working code a different way.

- `handoff.md` is missing → hard error. The previous session did not reach a phase
  boundary cleanly. Report `state.json`'s phase, `git log -5`, and `git status`, and
  ask whether to roll back to `lastGoodCommit` or to treat the working tree as-is.
- `handoff.md`'s `Phase:` or `Sprint:` disagrees with `state.json` → **stale
  handoff**, hard error. Show both. A stale handoff reads as authoritative and is
  the worst input a fresh agent can get.
- `handoff.md`'s `Last good commit` is not an ancestor of `HEAD`, or does not exist
  → report it with `git log --oneline -10` and ask.
- `git status` shows uncommitted changes while the phase is `qa` or `passed` → say
  so; something was edited outside the loop.
- A `.json` file directly in `.harness/captures/` (not under `placed/`) → an agent
  handed back a file it could not write, and the session ended before it was
  placed. Name the agent and its type from the file and ask. On continue, place it
  first, exactly as `/crystal-harness:build`'s "A file an agent handed back" says —
  never by copying it out yourself.
- `phase: "blocked"` → print `blockedReason` and the last verdict's blocking issues,
  and stop. A block is cleared by a human decision, not by resuming — tell them the
  decision is made by re-invoking `/crystal-harness:build`, which asks
  whether to clear it before doing anything else.

## 3. Confirm before continuing

Print a reconstruction summary and stop for confirmation:

- phase, current sprint or final round, and the sprint table with statuses
- whether a final assessment has passed yet — if not, say that the run is unfinished
  regardless of how many sprints passed
- the handoff's "Current goal", "In progress", "Known broken", "Approaches already
  tried and rejected", and "Next action"
- revision count against `maxRevisionsPerSprint`, and any issue id at ≥ 2 recurrences
- the six scores per round across this sprint or final sequence, each round's
  `verificationMode` from its `state.json` summary (not from `verdict.json`, which
  holds only the latest round), and the ledger totals so far as
  `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ledger.py" report` prints them. If
  what `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/round.py" settings` prints for that
  kind of round (`browser.sprint`, `browser.final`) disagrees with the last
  round's mode, say so — the config was changed mid-run and the rounds are not
  comparable. A headless sprint under `browserVerification: "final"` is not a
  disagreement.
- `lastGoodCommit` and whether the working tree is clean
- the first line of `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/backlog.py" list`, and
  whether any item is waiting for the human's approval
- the first line of `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/reported_issues.py" list`,
  and whether any report was returned to the human

Ask: continue from "Next action", or roll back to `lastGoodCommit` first?

## 4. Continue

On confirmation, re-enter the loop at the reconstructed phase by following
`/crystal-harness:build` from that point. Every subagent you spawn is fresh
and gets file paths — never a narrative reconstruction of what you just read.

Append a journal entry recording the resume, the phase resumed at, and the commit
the tree was at.
