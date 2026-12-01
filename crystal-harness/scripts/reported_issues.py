#!/usr/bin/env python3
"""Reported issues: defects the human found by using the product.

The issue log (`issues.jsonl`) holds what evaluators found. A person using the
product finds things too, and until now had no way to say so: the backlog is for
what the spec does not cover, and a defect is the opposite — the spec covers it
and the product falls short. Nothing changes in `spec.md` for a defect; the
product has to change.

A report rides along with the next build. It is handed to the generator as work
that has to be done and to the evaluator as something that has to be checked, and
the next verdict must say of every handed report what became of it:

- `fixed`    — the evaluator exercised the behaviour and it is right now;
- `present`  — it is still wrong. That is a blocking issue: the round fails;
- `returned` — it is not something the round can fix: the behaviour is what the
               spec says (a change of mind is a backlog item, not a defect), the
               report cannot be told apart from correct behaviour, or it cannot
               be exercised in this verification mode. It goes back to the human.

The human's word that something is broken is where this starts; whether it is
fixed is still the evaluator's finding, never the generator's claim.

- `add` records a report, in the human's words.
- `hand` writes the open reports to `<round dir>/reported-issues.json` before a
  build. `validate_verdict.py --reported` then requires the round's verdict to
  account for every one of them.
- `record` appends what a validated verdict said about each.
- `withdraw` records that the human took a report back.
- `list` says where every report stands. Nothing stores a status; it is derived
  from the log.

The file, `.harness/reported-issues.jsonl`, is JSON Lines and append-only — it is
written from `/crystal-harness:issue` while a build may be running elsewhere, so
nothing ever rewrites it.

Usage:
    reported_issues.py add --text-file .harness/artifacts/reported-issue.txt
    reported_issues.py hand --out .harness/sprints/03/reported-issues.json
    reported_issues.py record .harness/sprints/03/verdict.json
    reported_issues.py withdraw H-2 [--note-file …]
    reported_issues.py list [--status open] [--json]
"""

import argparse
import datetime
import hashlib
import json
import os
import re
import subprocess
import sys

try:
    import fcntl
except ImportError:  # Windows: appends are still single write() calls
    fcntl = None

LOG = os.path.join(".harness", "reported-issues.jsonl")
REPORT_ID = re.compile(r"^H-[0-9]+$")
SCOPE = "human"
RESULTS = ("fixed", "present", "returned")
STATUS_ORDER = ("open", "returned", "resolved", "withdrawn")
MAX_TEXT = 4000


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def fail(message):
    print(f"reported-issues: {message}", file=sys.stderr)
    return 1


def read_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def harness_dir(project_dir):
    return os.path.join(project_dir, ".harness")


def require_run(project_dir):
    if not os.path.isfile(os.path.join(harness_dir(project_dir), "state.json")):
        return f"{harness_dir(project_dir)}/state.json does not exist — this is not a harness run"
    return None


def run_position(project_dir):
    """(phase, sprint, round) from state.json, each None when unavailable."""
    try:
        state = read_json(os.path.join(harness_dir(project_dir), "state.json"))
    except Exception:  # noqa: BLE001
        return None, None, None
    if not isinstance(state, dict):
        return None, None, None

    def int_or_none(value):
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    phase = state.get("phase") if isinstance(state.get("phase"), str) else None
    return phase, int_or_none(state.get("currentSprint")), int_or_none(state.get("currentRound"))


def head_commit(project_dir):
    try:
        proc = subprocess.run(["git", "-C", project_dir, "rev-parse", "HEAD"], capture_output=True, text=True)
        return proc.stdout.strip() if proc.returncode == 0 and proc.stdout.strip() else None
    except OSError:
        return None


def ref_of(report_id):
    """How a report is named outside this log, beside `sprint-02/B-1` and `final/B-1`."""
    return f"{SCOPE}/{report_id}"


def fingerprint(text):
    normal = " ".join(str(text).casefold().split())
    return hashlib.sha1(normal.encode("utf-8")).hexdigest()[:12]


def clean_text(value, limit=MAX_TEXT):
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text if text and len(text) <= limit else None


def text_argument(inline, path, name):
    """The value of `--<name>` or of the file `--<name>-file` points at.

    A human's own words go through a file, not a shell argument: text holding a
    quote, a backtick or `$(…)` must reach the log as it was written, and must
    not be run. Returns (text or None, error or None).
    """
    if inline is not None and path is not None:
        return None, f"give --{name} or --{name}-file, not both"
    if path is None:
        return inline, None
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read(), None
    except (OSError, UnicodeDecodeError) as exc:
        return None, f"could not read {path}: {exc}"


# ---------------------------------------------------------------- the log


def load_log(project_dir):
    """(reports, results, withdrawals), in the order they were written."""
    path = os.path.join(project_dir, LOG)
    reports, results, withdrawals = [], [], []
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(entry, dict):
                    continue
                kind = entry.get("kind")
                if kind == "report" and isinstance(entry.get("id"), str) and REPORT_ID.match(entry["id"]):
                    reports.append(entry)
                elif kind == "result" and isinstance(entry.get("ref"), str) and entry.get("result") in RESULTS:
                    results.append(entry)
                elif kind == "withdrawn" and isinstance(entry.get("id"), str):
                    withdrawals.append(entry)
    return reports, results, withdrawals


def append_lines(project_dir, entries):
    if not entries:
        return
    path = os.path.join(project_dir, LOG)
    data = "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in entries).encode("utf-8")
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        if fcntl is not None:
            fcntl.flock(fd, fcntl.LOCK_EX)
        os.write(fd, data)
    finally:
        os.close(fd)


def round_label(entry):
    phase, sprint, round_ = entry.get("phase"), entry.get("sprint"), entry.get("round")
    if str(phase or "").startswith("final"):
        return f"final round {round_}" if round_ is not None else "the final assessment"
    if sprint is not None:
        return f"sprint {sprint}" + (f" round {round_}" if round_ is not None else "")
    return str(phase or "an unrecorded phase")


def report_state(project_dir):
    """One record per report, with the status the log supports.

    - `open`: nobody has shown it fixed. Handed to the next build.
    - `returned`: the last verdict that checked it sent it back to the human —
      not handed again; the human withdraws it, reports it again with more to go
      on, or asks for the change through the backlog.
    - `resolved`: the last verdict that checked it found the behaviour right.
    - `withdrawn`: the human took it back.

    The last result wins: a report found `present` after an earlier `fixed` is
    open again. A withdrawal is final.
    """
    reports, results, withdrawals = load_log(project_dir)
    last_result = {}
    for r in results:
        last_result[r["ref"]] = r
    withdrawn = {w["id"]: w for w in withdrawals}

    records = []
    for report in reports:
        report_id = report["id"]
        ref = ref_of(report_id)
        result = last_result.get(ref)
        if report_id in withdrawn:
            status = "withdrawn"
        elif result is None or result["result"] == "present":
            status = "open"
        else:
            status = "resolved" if result["result"] == "fixed" else "returned"
        records.append({
            "id": report_id,
            "ref": ref,
            "status": status,
            "text": report.get("text"),
            "reportedAt": report.get("ts"),
            "reportedAtCommit": report.get("commit"),
            "reportedDuring": round_label(report),
            "lastResult": None if result is None else {
                "result": result["result"],
                "evidence": result.get("evidence"),
                "issueId": result.get("issueId"),
                "where": round_label(result),
                "commit": result.get("commit"),
            },
            "note": withdrawn[report_id].get("note") if report_id in withdrawn else None,
            "fingerprint": report.get("fingerprint") or fingerprint(report.get("text") or ""),
        })
    return records


def count_state(records):
    return {status: sum(1 for r in records if r["status"] == status) for status in STATUS_ORDER}


def short(commit):
    return commit[:7] if isinstance(commit, str) and commit else "an unrecorded commit"


# ---------------------------------------------------------------- add


def cmd_add(args):
    project_dir = os.path.abspath(args.project_dir)
    problem = require_run(project_dir)
    if problem:
        return fail(problem)
    raw, error = text_argument(args.text, args.text_file, "text")
    if error:
        return fail(error)
    if raw is None:
        return fail("give the report with --text-file (or --text)")
    text = clean_text(raw)
    if text is None:
        return fail(f"the report must be a non-empty text of at most {MAX_TEXT} characters")

    records = report_state(project_dir)
    mark = fingerprint(text)
    for r in records:
        # Only an open report is a duplicate. One that was fixed and is seen again
        # came back; one that was returned and is made again is the human saying
        # the evaluator was wrong, or that the round can now check it. Both are new.
        if r["fingerprint"] == mark and r["status"] == "open":
            print(f"{r['ref']} already records this ({r['status']}); nothing added.")
            return 0
    highest = max((int(r["id"][2:]) for r in records), default=0)
    phase, sprint, round_ = run_position(project_dir)
    entry = {
        "kind": "report", "id": f"H-{highest + 1}", "ts": now_iso(), "text": text,
        "commit": head_commit(project_dir), "phase": phase, "sprint": sprint, "round": round_,
        "fingerprint": mark,
    }
    append_lines(project_dir, [entry])
    print(f"{ref_of(entry['id'])} recorded. It is handed to the next build, and the verdict after it has to "
          "say whether it is fixed.")
    return 0


# ---------------------------------------------------------------- hand


def cmd_hand(args):
    """Hand the open reports to a round: the generator fixes them, the evaluator checks each."""
    project_dir = os.path.abspath(args.project_dir)
    problem = require_run(project_dir)
    if problem:
        return fail(problem)
    issues = [
        {
            "ref": r["ref"],
            "text": r["text"],
            "reportedAt": r["reportedAt"],
            "reportedAtCommit": r["reportedAtCommit"],
            # What the last evaluator to look at it saw, when it was still there.
            "lastSeen": r["lastResult"],
        }
        for r in report_state(project_dir) if r["status"] == "open"
    ]
    if not issues:
        if os.path.exists(args.out):
            os.remove(args.out)  # never leave an earlier list to be read as this round's
        print("0 reported issue(s) to hand over.")
        return 0
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump({"issues": issues}, f, indent=2, ensure_ascii=False)
        f.write("\n")
    print(f"{len(issues)} reported issue(s) handed over: {', '.join(i['ref'] for i in issues)}")
    return 0


# ---------------------------------------------------------------- record


def cmd_record(args):
    """Append what a validated verdict said about each report it was handed."""
    project_dir = os.path.abspath(args.project_dir)
    problem = require_run(project_dir)
    if problem:
        return fail(problem)
    try:
        verdict = read_json(args.verdict)
    except Exception as exc:  # noqa: BLE001
        return fail(f"could not read {args.verdict}: {exc}")
    env = verdict.get("environment") if isinstance(verdict, dict) else None
    if not isinstance(env, dict):
        return fail(f"{args.verdict} is not a verdict")
    listed = env.get("reportedIssues")
    if listed is None:
        print("0 reported issue(s) in this verdict.")
        return 0
    if not isinstance(listed, list):
        return fail(f"{args.verdict}: environment.reportedIssues is not an array")

    reports, results, _ = load_log(project_dir)
    known = {ref_of(r["id"]) for r in reports}
    where = (verdict.get("phase"), verdict.get("sprint"), verdict.get("round"))
    already = {(r.get("phase"), r.get("sprint"), r.get("round"), r["ref"], r["result"]) for r in results}
    commit = head_commit(project_dir)
    lines, unknown = [], []
    for item in listed:
        if not isinstance(item, dict) or item.get("result") not in RESULTS or not isinstance(item.get("ref"), str):
            return fail(f"{args.verdict}: environment.reportedIssues has a malformed entry — validate the verdict first")
        if item["ref"] not in known:
            unknown.append(item["ref"])
            continue
        if (*where, item["ref"], item["result"]) in already:
            continue  # recording the same verdict twice adds nothing
        lines.append({
            "kind": "result", "ts": now_iso(), "ref": item["ref"], "result": item["result"],
            "evidence": item.get("evidence"), "issueId": item.get("issueId"),
            "phase": where[0], "sprint": where[1], "round": where[2], "commit": commit,
        })
    if unknown:
        return fail(f"{', '.join(unknown)} not in {LOG}; nothing recorded")
    append_lines(project_dir, lines)
    for line in lines:
        print(f"{line['ref']} {line['result']}")
    print(f"recorded {len(lines)} reported issue result(s)")
    return 0


# ---------------------------------------------------------------- withdraw


def cmd_withdraw(args):
    project_dir = os.path.abspath(args.project_dir)
    problem = require_run(project_dir)
    if problem:
        return fail(problem)
    records = {r["id"]: r for r in report_state(project_dir)}
    ids = [i[len(SCOPE) + 1:] if i.startswith(f"{SCOPE}/") else i for i in args.ids]
    errors = []
    for report_id in ids:
        if report_id not in records:
            errors.append(f"{report_id} is not a reported issue")
        elif records[report_id]["status"] == "withdrawn":
            errors.append(f"{report_id} is already withdrawn")
        elif records[report_id]["status"] == "resolved":
            errors.append(f"{report_id} is already resolved; there is nothing to withdraw")
    if errors:
        for line in errors:
            print(f"reported-issues: {line}", file=sys.stderr)
        return 1  # nothing is recorded unless every named report can be withdrawn
    raw_note, error = text_argument(args.note, args.note_file, "note")
    if error:
        return fail(error)
    note = clean_text(raw_note) if raw_note is not None else None
    append_lines(project_dir, [{"kind": "withdrawn", "ts": now_iso(), "id": i, "note": note} for i in ids])
    for report_id in ids:
        print(f"{ref_of(report_id)} withdrawn")
    return 0


# ---------------------------------------------------------------- list


def cmd_list(args):
    project_dir = os.path.abspath(args.project_dir)
    records = report_state(project_dir)
    counts = count_state(records)
    shown = [r for r in records if args.status is None or r["status"] == args.status]
    if args.json:
        print(json.dumps({"counts": counts, "issues": shown}, indent=2, ensure_ascii=False))
        return 0
    if not records:
        print(f"No reported issues recorded in {LOG}.")
        return 0
    # The first line stands on its own: it is what a run prints when it ends.
    print(f"{len(records)} reported issue(s): {counts['open']} open, {counts['returned']} returned to you, "
          f"{counts['resolved']} resolved, {counts['withdrawn']} withdrawn")
    headings = {
        "open": "Open — handed to the next build; the verdict after it has to say whether it is fixed",
        "returned": "Returned to you — the evaluator could not treat it as a defect. Withdraw it, report it "
                    "again with more to go on, or ask for the change with /crystal-harness:backlog",
        "resolved": "Resolved — an evaluator exercised the behaviour and found it right",
        "withdrawn": "Withdrawn",
    }
    for status in STATUS_ORDER:
        group = [r for r in shown if r["status"] == status]
        if not group:
            continue
        print(f"\n{headings[status]}")
        for r in group:
            print(f"  {r['ref']}  reported during {r['reportedDuring']} at {short(r['reportedAtCommit'])}")
            print(f"     {r['text']}")
            last = r["lastResult"]
            if last and status != "withdrawn":
                verb = {"fixed": "fixed", "present": "still present", "returned": "returned"}[last["result"]]
                tail = f" as {last['issueId']}" if last.get("issueId") else ""
                print(f"     {verb} in {last['where']} at {short(last['commit'])}{tail}: {last['evidence']}")
            if status == "withdrawn" and r["note"]:
                print(f"     note: {r['note']}")
    return 0


def main():
    parser = argparse.ArgumentParser(description="crystal-harness reported issues")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("add", help="record a defect the human reported")
    p.add_argument("--text", default=None)
    p.add_argument("--text-file", default=None, help="a file holding the report, verbatim")
    p.add_argument("--project-dir", default=os.getcwd())
    p = sub.add_parser("hand", help="write the open reports for a round")
    p.add_argument("--out", required=True)
    p.add_argument("--project-dir", default=os.getcwd())
    p = sub.add_parser("record", help="append what a validated verdict said about each report")
    p.add_argument("verdict")
    p.add_argument("--project-dir", default=os.getcwd())
    p = sub.add_parser("withdraw", help="record that the human took a report back")
    p.add_argument("ids", nargs="+")
    p.add_argument("--note", default=None)
    p.add_argument("--note-file", default=None, help="a file holding the human's reason, verbatim")
    p.add_argument("--project-dir", default=os.getcwd())
    p = sub.add_parser("list", help="where every report stands")
    p.add_argument("--status", choices=STATUS_ORDER, default=None)
    p.add_argument("--json", action="store_true")
    p.add_argument("--project-dir", default=os.getcwd())
    args = parser.parse_args()
    commands = {"add": cmd_add, "hand": cmd_hand, "record": cmd_record, "withdraw": cmd_withdraw, "list": cmd_list}
    return commands[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
