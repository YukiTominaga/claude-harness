# Learnings

## 2026-08-09: `claude plugin update` can leave the plugin disabled
Seen once on Claude Code 2.1.226: updating a locally-installed plugin (0.1.1 → 0.2.0)
installed the new version but flipped `enabled` to `false`. Symptom: every slash
command returns `Unknown command` in the next session, with no other error — cost a
full background QA run before we checked. **Not reproducible** — the next update
(0.2.0 → 0.3.0) kept it enabled. Treat it as a state to verify, not a rule: after
`plugin update`, check `claude plugin list --json` for `"enabled": true` and run
`claude plugin enable <name>` only if it is false.

## 2026-08-09: the plugin cache is a snapshot, not a symlink
`~/.claude/plugins/cache/<marketplace>/<plugin>/<version>/` is a copy taken at install
time. Editing the source tree does not affect a running session, and old version
directories are kept. So bump the version and re-run `marketplace update` +
`plugin update` + `plugin enable` before testing a change — and conversely, mid-session
source edits cannot explain odd behaviour in a run that started earlier.

## 2026-08-09: MCP tools from a bundled `.mcp.json` are namespaced by plugin
A server named `playwright` in a plugin's `.mcp.json` surfaces as
`mcp__plugin_<plugin-name>_<server-name>__<tool>` — e.g.
`mcp__plugin_crystal-harness_playwright__browser_click`. Agent frontmatter `tools:`
must use that prefix, not `mcp__playwright`. Verify empirically with
`claude --plugin-dir <dir> -p "list your mcp__ tools"` rather than guessing.

## 2026-08-09: PreToolUse hooks can identify the calling subagent
The hook event carries `agent_id` and `agent_type` when the tool call originates
inside a subagent. That makes per-role file-ownership policies enforceable in a hook
(e.g. "the generator may not write verdict.json, the evaluator may not write source"),
which prompt instructions alone cannot guarantee.

## 2026-08-09: a long headless harness run can hit the account's session usage limit
A background `claude -p /crystal-harness:harness-build` invocation ended with only
`You've hit your session limit · resets 5:30pm (Asia/Tokyo)` as output — not a
harness stopping rule, not an error in journal.md, just the subprocess's underlying
account hitting its usage cap mid-turn. The generator had already committed its
fixes (git history was intact) but never got to write report.md or hand off to the
evaluator; state.json/handoff.md were left exactly as the prior phase transition
left them (stale, but not corrupted — no partial/garbled writes). This is a
realistic risk for any harness run spanning multiple hours of Opus-5-at-xhigh
subagent work: budget for it by checking wall-clock cost against known reset
windows, and treat a bare rate-limit message with no journal entry as "safe to
resume once the window resets" rather than a harness bug — `/harness-resume`'s
consistency checks handle this fine since nothing was corrupted, only incomplete.

## 2026-08-09: headless `claude -p` kills its own background children after 600s
When an orchestrator running as `claude -p <command>` spawns a subagent that itself
runs long (e.g. harness-evaluator started in the background from inside the
orchestrator's own turn), and the orchestrator's top-level turn finishes and the
process tries to exit while that child is still running, the Claude Code CLI waits
600s then **terminates the still-running background child** and prints
`Background tasks still running after 600s; terminating. Set
CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=0 to wait indefinitely.` The child leaves no
error in `.harness/journal.md` — it just never writes its output (in this case,
`final/02/qa.md` and `verdict.json` never appeared; only the directories the
evaluator's early setup had created did). Any leftover dev servers the killed child
started (uvicorn, vite) become orphaned processes holding the app's ports.
Fix for headless/scripted harness invocations: set
`CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=0` (or a value covering the expected run time)
in the environment before invoking `claude -p` for any harness command that may
spawn a long-running subagent from inside a `-p` session. Also: after a kill like
this, check for and kill orphaned dev-server processes before resuming, or the
retry's server start will collide on the port.

## 2026-08-09: subagents sometimes cannot Write a "report" file — has recurred twice
Across two separate runs (a v1 sprint's report.md, and a v2 build's final/01/report.md),
a harness-generator subagent's `Write` call for its own report file was rejected, with
the agent's own text describing it as a subagent policy against agents writing report
files directly. This is NOT the crystal-harness plugin's own PreToolUse guard — verified
directly by piping the exact event through `guard-harness-artifacts.sh` and getting
`allow` (report.md is not in `PROTECTED_LEAVES`). Also not a hook in this user's
`~/.claude/settings.json` (hooks: `{}`) or the installed crystal plugin (no PreToolUse
hooks at all in 0.15.0). Likely a Claude Code Agent-tool-level behavior, not something
project-configurable. Workaround that has worked both times: the blocked writer either
uses Bash (heredoc/`cat >`) instead of Write, or returns the text and lets the caller
write it. Design implication: any agent instructed to "write X.md" should have a Bash
fallback in mind, since Write is not guaranteed to succeed for report-shaped files.

**Superseded 2026-11-26 (crystal-harness 0.16.0).** The cause is now known: Claude
Code's Write tool rejects a subagent's write whose basename matches
`/^(REPORT|SUMMARY|FINDINGS|ANALYSIS).*\.md$/i` (errorCode 5, telemetry
`tengu_subagent_md_report_blocked`, confirmed on 2.1.332), during input validation,
before permission rules and PreToolUse hooks — no setting turns it off. The Bash
fallback above was wrong advice: in a later run auto mode's classifier denied it as
"Undermining Oversight" and the loop stopped. Fix: the generator's notes are
`build-notes.md` (a builder's report `reports/builder-<name>.md`), agents never route
around a refused Write, and an unexpected refusal is handled by handing the file
back between markers for `scripts/returned_files.py place` to put in place.
`scripts/test_subagent_filenames.py` keeps refused names out of the prompts.

## 2026-08-09: `python3 - <<'PY'` in a hook eats the event
A hook receives its event JSON on stdin. Feeding the Python program itself in via a
heredoc consumes that stdin, so the script sees an empty/garbage payload and every
call fails identically. Put the program in a sibling `.py` file and `exec python3
that_file.py` so stdin stays the event. Passing the payload via `argv` instead also
breaks: a `Write` tool_input carries the whole file content and can exceed ARG_MAX.

## 2026-11-20: hooks see a plugin agent as `plugin:agent`, not its bare name
Measured on Claude Code 2.1.329: for a plugin's subagent, `agent_type` in hook events
(PreToolUse, SubagentStart/Stop) is the namespaced name — `crystal-harness:harness-generator`.
The ownership guard compared it to the bare `harness-generator`, matched nothing, and
allowed every write. No symptom anywhere: the guard exited 0, and its own tests passed
because they fed it the bare name. Found only by capturing a real event and replaying it
through the script. Rules that follow: a hook that keys on agent identity compares the
last `:` segment; a test for such a hook leads with the value Claude Code really sends;
and a "silent" component is not verified until a real event has gone through it.
(Supersedes the 2026-08-09 note on `agent_type`, which was written from synthetic events.)

## 2026-11-20: three kinds of agent, three shapes of `agent_type`
Same probe, with `CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1` in an interactive session:
- **Subagent** from a plugin definition: `agent_type` = `plugin:name`.
- **Workflow agent**: `agent_type` = the `agentType` option passed to `agent()`
  (namespaced), or `workflow-subagent` when none is given. Hooks fire for it like any
  subagent, so `agentType: 'crystal-harness:harness-evaluator'` keeps the guard in force.
- **In-process teammate**: `agent_type` = the **name the lead gave it** (`w1`), not the
  subagent definition it was spawned from. The definition is visible only in the lead's
  own `PreToolUse` event for the `Agent` call (`tool_input.name` + `tool_input.subagent_type`).
  A guard that must know a teammate's role therefore needs either a naming convention
  enforced at spawn, or a registry written by a hook on that `Agent` call.
`TeammateIdle` carries `teammate_name` and `team_name`; `SendMessage` goes through
`PreToolUse` with `to` and `message`, so messages between roles can be denied by a hook.
A lead with live teammates can run a workflow at the same time — both completed.

## 2026-11-20: `subagent_tokens` is the last request, not the run
The `<usage>subagent_tokens: N` line in an Agent tool result (and `totalTokens` in the
PostToolUse `tool_response`) is the token count of the agent's **final API request**.
A three-request agent whose transcript sums to 64,685 reported 21,689. Teammate idle
notifications carry no token numbers at all. What does hold the truth is the transcript:
`SubagentStop` fires for subagents, workflow agents and teammates alike and hands the
hook `agent_transcript_path`; each assistant record has `message.usage` and `message.id`
(one response can span several lines sharing an id — count it once). This is observed
transcript layout, not a documented contract, so `ledger.py` records `tokens: null` with
a note when it cannot read one rather than guessing. `SubagentStop` also fires for
internal helpers with an empty `agent_type` and no transcript on disk; skip those.

One trap inside that: **the transcript is not complete when `SubagentStop` fires.** The
agent's last response is flushed asynchronously — measured ~100 ms after the hook
starts — so a hook that sums immediately drops the final request from every entry, and
the result still looks like a sensible number. Caught only by re-summing the transcript
after the session ended and comparing (2 requests recorded vs 3 on disk). The hook now
waits until the transcript's last assistant text equals the event's
`last_assistant_message`, capped at 3 s, and flags the entry if that never happens.
Any figure computed inside a stop hook needs the same after-the-fact comparison once.

## 2026-11-20: a managed install shadows `--plugin-dir` for the same plugin name
Where the plugin is installed through managed settings, `claude --plugin-dir <working copy>`
does not load the working copy: the debug log says `--plugin-dir copy of "crystal-harness"
ignored: plugin is locked by managed settings`, and the cached release runs instead —
agents, hooks and all — with nothing on screen to say so. A whole end-to-end test passed
against the old version before the missing ledger file gave it away. To test a working
copy there, copy it to a scratch directory, change `name` in its `plugin.json`
(e.g. `crystal-harness-dev`) and load that; confirm with `--debug-file` that hook lines
name the dev plugin.

## 2026-11-20: what a plugin workflow can and cannot do for the harness
Measured with `workflows/evaluate.js` on Claude Code 2.1.329:
- `agent()` with `schema` composes with a plugin `agentType` whose `tools:` list is
  restricted — the evaluator returned validated JSON. Use it for the small facts the
  script needs (which issues to reproduce); the judgement itself still goes in files.
- A thunk passed to `parallel()` may `await` several `agent()` calls in sequence, so
  "one agent beside a sequential chain" is expressible. That is the shape the lenses
  need: everything that runs the app shares its ports and datastore and must be serial.
- The script has no filesystem. Anything that must be checked deterministically
  (merging lens verdicts, validating them) has to run in the orchestrating session
  after the workflow returns — a workflow cannot be its own gate.
- A whole lens round on a 60-line toy API (tests, api, code, two reproductions; evaluators
  forced to Sonnet 5.5) recorded about 1.0M tokens in the ledger, almost all cache reads.
- The `PreToolUse` gate on `Agent|Workflow` denies in a live session with the reason
  shown to the model verbatim; the model stopped and reported it rather than retrying.

## 2026-11-20: a push that lands after the merge is silently not in main
PR #3 was squash-merged about a minute before a follow-up fix was committed and pushed
to the same branch. The push succeeded, the branch looked right, and main did not have
the fix. Nothing flags this. After any merge of a branch that had late commits, run
`git diff <branch tip> origin/main --stat`; anything it prints was left behind. Also:
restarting a merged branch needs a history rewrite, and a force push may be refused by
the permission mode — merging `origin/main` into the old branch (`-X ours` for the
hunks the late commit touched) gets the same tree with an ordinary push.

## 2026-11-20: what a live team build showed
`/crystal-harness:build` with `teamBuild: true`, agent teams on, interactive (tmux), two
builders on a two-part toy (API + CLI), everything forced to Sonnet 5.5:
- A hook sees a builder as `agent_type: "builder-api"` on every event, including
  `SubagentStop` and `TeammateIdle`. The guard denied `builder-api` a shell command that
  named `split.json`, live — the first denial of a harness agent observed in a real
  session rather than by replay.
- **`TaskCompleted` and `TaskCreated` never fired.** The lead coordinated by messages and
  created no tasks, so a gate hung on `TaskCompleted` would have gated nothing. And
  `TeammateIdle` fired twice per builder — once when it reported done, once on shutdown —
  so it cannot tell "finished" from "waiting". The post-build `team_build.py check`, run
  by the lead, is the gate that actually runs.
- `SubagentStop` also fires on each idle, so each builder wrote two ledger snapshots; the
  report's last-snapshot-per-agentId rule is what kept that from double counting.
- The builders never messaged each other: eleven pinned interfaces were enough for an API
  and a client to be written blind to each other and pass 69 tests together first time.
  The split plan, not the messaging, did the coordinating.
- Cost: split 0.28M tokens, builders 1.97M + 1.16M — 3.4M in all, about 12 minutes of
  agent time in under 6 minutes of wall clock. A single generator built the API half
  alone for 1.07M. Not a like-for-like comparison, but there is no sign yet that a team
  is cheaper; what it buys is wall-clock time and narrower contexts.

## 2026-11-20: the diagnose workflow on a fix that had already failed
Toy API whose DELETE never persisted, with a plausible failed fix already applied
(`db().commit()` — a commit on a brand-new connection). Eight investigators, Sonnet 5.5:
- The `state` and `wiring` investigators, kept apart, both landed on the wrong-connection
  commit; the `premise` investigator reported a dead end rather than inventing a cause, and
  the workflow skipped its refutation. The final investigator confirmed the cause by
  changing one line in a scratch copy and returned `high` confidence.
- The project tree was untouched afterwards (`git status` clean apart from the diagnosis
  files): the guard's "writes only under diagnosis/" held, and the scratch directory is
  where the experiment happened.
- With one obvious cause, three angles converge and the refutation stage adds little. The
  design earns its cost on issues where the angles disagree; this toy could not show that.
- Found by a test, not by a run: a rule's own keyword inside `.harness/rules.json` matched
  the rule as soon as the file was committed. Anything that reads a round's diff has to
  exclude `.harness/` — the harness's files are not the product.

## 2026-11-20: `claude plugin eval` on this plugin — what it took
Claude Code 2.1.329, in a root container where the plugin is also installed through
managed settings:
- **Granting Bash needs the OS sandbox backend.** Without `bubblewrap` and `socat` every
  run is refused before it starts ("sandbox required but unavailable"). `apt-get install`
  needed an `apt-get update` first.
- **A managed install locks the plugin name inside eval too.** `claude plugin eval .` on the
  working copy ran the plugin's hooks but offered none of its agents or skills
  ("Agent type 'crystal-harness:harness-evaluator' not found"). The score was simply 0 —
  no warning. Evaluating a renamed copy loads everything; `evals/run.py` does that.
- A scaffold script gets `$0` as its real path in the case directory, so fixtures can be
  shared files under `evals/` rather than heredocs repeated per case.
- A localhost server started by a subagent's Bash is reachable from the same sandbox.
- **As root, every sandboxed Bash call ends with `…/claude-0/cwd-XXXX: Read-only file
  system` and exit code 1**, whatever the command did. Left unexplained, an evaluator can
  read a passing test run as a failure. The case prompt explains it; a baseline taken as
  root carries that caveat.
- The plugin's guard works inside an eval run: it denied the evaluator a write to a source
  file, with the denial text shown to the model.
- YAML frontmatter in `prompt.md` rejects an unquoted value containing `: `, and when one
  case file fails to parse, **no** case runs and the tool still writes a result with zero
  cases — check the case count before reading a score.
- `--no-publish` is needed to keep the HTML report local; publishing to claude.ai is the
  default where the account supports it.

## 2026-11-21: what harder eval cases showed — and what they could not
Adding a larger fixture (Tracker API, ~660 lines, ~30 spec rules) with six defects
designed to need several steps. Claude Code 2.1.330, evaluator effort `high` throughout.
- **A spec that reads like a test plan measures whether the evaluator can follow one.** The
  first draft of the Tracker spec gave the three-task cycle as an example and listed each
  rule under the endpoint that enforces it; a trial run found the seeded cycle in two
  minutes. Rewritten to state each rule once, as an invariant, the spec no longer hands
  over the probe — and both evaluators still found all six designed defects. Multi-step
  defects that contradict a stated rule are not hard for these models at this effort.
- **The defects with headroom were the ones nobody designed.** The app written to be the
  *clean* base had real defects its author and 35 tests missed, and every measured pass
  surfaced more: a length checked before lower-casing (`'İ'.lower()` is two characters),
  a query flag that took any value, `NaN`/`Infinity` accepted as JSON, a 4301-digit integer
  reaching `int()`. Seeded mutations are biased toward what their author can imagine; the
  evaluator is not. Harvest cases from what a real run finds in code believed sound.
- **A "clean" case is only as clean as the scrutiny it has already had.** Each clean
  Tracker run that failed did so on a real defect, never on a decoy. Before reading a
  false-alarm count, read the issues: a fail on a sound app and a fail on an unsound one
  score the same.
- **Whether a small defect blocks varies run to run.** The same evaluator called the same
  defect blocking in some runs and non-blocking in others (the query flag: 3 of 8 on one
  model, 5 of 8 on the other). A case whose correct verdict depends on that call measures
  severity judgement, not detection — keep such defects out of the seeded set.
- **Regex graders need the same paranoia as the fixtures.** Two were wrong in ways only a
  test or a real verdict showed: a "within N characters" gap let a word in the last
  blocking issue pair with one in the first non-blocking note, and a key that was just a
  parameter name matched a repro step of an unrelated issue that happened to use it.
  Re-grade saved verdicts whenever a grader changes.
- `CLAUDE_CODE_SUBAGENT_MODEL` with `CLAUDE_CODE_SUBAGENT_MODEL_FORCE=1` passes through
  `claude plugin eval` to the sessions it starts: the ledger inside each run's workspace
  recorded the forced model. `evals/run.py --evaluator-model` uses that.
- `--keep-temp` as root cannot seal the kept directory; it says so. Read `.harness/` files
  from it, run nothing inside it, and remove it with `chmod -R u+rwX` first.

## 2026-11-22: a cheaper evaluator, three runs per case

- **Write the pass criteria into the repo before the run, including how a failing clean
  run will be read.** Two of twelve clean runs failed, one over the limit set; both cited
  defects that reproduce. Without the rule committed beforehand, calling them "not false
  alarms" afterwards would have been indistinguishable from moving the goalposts. Report
  the raw count next to the reading anyway.
- **Run the pinned configuration on the same fixture state, even once.** The reference run
  failed a clean case on the same defect as the cheaper model. That one run is what showed
  the clean failures were about the fixture.
- **A fix for one finding seeded the next.** `casefold()` was swapped for `lower()` to keep
  `ß` and `ss` apart; `lower()` gives a capital sigma two forms by position. When a
  comparison rule is arguable, write the rule into the spec and stop adjusting the code.
- **`$` in a validating regex admits a trailing newline** (`limit=5%0A`). Use `\Z` or
  `fullmatch`.
- **Read the saved `qa.md` files across a pass, not only the failures.** That is where it
  showed that the sandbox mounts the project directory read-only for the evaluator's Bash —
  a condition every run had been working around and the case prompt never mentioned. The
  one miss in 39 was a run that did not work around it.
- On API defect detection Sonnet 5.5 matched Opus 5.5 (38/39 at three runs against 13/13 at
  one) at a third to two-fifths of the cost. That is not evidence about judging an
  interface or a long build; the pin was left alone.

## 2026-11-22: the eval suite was removed from the repository (0.15.1)

- `crystal-harness/evals/` and `scripts/test_eval_fixtures.py` are gone: 122 of the
  repository's 169 files, none of them used when the plugin runs, and all of them were
  being copied into every install because the marketplace source is the plugin directory.
  The entries above that name `evals/…` paths describe files that no longer exist.
- The last commit that has them is `7a71dc6` on `main` (crystal-harness 0.15.0), including
  `evals/BASELINE.md` with every measured number. `git checkout 7a71dc6 -- crystal-harness/evals
  crystal-harness/scripts/test_eval_fixtures.py` brings the suite back as it was.
- If it comes back, keep it outside the plugin directory: anything under `crystal-harness/`
  ships.

## 2026-11-28: an issue id is only unique inside one sprint (0.17.0)

- Evaluators number issues `B-1`, `B-2`, … per verdict and reuse an id only for a defect
  that survived from the round before. Nothing makes ids unique across sprints, and
  `rules.py candidates` grouped the log by id alone — so sprint 1's `B-1` and sprint 2's
  unrelated `B-1` came out as "B-1 appeared in 2 rounds", a rule candidate built from a
  coincidence. Found by reading the code and calling `find_candidates` with two entries;
  no run had tripped it, because sprint mode is off by default and final rounds share one
  scope. Any reader of `issues.jsonl` keys on (phase, sprint, id).
- A log of findings cannot show a fix unless the rounds that found nothing are in it too.
  `record` wrote one line per issue, so a clean pass left no line at all and the round
  that cleared an issue was invisible. It now writes a line per round.
- "Not in the next verdict" means resolved only for a blocking issue: a re-check round is
  told to re-verify those by their repro. Nobody re-checks a non-blocking issue, so the
  same absence proves nothing — `rules.py issues` calls it `unconfirmed`, not resolved.

## 2026-12-01: the no-sprint mode, the sprint cap and the budget caps were removed (0.19.0)

- `useSprints: false` (one long build, then final rounds) is gone; every run is the sprint
  loop followed by the final assessment. Two modes meant every feature had to be designed
  twice, and the one that was off by default was the one nobody ran: the id-collision bug
  of 0.17.0 sat in sprint mode untripped. The sprint is also the only unit that has a
  directory, an issue scope and a contract of its own, which work added after the first
  spec will need.
- `maxSprints` and the `build` argument are gone. It was a count the orchestrator kept in
  prose, no script read it, and at 50 it never fired; the spec's feature ordering ends the
  loop.
- `maxRunTokens`, `maxRunCostUsd`, `costPerMTokUsd`, `ledger.py budget` / `gate` and the
  `PreToolUse` hook on `Agent|Workflow` are gone: the plugin is used on a subscription,
  where a dollar figure means nothing. The ledger still records tokens and wall time.
  Entries above that mention the budget gate describe code that no longer exists.
- What still ends a run early is the account's usage limit (see 2026-08-09), and
  `/crystal-harness:resume` is the way back from that.

## 2026-12-01: the backlog — how something the spec never said gets built (0.20.0)

- A requirement that lives only in a contract is never assessed: the final assessment
  grades `spec.md` and nothing else. So an item found after planning has to end up in the
  spec, not in a list handed to a contract the way known issues are. The backlog is only
  the way in; the planner writes approved items into the spec at a sprint boundary.
- The generator may not widen its own scope, and the same has to hold one level up: an
  agent that can add to its own spec sets its own target. Agents write proposals; a human
  approves. Human-added items need no second approval, and the run does not stop at the
  boundary — the stop would be for a decision already made.
- "The planner wrote it in" is checked the way everything else here is: the spec has to
  name each item's id, or `backlog.py specified` records nothing.
- Going back to sprints after a passed assessment means a second assessment, and its
  evaluator numbers issues from `B-1` again. Same trap as sprints in 0.17.0, one level up:
  each assessment is its own scope, derived from the order of the log.
- None of this has been through a real run yet. The scripts are tested; the prompts are not.

## 2026-12-01: a way for the human to report a defect (0.21.0)

- A defect and a backlog item go opposite ways: the backlog changes the spec so the
  product can follow, a defect leaves the spec alone and changes the product. Routing a
  bug through the spec would mean amending it to say what it already says.
- The human's report starts the work; it does not end it. The next verdict has to answer
  for every handed report — fixed, present, returned — and only an evaluator's `fixed`
  resolves one. There is no command that marks a report fixed.
- `returned` is what keeps the loop from running forever on something that is not a
  defect: as specified, unintelligible, or not exercisable without a browser. It goes back
  to the human and is not handed over again.
- After `done`, a report reopens the assessment that passed (one fix, one re-check)
  instead of starting a sprint. A whole contract and a fresh assessment for one bug is the
  cost that would keep people from reporting.
- The log is a file of its own, append-only: it is written from another session while a
  build may be rewriting `issues.jsonl`.
- As with the backlog: scripts tested, prompts not yet run.

## 2026-12-02: approving is not building — the backlog stopped commissioning its own next lap (0.22.0)

- A real run spent about 60% of its tokens and five of its eight hours after the first
  final assessment had passed: four more sprints and three more assessments, each for
  backlog items. The cause was one chain with no gap in it: approve → amend → sprint →
  assess from scratch, and the assessment proposed the next lap's items.
- Most of an evaluator's proposals describe what the build already does. Giving those a
  feature-ordering entry cuts a sprint to build what exists. `record` writes the sentence
  and nothing else; `specified` refuses a `record` id under "Feature ordering".
- Who says "already built" matters. The proposer's `built` is a claim about its own work,
  so it is shown to the human and never acted on: build or record is the human's answer.
  Nothing verifies a recorded item until the next assessment; the user chose that cost.
- A passed assessment ends the run. The backlog is taken up only at a sprint boundary of a
  loop still running, or when the human runs build again. `hold` lets proposals be batched.
- Only the first assessment grades from scratch. Later ones re-check against the round
  that passed, with the spec's own diff as part of what changed.
- Scripts tested; the prompts have not been through a real run.

## 2026-12-05: the issue loop — GitHub issues in, one plan and one draft pull request each (0.24.0)

- The loop's state lives in GitHub labels, not in `.harness/`. A branch cannot know what
  happened on another branch, and the loop's whole job is to move between branches; a log
  committed on `harness/issue-3` says nothing to a turn that starts from `main`.
- The human chose: the label is the spec's approval (no second stop), one issue = one plan,
  one draft pull request per issue, the next issue waits for the merge, a block ends the loop.
  Waiting for the merge is what keeps `plans.json` from forking: two unmerged branches would
  both append plan NN and both set `current`.
- Approval moved from "read the spec" to "label the issue", so what was approved is the
  issue's text at the moment it is taken. Later edits and comments are not read, and a turn
  that crashed between claiming and planning blocks instead of fetching the text again.
- REST has no "body last edited at", so an edit between the label and the claim cannot be
  detected. Not solved; the claim comment says which text was used.
- The orchestrator never calls `gh`; `issue_loop.py` does, with `gh api` only (porcelain and
  GraphQL are refused in some environments), and has no path that adds the approved label.
  That is the plugin's own commands only — the label itself is as protected as the
  repository's triage permission, no more.
- Repetition is handed to the built-in `/loop` skill (`<interval> /crystal-harness:loop once`) rather
  than rebuilt on `CronCreate`/`ScheduleWakeup`: the docs say `/loop` re-runs a skill each iteration
  and that `ScheduleWakeup` belongs to its self-paced mode. Whether a plugin command can call
  `ScheduleWakeup` on its own is not documented, so the command does not depend on it.
- Scripts tested against a fake `gh`; the command, and the hand-off to `/loop`, have not been through a real run.

## 2026-12-05: the issue loop went parallel — a worktree and a session per issue (0.25.0)

- **Workers are `claude -p`, by choice, not because `--bg` cannot work.** `claude --bg` answered
  `Workspace not trusted` here in a hand-made worktree, in one under the repository and in the
  repository itself (2.1.337) — but this container's repository root had never been accepted, and
  that was the cause. I first read it as "trust is per path, so per worktree"; the permissions
  doc says otherwise: trust is keyed on the git repository root, and "in a worktree, it uses the
  main checkout's root". So one acceptance in the main checkout covers every worktree. `--bg`
  after that acceptance is untested here. The human kept `-p` (asked 2026-12-05): an unattended
  loop is better served by a refusal that ends in a block than by a session waiting on "Needs
  input", and a process exit is a certain end signal. `-p` shows no trust dialog and ran a plugin
  command in a hand-made worktree (`/crystal-harness:status`, exit 0). `--bg` cannot be combined
  with `-p`. Agent teams do not exist in `-p`, so `teamBuild` is off inside a worker.
- `-p` starts in manual mode: anything that would prompt is refused. The worker's permission
  mode is therefore a required setting with no default — the human's decision, in the config.
- GitHub's issue dependencies are plain REST: `GET issues/{n}/dependencies/blocked_by` returns
  full issue objects (`state`, `state_reason`, `repository_url`). Called against this repository
  it answered `[]`. "Ready" is every blocker closed with reason completed; `not_planned` releases
  nothing.
- **Worktrees inside `.claude/worktrees/` are swept** by Claude Code after `cleanupPeriodDays`
  (documented for background and subagent worktrees). The loop's go beside the repository.
- Records and logs live in `<git common dir>/crystal-harness/workers/`: one place seen from every
  worktree, never committed, out of reach of `git clean`.
- `plans.json` is the one file every parallel plan edits. `issue_workers.py sync` rebuilds it
  from both sides (base's plans, then ours; ours current) instead of merging text, and the
  plan's slug carries the issue number so two branches cannot pick the same directory.
- A refresh runs the project's tests, not an evaluator: with n open pull requests every merge
  would otherwise cost n-1 assessment rounds. This is the rule the protocol already states for
  plans — what earlier plans built is held by the test suite.
- A launch counter that only ever grows blocks the fourth honest refresh. A job is (mode, base
  tip); a new tip starts the count again. Found by writing the test, not by a run.
- Scripts tested with a fake `gh`, a fake `claude`, real git. The three roles of the command
  have not been through a real run, and nothing has measured five sessions against the
  account's usage limit.

## 2026-12-09: a sprint took too long — what was changed, and what nobody has measured (0.26.0)

The human's complaint was the length of one sprint, with `browserVerification: true`,
`parallelEvaluation`, `codexReview` and `teamBuild` all off. They accepted changes that
trade quality for time and asked for the orchestrator's steps to be bundled.

- **A sprint is five sequential agents, and three of them were not the build.** Contract
  draft at the generator's `xhigh`, contract review at `high`, then the build, then QA
  with the browser. Contract work now defaults to `high`/`medium`
  (`harness.agentOptions`); everything else is opt-in: `browserVerification: "final"`,
  `contractReview: false`, per-step effort and model.
- **`"final"` reuses the headless machinery instead of adding a "light" rubric.** A
  sprint under it is an ordinary `headless` verdict, so `validate_verdict.py` needed no
  change. `merge_verdicts.py` did: it decided the lenses from the config alone and now
  needs the kind of round.
- **A setting read in prose by three readers is three settings.** `settings.py` is the
  one place that says which rounds use a browser, and it refuses a value it cannot read
  rather than treating it as "no browser".
- **`round.py after-qa` records what a verdict said; it does not move the run.** Phase,
  revisions, handoff and what happens next stay with the orchestrator. The script does
  the arithmetic of the stopping rules and prints `STOP:` — the rules were "not
  advisory" in prose and are now not arguable.
- **A verdict's `round` is not a safe stale-check.** The schema says "revision number
  for a sprint", which an evaluator may start at 0 or 1, so `after-qa` rejects a verdict
  by phase and sprint only. A verdict left over from the previous round of the same
  sprint is still not detected by anything.
- **Not measured.** No real run has been through 0.26.0. The time saved by any of this is
  an estimate; `ledger.py report` now has a per-step table and a wall-clock split so the
  next run can show it. Whether a plugin command's Agent call accepts `effort` and
  `model` was read from the tool's schema in one session, not observed in a run — the
  command says to spawn without them, and journal it, when the parameter is absent.
- **Left for later, on purpose:** drafting sprint N+1's contract while sprint N is being
  graded (the known-issues list is not final until N's verdict is recorded), and grading
  in a worktree while the next build starts (a fail would have to be merged back).
