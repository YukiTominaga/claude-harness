#!/usr/bin/env python3
"""Regression tests for plans (scripts/plans.py, scripts/plan_paths.py).

A plan is one unit of development with a directory of its own. What can go
wrong is quiet: a record written into the wrong plan, a finished plan an agent
can still edit, a new plan started over one that is half built, or a run from
before plans existed that stops working. Each is tested here, across the
scripts that resolve "the current plan".

No framework — run it directly:

    python3 crystal-harness/scripts/test_plans.py

Exits 0 when every case passes, 1 otherwise.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
FAILURES = []
COUNT = 0


def script(name):
    return os.path.join(HERE, name)


def check(name, condition, detail=""):
    global COUNT
    COUNT += 1
    if not condition:
        FAILURES.append(name)
    print(f"{'PASS' if condition else 'FAIL'}  {name}{'' if condition else '  <- ' + str(detail)}")


def run(root, name, *args, stdin=None):
    return subprocess.run(["python3", script(name), *args, "--project-dir", root],
                          capture_output=True, text=True, input=stdin)


def write(root, rel, content):
    path = os.path.join(root, *rel.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content if isinstance(content, str) else json.dumps(content))
    return path


def read_json(root, rel):
    with open(os.path.join(root, *rel.split("/")), "r", encoding="utf-8") as f:
        return json.load(f)


def exists(root, rel):
    return os.path.exists(os.path.join(root, *rel.split("/")))


def initialized():
    """A project as /crystal-harness:init leaves it: a config, an empty plan index."""
    root = tempfile.mkdtemp(prefix="plans-test-")
    write(root, ".harness/config.json", {"harness": {}})
    write(root, ".harness/plans.json", {"schemaVersion": 1, "current": None, "plans": []})
    return root


def legacy(state):
    """A run started before 0.23.0: one plan, directly in .harness/."""
    root = tempfile.mkdtemp(prefix="plans-test-")
    write(root, ".harness/config.json", {"harness": {}})
    write(root, ".harness/state.json", state)
    return root


def set_state(root, plan, **fields):
    rel = f".harness/plans/{plan}/state.json"
    state = read_json(root, rel)
    state.update(fields)
    write(root, rel, state)


def guard(root, agent, path):
    event = {"agent_type": agent, "cwd": root, "tool_name": "Write", "tool_input": {"file_path": path}}
    proc = subprocess.run(["python3", script("guard_harness_artifacts.py")], input=json.dumps(event),
                          capture_output=True, text=True, cwd=root)
    if proc.returncode != 0:
        return f"exit {proc.returncode}"
    return json.loads(proc.stdout)["hookSpecificOutput"]["permissionDecision"] if proc.stdout.strip() else "allow"


def session_start(root):
    proc = subprocess.run(["python3", script("inject_harness_context.py")],
                          input=json.dumps({"hook_event_name": "SessionStart", "cwd": root}),
                          capture_output=True, text=True, cwd=root)
    return json.loads(proc.stdout)["hookSpecificOutput"]["additionalContext"] if proc.stdout.strip() else ""


def main():
    roots = []
    try:
        # ------------------------------------------------ init
        root = tempfile.mkdtemp(prefix="plans-test-")
        roots.append(root)
        check("init without a config is refused", run(root, "plans.py", "init").returncode == 1)
        write(root, ".harness/config.json", {"harness": {}})
        proc = run(root, "plans.py", "init")
        check("init writes an empty index",
              proc.returncode == 0 and read_json(root, ".harness/plans.json") == {"schemaVersion": 1, "current": None, "plans": []},
              proc.stderr)
        run(root, "plans.py", "new", "--slug", "first", "--idea", "x")
        proc = run(root, "plans.py", "init")
        check("init again leaves an existing index alone",
              proc.returncode == 0 and read_json(root, ".harness/plans.json")["current"] == "01-first", proc.stdout)

        # ------------------------------------------------ before the first plan
        root = initialized()
        roots.append(root)
        proc = run(root, "plans.py", "current")
        check("no plan yet: current exits 3", proc.returncode == 3, proc.stderr)
        proc = run(root, "plans.py", "check")
        check("no plan yet: check says first", proc.stdout.startswith("first\n"), proc.stdout)
        proc = run(root, "backlog.py", "add", "--text", "export to CSV")
        check("no plan yet: a backlog item is refused, not written somewhere",
              proc.returncode == 1 and "no plan yet" in proc.stderr and not exists(root, ".harness/backlog.jsonl"),
              proc.stderr)
        check("no plan yet: listing the backlog is empty, not an error", run(root, "backlog.py", "list").returncode == 0)
        check("no plan yet: the cost report is empty, not an error", run(root, "ledger.py", "report").returncode == 0)
        check("no plan yet: session start points at /plan", "no plan yet" in session_start(root))

        # ------------------------------------------------ the first plan
        proc = run(root, "plans.py", "new", "--slug", "Kanban Board", "--idea", "a kanban board")
        check("a slug that is not kebab-case is refused", proc.returncode == 1 and not exists(root, ".harness/plans"))
        proc = run(root, "plans.py", "new", "--slug", "kanban", "--idea", "  ")
        check("an empty idea is refused", proc.returncode == 1)
        proc = run(root, "plans.py", "new", "--slug", "kanban", "--idea", "a kanban board\nwith swimlanes")
        check("new prints the plan directory", proc.stdout.strip() == ".harness/plans/01-kanban", proc.stdout + proc.stderr)
        state = read_json(root, ".harness/plans/01-kanban/state.json")
        check("new writes a planning state for that plan",
              state["phase"] == "planning" and state["plan"] == "01-kanban" and state["sprints"] == []
              and state["finalRounds"] == [] and state["currentSprint"] is None, state)
        index = read_json(root, ".harness/plans.json")
        check("new makes the plan current and keeps the idea",
              index["current"] == "01-kanban" and index["plans"][0]["title"] == "a kanban board"
              and index["plans"][0]["idea"] == "a kanban board\nwith swimlanes", index)
        check("new creates the round directories and a journal",
              exists(root, ".harness/plans/01-kanban/sprints/.gitkeep") and exists(root, ".harness/plans/01-kanban/final/.gitkeep")
              and exists(root, ".harness/plans/01-kanban/journal.md"))
        check("current prints it", run(root, "plans.py", "current").stdout.strip() == ".harness/plans/01-kanban")

        proc = run(root, "plans.py", "check")
        check("a plan that has not started building: check says replan", proc.stdout.startswith("replan\n"), proc.stdout)
        proc = run(root, "plans.py", "new", "--slug", "other", "--idea", "something else")
        check("a second plan is refused while the first has not been built",
              proc.returncode == 1 and not exists(root, ".harness/plans/02-other"), proc.stderr)

        set_state(root, "01-kanban", phase="building", currentSprint=1, sprints=[{"index": 1, "status": "building"}])
        proc = run(root, "plans.py", "check")
        check("a plan being built: check says busy", proc.stdout.startswith("busy\n"), proc.stdout)
        proc = run(root, "plans.py", "new", "--slug", "other", "--idea", "something else")
        check("a second plan is refused while the first is being built",
              proc.returncode == 1 and "not finished" in proc.stderr and not exists(root, ".harness/plans/02-other"),
              proc.stderr)

        # ------------------------------------------------ records go to the current plan
        proc = run(root, "backlog.py", "add", "--text", "cards can be archived")
        check("a backlog item lands in the plan's backlog",
              proc.returncode == 0 and exists(root, ".harness/plans/01-kanban/backlog.jsonl")
              and not exists(root, ".harness/backlog.jsonl"), proc.stderr)
        proc = run(root, "reported_issues.py", "add", "--text", "dragging a card loses it")
        check("a reported issue lands in the plan's log",
              proc.returncode == 0 and exists(root, ".harness/plans/01-kanban/reported-issues.jsonl")
              and not exists(root, ".harness/reported-issues.jsonl"), proc.stderr)
        proc = run(root, "ledger.py", "append", "--agent", "codex-review", "--duration-ms", "1200")
        check("a ledger entry lands in the plan's ledger",
              proc.returncode == 0 and exists(root, ".harness/plans/01-kanban/ledger.jsonl")
              and not exists(root, ".harness/ledger.jsonl"), proc.stderr)
        write(root, ".harness/plans/01-kanban/sprints/01/proposals/generator.json",
              {"proposals": [{"text": "empty columns show a hint", "why": "the spec is silent on empty columns"}]})
        proc = run(root, "backlog.py", "collect", ".harness/plans/01-kanban/sprints/01")
        check("proposals are collected from the plan's round directory", proc.returncode == 0 and "BL-2" in proc.stdout,
              proc.stdout + proc.stderr)
        proc = run(root, "backlog.py", "collect", ".harness/sprints/01")
        check("a round directory outside the current plan is refused", proc.returncode == 1, proc.stdout)
        verdict = write(root, ".harness/plans/01-kanban/sprints/01/verdict.json", {
            "phase": "sprint", "sprint": 1, "round": 1, "overall": "fail",
            "blockingIssues": [{"id": "B-1", "summary": "drag loses the card"}], "nonBlockingIssues": []})
        proc = run(root, "rules.py", "record", verdict)
        check("a verdict's issues land in the plan's issue log",
              proc.returncode == 0 and exists(root, ".harness/plans/01-kanban/issues.jsonl")
              and not exists(root, ".harness/issues.jsonl"), proc.stderr)

        # ------------------------------------------------ the guard, one plan
        gen, ev = "crystal-harness:harness-generator", "crystal-harness:harness-evaluator"
        base = ".harness/plans/01-kanban"
        check("generator may not write the plan's verdict", guard(root, gen, f"{base}/sprints/01/verdict.json") == "deny")
        check("generator may not write the plan's spec", guard(root, gen, f"{base}/spec.md") == "deny")
        check("generator may not write the plan's state", guard(root, gen, f"{base}/state.json") == "deny")
        check("generator may not write the plan's backlog", guard(root, gen, f"{base}/backlog.jsonl") == "deny")
        check("generator may not write plans.json", guard(root, gen, ".harness/plans.json") == "deny")
        check("generator may not write directly into plans/", guard(root, gen, ".harness/plans/notes.md") == "deny")
        check("generator may write its notes in the plan", guard(root, gen, f"{base}/sprints/01/build-notes.md") == "allow")
        check("generator may write its own proposals in the plan",
              guard(root, gen, f"{base}/sprints/01/proposals/generator.json") == "allow")
        check("generator may not write the evaluator's proposals in the plan",
              guard(root, gen, f"{base}/sprints/01/proposals/evaluator.json") == "deny")
        check("generator may still write the product", guard(root, gen, "src/app.py") == "allow")
        check("evaluator may write the plan's verdict", guard(root, ev, f"{base}/sprints/01/verdict.json") == "allow")
        check("evaluator may not write the generator's notes in the plan",
              guard(root, ev, f"{base}/sprints/01/build-notes.md") == "deny")
        check("evaluator may not write the plan's spec", guard(root, ev, f"{base}/spec.md") == "deny")
        check("evaluator may not write plans.json", guard(root, ev, ".harness/plans.json") == "deny")
        check("evaluator may write scratch artifacts", guard(root, ev, ".harness/artifacts/shot.png") == "allow")
        check("investigator may write a diagnosis in the plan",
              guard(root, "harness-investigator", f"{base}/sprints/01/diagnosis/B-1/evidence.md") == "allow")
        check("a plan that does not exist is nobody's to write",
              guard(root, ev, ".harness/plans/09-ghost/final/01/verdict.json") == "deny")

        # ------------------------------------------------ the second plan
        set_state(root, "01-kanban", phase="done", sprints=[{"index": 1, "status": "passed"}],
                  finalRounds=[{"round": 1, "overall": "pass"}])
        check("a done plan: check says next", run(root, "plans.py", "check").stdout.startswith("next\n"))
        check("a done plan: session start says a further feature is its own plan",
              "its own plan" in session_start(root))
        proc = run(root, "plans.py", "new", "--slug", "kanban", "--idea", "again")
        check("a slug already used is refused", proc.returncode == 1 and "already exists" in proc.stderr, proc.stderr)
        proc = run(root, "plans.py", "new", "--slug", "csv-export", "--idea-file",
                   write(root, ".harness/artifacts/plan-idea.txt", "export boards to CSV"))
        check("the next plan is numbered after the last", proc.stdout.strip() == ".harness/plans/02-csv-export",
              proc.stdout + proc.stderr)
        check("the next plan is current", read_json(root, ".harness/plans.json")["current"] == "02-csv-export")
        state = read_json(root, ".harness/plans/02-csv-export/state.json")
        check("the next plan starts from sprint nothing", state["sprints"] == [] and state["phase"] == "planning", state)
        check("the first plan's records are untouched",
              read_json(root, ".harness/plans/01-kanban/state.json")["phase"] == "done"
              and exists(root, ".harness/plans/01-kanban/backlog.jsonl"))

        listed = json.loads(run(root, "backlog.py", "list", "--json").stdout)
        check("the new plan's backlog starts empty", listed["items"] == [], listed)
        listed = json.loads(run(root, "backlog.py", "list", "--json", "--plan", "01-kanban").stdout)
        check("the first plan's backlog is still readable by name", len(listed["items"]) == 2, listed)
        listed = json.loads(run(root, "reported_issues.py", "list", "--json", "--plan", "01-kanban").stdout)
        check("the first plan's reported issues are readable by name", len(listed["issues"]) == 1, listed)
        listed = json.loads(run(root, "rules.py", "issues", "--json", "--plan", "01-kanban").stdout)
        check("the first plan's issue log is readable by name", listed["counts"]["total"] == 1, listed)
        check("the new plan's issue log starts empty",
              json.loads(run(root, "rules.py", "issues", "--json").stdout)["counts"]["total"] == 0)
        report = json.loads(run(root, "ledger.py", "report", "--json", "--plan", "01-kanban").stdout)
        check("the first plan's cost is readable by name", report["entries"] == 1, report)
        check("the new plan's cost starts at nothing",
              json.loads(run(root, "ledger.py", "report", "--json").stdout)["entries"] == 0)
        proc = run(root, "backlog.py", "list", "--plan", "07-nope")
        check("a plan that does not exist is an error, not an empty list", proc.returncode == 1, proc.stdout)

        proc = run(root, "backlog.py", "add", "--text", "CSV uses the board's column order")
        added = json.loads(run(root, "backlog.py", "list", "--json").stdout)["items"]
        check("a new item goes to the new plan and is numbered within it",
              proc.returncode == 0 and [i["id"] for i in added] == ["BL-1"], added)
        proc = run(root, "backlog.py", "collect", ".harness/plans/01-kanban/sprints/01")
        check("a finished plan's round directory is not collected from", proc.returncode == 1, proc.stdout)

        rows = json.loads(run(root, "plans.py", "list", "--json").stdout)
        check("list shows both plans, where each stands, and which is current",
              [(r["id"], r["phase"], r["current"]) for r in rows]
              == [("01-kanban", "done", False), ("02-csv-export", "planning", True)], rows)
        check("list counts a plan's passed sprints", rows[0]["sprintsPassed"] == 1 and rows[0]["finalRounds"] == 1, rows[0])
        text = run(root, "plans.py", "list").stdout
        check("list as text marks the current plan", "| → | 02-csv-export |" in text, text)

        # ------------------------------------------------ the guard, two plans
        check("evaluator may write the current plan's verdict",
              guard(root, ev, ".harness/plans/02-csv-export/final/01/verdict.json") == "allow")
        check("evaluator may not rewrite a finished plan's verdict",
              guard(root, ev, ".harness/plans/01-kanban/final/01/verdict.json") == "deny")
        check("generator may not write into a finished plan",
              guard(root, gen, ".harness/plans/01-kanban/sprints/01/build-notes.md") == "deny")
        check("the plan id is matched whatever its case",
              guard(root, ev, ".harness/plans/02-CSV-EXPORT/final/01/verdict.json") == "allow")
        write(root, ".harness/plans.json", "{not json")
        check("an unreadable plans.json lets no agent write into any plan",
              guard(root, ev, ".harness/plans/02-csv-export/final/01/verdict.json") == "deny")
        check("an unreadable plans.json is refused by the scripts", run(root, "plans.py", "current").returncode == 1)
        check("an unreadable plans.json is flagged at session start", "could not be" in session_start(root))

        # ------------------------------------------------ a run from before plans
        old = legacy({"schemaVersion": 3, "phase": "building", "currentSprint": 2, "currentRound": 1,
                      "sprints": [{"index": 1, "status": "passed"}, {"index": 2, "status": "building"}],
                      "finalRounds": [], "lastGoodCommit": None, "baseCommit": None})
        roots.append(old)
        check("legacy: the plan directory is .harness itself", run(old, "plans.py", "current").stdout.strip() == ".harness")
        proc = run(old, "backlog.py", "add", "--text", "one more thing")
        check("legacy: records still go where they always did",
              proc.returncode == 0 and exists(old, ".harness/backlog.jsonl"), proc.stderr)
        check("legacy: the guard still holds", guard(old, gen, ".harness/sprints/02/verdict.json") == "deny"
              and guard(old, ev, ".harness/sprints/02/verdict.json") == "allow")
        check("legacy: a round directory is still .harness/sprints/NN",
              run(old, "backlog.py", "collect", ".harness/sprints/02").returncode == 0)
        check("legacy: session start still finds the run", ".harness/state.json" in session_start(old))
        check("legacy: init is refused and writes no index",
              run(old, "plans.py", "init").returncode == 1 and not exists(old, ".harness/plans.json"))
        check("legacy, mid-run: check says busy", run(old, "plans.py", "check").stdout.startswith("busy\n"))
        proc = run(old, "plans.py", "migrate", "--slug", "kanban")
        check("legacy, mid-run: migrate is refused and moves nothing",
              proc.returncode == 1 and exists(old, ".harness/state.json") and not exists(old, ".harness/plans"), proc.stderr)
        proc = run(old, "plans.py", "new", "--slug", "next", "--idea", "x")
        check("legacy, mid-run: a new plan is refused", proc.returncode == 1, proc.stdout)
        proc = run(old, "backlog.py", "list", "--plan", "01-kanban")
        check("legacy: --plan is an error, there is only one", proc.returncode == 1, proc.stdout)

        state = read_json(old, ".harness/state.json")
        state.update(phase="done", finalRounds=[{"round": 1, "overall": "pass"}], baseCommit="abc123")
        write(old, ".harness/state.json", state)
        write(old, ".harness/spec.md", "# Kanban board\n\nA board.\n")
        write(old, ".harness/handoff.md", "# Handoff\n")
        write(old, ".harness/journal.md", "## earlier\n")
        write(old, ".harness/rules.json", {"rules": []})
        write(old, ".harness/sprints/01/contract.md", "# Sprint 1\n")
        write(old, ".harness/final/01/qa.md", "pass\n")
        check("legacy, done: check says migrate", run(old, "plans.py", "check").stdout.startswith("migrate\n"))
        proc = run(old, "plans.py", "new", "--slug", "next", "--idea", "x")
        check("legacy, done: new is refused until the run is migrated", proc.returncode == 1 and "migrate" in proc.stderr,
              proc.stderr)
        write(old, ".harness/split.json", {"builders": []})
        proc = run(old, "plans.py", "migrate", "--slug", "kanban")
        check("migrate is refused while a team build is active", proc.returncode == 1 and exists(old, ".harness/state.json"))
        os.remove(os.path.join(old, ".harness", "split.json"))
        proc = run(old, "plans.py", "migrate", "--slug", "kanban")
        check("migrate prints the plan directory", proc.stdout.strip() == ".harness/plans/01-kanban", proc.stdout + proc.stderr)
        moved = all(exists(old, f".harness/plans/01-kanban/{n}") for n in
                    ("state.json", "spec.md", "handoff.md", "journal.md", "backlog.jsonl",
                     "sprints/01/contract.md", "final/01/qa.md"))
        gone = not any(exists(old, f".harness/{n}") for n in
                       ("state.json", "spec.md", "handoff.md", "journal.md", "backlog.jsonl", "sprints", "final"))
        check("migrate moves the plan's files and leaves none behind", moved and gone)
        check("migrate leaves the project's files where they are",
              exists(old, ".harness/config.json") and exists(old, ".harness/rules.json"))
        index = read_json(old, ".harness/plans.json")
        check("migrate records the plan, titled from its spec",
              index["current"] == "01-kanban" and index["plans"][0]["title"] == "Kanban board"
              and index["plans"][0]["baseCommit"] == "abc123", index)
        state = read_json(old, ".harness/plans/01-kanban/state.json")
        check("migrate keeps the state and names the plan in it",
              state["phase"] == "done" and state["plan"] == "01-kanban" and len(state["sprints"]) == 2, state)
        check("the migrated backlog is the current plan's",
              len(json.loads(run(old, "backlog.py", "list", "--json").stdout)["items"]) == 1)
        check("migrate cannot be run twice", run(old, "plans.py", "migrate", "--slug", "again").returncode == 1)
        proc = run(old, "plans.py", "new", "--slug", "csv-export", "--idea", "export boards to CSV")
        check("after migrating, the next plan is 02", proc.stdout.strip() == ".harness/plans/02-csv-export", proc.stderr)

        # ------------------------------------------------ a legacy run that never started building
        fresh = legacy({"schemaVersion": 3, "phase": "contracting", "currentSprint": 1, "currentRound": None,
                        "sprints": [], "finalRounds": [], "lastGoodCommit": None})
        roots.append(fresh)
        check("legacy, not built yet: check says replan", run(fresh, "plans.py", "check").stdout.startswith("replan\n"))

        # ------------------------------------------------ not a harness project
        bare = tempfile.mkdtemp(prefix="plans-test-")
        roots.append(bare)
        check("no .harness: current exits 1", run(bare, "plans.py", "current").returncode == 1)
        check("no .harness: check exits 1", run(bare, "plans.py", "check").returncode == 1)
        check("no .harness: new is refused and creates nothing",
              run(bare, "plans.py", "new", "--slug", "x", "--idea", "x").returncode == 1 and not exists(bare, ".harness"))
        check("no .harness: session start says nothing", session_start(bare) == "")
        check("no .harness: the guard lets a harness agent write the product",
              guard(bare, gen, "src/app.py") == "allow")
    finally:
        for root in roots:
            shutil.rmtree(root, ignore_errors=True)

    print()
    if FAILURES:
        print(f"{len(FAILURES)} failing case(s): {', '.join(FAILURES)}")
        return 1
    print(f"all {COUNT} plan cases pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
