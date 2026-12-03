---
description: Start a plan — one unit of development — from a product or feature idea. Runs the planner, produces that plan's spec.md, then waits for your approval. Works on a new project and again after each plan is done.
argument-hint: "<one-line product or feature idea>"
allowed-tools: Read, Write, Bash, Glob, Grep, Skill, Agent(harness-planner)
---

Start a plan and produce its specification.

Idea: `$ARGUMENTS`

Read the `crystal-harness:harness-protocol` skill — its "Plans" section defines
what a plan is and what `<plan>` means. Require `.harness/config.json` to exist —
if it does not, stop and tell the human to run `/crystal-harness:init` first. Do
not initialize on their behalf; init needs their confirmation of the detected
commands.

If `$ARGUMENTS` is empty, ask for the idea and stop.

## 1. Find out what starting a plan means here

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/plans.py" check
```

It prints one word, then a sentence. Act on the word:

| Word | Where the project stands | What this command does |
| --- | --- | --- |
| `first` | initialized, no plan yet | step 2, then the planner |
| `next` | the current plan is `done` | step 2 — "Before a later plan" first — then the planner |
| `migrate` | a run started before 0.23.0, and `done` | "A run from before plans" below, then as `next` |
| `replan` | the current plan has a spec or is being planned, and nothing is built | skip step 2: plan it again in place, in the directory it has |
| `busy` | the current plan's sprints or final assessment have begun and it is not `done` | stop |

**`busy` is a stop, not something to work around.** A plan that is partly built is
never re-planned, and a second plan is never started beside it: the first would be
left without the final assessment that says it exists. Tell the human the sentence
`check` printed, and what is open to them instead:

- something this plan's spec does not cover →
  `/crystal-harness:backlog <what the product should also do>`; it is written into
  the spec before the next sprint;
- the idea is a separate feature → finish this plan with `/crystal-harness:build`
  and run `/crystal-harness:plan` again once it is `done`;
- a wholesale change of direction → their own edit to `<plan>/spec.md`.

### Before a later plan

The current plan is done and about to become a record. Show the human what it
leaves open, so nothing is dropped by starting over:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/backlog.py" list
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/reported_issues.py" list
```

If the backlog has items waiting for approval, held, or approved and not yet in
the spec, or a reported issue is open, print those lines and say plainly: **they
stay with the plan they were raised in and no build of the new plan will pick them
up.** Then ask which they want — build them in the plan that is done first
(`/crystal-harness:build`), carry them into the new idea in their own words, or
leave them — and **wait for the answer**. With nothing open, do not ask; go on.

### A run from before plans

`check` said `migrate`: the run lives directly in `.harness/`. Tell the human it
will be moved to `.harness/plans/01-<slug>/` — its files unchanged, so the new plan
gets a directory of its own — and name the slug you intend, a short kebab-case
name for what that run built, taken from its `spec.md` title. Then:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/plans.py" migrate --slug <slug>
git add -A .harness && git commit -m "harness: move the first run into plans/01-<slug>"
```

Commit the move on its own, before anything of the new plan exists, so the history
shows a rename and nothing else. If `migrate` refuses, pass its message on and stop.

## 2. Create the plan

Write the idea, character for character, to `.harness/artifacts/plan-idea.txt`
with the Write tool — never put the human's text on a command line, where a quote
or `$(…)` in it would be read by the shell. Choose a slug: one to four lowercase
words joined by hyphens that a person listing `.harness/plans/` would recognise
the feature by (`csv-export`, `team-invitations`). Then:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/plans.py" new --slug <slug> --idea-file .harness/artifacts/plan-idea.txt
```

It creates `.harness/plans/NN-<slug>/` with a `state.json` in `phase: "planning"`
whose `baseCommit` is `HEAD`, makes that plan current, and prints the directory.
That printed path is `<plan>` from here on. If it refuses, pass its message on and
stop; do not create the directory or edit `plans.json` yourself.

For `replan`, `<plan>` is what `plans.py current` prints, and `state.json` there
gets `phase: "planning"`.

## 3. Run the planner

Spawn the **`harness-planner`** subagent with:

- the idea verbatim;
- the path to `.harness/config.json` and the target directory;
- `<plan>`, resolved, and the instruction to write `<plan>/spec.md`;
- **for a plan after the first:** the paths of every earlier plan's `spec.md`, in
  order (`plans.py list --json` gives each plan's `directory`), with the statement
  that the product they describe is built and that this plan's spec says only what
  this plan adds or changes.

Give it nothing else — the planner's whole value is that it reasons from the idea
and the domain, not from your framing of it.

When it returns, read `<plan>/spec.md` yourself. Check for the failure modes the
planner is prone to:

- implementation detail leaking in (file names, component trees, library choices,
  route shapes) — if present, say so in your summary; it will cascade.
- a "Feature ordering" item that is not traceable to a described surface and
  behaviour.
- an invented AI feature in "Where AI adds real value" that the product does not
  need.
- **in a later plan:** a feature-ordering item that restates something an earlier
  plan's spec already describes — a sprint would be cut to build what exists — and
  a missing "Builds on" section.

Then:

1. Append a journal entry to `<plan>/journal.md`.
2. Write `<plan>/handoff.md` with `phase: planning` complete and "Next action" =
   run `/crystal-harness:build`.
3. Set `<plan>/state.json` `phase: "contracting"`, `currentSprint: 1`.
4. Commit `.harness/`: the plan exists from this commit on.

## Then stop

Show the human:

- the plan's id and directory, and — in a later plan — which plans it builds on
- the one-liner and the surfaces list
- the full prioritized feature ordering
- the non-goals
- every open question with the assumption the planner made
- anything you flagged in step 3

Then **wait**. Do not start building. `/crystal-harness:build` is a separate,
deliberate step, because the spec is the one artifact where a wrong assumption is
cheap to fix now and expensive to fix after four sprints are built on it.
