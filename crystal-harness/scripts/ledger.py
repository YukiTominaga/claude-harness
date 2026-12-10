#!/usr/bin/env python3
"""The cost ledger: the plan's ledger.jsonl — written by code, never by a model.

The recurring judgement this harness exists to support is "is this component
still worth its cost", and the ledger is the only evidence for it. Three things
made the previous design (the orchestrator appending `subagent_tokens` to
state.json after every Agent call) unable to carry that weight:

- `subagent_tokens` in an Agent tool result is the size of the subagent's FINAL
  API request, not the total across its run. Measured on Claude Code 2.1.329: a
  two-request subagent reported 4,810 where its transcript sums to 9,422. For a
  long generator session the gap is orders of magnitude.
- Agent-team teammates report no token numbers to the lead at all, and a workflow
  reports one aggregate, so the orchestrator has nothing to copy for either.
- An entry the model must remember to append is an entry that goes missing, and
  parallel agents finishing together would race on state.json.

So the ledger is now recorded by a `SubagentStop` hook, which fires for plain
subagents, workflow agents and in-process teammates alike, and which is handed
`agent_transcript_path`. The transcript carries the usage of every API request
the agent made; this script sums it.

Subcommands:

    ledger.py hook      SubagentStop hook entry point (event JSON on stdin)
    ledger.py append    record a component that is not an agent (codex-review)
    ledger.py report    aggregate the ledger; --json for machines

The file is JSON Lines and append-only. An agent that stops more than once (a
teammate going idle repeatedly, a subagent continued with SendMessage) writes a
new cumulative snapshot each time, so the LAST line for an `agentId` supersedes
the earlier ones — `report` applies that rule; do not sum the raw file.

Contract of `hook`: it always exits 0 and prints nothing. Exit 2 on SubagentStop
would stop the agent from stopping, and a bookkeeping failure must never do
that. A failure is instead made visible in the data: the entry is written with
`tokens: null` and a `note`, and `report` counts such entries.
"""

import argparse
import datetime
import json
import os
import sys
import time

import plan_paths as pp

try:
    import fcntl
except ImportError:  # Windows: appends are still single write() calls
    fcntl = None

ROLES = ("harness-planner", "harness-generator", "harness-evaluator", "harness-investigator")
# Components with a cost that are not agents and so produce no SubagentStop.
EXTERNAL = ("codex-review",)
TOKEN_FIELDS = (
    ("input", "input_tokens"),
    ("output", "output_tokens"),
    ("cacheWrite", "cache_creation_input_tokens"),
    ("cacheRead", "cache_read_input_tokens"),
)
LEDGER_NAME = "ledger.jsonl"  # in the plan directory: each plan has its own cost
# Set by `report --plan <id>` to read a finished plan's ledger; None is the current plan.
PLAN = None
# Claude Code writes an agent's last response to its transcript asynchronously —
# measured about 100 ms AFTER the SubagentStop hook starts. Summing at once
# drops the final request from every entry. The hook therefore waits, up to this
# cap, for the final message to appear. Overridable so the tests need not wait.
SETTLE_CAP_S = float(os.environ.get("CRYSTAL_HARNESS_LEDGER_SETTLE_MS", "3000")) / 1000
SETTLE_POLL_S = 0.05
SETTLE_QUIET_S = 1.0
# A gap between two agents longer than this is somebody having stopped the run —
# a block waiting for a human, a session that ended — not the time the
# orchestrating session took to get from one agent to the next.
PAUSE_MS = 30 * 60 * 1000


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def role_of(agent_type):
    """Map a hook `agent_type` to a harness role, or "other".

    A plugin agent arrives namespaced — `crystal-harness:harness-evaluator` —
    so only the last segment is compared. A workflow agent given no agentType
    arrives as `workflow-subagent`, and a teammate arrives under the NAME the
    lead gave it rather than its definition's type; both are "other" here —
    except a `builder-<x>` teammate, which is a generator by construction.
    """
    leaf = (agent_type or "").rsplit(":", 1)[-1]
    if leaf in ROLES:
        return leaf
    # A team-build builder is a generator teammate; scripts/team_build.py's gate
    # guarantees only a harness-generator can carry this name.
    if (agent_type or "").startswith("builder-") and len(agent_type) > len("builder-"):
        return "harness-generator"
    return "other"


def has_run(project_dir):
    return pp.require_run(project_dir, PLAN) is None


def read_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def run_position(project_dir):
    """(phase, sprint, round) from the plan's state.json, each None when unavailable."""
    return pp.run_position(project_dir, PLAN)


def parse_ts(value):
    if not isinstance(value, str):
        return None
    try:
        return datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def summarize_transcript(path):
    """Sum API usage across every request recorded in an agent transcript.

    One API response can be written as several lines (one per content block)
    that share a `message.id` and repeat its usage, so usage is taken once per
    id — the per-field maximum, which also absorbs a partial count on an early
    line. Returns a dict, or raises if the file cannot be read at all.
    """
    per_message = {}
    models = []
    first_ts = last_ts = None
    last_text = None
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except ValueError:
                continue  # a torn final line while the file is still being written
            if not isinstance(record, dict):
                continue
            ts = parse_ts(record.get("timestamp"))
            if ts is not None:
                first_ts = ts if first_ts is None or ts < first_ts else first_ts
                last_ts = ts if last_ts is None or ts > last_ts else last_ts
            message = record.get("message")
            if not isinstance(message, dict):
                continue
            usage = message.get("usage")
            if not isinstance(usage, dict):
                continue
            content = message.get("content")
            if isinstance(content, list):
                for block in content:
                    if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str):
                        last_text = block["text"]
            model = message.get("model")
            if isinstance(model, str) and model not in models and not model.startswith("<"):
                models.append(model)
            key = message.get("id") or record.get("uuid") or len(per_message)
            seen = per_message.setdefault(key, {})
            for _name, field in TOKEN_FIELDS:
                value = usage.get(field)
                if isinstance(value, int) and not isinstance(value, bool):
                    seen[field] = max(seen.get(field, 0), value)

    tokens = {name: sum(m.get(field, 0) for m in per_message.values()) for name, field in TOKEN_FIELDS}
    duration_ms = None
    if first_ts is not None and last_ts is not None:
        duration_ms = int((last_ts - first_ts).total_seconds() * 1000)
    return {
        "tokens": tokens,
        "requests": len(per_message),
        "models": models,
        "durationMs": duration_ms,
        "lastText": last_text,
    }


def summarize_when_settled(path, final_message):
    """Summarize a transcript once the agent's final response has reached it.

    `final_message` is the hook event's `last_assistant_message`. The transcript
    is complete when its last assistant text is that message. If the event gave
    no message, or the two never match, fall back to the file having stopped
    growing. Returns (summary, confirmed); raises what `summarize_transcript`
    raises if the file is still unreadable when the cap is reached.

    Waiting here delays nothing but this hook: the write it waits for is not
    blocked by the hook, which is how it lands while the hook is still running.
    """
    want = final_message.strip() if isinstance(final_message, str) and final_message.strip() else None
    deadline = time.monotonic() + SETTLE_CAP_S
    last_size, quiet_since = None, time.monotonic()
    while True:
        error = None
        try:
            summary = summarize_transcript(path)
        except Exception as exc:  # noqa: BLE001 - may simply not be written yet
            summary, error = None, exc
        if summary is not None and want is not None and (summary["lastText"] or "").strip() == want:
            return summary, True
        now = time.monotonic()
        try:
            size = os.path.getsize(path)
        except OSError:
            size = None
        if size != last_size:
            last_size, quiet_since = size, now
        settled = summary is not None and now - quiet_since >= SETTLE_QUIET_S
        if now >= deadline or settled:
            if summary is None:
                raise error
            return summary, want is None
        time.sleep(SETTLE_POLL_S)


def agent_kind(transcript_path):
    """subagent | workflow | teammate — best effort, from where the transcript lives.

    Workflow agents are stored under `subagents/workflows/<run>/`. A teammate has
    a sidecar `agent-<id>.meta.json` naming `taskKind: in_process_teammate`. Both
    are observed layout, not a documented contract, so anything unrecognised is a
    plain subagent rather than an error.
    """
    if not isinstance(transcript_path, str) or not transcript_path:
        return "subagent"
    normalized = transcript_path.replace("\\", "/")
    if "/subagents/workflows/" in normalized:
        return "workflow"
    meta_path = transcript_path[: -len(".jsonl")] + ".meta.json" if transcript_path.endswith(".jsonl") else None
    if meta_path and os.path.isfile(meta_path):
        try:
            meta = read_json(meta_path)
            if isinstance(meta, dict) and "teammate" in str(meta.get("taskKind", "")):
                return "teammate"
        except Exception:  # noqa: BLE001
            pass
    return "subagent"


def append_entry(project_dir, entry):
    """Append one JSON line. A single O_APPEND write, under a lock where available."""
    path = pp.plan_path(project_dir, LEDGER_NAME, plan=PLAN)
    data = (json.dumps(entry, ensure_ascii=False) + "\n").encode("utf-8")
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        if fcntl is not None:
            fcntl.flock(fd, fcntl.LOCK_EX)
        os.write(fd, data)
    finally:
        os.close(fd)


# ---------------------------------------------------------------- hook


def cmd_hook(_args):
    try:
        event = json.load(sys.stdin)
    except Exception:  # noqa: BLE001
        return 0
    if not isinstance(event, dict) or event.get("hook_event_name") != "SubagentStop":
        return 0

    project_dir = os.environ.get("CLAUDE_PROJECT_DIR") or event.get("cwd") or os.getcwd()
    if not has_run(project_dir):
        return 0  # not a harness run, or no plan yet; say nothing, write nothing

    agent_type = event.get("agent_type")
    agent_id = event.get("agent_id")
    # Claude Code also fires SubagentStop for internal helpers with an empty type
    # and no transcript on disk. They are not components anyone can strip.
    if not isinstance(agent_type, str) or not agent_type or not isinstance(agent_id, str) or not agent_id:
        return 0

    transcript_path = event.get("agent_transcript_path")
    phase, sprint, round_ = run_position(project_dir)
    entry = {
        "ts": now_iso(),
        "agent": role_of(agent_type),
        "agentType": agent_type,
        "agentId": agent_id,
        "kind": agent_kind(transcript_path),
        "phase": phase,
        "sprint": sprint,
        "round": round_,
        "durationMs": None,
        "requests": None,
        "tokens": None,
        "models": [],
        "source": "transcript",
    }
    try:
        summary, confirmed = summarize_when_settled(transcript_path, event.get("last_assistant_message"))
        summary.pop("lastText", None)
        if summary["requests"] == 0:
            entry["note"] = "transcript held no API usage records"
        else:
            entry.update(summary)
            if not confirmed:
                entry["note"] = "final response not confirmed in the transcript; its request may be missing"
    except Exception as exc:  # noqa: BLE001 - recorded, never raised
        entry["note"] = f"transcript unreadable: {type(exc).__name__}"

    try:
        append_entry(project_dir, entry)
    except Exception:  # noqa: BLE001 - nowhere left to record it
        pass
    return 0


# ---------------------------------------------------------------- append


def cmd_append(args):
    project_dir = args.project_dir
    problem = pp.require_run(project_dir, PLAN)
    if problem:
        print(f"ledger: {problem}", file=sys.stderr)
        return 1
    phase, sprint, round_ = run_position(project_dir)
    entry = {
        "ts": now_iso(),
        "agent": args.agent,
        "agentType": None,
        "agentId": None,
        "kind": "external",
        "phase": args.phase if args.phase is not None else phase,
        "sprint": args.sprint if args.sprint is not None else sprint,
        "round": args.round if args.round is not None else round_,
        "durationMs": args.duration_ms,
        "requests": None,
        "tokens": None,
        "models": [],
        "source": "manual",
    }
    if args.note:
        entry["note"] = args.note
    append_entry(project_dir, entry)
    print(json.dumps(entry, ensure_ascii=False))
    return 0


# ---------------------------------------------------------------- report


def load_entries(project_dir):
    """(effective entries, unreadable line count). Last snapshot per agentId wins."""
    path = pp.plan_path(project_dir, LEDGER_NAME, plan=PLAN)
    ordered, by_id, unreadable = [], {}, 0
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                except ValueError:
                    unreadable += 1
                    continue
                if not isinstance(entry, dict) or not isinstance(entry.get("agent"), str):
                    unreadable += 1
                    continue
                agent_id = entry.get("agentId")
                if isinstance(agent_id, str) and agent_id:
                    if agent_id in by_id:
                        ordered[by_id[agent_id]] = entry
                    else:
                        by_id[agent_id] = len(ordered)
                        ordered.append(entry)
                else:
                    ordered.append(entry)
    return ordered, unreadable


def load_legacy(project_dir):
    """Entries from a schemaVersion 2 state.json `ledger` array, if any.

    Their `tokens` is the final-request figure the Agent tool reported, so they
    are counted for calls and wall time but kept out of every token total.
    """
    try:
        state = read_json(pp.plan_path(project_dir, "state.json", plan=PLAN))
    except Exception:  # noqa: BLE001
        return []
    legacy = state.get("ledger") if isinstance(state, dict) else None
    return [e for e in legacy if isinstance(e, dict)] if isinstance(legacy, list) else []


def empty_bucket():
    return {
        "calls": 0,
        "durationMs": 0,
        "tokens": {name: 0 for name, _ in TOKEN_FIELDS},
        "callsWithoutTokens": 0,
    }


def add_to(bucket, entry, count_tokens=True):
    bucket["calls"] += 1
    duration = entry.get("durationMs")
    if isinstance(duration, int) and not isinstance(duration, bool):
        bucket["durationMs"] += duration
    tokens = entry.get("tokens")
    if count_tokens and isinstance(tokens, dict):
        for name, _ in TOKEN_FIELDS:
            value = tokens.get(name)
            if isinstance(value, int) and not isinstance(value, bool):
                bucket["tokens"][name] += value
    elif entry.get("agent") not in EXTERNAL:
        bucket["callsWithoutTokens"] += 1


def finish(bucket):
    bucket["totalTokens"] = sum(bucket["tokens"].values())
    return bucket


def round_label(entry):
    """The row an entry belongs to in the per-round table."""
    phase = entry.get("phase") or "unknown"
    sprint, round_ = entry.get("sprint"), entry.get("round")
    if str(phase).startswith("final"):
        return f"final round {round_}" if round_ is not None else "final"
    if sprint is not None:
        return f"sprint {sprint} round {round_}" if round_ is not None else f"sprint {sprint}"
    return str(phase)  # planning


def step_label(entry):
    """The row an entry belongs to in the per-step table: what kind of work, done by whom."""
    return f"{entry.get('phase') or 'unknown'} — {entry.get('agent')}"


def wall_clock(entries):
    """Where the elapsed time of the run went, or None when no entry has a start and an end.

    An entry's `ts` is when its agent stopped and `durationMs` how long it ran,
    so each is an interval. Time covered by at least one interval is time spent
    in agents — counted once where agents ran side by side, which is what makes
    this differ from the sum of the wall-time column. What is left between
    intervals is the orchestrating session: its own turns, and the scripts it
    runs. A gap longer than PAUSE_MS is a pause and is kept apart.
    """
    intervals = []
    for entry in entries:
        end = parse_ts(entry.get("ts"))
        duration = entry.get("durationMs")
        if end is None or not isinstance(duration, int) or isinstance(duration, bool) or duration < 0:
            continue
        end_ms = int(end.timestamp() * 1000)
        intervals.append((end_ms - duration, end_ms))
    if not intervals:
        return None
    intervals.sort()
    merged = [list(intervals[0])]
    for start, end in intervals[1:]:
        if start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    gaps = [later[0] - earlier[1] for earlier, later in zip(merged, merged[1:])]
    pauses = [gap for gap in gaps if gap > PAUSE_MS]
    return {
        "elapsedMs": merged[-1][1] - merged[0][0],
        "inAgentsMs": sum(end - start for start, end in merged),
        "betweenAgentsMs": sum(gap for gap in gaps if gap <= PAUSE_MS),
        "pausedMs": sum(pauses),
        "pauses": len(pauses),
        "measuredCalls": len(intervals),
    }


def build_report(project_dir):
    entries, unreadable = load_entries(project_dir)
    legacy = load_legacy(project_dir)

    by_agent, by_round, by_step = {}, {}, {}
    total = empty_bucket()
    for entry in entries:
        add_to(by_agent.setdefault(entry["agent"], empty_bucket()), entry)
        add_to(total, entry)
        add_to(by_round.setdefault(round_label(entry), empty_bucket()), entry)
        add_to(by_step.setdefault(step_label(entry), empty_bucket()), entry)
    for entry in legacy:
        agent = entry.get("agent") if isinstance(entry.get("agent"), str) else "other"
        add_to(by_agent.setdefault(agent, empty_bucket()), entry, count_tokens=False)
        add_to(total, entry, count_tokens=False)

    order = list(ROLES) + list(EXTERNAL) + ["other"]
    agents = sorted(by_agent, key=lambda a: (order.index(a) if a in order else len(order), a))
    report = {
        "byAgent": {a: finish(by_agent[a]) for a in agents},
        "byRound": {k: finish(v) for k, v in by_round.items()},
        "byStep": {k: finish(v) for k, v in by_step.items()},
        "wallClock": wall_clock(entries),
        "total": finish(total),
        "evaluatorTokenShare": None,
        "entries": len(entries),
        "legacyEntries": len(legacy),
        "unreadableLines": unreadable,
    }
    if report["total"]["totalTokens"] > 0 and "harness-evaluator" in by_agent:
        report["evaluatorTokenShare"] = round(
            by_agent["harness-evaluator"]["totalTokens"] / report["total"]["totalTokens"], 4
        )
    return report


def fmt_duration(ms):
    seconds = int(round(ms / 1000))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}h{minutes:02d}m"
    if minutes:
        return f"{minutes}m{secs:02d}s"
    return f"{secs}s"


def fmt_tokens(n):
    return f"{n:,}"


def render(report):
    lines = []

    def table(title, first_column, rows):
        header = [first_column, "calls", "input", "cache write", "cache read", "output", "total tokens", "wall time"]
        lines.append(f"### {title}")
        lines.append("")
        lines.append("| " + " | ".join(header) + " |")
        lines.append("| " + " | ".join(["---"] * len(header)) + " |")
        for name, b in rows:
            external = name in EXTERNAL
            t = b["tokens"]
            cells = [name, str(b["calls"])]
            cells += ["—"] * 5 if external else [
                fmt_tokens(t["input"]), fmt_tokens(t["cacheWrite"]), fmt_tokens(t["cacheRead"]),
                fmt_tokens(t["output"]), fmt_tokens(b["totalTokens"]),
            ]
            cells.append(fmt_duration(b["durationMs"]))
            lines.append("| " + " | ".join(cells) + " |")
        lines.append("")

    if report["entries"] == 0 and report["legacyEntries"] == 0:
        return "The ledger is empty — no agent has finished in this run yet.\n"

    table("By agent", "agent", list(report["byAgent"].items()) + [("**total**", report["total"])])
    if report["byRound"]:
        table("By round", "round", list(report["byRound"].items()))
    if report.get("byStep"):
        # Which step makes a sprint long: slowest first.
        table("By step", "phase — agent",
              sorted(report["byStep"].items(), key=lambda item: -item[1]["durationMs"]))

    clock = report.get("wallClock")
    if clock:
        line = (
            f"Wall clock: {fmt_duration(clock['elapsedMs'] - clock['pausedMs'])} of work — "
            f"{fmt_duration(clock['inAgentsMs'])} in agents, "
            f"{fmt_duration(clock['betweenAgentsMs'])} between agents (the orchestrating session and its scripts)."
        )
        if clock["pauses"]:
            line += (
                f" {clock['pauses']} gap(s) of more than {PAUSE_MS // 60000} minutes, "
                f"{fmt_duration(clock['pausedMs'])} in all, are counted as pauses and left out."
            )
        lines.append(line)

    share = report["evaluatorTokenShare"]
    if share is not None:
        lines.append(f"Evaluator share of total tokens: {share * 100:.1f}%.")
    missing = report["total"]["callsWithoutTokens"]
    if missing:
        lines.append(
            f"{missing} call(s) have no token data and are missing from every token total — "
            "the transcript could not be read, or the entry predates the transcript-based ledger."
        )
    if report["legacyEntries"]:
        lines.append(
            f"{report['legacyEntries']} entry(ies) come from a schemaVersion 2 state.json. Their token "
            "figure was the agent's final request only, so they count toward calls and wall time but not tokens."
        )
    if report["unreadableLines"]:
        lines.append(f"{report['unreadableLines']} line(s) of ledger.jsonl could not be parsed and were skipped.")
    lines.append(
        "Token totals cover agents (subagents, workflow agents, teammates). The orchestrating "
        "session's own usage is not in the ledger."
    )
    return "\n".join(lines) + "\n"


def cmd_report(args):
    if not os.path.isdir(pp.harness_dir(args.project_dir)):
        print(f"ledger: {pp.harness_dir(args.project_dir)} does not exist", file=sys.stderr)
        return 1
    try:
        pp.plan_rel(args.project_dir, PLAN)
    except pp.NoPlan as exc:
        if PLAN is not None:
            print(f"ledger: {exc}", file=sys.stderr)
            return 1
        print("No plan yet, so nothing has been recorded.")
        return 0
    except ValueError as exc:
        print(f"ledger: {exc}", file=sys.stderr)
        return 1
    report = build_report(args.project_dir)
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        sys.stdout.write(render(report))
    return 0


def main():
    parser = argparse.ArgumentParser(description="crystal-harness cost ledger")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("hook", help="SubagentStop hook entry point; reads the event on stdin")

    p_append = sub.add_parser("append", help="record a non-agent component")
    p_append.add_argument("--agent", required=True, choices=EXTERNAL)
    p_append.add_argument("--duration-ms", type=int, default=None)
    p_append.add_argument("--phase", default=None, help="defaults to state.json's phase")
    p_append.add_argument("--sprint", type=int, default=None, help="defaults to state.json's currentSprint")
    p_append.add_argument("--round", type=int, default=None, help="defaults to state.json's currentRound")
    p_append.add_argument("--note", default=None)
    p_append.add_argument("--project-dir", default=os.getcwd())

    p_report = sub.add_parser("report", help="aggregate the ledger")
    p_report.add_argument("--json", action="store_true")
    p_report.add_argument("--plan", default=None, help="a finished plan's id, to report its ledger instead of the current plan's")
    p_report.add_argument("--project-dir", default=os.getcwd())

    args = parser.parse_args()
    global PLAN
    PLAN = getattr(args, "plan", None)
    commands = {"hook": cmd_hook, "append": cmd_append, "report": cmd_report}
    return commands[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
