#!/usr/bin/env python3
"""Project rules: what this project's evaluator has learned to look for.

An evaluator starts every round knowing nothing about the rounds before it —
that is the point of a context reset — so a kind of defect it missed once it can
miss again. This script is the memory that survives the reset, kept as data and
applied by code:

- `record` appends every issue of a validated verdict to the plan's `issues.jsonl`,
  and one line for the round itself. A verdict file is overwritten by the next
  round; this log is what remains — and a round that raised nothing still has to
  leave a trace, or nobody can tell that it cleared what the round before it found.
- `issues` reads that log and says what became of each issue: still open, gone
  after a later round re-checked it, or simply not reported again.
- `carry` writes the issues nobody has shown fixed to
  `<sprint dir>/known-issues.json` before a sprint's contract is drafted.
  `validate_contract.py --known-issues` then requires the contract to say of each
  whether the sprint takes it or leaves it, and when a taken issue's criteria
  pass, `record` notes in the log that the sprint closed it.
- `candidates` reads that log and lists what has come back: an issue seen in two
  or more rounds, or one source file blamed by two or more distinct issues.
  These are candidates for a rule, nothing more. A human decides.
- `add` validates a rule the human approved and appends it to
  `.harness/rules.json`. A rule has a trigger that can be read from a diff —
  path globs and/or keywords in added lines — and a concrete check.
- `match` reads a round's diff and writes the rules whose trigger it hits to
  `<round dir>/rules-to-check.json`, before the evaluator is spawned.
  `validate_verdict.py --rules` then requires the verdict to account for every
  one of them.

Triggers exist so the checklist does not grow into something nobody reads: a
round is asked only about the rules its own diff touches.

Usage:
    rules.py record <plan>/final/02/verdict.json
    rules.py issues [--json]
    rules.py carry --sprint 3 --out <plan>/sprints/03/known-issues.json
    rules.py candidates [--json]
    rules.py add --file proposed-rule.json
    rules.py list
    rules.py match --base <commit> --out <plan>/final/02/rules-to-check.json
"""

import argparse
import datetime
import fnmatch
import json
import os
import re
import subprocess
import sys

import plan_paths as pp
import validate_contract

EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
# The issue log belongs to a plan; the rules drawn from it belong to the project
# and outlive every plan (scripts/plan_paths.py).
ISSUES = "issues.jsonl"
RULES = os.path.join(".harness", "rules.json")
# Set by `issues --plan <id>` and `candidates --plan <id>` to read a finished
# plan's log; None is the current plan.
PLAN = None
RULE_ID = re.compile(r"^R-[0-9]+$")


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def git(project_dir, *args):
    proc = subprocess.run(["git", "-C", project_dir, *args], capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr.strip() or proc.stdout.strip()}")
    return proc.stdout


def fail(message):
    print(f"rules: {message}", file=sys.stderr)
    return 1


# ---------------------------------------------------------------- identity
#
# An issue id means something only inside the rounds one evaluator can see: the
# rounds of one sprint, or the rounds of the final assessment. An evaluator reuses
# an id for a defect that survived from the round before it, and it never reads
# another sprint's verdict — so `B-1` in sprint 1 and `B-1` in sprint 2 are two
# issues that happen to share a label. Everything below keys on scope *and* id.
#
# A run can have more than one final assessment: when backlog items are built in
# new sprints after an assessment passed, the product is assessed again, by an
# evaluator that starts from the spec and has never seen the earlier assessment.
# Its `B-1` is not the first assessment's `B-1` either, so each assessment is a
# scope of its own — `final/B-1`, then `final-2/B-1`.


def round_key(entry):
    return (entry.get("phase"), entry.get("sprint"), entry.get("round"))


def assessment_of(entry):
    """Which final assessment a line belongs to. Lines written before there could
    be a second one carry no number and belong to the first."""
    value = entry.get("assessment")
    return value if type(value) is int and value >= 1 else 1


def scope_of(entry):
    if entry.get("phase") == "sprint":
        return ("sprint", entry.get("sprint"))
    return (entry.get("phase"), assessment_of(entry))


def scope_label(scope):
    phase, number = scope
    if phase == "sprint":
        return f"sprint-{number:02d}" if type(number) is int else f"sprint-{number}"
    label = str(phase or "final")
    return label if number == 1 else f"{label}-{number}"


def assessment_for_next_round(earlier):
    """The assessment a final round recorded now belongs to, from the log so far.

    Rounds are appended as they happen. If the last thing recorded was a final
    round, this one continues that assessment; if it was a sprint — or nothing —
    a new assessment starts. Derived from the log rather than passed in, so the
    orchestrator cannot file a round under the wrong one.
    """
    last = None
    highest = 0
    for entry in earlier:
        phase = entry.get("phase")
        if not isinstance(phase, str):
            continue
        last = entry
        if phase != "sprint":
            highest = max(highest, assessment_of(entry))
    if last is not None and last.get("phase") != "sprint":
        return assessment_of(last)
    return highest + 1


def issue_key(entry):
    return (scope_of(entry), entry["id"])


def issue_ref(entry):
    """How an issue is named outside its own verdict: `sprint-02/B-1`, `final/B-api-1`."""
    return f"{scope_label(scope_of(entry))}/{entry['id']}"


def round_order(value):
    return (0, value) if type(value) is int else (1, str(value))


# ---------------------------------------------------------------- record


def cmd_record(args):
    project_dir = os.path.abspath(args.project_dir)
    try:
        verdict = read_json(args.verdict)
    except Exception as exc:  # noqa: BLE001
        return fail(f"could not read {args.verdict}: {exc}")
    if not isinstance(verdict, dict) or not isinstance(verdict.get("blockingIssues"), list):
        return fail(f"{args.verdict} is not a verdict")
    try:
        commit = git(project_dir, "rev-parse", "HEAD").strip()
    except Exception:  # noqa: BLE001
        commit = None

    key = round_key(verdict)
    try:
        path = pp.plan_path(project_dir, ISSUES)
    except pp.NoPlan as exc:
        return fail(str(exc))
    kept = []
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                # Recording the same round twice replaces it rather than doubling it.
                if isinstance(entry, dict) and round_key(entry) != key:
                    kept.append(entry)

    # A final round is filed under its assessment; a sprint round needs no number.
    assessment = None if verdict.get("phase") == "sprint" else assessment_for_next_round(kept)
    stamp = {} if assessment is None else {"assessment": assessment}
    added = []
    for blocking, list_key in ((True, "blockingIssues"), (False, "nonBlockingIssues")):
        for issue in verdict.get(list_key) or []:
            if not isinstance(issue, dict) or not isinstance(issue.get("id"), str):
                continue
            cause = issue.get("cause") if isinstance(issue.get("cause"), dict) else {}
            added.append({
                "ts": now_iso(),
                "phase": verdict.get("phase"),
                "sprint": verdict.get("sprint"),
                "round": verdict.get("round"),
                **stamp,
                "commit": commit,
                "id": issue["id"],
                "blocking": blocking,
                "preExisting": issue.get("preExisting") is True,
                "dimension": issue.get("dimension"),
                "criterionId": issue.get("criterionId"),
                "summary": issue.get("summary"),
                # The next round overwrites the verdict these came from, so what a
                # later reader needs to try the issue again has to be kept here.
                "repro": issue.get("repro"),
                "observed": issue.get("observed"),
                "expected": issue.get("expected"),
                "file": cause.get("file"),
                "line": cause.get("line"),
                "mechanism": cause.get("mechanism"),
            })
    # The round itself, issues or none. Without it a round that raised nothing is
    # invisible, and so is the fact that it cleared the round before it.
    marker = {
        "kind": "round",
        "ts": now_iso(),
        "phase": verdict.get("phase"),
        "sprint": verdict.get("sprint"),
        "round": verdict.get("round"),
        **stamp,
        "commit": commit,
        "overall": verdict.get("overall"),
        "blocking": sum(1 for e in added if e["blocking"]),
        "nonBlocking": sum(1 for e in added if not e["blocking"]),
    }
    closed = closures_for(verdict, args.verdict, kept, commit)
    with open(path, "w", encoding="utf-8") as f:
        for entry in kept + [marker] + added + closed:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    for entry in closed:
        print(f"{entry['ref']} closed by {', '.join(entry['criteria'])}")
    where = f"sprint {key[1]}" if assessment is None else scope_label((key[0], assessment))
    print(f"recorded {len(added)} issue(s) for {where} round {key[2]}")
    return 0


def closures_for(verdict, verdict_path, earlier, commit):
    """Known issues this sprint's contract took, whose criteria all pass in this verdict.

    A sprint is handed the issues nobody has shown fixed and its contract says
    which it takes, naming the criteria that cover each. A taken issue is closed
    by the verdict in which every one of those criteria passes — which is the
    evaluator's finding, not the generator's claim.
    """
    if verdict.get("phase") != "sprint":
        return []
    contract = os.path.join(os.path.dirname(os.path.abspath(verdict_path)), "contract.md")
    try:
        with open(contract, "r", encoding="utf-8") as f:
            taken = validate_contract.taken_issues(f.read())
    except OSError:
        return []
    here = scope_of(verdict)
    # Only issues the log knows, raised somewhere other than this sprint.
    refs = {issue_ref(e) for e in earlier if isinstance(e.get("id"), str) and e.get("kind") is None and scope_of(e) != here}
    results = {c.get("id"): c.get("result") for c in verdict.get("criteria") or [] if isinstance(c, dict)}
    return [{
        "kind": "closure",
        "ts": now_iso(),
        "phase": verdict.get("phase"),
        "sprint": verdict.get("sprint"),
        "round": verdict.get("round"),
        "commit": commit,
        "ref": ref,
        "criteria": criteria,
    } for ref, criteria in taken.items()
        if ref in refs and criteria and all(results.get(c) == "pass" for c in criteria)]


# ---------------------------------------------------------------- reading the log


def load_log(project_dir):
    """The issue lines, the round lines and the closure lines of the plan's `issues.jsonl`."""
    issues, rounds, closures = [], [], []
    try:
        path = pp.plan_path(project_dir, ISSUES, plan=PLAN)
    except pp.NoPlan:
        if PLAN is not None:
            raise
        return issues, rounds, closures  # no plan yet: nothing has been recorded
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(entry, dict):
                    continue
                if entry.get("kind") == "round":
                    rounds.append(entry)
                elif entry.get("kind") == "closure":
                    closures.append(entry)
                elif isinstance(entry.get("id"), str):
                    issues.append(entry)
    return issues, rounds, closures


def load_issues(project_dir):
    return load_log(project_dir)[0]


# ---------------------------------------------------------------- issues

STATUS_ORDER = ("open", "unconfirmed", "resolved")


def issue_history(issues, rounds, closures=()):
    """One record per issue, saying only what the log can support.

    - `open`: the issue is in the latest recorded round of its scope.
    - `resolved`: it was blocking, and a later round of its scope does not have it.
      A re-check round re-verifies every earlier blocking issue by its repro and
      reuses the id if it survives, so its absence there is a finding. Or: a
      later sprint took it, and the criteria that sprint named for it pass in
      that sprint's latest verdict.
    - `unconfirmed`: it was non-blocking, and a later round does not have it.
      Nobody is asked to re-check a non-blocking issue, so its absence is not a fix.

    Returns the records and the number of rounds known only from their issue lines:
    a log written before round lines existed has no trace of a round that raised
    nothing, so an issue such a round cleared still reads as open.
    """
    known = {}  # scope -> {round: commit}
    marked = set()
    for r in rounds:
        known.setdefault(scope_of(r), {})[r.get("round")] = r.get("commit")
        marked.add(round_key(r))
    unmarked = set()
    by_issue = {}
    for e in issues:
        if round_key(e) not in marked:
            unmarked.add(round_key(e))
            known.setdefault(scope_of(e), {}).setdefault(e.get("round"), e.get("commit"))
        by_issue.setdefault(issue_key(e), []).append(e)

    # A closure counts while it is in the latest verdict of the sprint that made
    # it: if a later round of that sprint fails the criterion, the issue is back.
    closed = {}
    for c in closures:
        rounds_of = known.get(scope_of(c))
        if rounds_of and isinstance(c.get("ref"), str) and c.get("round") == max(rounds_of, key=round_order):
            closed[c["ref"]] = c

    history = []
    for (scope, issue_id), group in by_issue.items():
        group.sort(key=lambda e: round_order(e.get("round")))
        last = group[-1]
        later = sorted((r for r in known[scope] if round_order(r) > round_order(last.get("round"))), key=round_order)
        blocking = last.get("blocking") is True
        status = "open" if not later else "resolved" if blocking else "unconfirmed"
        gone_round, gone_commit = (later[0], known[scope][later[0]]) if later else (None, None)
        closure = closed.get(issue_ref(last)) if status != "resolved" else None
        if closure:
            status, gone_round, gone_commit = "resolved", None, closure.get("commit")
        history.append({
            "ref": issue_ref(last),
            "id": issue_id,
            "phase": scope[0],
            "sprint": scope[1] if scope[0] == "sprint" else None,
            "assessment": None if scope[0] == "sprint" else scope[1],
            "status": status,
            "blocking": blocking,
            "preExisting": any(e.get("preExisting") is True for e in group),
            "rounds": sorted({e.get("round") for e in group}, key=round_order),
            "firstCommit": group[0].get("commit"),
            "lastCommit": last.get("commit"),
            "goneInRound": gone_round,
            "goneAtCommit": gone_commit,
            "closedBy": {"scope": scope_label(scope_of(closure)), "round": closure.get("round"),
                         "criteria": closure.get("criteria") or []} if closure else None,
            "dimension": last.get("dimension"),
            "criterionId": last.get("criterionId"),
            "summary": last.get("summary"),
            "repro": last.get("repro"),
            "observed": last.get("observed"),
            "expected": last.get("expected"),
            "file": last.get("file"),
            "line": last.get("line"),
            "mechanism": last.get("mechanism"),
        })
    history.sort(key=lambda h: (
        STATUS_ORDER.index(h["status"]), not h["blocking"],
        h["phase"] != "sprint", round_order(h["sprint"] if h["phase"] == "sprint" else h["assessment"]), h["id"],
    ))
    return history, len(unmarked)


def count_history(history):
    return {
        "total": len(history),
        "openBlocking": sum(1 for h in history if h["status"] == "open" and h["blocking"]),
        "openNonBlocking": sum(1 for h in history if h["status"] == "open" and not h["blocking"]),
        "unconfirmed": sum(1 for h in history if h["status"] == "unconfirmed"),
        "resolved": sum(1 for h in history if h["status"] == "resolved"),
    }


def short(commit):
    return commit[:7] if isinstance(commit, str) and commit else "an unrecorded commit"


def cmd_issues(args):
    history, unmarked = issue_history(*load_log(os.path.abspath(args.project_dir)))
    counts = count_history(history)
    if args.json:
        print(json.dumps({"counts": counts, "unmarkedRounds": unmarked, "issues": history}, indent=2, ensure_ascii=False))
        return 0
    if not history:
        print(f"No issues recorded in {ISSUES}.")
        return 0
    # The first line stands on its own: it is what a run prints when it ends.
    print(f"{counts['total']} issue(s) recorded: {counts['openBlocking']} open blocking, "
          f"{counts['openNonBlocking']} open non-blocking, {counts['unconfirmed']} unconfirmed, "
          f"{counts['resolved']} resolved")
    headings = {
        "open": "Open — in the latest recorded round of its sprint, or of its final assessment",
        "unconfirmed": "Unconfirmed — non-blocking and not reported again. Nobody re-checks a "
                       "non-blocking issue, so this is not a fix",
        "resolved": "Resolved — gone when a later round re-checked it by its repro, or taken by a "
                    "later sprint whose criteria for it passed",
    }
    for status in STATUS_ORDER:
        group = [h for h in history if h["status"] == status]
        if not group:
            continue
        print(f"\n{headings[status]}")
        for h in group:
            rounds = ", ".join(str(r) for r in h["rounds"])
            seen = f"round{'s' if len(h['rounds']) > 1 else ''} {rounds}"
            if status == "open":
                fate = f"last at {short(h['lastCommit'])}"
            elif h["closedBy"]:
                by = h["closedBy"]
                fate = (f"taken by {by['scope']} as {', '.join(by['criteria'])}, "
                        f"passed in round {by['round']} at {short(h['goneAtCommit'])}")
            elif status == "resolved":
                fate = f"gone in round {h['goneInRound']} at {short(h['goneAtCommit'])}"
            else:
                fate = f"not in round {h['goneInRound']}"
            kind = "blocking" if h["blocking"] else "non-blocking"
            print(f"  {h['ref']}  {kind}{', pre-existing' if h['preExisting'] else ''}  {seen}; {fate}")
            print(f"     {h['summary']}")
            where = h["file"] or "not located"
            if h["file"] and h["line"] is not None:
                where += f":{h['line']}"
            print(f"     cause: {where} — {h['mechanism']}")
    if unmarked:
        print(f"\nNote: {unmarked} round(s) were recorded before the log kept a line per round "
              "(crystal-harness < 0.17.0). A later round that raised nothing left no trace then, "
              "so an issue it cleared can still read as open.")
    return 0


# ---------------------------------------------------------------- carry

CARRIED_FIELDS = ("ref", "status", "blocking", "preExisting", "rounds", "lastCommit", "dimension",
                  "summary", "repro", "observed", "expected", "file", "line", "mechanism")


def cmd_carry(args):
    """Hand a sprint the issues nobody has shown fixed, before its contract is drafted."""
    history, _ = issue_history(*load_log(os.path.abspath(args.project_dir)))
    carried = [
        {key: h[key] for key in CARRIED_FIELDS} for h in history
        if h["status"] != "resolved" and not (h["phase"] == "sprint" and h["sprint"] == args.sprint)
    ]
    report = {"sprint": args.sprint, "issues": carried}
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2, ensure_ascii=False)
        f.write("\n")
    blocking = sum(1 for h in carried if h["blocking"])
    print(f"{len(carried)} known issue(s) handed to sprint {args.sprint}: "
          f"{blocking} blocking, {len(carried) - blocking} non-blocking")
    return 0


# ---------------------------------------------------------------- candidates


def find_candidates(entries):
    by_issue, by_file = {}, {}
    for e in entries:
        by_issue.setdefault(issue_key(e), []).append(e)
        if isinstance(e.get("file"), str) and e["file"]:
            by_file.setdefault(e["file"], []).append(e)

    candidates = []
    for group in by_issue.values():
        # Rounds of the issue's own sprint (or of its final assessment): the same
        # id in another sprint or another assessment is another issue, not this one
        # coming back.
        rounds = {e.get("round") for e in group}
        if len(rounds) >= 2:
            last = group[-1]
            candidates.append({
                "kind": "recurring-issue",
                "reason": f"{issue_ref(last)} appeared in {len(rounds)} rounds",
                "issues": [issue_ref(last)],
                "files": sorted({e["file"] for e in group if e.get("file")}),
                "summary": last.get("summary"),
                "mechanism": last.get("mechanism"),
            })
    for file, group in by_file.items():
        refs = sorted({issue_ref(e) for e in group})
        if len(refs) >= 2:
            candidates.append({
                "kind": "repeat-offender-file",
                "reason": f"{len(refs)} distinct issues were traced to {file}",
                "issues": refs,
                "files": [file],
                "summary": "; ".join(sorted({str(e.get("summary")) for e in group}))[:600],
                "mechanism": "; ".join(sorted({str(e.get("mechanism")) for e in group}))[:600],
            })
    return candidates


def cmd_candidates(args):
    candidates = find_candidates(load_issues(os.path.abspath(args.project_dir)))
    if args.json:
        print(json.dumps(candidates, indent=2, ensure_ascii=False))
        return 0
    if not candidates:
        print("No candidates: nothing in this plan's issues.jsonl has come back yet.")
        return 0
    for i, c in enumerate(candidates, 1):
        print(f"{i}. [{c['kind']}] {c['reason']}")
        print(f"   issues: {', '.join(c['issues'])}   files: {', '.join(c['files']) or '—'}")
        print(f"   what happened: {c['summary']}")
        print(f"   why: {c['mechanism']}")
    return 0


# ---------------------------------------------------------------- rules file


def load_rules(project_dir):
    path = os.path.join(project_dir, RULES)
    if not os.path.isfile(path):
        return []
    data = read_json(path)
    if not isinstance(data, dict) or not isinstance(data.get("rules"), list):
        raise ValueError(f"{RULES} must be an object with a `rules` array")
    return data["rules"]


def validate_rule(rule):
    errors = []
    if not isinstance(rule, dict):
        return ["a rule must be a JSON object"]
    for key in ("title", "check"):
        if not isinstance(rule.get(key), str) or not rule[key].strip():
            errors.append(f"`{key}` must be a non-empty string")
    paths = rule.get("paths", [])
    keywords = rule.get("keywords", [])
    for key, value in (("paths", paths), ("keywords", keywords)):
        if not isinstance(value, list) or any(not isinstance(x, str) or not x.strip() for x in value):
            errors.append(f"`{key}` must be an array of non-empty strings")
    if isinstance(paths, list) and isinstance(keywords, list) and not paths and not keywords:
        errors.append(
            "a rule needs a trigger that can be read from a diff: at least one entry in `paths` "
            "(globs over changed files) or `keywords` (text in added lines). A rule that always "
            "applies is a line for the rubric, not a rule"
        )
    if isinstance(paths, list) and any(isinstance(p, str) and p.strip() in ("*", "**", "**/*") for p in paths):
        errors.append("`paths` must not match every file")
    origin = rule.get("origin", [])
    if not isinstance(origin, list) or any(not isinstance(x, str) for x in origin):
        errors.append("`origin` must be an array of issue ids")
    for key in rule:
        if key not in ("id", "title", "check", "paths", "keywords", "origin", "addedAt"):
            errors.append(f"unexpected key {key!r}")
    return errors


def cmd_add(args):
    project_dir = os.path.abspath(args.project_dir)
    try:
        proposed = read_json(args.file)
    except Exception as exc:  # noqa: BLE001
        return fail(f"could not read {args.file}: {exc}")
    proposed = proposed if isinstance(proposed, list) else [proposed]
    try:
        rules = load_rules(project_dir)
    except Exception as exc:  # noqa: BLE001
        return fail(str(exc))

    problems = []
    for i, rule in enumerate(proposed):
        problems += [f"rule {i + 1}: {e}" for e in validate_rule(rule)]
    if problems:
        for line in problems:
            print(f"invalid: {line}")
        return 1

    numbers = [int(r["id"][2:]) for r in rules if isinstance(r, dict) and RULE_ID.match(str(r.get("id")))]
    next_number = max(numbers, default=0) + 1
    for rule in proposed:
        entry = {
            "id": f"R-{next_number}",
            "title": rule["title"].strip(),
            "check": rule["check"].strip(),
            "paths": [p.strip() for p in rule.get("paths", [])],
            "keywords": [k.strip() for k in rule.get("keywords", [])],
            "origin": rule.get("origin", []),
            "addedAt": now_iso(),
        }
        rules.append(entry)
        print(f"added {entry['id']}: {entry['title']}")
        next_number += 1
    with open(os.path.join(project_dir, RULES), "w", encoding="utf-8") as f:
        json.dump({"rules": rules}, f, indent=2, ensure_ascii=False)
        f.write("\n")
    return 0


def cmd_list(args):
    try:
        rules = load_rules(os.path.abspath(args.project_dir))
    except Exception as exc:  # noqa: BLE001
        return fail(str(exc))
    if not rules:
        print("No rules yet.")
        return 0
    for rule in rules:
        trigger = "; ".join(filter(None, [
            "paths " + ", ".join(rule.get("paths", [])) if rule.get("paths") else "",
            "keywords " + ", ".join(rule.get("keywords", [])) if rule.get("keywords") else "",
        ]))
        print(f"{rule.get('id')}: {rule.get('title')}\n   when: {trigger}\n   check: {rule.get('check')}")
    return 0


# ---------------------------------------------------------------- match


def path_matches(pattern, path):
    pattern = pattern.replace("\\", "/")
    if fnmatch.fnmatchcase(path, pattern):
        return True
    # `src/api/**` should also match files directly inside and below src/api/.
    if pattern.endswith("/**") and (path + "/").startswith(pattern[:-2]):
        return True
    return False


def cmd_match(args):
    project_dir = os.path.abspath(args.project_dir)
    try:
        rules = load_rules(project_dir)
        base = EMPTY_TREE if args.base is None else git(project_dir, "rev-parse", f"{args.base}^{{commit}}").strip()
        head = git(project_dir, "rev-parse", "HEAD").strip()
        # The harness's own files are not the product: a rule's keyword sitting in
        # .harness/rules.json must not trigger that rule the moment it is added.
        product = ["--", ".", ":(exclude).harness"]
        changed = [p for p in git(project_dir, "diff", "--name-only", "-z", base, "HEAD", *product).split("\0") if p]
        added_lines = []
        if any(rule.get("keywords") for rule in rules if isinstance(rule, dict)):
            for line in git(project_dir, "diff", "-U0", base, "HEAD", *product).splitlines():
                if line.startswith("+") and not line.startswith("+++"):
                    added_lines.append(line[1:].casefold())
    except Exception as exc:  # noqa: BLE001
        if args.out and os.path.exists(args.out):
            os.remove(args.out)  # never leave an earlier round's list to be read as this one's
        return fail(str(exc))

    matched = []
    for rule in rules:
        if not isinstance(rule, dict) or not RULE_ID.match(str(rule.get("id"))):
            continue
        hit_paths = sorted({p for p in changed for pattern in rule.get("paths", []) if path_matches(pattern, p)})
        hit_keywords = sorted({k for k in rule.get("keywords", []) if any(k.casefold() in line for line in added_lines)})
        if hit_paths or hit_keywords:
            matched.append({
                "id": rule["id"],
                "title": rule.get("title"),
                "check": rule.get("check"),
                "origin": rule.get("origin", []),
                "matchedPaths": hit_paths,
                "matchedKeywords": hit_keywords,
            })
    report = {"base": base, "head": head, "rulesTotal": len(rules), "rules": matched}
    text = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text)
    sys.stdout.write(text)
    return 0


def main():
    parser = argparse.ArgumentParser(description="crystal-harness project rules")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("record")
    p.add_argument("verdict")
    p.add_argument("--project-dir", default=os.getcwd())
    p = sub.add_parser("issues")
    p.add_argument("--json", action="store_true")
    p.add_argument("--plan", default=None, help="a finished plan's id, to read its issue log instead of the current plan's")
    p.add_argument("--project-dir", default=os.getcwd())
    p = sub.add_parser("carry")
    p.add_argument("--sprint", type=int, required=True, help="the sprint about to be contracted")
    p.add_argument("--out", required=True)
    p.add_argument("--project-dir", default=os.getcwd())
    p = sub.add_parser("candidates")
    p.add_argument("--json", action="store_true")
    p.add_argument("--plan", default=None, help="a finished plan's id, to read its issue log instead of the current plan's")
    p.add_argument("--project-dir", default=os.getcwd())
    p = sub.add_parser("add")
    p.add_argument("--file", required=True, help="a JSON rule, or an array of rules, approved by the human")
    p.add_argument("--project-dir", default=os.getcwd())
    p = sub.add_parser("list")
    p.add_argument("--project-dir", default=os.getcwd())
    p = sub.add_parser("match")
    p.add_argument("--base", default=None)
    p.add_argument("--out", default=None)
    p.add_argument("--project-dir", default=os.getcwd())
    args = parser.parse_args()
    global PLAN
    PLAN = getattr(args, "plan", None)
    commands = {"record": cmd_record, "issues": cmd_issues, "carry": cmd_carry, "candidates": cmd_candidates, "add": cmd_add, "list": cmd_list, "match": cmd_match}
    try:
        return commands[args.command](args)
    except pp.NoPlan as exc:
        return fail(str(exc))


if __name__ == "__main__":
    sys.exit(main())
