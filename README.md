# claude-harness

English | [日本語](README.ja.md)

A Claude Code plugin marketplace hosting one plugin, **[crystal-harness](crystal-harness/)**:
a multi-agent harness for long-running application development. It turns a one-line
product idea into a built, independently graded application — a planner writes the
spec, a generator builds it, and a separate evaluator exercises the running app and
decides whether it passed.

```
/plugin marketplace add YukiTominaga/claude-harness
/plugin install crystal-harness@crystal-harness

/crystal-harness:init
/crystal-harness:plan a pomodoro timer with session history
/crystal-harness:build
```

From `/crystal-harness:plan` to the end of `/crystal-harness:build` is one **plan**,
the unit of development. After a plan is done, the next feature is started by
running `/crystal-harness:plan <idea>` again in the same repository. Each plan has
its own `.harness/plans/NN-<slug>/`, which holds that plan's spec, sprints, final
assessment, backlog, issue logs and cost.

`/crystal-harness:loop` starts plans from GitHub issues instead: each issue you
label `harness:approved` is built as a plan in its own git worktree, by its own
headless Claude Code session, and comes back as a draft pull request. Up to five
are built at once, in the order GitHub's issue dependencies give: an issue
blocked by another waits until that one's pull request is merged. The label is
the approval the spec otherwise waits for, a blocked plan stops its own issue and
what depends on it, and the repetition is Claude Code's own `/loop`.

Full documentation — install options, configuration, the rubric, verification
modes, resuming, and what to strip as models improve — is in
[`crystal-harness/README.md`](crystal-harness/README.md). This page is the map.

## How it works

Who does what, who reads whose output, and who decides. The detail behind each
diagram — the loop step by step, the rubric, the ownership hook — is in
[`crystal-harness/README.md`](crystal-harness/README.md).

### The cast

```mermaid
flowchart TB
    human(["👤 Human"])

    subgraph session["Your Claude Code session (model: whatever the session runs)"]
        orch["<b>Orchestrator</b><br/>the /crystal-harness:* commands<br/>moves phases, spawns agents,<br/>owns state.json · handoff.md · journal.md"]
    end

    subgraph agents["Subagents — each spawned fresh, one at a time, no shared context"]
        planner["<b>harness-planner</b><br/>claude-opus-5-5 · effort high"]
        gen["<b>harness-generator</b><br/>claude-opus-5-5 · effort xhigh"]
        evalr["<b>harness-evaluator</b><br/>claude-opus-5-5 · effort high"]
    end

    subgraph det["Deterministic code — no model, no judgement"]
        vc["validate_contract.py"]
        vv["validate_verdict.py"]
        mv["merge_verdicts.py"]
        tc["test_changes.py"]
        tb["team_build.py<br/>(also a PreToolUse hook)"]
        rl["rules.py"]
        bl["backlog.py"]
        ri["reported_issues.py"]
        led["ledger.py<br/>(SubagentStop hook)"]
        guard["guard_harness_artifacts.py<br/>(PreToolUse hook)"]
        inject["inject_harness_context.py<br/>(SessionStart hook)"]
    end

    subgraph ext["External plugins / servers"]
        pw["Playwright MCP<br/>@playwright/mcp — bundled in .mcp.json"]
        codex["codex plugin<br/>openai/codex-plugin-cc — optional<br/>non-Claude model, via codex_review.py"]
    end

    human -- "approves config, spec,<br/>backlog items; reports defects;<br/>clears blocks" --> orch
    orch -- spawns --> planner & gen & evalr
    orch -- runs --> vc & vv & mv & tc & tb & rl & bl & ri
    orch -- "runs codex_review.py" --> codex
    evalr -- "drives the UI<br/>(browserVerification: true)" --> pw
    guard -. "blocks writes outside<br/>each agent's lane" .-> gen & evalr
    led -. "sums each agent's transcript<br/>into ledger.jsonl" .-> planner & gen & evalr
```

| Role | Runs on | Tools | Writes | Never |
| --- | --- | --- | --- | --- |
| **Orchestrator** | The main session (not pinned) | `Agent`, `Read`, `Write`, `Bash`, … | `state.json`, `handoff.md`, `journal.md`, git commits of artifacts | writes app code, grades, reads or relays `codex-review.md` |
| **harness-planner** | `claude-opus-5-5`, `high` | Read, Grep, Glob, Write, WebSearch, WebFetch | `spec.md` — at planning, and again when approved backlog items are written into it — and nothing else | scaffolds, installs, writes code |
| **harness-generator** | `claude-opus-5-5`, `xhigh` | + Edit, Bash, Skill, TodoWrite | `contract.md` (draft / revision), application code + commits, `build-notes.md`, `proposals/generator.json` (gaps in the spec) | writes `qa.md`, `verdict.json`, `screenshots/`, `codex-review.md`, the backlog, the reported issues; edits criteria after building |
| **harness-evaluator** | `claude-opus-5-5`, `high` | Read, Grep, Glob, Write, Bash, Skill, Playwright MCP — **no Edit** | contract review block, `qa.md`, `verdict.json`, `screenshots/`, `proposals/evaluator.json` (gaps in the spec) | writes anything outside `.harness/`; writes `codex-review.md`, the backlog or the reported issues |
| **codex review** | Codex CLI's own configured model (this plugin does not choose it) | — | `codex-review.md`, via `codex_review.py` | gates a round — it is evidence, not a verdict |

Skills each role loads: `harness-protocol` (everyone who touches `.harness/`),
`sprint-contract` (generator drafting, evaluator reviewing), `qa-rubric` (evaluator).

### Who produces what, and who consumes it

One round of a sprint: build, then grade. Solid arrows are files; the label on each
agent is what it decides. A pass leads to the next sprint or, after the last
sprint, to the final assessment.

```mermaid
flowchart LR
    idea(["one-line idea"]) --> planner
    planner["harness-planner<br/><i>decides: scope</i>"] --> spec[/"spec.md"/]
    spec --> hgate{"👤 approve spec"}
    hgate --> ct[/"contract.md<br/>(next diagram)"/]
    ct --> gen

    gen["harness-generator<br/><i>decides: how to build</i>"] --> code[/"app code + commits"/]
    gen --> notes[/"build-notes.md"/]

    code --> codex["codex review<br/><i>raises findings</i>"]
    codex --> cr[/"codex-review.md"/]

    spec & ct & code & notes & cr --> evalr["harness-evaluator<br/><i>decides: pass / fail</i>"]
    evalr --> qa[/"qa.md"/]
    evalr --> vj[/"verdict.json"/]

    vj --> vv{"validate_verdict.py<br/>is this pass allowed?"}
    vv -- "violations → send back once" --> evalr
    vv -- valid --> branch{"Orchestrator<br/>overall?"}
    branch -- "pass" --> next(["next sprint, or after the last one<br/>the final assessment"])
    branch -- "fail → blocking issues only" --> gen
    branch -- "stopping rule hit" --> blocked(["👤 phase: blocked"])
```

The whole run: a contract is negotiated before each sprint's build, the loop above
runs per sprint, and a final assessment over the whole spec ends the run. Backlog
items you approved meanwhile wait: running `/crystal-harness:build` again grows
the spec and goes back to sprints for the ones to build, and only writes the spec
for the ones the build already does. A defect you report after the run is done
reopens the assessment that passed, without a sprint:

```mermaid
flowchart LR
    spec[/"spec.md"/] --> g1["generator<br/>drafts contract"]
    g1 --> c[/"contract.md"/]
    c --> vc{"validate_contract.py<br/>≤ 20 criteria, 3–7 scope items"}
    vc -- "violations → revise once" --> g1
    vc -- ok --> er["evaluator<br/>reviews contract"]
    er -- "accepted /<br/>accepted-with-amendments" --> g2["generator<br/>builds sprint"]
    er -- "changes-requested<br/>(max 2 rounds)" --> g1
    g2 --> loop["codex → evaluator QA →<br/>validate → pass / revise"]
    loop -- "pass, next sprint" --> g1
    loop -- "feature ordering done" --> final["final assessment<br/>evaluator derives SPEC-n from spec.md"]
    final -- "fail → fix blocking issues,<br/>re-assess" --> final
    final -- "pass" --> done(["phase: done"])
    done -- "human runs build again,<br/>approved backlog items:<br/>planner amends" --> spec
    done -- "human reports a defect:<br/>one fix, one re-check" --> final
```

Two more pieces sit beside the loop. A fourth agent, `harness-investigator`, is
used only by the optional `diagnose` workflow, which works out why a blocking issue
came back before the generator tries again. And `rules.py` keeps what the project's
evaluators have learned — an issue log, and human-approved rules that later rounds
are checked against.

A third is the **backlog**, for what the spec did not cover: a requirement you add
with `/crystal-harness:backlog` during a run or after it is done, or a gap in the
spec that an agent proposes while building or grading. An agent's proposal reaches
the spec only if you approve it — an agent that could add to its own spec would be
setting its own target. Approving is one of three answers: build it, hold it for
later, or only record what the build already does — which costs one planner call
and no sprint. The planner writes approved items into `spec.md` at a
sprint boundary, `backlog.py` checks that the spec names each one, and later
sprints build the ones to build before the product is re-checked against the
assessment that passed. The sprint under way is
never changed.

A fourth is for **defects you find yourself** by using the product, reported with
`/crystal-harness:issue`. A defect is not a backlog item: the spec already says
what should happen, so the spec does not change and nothing is planned or
contracted. `reported_issues.py` keeps the report in your words and hands the
open ones to the next build — a sprint's first build, or a final round. The
generator is told to fix them, and the evaluator of that round has to answer for
each: fixed, still present (a blocking issue, and the round fails), or returned to
you because it is what the spec says, cannot be understood, or cannot be exercised
in that verification mode. Only an evaluator's `fixed` resolves a report; no
command does.

With `teamBuild: true` the single generator of a sprint's first build becomes up
to three `builder-<name>` teammates working at once, each confined by the guard to
the paths a validated split plan gives it; `team_build.py` validates the plan, makes
each builder's commits, and checks what they left. Fixes after a failed round
still go to one generator.

With `parallelEvaluation: true` the single evaluator in these diagrams becomes one
evaluator per lens (`tests`, `api`, `code`, and `screen` when the browser is on),
run by the plugin's `evaluate` workflow. `merge_verdicts.py` turns their files into
the round's `verdict.json` — or into no verdict at all if a lens is missing — and
the rest of the loop is unchanged.

### Who decides what

| Decision | Made by | Based on | Outcomes |
| --- | --- | --- | --- |
| Commands, URLs, database | Orchestrator (`init`) detects, **human confirms** | `package.json`, lockfiles, framework and ORM configs | `config.json`; ambiguity is a question, never a guess |
| What the product covers | harness-planner, **human approves** | the idea and the domain | `spec.md`: surfaces, feature ordering, non-goals, open questions |
| What enters the spec after planning | **Human** (`/crystal-harness:backlog`); harness-planner writes it in | the human's own requirement, or an agent's proposal with its evidence | backlog item approved or rejected; an approved one is in `spec.md` before the next sprint is contracted, and `backlog.py` checks the spec names it |
| Is the contract well-formed | `validate_contract.py` | criterion cap, scope size, unique ids | ok / one revision / escalate |
| Is the contract testable and worth building | harness-evaluator | the `sprint-contract` five review questions | `accepted` · `accepted-with-amendments` · `changes-requested` |
| How to implement | harness-generator | contract or spec, previous blocking issues | code, commits, `build-notes.md` (complete / partial / not attempted) |
| Is a codex finding real | harness-evaluator | reading the code | confirmed or rejected in `qa.md`; unconfirmed never blocks |
| Did the round pass | harness-evaluator | running the app: tests, API, datastore, and the browser when enabled; six rubric dimensions against thresholds | `verdict.json`: `pass` / `fail`, scores, blocking issues with repro and cause, `verificationMode` |
| Is that `pass` permitted | `validate_verdict.py` | schema, thresholds, mode rules (`degraded` never passes; headless needs something executed) | valid / sent back once |
| Is something the human found a defect, and is it fixed | **Human** reports it (`/crystal-harness:issue`); harness-evaluator answers — never the generator, and no command | the human's own words; the evaluator exercising that behaviour in the product, against `spec.md` | `fixed` → resolved · `present` → a blocking issue, the round fails · `returned` to the human when it is what the spec says, cannot be understood, or cannot be exercised in this mode. `validate_verdict.py` rejects a verdict that leaves a handed report out, or passes with one still present |
| Continue, revise, or stop | Orchestrator | verdict + counters in `state.json` | next sprint · revise blocking issues only · `blocked` when revisions run out, an issue recurs 3×, two `degraded` rounds in a row, or the round cap is hit |
| Resume after a block | **Human** | `blockedReason` and the last blocking issues | cleared (journaled) or not |

Two properties hold across all three diagrams: **the agent that builds never
decides whether it passed**, and **every judgement a model makes is checked by code
before the orchestrator acts on it**, wherever code can check it.

