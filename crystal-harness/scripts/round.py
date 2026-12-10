#!/usr/bin/env python3
"""The mechanical steps around a QA round, in one command each.

A round used to cost the orchestrating session a dozen turns that decided
nothing: run the codex review, wait, run the test-changes report, run the rule
match, validate the verdict, record its issues, record what it said of the
human's reports, collect proposals, copy the scores into state.json, count how
often each blocking issue has come back, look the round up in the ledger. Each
turn re-reads a long conversation, and the codex review was waited for while
nothing else ran. None of that is judgement, so none of it needs a model.

    round.py settings
        What config.json asks for, resolved: which rounds use the browser,
        whether contracts are reviewed, and the effort/model per step.

    round.py before-qa --round-dir <plan>/sprints/NN --base <commit>
        The evidence an evaluator is handed: the codex review, the test-changes
        report and the project rules the diff triggers — gathered at the same
        time, not one after another. Never blocks a round: exit 0 whatever
        each of them said.

    round.py after-qa --round-dir <plan>/sprints/NN
        Validates verdict.json. If it is valid: records its issues, what it
        said of the human's reports and the proposals beside it; appends the
        round's summary to state.json; updates the count of how often each
        blocking issue has come back; and prints the round's report with the
        stopping rules that now hold.
        Exit 0: recorded. Exit 2: the verdict was rejected and NOTHING was
        recorded — the lines printed are the list to send back.

What this script does not do is move the run. `phase`, `currentRound`, a
sprint's `status` and `revisions`, the handoff and every decision about what
happens next stay with the orchestrating command: this records what a verdict
said, and the command acts on it.

Exit 1 means the command could not run at all (no plan, not a round directory,
an unreadable config.json).
"""

import argparse
import concurrent.futures
import datetime
import json
import os
import subprocess
import sys
import time

import plan_paths as pp
import settings

HERE = os.path.dirname(os.path.abspath(__file__))
SCORE_KEYS = ("productDepth", "functionality", "design", "originality", "craft", "codeQuality")
SCORE_NAMES = {
    "productDepth": "product depth", "functionality": "functionality", "design": "design",
    "originality": "originality", "craft": "craft", "codeQuality": "code quality",
}
WAIVED_IN_HEADLESS = ("design", "originality", "craft")
EVIDENCE = ("codex-review.md", "test-changes.json", "rules-to-check.json")
DEFAULT_MAX_REVISIONS = 5
DEFAULT_MAX_FINAL_ROUNDS = 5


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def fail(message):
    print(f"round: {message}", file=sys.stderr)
    return 1


def read_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def write_json_atomic(path, value):
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(json.dumps(value, indent=2, ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def run_script(name, *args, cwd):
    """(exit code, stdout, stderr, milliseconds) of one of the plugin's scripts."""
    started = time.monotonic()
    proc = subprocess.run(
        [sys.executable, os.path.join(HERE, name), *args],
        cwd=cwd, capture_output=True, text=True,
    )
    return proc.returncode, proc.stdout, proc.stderr, int((time.monotonic() - started) * 1000)


def last_line(text):
    lines = [line for line in text.strip().splitlines() if line.strip()]
    return lines[-1].strip() if lines else ""


def git_head(project_dir):
    proc = subprocess.run(["git", "-C", project_dir, "rev-parse", "HEAD"], capture_output=True, text=True)
    return proc.stdout.strip() if proc.returncode == 0 and proc.stdout.strip() else None


def product_unchanged_since(project_dir, base):
    """True when nothing outside .harness/ differs between `base` and HEAD."""
    proc = subprocess.run(
        ["git", "-C", project_dir, "diff", "--quiet", base, "HEAD", "--", ".", ":(exclude).harness"],
        capture_output=True, text=True,
    )
    return proc.returncode == 0


def locate(project_dir, round_dir):
    """(kind, 'NN', project-relative round dir, absolute round dir) or None."""
    located = pp.round_dir_parts(project_dir, round_dir)
    if located is None:
        return None
    kind, number = located
    return kind, number, pp.round_dir_rel(project_dir, round_dir), pp.plan_path(project_dir, kind, number)


def round_title(kind, number, state):
    if kind == "final":
        return f"final round {number}"
    current = state.get("currentRound") if isinstance(state, dict) else None
    return f"sprint {number} round {current}" if isinstance(current, int) else f"sprint {number}"


def append_journal(project_dir, heading, lines):
    """One journal entry. The journal is append-only; a failure to write it never fails the step."""
    try:
        path = pp.plan_path(project_dir, "journal.md")
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"\n## {now_iso()} — {heading}\n" + "\n".join(lines) + "\n")
    except Exception as exc:  # noqa: BLE001
        print(f"round: could not append to journal.md ({exc}) — add the lines above to it yourself")


# ---------------------------------------------------------------- settings


def cmd_settings(args):
    try:
        resolved = settings.resolve(os.path.abspath(args.project_dir))
    except settings.ConfigError as exc:
        return fail(str(exc))
    print(json.dumps(resolved, indent=2, ensure_ascii=False))
    return 0


# ---------------------------------------------------------------- before-qa


def cmd_before_qa(args):
    project_dir = os.path.abspath(args.project_dir)
    problem = pp.require_run(project_dir)
    if problem:
        return fail(problem)
    where = locate(project_dir, args.round_dir)
    if where is None:
        return fail(f"{args.round_dir} is not a round directory ({pp.round_dir_help(project_dir)}) of the current plan")
    kind, number, rel, absolute = where
    try:
        harness = settings.read_harness(project_dir)
    except settings.ConfigError as exc:
        return fail(str(exc))
    state = pp.read_state(project_dir) or {}
    os.makedirs(absolute, exist_ok=True)
    paths = {name: os.path.join(absolute, name) for name in EVIDENCE}

    # A final assessment's first round usually has no diff of its own: every
    # change was examined in its sprint. With nothing to examine, examine nothing
    # — and leave no earlier file behind to be read as this round's.
    if kind == "final" and args.base and product_unchanged_since(project_dir, args.base):
        for path in paths.values():
            if os.path.exists(path):
                os.remove(path)
        line = f"Nothing outside .harness/ changed since {args.base[:12]}: no codex review, test-changes report or rule match for this round."
        print(line)
        append_journal(project_dir, f"{round_title(kind, number, state)} — evidence before QA", [line])
        return 0

    codex = harness.get("codexReview", "auto")
    jobs = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        if codex is not False and args.base:
            codex_args = ["--out", paths["codex-review.md"], "--scope", "branch", "--base", args.base, "--cwd", project_dir]
            if codex is True:
                codex_args.append("--required")
            jobs["codex"] = pool.submit(run_script, "codex_review.py", *codex_args, cwd=project_dir)
        base = ["--base", args.base] if args.base else []
        jobs["tests"] = pool.submit(
            run_script, "test_changes.py", *base, "--out", paths["test-changes.json"], "--repo", project_dir, cwd=project_dir)
        jobs["rules"] = pool.submit(
            run_script, "rules.py", "match", *base, "--out", paths["rules-to-check.json"], "--project-dir", project_dir,
            cwd=project_dir)
    results = {name: job.result() for name, job in jobs.items()}

    lines = []
    if codex is False:
        lines.append("Codex review: off (harness.codexReview is false).")
    elif "codex" not in results:
        if os.path.exists(paths["codex-review.md"]):
            os.remove(paths["codex-review.md"])
        lines.append("Codex review: not run — no base commit to review against.")
    else:
        code, out, err, ms = results["codex"]
        if code == 0:
            lines.append(f"Codex review: {last_line(out) or 'written'} ({ms // 1000}s).")
        elif code == 3:
            lines.append(f"Codex review: not available — {last_line(err) or 'the codex plugin is not installed or not authenticated'}. Not a failure.")
        else:
            lines.append(f"Codex review: FAILED — {last_line(err) or 'no reason given'} ({ms // 1000}s). The round goes on without it.")
        if code in (0, 1):
            # Not an agent, so no hook records it. A component left out of the
            # ledger is one nobody can decide to strip.
            run_script("ledger.py", "append", "--agent", "codex-review", "--duration-ms", str(ms),
                       "--project-dir", project_dir, cwd=project_dir)

    code, _out, err, _ms = results["tests"]
    if code == 0 and os.path.isfile(paths["test-changes.json"]):
        try:
            report = read_json(paths["test-changes.json"])
        except Exception:  # noqa: BLE001
            report = {}
        if report.get("weakened"):
            reasons = report.get("reasons") or []
            lines.append(f"Test changes: the round WEAKENED its tests ({len(reasons)} reason(s)); judging that is the evaluator's.")
        else:
            lines.append("Test changes: report written, suite not weakened.")
    else:
        lines.append(f"Test changes: no report — {last_line(err) or 'git could not produce the diff'}.")

    code, _out, err, _ms = results["rules"]
    if code == 0 and os.path.isfile(paths["rules-to-check.json"]):
        try:
            report = read_json(paths["rules-to-check.json"])
        except Exception:  # noqa: BLE001
            report = {}
        lines.append(f"Project rules: {len(report.get('rules') or [])} of {report.get('rulesTotal', 0)} triggered by this diff.")
    else:
        lines.append(f"Project rules: no list — {last_line(err) or 'the diff or rules.json could not be read'}.")

    present = [f"{rel}/{name}" for name in EVIDENCE if os.path.isfile(paths[name])]
    lines.append("Evidence for the evaluator: " + (", ".join(present) if present else "none") + ".")
    print("\n".join(lines))
    append_journal(project_dir, f"{round_title(kind, number, state)} — evidence before QA", lines)
    return 0


# ---------------------------------------------------------------- after-qa


def fmt_score(value):
    return "–" if value is None else str(value)


def score_line(scores, previous, mode):
    parts = []
    for key in SCORE_KEYS:
        value = scores.get(key) if isinstance(scores, dict) else None
        if mode == "headless" and key in WAIVED_IN_HEADLESS and value is None:
            parts.append(f"{SCORE_NAMES[key]} waived")
            continue
        text = f"{SCORE_NAMES[key]} {fmt_score(value)}"
        if isinstance(previous, dict):
            text += f" (was {fmt_score(previous.get(key))})"
        parts.append(text)
    return ", ".join(parts)


def summaries_for(state, kind, number):
    """The verdict-summary list this round belongs to, created if absent."""
    if kind == "final":
        if not isinstance(state.get("finalRounds"), list):
            state["finalRounds"] = []
        return state["finalRounds"]
    if not isinstance(state.get("sprints"), list):
        state["sprints"] = []
    for sprint in state["sprints"]:
        if isinstance(sprint, dict) and sprint.get("index") == int(number):
            if not isinstance(sprint.get("verdicts"), list):
                sprint["verdicts"] = []
            return sprint["verdicts"]
    # A verdict for a sprint state.json never listed is still a verdict: losing
    # its scores to a missing entry would be worse than adding the entry.
    state["sprints"].append({"index": int(number), "status": "qa", "verdicts": []})
    return state["sprints"][-1]["verdicts"]


def sprint_entry(state, number):
    for sprint in state.get("sprints") or []:
        if isinstance(sprint, dict) and sprint.get("index") == int(number):
            return sprint
    return None


def assessment_of_round(project_dir, round_number):
    """The assessment `rules.py record` filed this final round under, read back from the log."""
    found = None
    try:
        with open(pp.plan_path(project_dir, "issues.jsonl"), "r", encoding="utf-8") as f:
            for line in f:
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if (isinstance(entry, dict) and entry.get("kind") == "round" and entry.get("phase") == "final"
                        and entry.get("round") == round_number and isinstance(entry.get("assessment"), int)):
                    found = entry["assessment"]
    except OSError:
        return None
    return found


def ledger_line(project_dir, kind, number, state):
    """'tokens, wall time' for this round as ledger.py reports it, or None."""
    code, out, _err, _ms = run_script("ledger.py", "report", "--json", "--project-dir", project_dir, cwd=project_dir)
    if code != 0:
        return None
    try:
        by_round = json.loads(out).get("byRound") or {}
    except ValueError:
        return None
    current = state.get("currentRound")
    label = f"final round {int(number)}" if kind == "final" else f"sprint {int(number)} round {current}"
    bucket = by_round.get(label)
    if not isinstance(bucket, dict):
        return None
    seconds = int(round(bucket.get("durationMs", 0) / 1000))
    minutes, secs = divmod(seconds, 60)
    return f"{bucket.get('totalTokens', 0):,} tokens, {minutes}m{secs:02d}s of agent time in {bucket.get('calls', 0)} call(s) ({label})"


def stopping_rules(kind, number, state, harness, overall, fingerprints, summaries):
    """(stop lines, diagnose ids). Arithmetic only — acting on it is the orchestrator's."""
    stops, diagnose = [], []
    if overall != "fail":
        return stops, diagnose
    for issue_id, count in sorted(fingerprints.items()):
        if count >= 3:
            stops.append(f"{issue_id} has been a blocking issue in {count} verdicts in a row")
        elif count == 2 and harness.get("diagnoseRecurringIssues") is True:
            diagnose.append(issue_id)
    if kind == "sprints":
        sprint = sprint_entry(state, number) or {}
        revisions = sprint.get("revisions") if isinstance(sprint.get("revisions"), int) else 0
        limit = harness.get("maxRevisionsPerSprint", DEFAULT_MAX_REVISIONS)
        if isinstance(limit, int) and revisions + 1 > limit:
            stops.append(f"another revision would be revision {revisions + 1}, over maxRevisionsPerSprint ({limit})")
    else:
        mine = summaries[-1].get("assessment", 1)
        since = 0
        for entry in reversed(summaries):
            if entry.get("assessment", 1) != mine or entry.get("overall") == "pass":
                break
            since += 1
        limit = harness.get("maxFinalQaRounds", DEFAULT_MAX_FINAL_ROUNDS)
        if isinstance(limit, int) and since + 1 > limit:
            stops.append(
                f"this assessment has had {since} round(s) since it began or last passed; "
                f"another would exceed maxFinalQaRounds ({limit})"
            )
    modes = [entry.get("verificationMode") for entry in summaries[-2:]]
    if len(modes) == 2 and all(mode == "degraded" for mode in modes):
        stops.append("the last two verdicts were both degraded: browser verification was asked for and did not work")
    return stops, diagnose


def cmd_after_qa(args):
    project_dir = os.path.abspath(args.project_dir)
    problem = pp.require_run(project_dir)
    if problem:
        return fail(problem)
    where = locate(project_dir, args.round_dir)
    if where is None:
        return fail(f"{args.round_dir} is not a round directory ({pp.round_dir_help(project_dir)}) of the current plan")
    kind, number, rel, absolute = where
    try:
        harness = settings.read_harness(project_dir)
    except settings.ConfigError as exc:
        return fail(str(exc))
    state_path = pp.plan_path(project_dir, "state.json")
    try:
        state = read_json(state_path)
    except Exception as exc:  # noqa: BLE001
        return fail(f"could not read {state_path}: {exc}")
    if not isinstance(state, dict):
        return fail(f"{state_path} is not an object")

    verdict_path = os.path.join(absolute, "verdict.json")
    if not os.path.isfile(verdict_path):
        print(f"REJECTED  {rel}/verdict.json does not exist. If the evaluator handed it back, place it first "
              "(returned_files.py place); otherwise the round has no verdict yet.")
        return 2

    # 1. Validate, with every piece of evidence the round was given.
    flags = []
    for flag, name in (("--test-changes", "test-changes.json"), ("--rules", "rules-to-check.json"),
                       ("--reported", "reported-issues.json")):
        if os.path.isfile(os.path.join(absolute, name)):
            flags += [flag, os.path.join(absolute, name)]
    code, out, err, _ms = run_script("validate_verdict.py", verdict_path, *flags, cwd=project_dir)
    if code != 0:
        print(f"REJECTED  {rel}/verdict.json — nothing was recorded. Send this exact list back once:")
        print((out + err).strip())
        return 2
    verdict = read_json(verdict_path)
    expected_phase = "final" if kind == "final" else "sprint"
    misfiled = []
    if verdict.get("phase") != expected_phase:
        misfiled.append(f"$.phase: is {json.dumps(verdict.get('phase'))} in a {expected_phase} round directory")
    if kind == "sprints" and verdict.get("sprint") != int(number):
        misfiled.append(f"$.sprint: is {json.dumps(verdict.get('sprint'))} in the directory of sprint {int(number)}")
    if misfiled:
        print(f"REJECTED  {rel}/verdict.json — nothing was recorded. It is not this round's verdict:")
        print("\n".join(f"invalid: {line}" for line in misfiled))
        return 2

    # 2. Record what it said, where it outlives the next round's overwrite.
    notes = []
    for label, script, script_args in (
        ("issue log", "rules.py", ["record", verdict_path, "--project-dir", project_dir]),
        ("reported issues", "reported_issues.py", ["record", verdict_path, "--project-dir", project_dir]),
        ("proposals", "backlog.py", ["collect", absolute, "--project-dir", project_dir]),
    ):
        code, out, err, _ms = run_script(script, *script_args, cwd=project_dir)
        text = (out + err).strip()
        if code != 0 and not (script == "backlog.py" and code == 2):
            notes.append(f"{label}: FAILED (exit {code}) — {last_line(text) or 'no output'}. Run it by hand before going on.")
        else:
            notes.extend(f"{label}: {line}" for line in text.splitlines() if line.strip())

    # 3. The round's summary, and how often each blocking issue has now come back.
    summaries = summaries_for(state, kind, number)
    env = verdict.get("environment") if isinstance(verdict.get("environment"), dict) else {}
    mode = env.get("verificationMode")
    blocking = [i for i in verdict.get("blockingIssues") or [] if isinstance(i, dict)]
    blocking_ids = [i["id"] for i in blocking if isinstance(i.get("id"), str)]
    commit = git_head(project_dir)
    overall = verdict.get("overall")
    summary = {
        "round": verdict.get("round"),
        "overall": overall,
        "verificationMode": mode,
        "scores": verdict.get("scores"),
        "blockingCount": len(blocking),
        "commit": commit,
    }
    if kind == "final":
        summary["assessment"] = assessment_of_round(project_dir, verdict.get("round")) or (
            summaries[-1].get("assessment", 1) if summaries else 1)

    again = bool(summaries) and summaries[-1].get("round") == summary["round"] and (
        summaries[-1].get("overall") is None or summaries[-1].get("commit") == commit)
    already_counted = again and summaries[-1].get("overall") is not None
    previous = summaries[-2] if again and len(summaries) > 1 else (summaries[-1] if summaries and not again else None)
    if again:
        summaries[-1] = summary
    else:
        summaries.append(summary)

    old = state.get("repeatedIssueFingerprints")
    old = old if isinstance(old, dict) else {}
    if already_counted:
        fingerprints = old  # the same verdict recorded twice is not a second appearance
    elif overall == "fail":
        fingerprints = {i: (old.get(i) if isinstance(old.get(i), int) else 0) + 1 for i in blocking_ids}
    else:
        fingerprints = {}
    state["repeatedIssueFingerprints"] = fingerprints
    state["updatedAt"] = now_iso()
    write_json_atomic(state_path, state)

    # 4. The report: facts for the human, and the stopping rules that now hold.
    stops, diagnose = stopping_rules(kind, number, state, harness, overall, fingerprints, summaries)
    title = round_title(kind, number, state)
    lines = [f"{title}: {str(overall).upper()} — mode {mode}"]
    lines.append("Scores: " + score_line(verdict.get("scores"), (previous or {}).get("scores") if previous else None, mode))
    if previous and previous.get("verificationMode") not in (None, mode):
        lines.append(f"The previous round was graded in {previous.get('verificationMode')} mode: the two score lines are not comparable.")
    criteria = [c for c in verdict.get("criteria") or [] if isinstance(c, dict)]
    counts = {r: sum(1 for c in criteria if c.get("result") == r) for r in ("pass", "fail", "not_verified")}
    browser_only = sum(1 for c in criteria if c.get("result") == "not_verified" and c.get("browserOnly") is True)
    lines.append(
        f"Criteria: {counts['pass']} pass, {counts['fail']} fail, {counts['not_verified']} not verified"
        + (f" ({browser_only} of them browser-only)" if browser_only else "")
    )
    reproduced = sum(1 for i in blocking if i.get("verification") == "reproduced")
    checked = sum(1 for i in blocking if i.get("verification") in ("reproduced", "not_reproduced"))
    lines.append(
        f"Blocking issues: {len(blocking)}"
        + (f" ({reproduced} of {checked} independently reproduced)" if checked else "")
        + f"; non-blocking: {len(verdict.get('nonBlockingIssues') or [])}"
    )
    for issue in blocking:
        count = fingerprints.get(issue.get("id"))
        lines.append(f"  - {issue.get('id')}: {issue.get('summary')}" + (f" [verdict {count} in a row]" if count and count > 1 else ""))
    lines.append("Codex review: " + ("ran" if os.path.isfile(os.path.join(absolute, "codex-review.md")) else "none for this round"))
    test_changes = os.path.join(absolute, "test-changes.json")
    if os.path.isfile(test_changes):
        try:
            weakened = read_json(test_changes).get("weakened") is True
        except Exception:  # noqa: BLE001
            weakened = False
        lines.append("Tests: " + ("the round WEAKENED its tests" if weakened else "not weakened"))
    for item in env.get("reportedIssues") or []:
        if isinstance(item, dict):
            lines.append(f"Reported {item.get('ref')}: {item.get('result')}")
    cost = ledger_line(project_dir, kind, number, state)
    if cost:
        lines.append(f"Ledger: {cost}")
    lines.extend(notes)
    lines.extend(f"STOP: {reason}" for reason in stops)
    lines.extend(f"DIAGNOSE: {issue_id} has come back once — run the diagnose workflow before the next revision" for issue_id in diagnose)
    if already_counted:
        lines.append("This verdict was already recorded; its summary was replaced and nothing was counted twice.")
    print("\n".join(lines))
    append_journal(project_dir, f"{title} — verdict: {overall}", lines[1:])
    return 0


def main():
    parser = argparse.ArgumentParser(description="crystal-harness: the mechanical steps around a QA round")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("settings", help="what config.json asks for, resolved")
    p.add_argument("--project-dir", default=os.getcwd())
    p = sub.add_parser("before-qa", help="gather the evidence an evaluator is handed")
    p.add_argument("--round-dir", required=True)
    p.add_argument("--base", default=None, help="the commit the round started from")
    p.add_argument("--project-dir", default=os.getcwd())
    p = sub.add_parser("after-qa", help="validate a verdict and record what it said")
    p.add_argument("--round-dir", required=True)
    p.add_argument("--project-dir", default=os.getcwd())
    args = parser.parse_args()
    return {"settings": cmd_settings, "before-qa": cmd_before_qa, "after-qa": cmd_after_qa}[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
