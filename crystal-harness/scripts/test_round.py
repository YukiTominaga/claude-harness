#!/usr/bin/env python3
"""Regression tests for scripts/round.py and scripts/settings.py.

round.py took over steps the orchestrating command used to do by hand, one turn
each. Two of them are load-bearing and fail silently if they go wrong: a verdict
that was rejected must leave no trace in the logs or in state.json, and the count
of how often a blocking issue has come back is what the stopping rules read. And
settings.py decides which rounds use a browser — a setting it misread would turn
a configured check into one nobody ran.

No framework — run it directly:

    python3 crystal-harness/scripts/test_round.py

Exits 0 when every case passes, 1 otherwise.
"""

import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "round.py")
sys.path.insert(0, HERE)
import settings  # noqa: E402

PLAN = ".harness/plans/01-notes"
FAILURES = []
COUNT = 0


def check(name, condition, detail=""):
    global COUNT
    COUNT += 1
    if not condition:
        FAILURES.append(name)
    print(f"{'PASS' if condition else 'FAIL'}  {name}{'' if condition else '  <- ' + str(detail)[:600]}")


def run(root, *args):
    return subprocess.run([sys.executable, SCRIPT, *args, "--project-dir", root], capture_output=True, text=True, cwd=root)


def git(root, *args):
    return subprocess.run(["git", "-C", root, *args], check=True, capture_output=True, text=True).stdout.strip()


def write(root, path, content):
    full = os.path.join(root, path)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w", encoding="utf-8") as f:
        f.write(content if isinstance(content, str) else json.dumps(content, indent=2))
    return full


def read(root, path):
    with open(os.path.join(root, path), encoding="utf-8") as f:
        return json.load(f)


def lines_of(root, path):
    full = os.path.join(root, path)
    if not os.path.isfile(full):
        return []
    with open(full, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def new_project(harness=None, sprints=None, **state):
    root = tempfile.mkdtemp(prefix="round-test-")
    git(root, "init", "-q")
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "user.name", "t")
    write(root, ".harness/config.json", {"harness": {"codexReview": False, **(harness or {})}})
    write(root, ".harness/plans.json", {
        "schemaVersion": 1, "current": "01-notes",
        "plans": [{"id": "01-notes", "number": 1, "title": "notes", "idea": "notes"}],
    })
    write(root, f"{PLAN}/state.json", {
        "schemaVersion": 3, "plan": "01-notes", "phase": "building", "currentSprint": 1, "currentRound": 1,
        "sprints": sprints if sprints is not None else [{"index": 1, "status": "building", "revisions": 0}],
        "finalRounds": [], "lastGoodCommit": None, "updatedAt": "2026-12-01T00:00:00Z", **state,
    })
    write(root, f"{PLAN}/journal.md", "# Journal\n")
    write(root, "app/notes.py", "def delete(conn, nid):\n    conn.execute('delete from notes where id=?', (nid,))\n")
    write(root, "tests/test_notes.py", "def test_delete():\n    assert True\n\n\ndef test_create():\n    assert True\n")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "base")
    return root, git(root, "rev-parse", "HEAD")


def issue(issue_id, **extra):
    return {"id": issue_id, "summary": f"{issue_id} is broken", "repro": ["open", "save"], "observed": "nothing",
            "expected": "a row", "cause": {"file": "app/notes.py", "line": 2, "mechanism": "never commits"}, **extra}


def verdict(overall="pass", mode="headless", phase="sprint", sprint=1, round_number=1, blocking=(), scores=None):
    body = {
        "schemaVersion": 3, "phase": phase, "sprint": sprint if phase == "sprint" else None, "round": round_number,
        "overall": overall,
        "scores": {"productDepth": 4, "functionality": 4, "design": 4, "originality": 4, "craft": 3, "codeQuality": 3},
        "criteria": [{"id": "AC-1", "text": "c", "result": "pass" if overall == "pass" else "fail"}],
        "blockingIssues": list(blocking), "nonBlockingIssues": [],
        "environment": {
            "verificationMode": mode, "playwrightAvailable": mode == "browser", "degraded": mode == "degraded",
            "apiVerified": True, "persistenceVerified": True, "testsVerified": True,
        },
        "evaluatedAt": "2026-12-09T00:00:00Z",
    }
    if mode == "headless":
        for key in ("design", "originality", "craft"):
            body["scores"][key] = None
    if mode == "degraded":
        body["environment"]["degradedReason"] = "Playwright MCP did not respond"
        for key in ("design", "originality", "craft"):
            body["scores"][key] = None
    if overall == "fail" and mode != "degraded":
        body["scores"]["functionality"] = 2
    if scores:
        body["scores"].update(scores)
    return body


def test_settings():
    def resolved(harness):
        return {
            "setting": settings.browser_setting(harness),
            "sprint": settings.browser_wanted(harness, "sprint"),
            "final": settings.browser_wanted(harness, "final"),
        }

    check("browser true is every round", resolved({"browserVerification": True}) == {"setting": True, "sprint": True, "final": True})
    check("browser false is no round", resolved({"browserVerification": False}) == {"setting": False, "sprint": False, "final": False})
    check("browser absent is no round", resolved({}) == {"setting": False, "sprint": False, "final": False})
    check('browser "final" is the final assessment only',
          resolved({"browserVerification": "final"}) == {"setting": "final", "sprint": False, "final": True})
    for bad in ("Final", "true", "sprint", 1, None):
        try:
            settings.browser_setting({"browserVerification": bad})
            check(f"browser {bad!r} is refused", False, "no error")
        except settings.ConfigError:
            check(f"browser {bad!r} is refused", True)

    check("contract review defaults to on", settings.contract_review({}) is True)
    check("contract review can be turned off", settings.contract_review({"contractReview": False}) is False)
    try:
        settings.contract_review({"contractReview": "no"})
        check("contract review must be a boolean", False, "no error")
    except settings.ConfigError:
        check("contract review must be a boolean", True)

    defaults = settings.all_agent_options({})
    check("contract drafting defaults to high effort", defaults["contract"] == {"effort": "high"}, defaults)
    check("contract review defaults to medium effort", defaults["contractReview"] == {"effort": "medium"}, defaults)
    check("build, revision and QA default to the agent definition",
          all(defaults[s] == {} for s in ("build", "revision", "sprintQa", "finalQa")), defaults)
    custom = settings.all_agent_options({"agentOptions": {
        "contract": {"effort": None}, "build": {"effort": "high"}, "sprintQa": {"model": "sonnet", "effort": "medium"},
    }})
    check("null removes a default", custom["contract"] == {}, custom)
    check("a step can be given an effort", custom["build"] == {"effort": "high"}, custom)
    check("a step can be given a model and an effort", custom["sprintQa"] == {"model": "sonnet", "effort": "medium"}, custom)
    check("an untouched step keeps its default", custom["contractReview"] == {"effort": "medium"}, custom)
    for label, bad in (
        ("an unknown step", {"agentOptions": {"qa": {"effort": "high"}}}),
        ("an unknown option", {"agentOptions": {"build": {"temperature": "1"}}}),
        ("an unknown effort", {"agentOptions": {"build": {"effort": "turbo"}}}),
        ("an empty model", {"agentOptions": {"build": {"model": ""}}}),
        ("a non-object", {"agentOptions": ["build"]}),
    ):
        try:
            settings.all_agent_options(bad)
            check(f"agentOptions with {label} is refused", False, "no error")
        except settings.ConfigError:
            check(f"agentOptions with {label} is refused", True)


def test_settings_command():
    root, _ = new_project(harness={"browserVerification": "final", "contractReview": False})
    try:
        proc = run(root, "settings")
        out = json.loads(proc.stdout) if proc.returncode == 0 else {}
        check("settings prints the resolved config", proc.returncode == 0 and out.get("browser") == {"sprint": False, "final": True}
              and out.get("contractReview") is False and out["agentOptions"]["contract"] == {"effort": "high"}, proc.stdout + proc.stderr)
        write(root, ".harness/config.json", {"harness": {"browserVerification": "sometimes"}})
        proc = run(root, "settings")
        check("settings refuses a config it cannot read", proc.returncode == 1 and "browserVerification" in proc.stderr, proc.stderr)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_before_qa():
    root, base = new_project()
    round_dir = f"{PLAN}/sprints/01"
    try:
        write(root, ".harness/rules.json", {"schemaVersion": 1, "rules": [{
            "id": "R-1", "title": "deletes commit", "check": "delete then read back", "paths": ["app/*.py"], "keywords": [],
        }]})
        write(root, "app/notes.py", "def delete(conn, nid):\n    conn.execute('delete from notes where id=?', (nid,))\n    conn.commit()\n")
        write(root, "tests/test_notes.py", "def test_create():\n    assert True\n")
        write(root, f"{round_dir}/codex-review.md", "a review of some earlier diff\n")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "sprint 1")
        proc = run(root, "before-qa", "--round-dir", round_dir, "--base", base)
        check("before-qa exits 0", proc.returncode == 0, proc.stdout + proc.stderr)
        report = read(root, f"{round_dir}/test-changes.json") if os.path.isfile(os.path.join(root, round_dir, "test-changes.json")) else {}
        check("before-qa writes the test-changes report", report.get("weakened") is True, report)
        check("before-qa says the suite was weakened", "WEAKENED" in proc.stdout, proc.stdout)
        matched = read(root, f"{round_dir}/rules-to-check.json") if os.path.isfile(os.path.join(root, round_dir, "rules-to-check.json")) else {}
        check("before-qa writes the rules the diff triggers", [r["id"] for r in matched.get("rules", [])] == ["R-1"], matched)
        check("before-qa says codex is off", "Codex review: off" in proc.stdout, proc.stdout)
        with open(os.path.join(root, PLAN, "journal.md"), encoding="utf-8") as f:
            journal = f.read()
        check("before-qa journals what it gathered", "sprint 01 round 1 — evidence before QA" in journal and "WEAKENED" in journal, journal)

        proc = run(root, "before-qa", "--round-dir", "src", "--base", base)
        check("before-qa refuses a path that is not a round directory", proc.returncode == 1, proc.stdout + proc.stderr)

        # A final round whose base is HEAD has nothing to examine — and must not
        # leave an earlier file to be read as this round's.
        head = git(root, "rev-parse", "HEAD")
        final_dir = f"{PLAN}/final/01"
        write(root, f"{final_dir}/test-changes.json", {"weakened": True})
        proc = run(root, "before-qa", "--round-dir", final_dir, "--base", head)
        check("a final round with no diff gathers nothing", proc.returncode == 0 and "Nothing outside .harness/ changed" in proc.stdout,
              proc.stdout + proc.stderr)
        check("a final round with no diff removes a stale report", not os.path.exists(os.path.join(root, final_dir, "test-changes.json")))
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_before_qa_codex_unavailable():
    # codexReview "auto" with no codex plugin installed: a line, not a failure.
    root, base = new_project(harness={"codexReview": "auto"})
    round_dir = f"{PLAN}/sprints/01"
    try:
        write(root, "app/more.py", "x = 1\n")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "more")
        env = dict(os.environ, HOME=root, CLAUDE_PLUGIN_ROOT=HERE)
        proc = subprocess.run([sys.executable, SCRIPT, "before-qa", "--round-dir", round_dir, "--base", base, "--project-dir", root],
                              capture_output=True, text=True, cwd=root, env=env)
        check("codex being unavailable does not fail before-qa", proc.returncode == 0, proc.stdout + proc.stderr)
        check("codex being unavailable is said in one line", "Codex review: not available" in proc.stdout
              or "Codex review:" in proc.stdout, proc.stdout)
        check("the other evidence is still gathered", os.path.isfile(os.path.join(root, round_dir, "test-changes.json")))
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_after_qa_sprint():
    root, _ = new_project(harness={"maxRevisionsPerSprint": 2, "diagnoseRecurringIssues": True})
    round_dir = f"{PLAN}/sprints/01"
    state_path = f"{PLAN}/state.json"
    try:
        proc = run(root, "after-qa", "--round-dir", round_dir)
        check("a missing verdict is rejected", proc.returncode == 2 and "does not exist" in proc.stdout, proc.stdout + proc.stderr)

        # A verdict that contradicts itself: nothing may be recorded.
        bad = verdict(overall="pass", blocking=[issue("B-1")])
        write(root, f"{round_dir}/verdict.json", bad)
        before = read(root, state_path)
        proc = run(root, "after-qa", "--round-dir", round_dir)
        check("an invalid verdict exits 2", proc.returncode == 2 and "REJECTED" in proc.stdout and "invalid:" in proc.stdout, proc.stdout)
        check("an invalid verdict leaves state.json alone", read(root, state_path) == before)
        check("an invalid verdict leaves the issue log alone", lines_of(root, f"{PLAN}/issues.jsonl") == [])

        # A verdict filed in the wrong sprint's directory.
        write(root, f"{round_dir}/verdict.json", verdict(overall="pass", sprint=2))
        proc = run(root, "after-qa", "--round-dir", round_dir)
        check("another sprint's verdict is rejected", proc.returncode == 2 and "$.sprint" in proc.stdout, proc.stdout)
        check("another sprint's verdict leaves state.json alone", read(root, state_path) == before)

        # Round 1 fails on B-1 and B-2.
        write(root, f"{round_dir}/verdict.json", verdict(overall="fail", blocking=[issue("B-1"), issue("B-2")]))
        write(root, f"{round_dir}/proposals/evaluator.json", {"proposals": [
            {"text": "the spec does not say what an empty note is", "why": "AC-3 had to assume one"}]})
        proc = run(root, "after-qa", "--round-dir", round_dir)
        state = read(root, state_path)
        summaries = state["sprints"][0].get("verdicts", [])
        check("a failing verdict is recorded", proc.returncode == 0, proc.stdout + proc.stderr)
        check("the summary carries the mode, scores and blocking count",
              len(summaries) == 1 and summaries[0]["overall"] == "fail" and summaries[0]["verificationMode"] == "headless"
              and summaries[0]["blockingCount"] == 2 and summaries[0]["scores"]["functionality"] == 2
              and isinstance(summaries[0]["commit"], str), summaries)
        check("each blocking issue is counted once", state["repeatedIssueFingerprints"] == {"B-1": 1, "B-2": 1}, state)
        check("the issue log has the round and its issues",
              sorted(e.get("id", "round") for e in lines_of(root, f"{PLAN}/issues.jsonl")) == ["B-1", "B-2", "round"])
        check("the report names the verdict and the waived dimensions", "sprint 01 round 1: FAIL — mode headless" in proc.stdout
              and "design waived" in proc.stdout, proc.stdout)
        check("no stopping rule holds after one failure", "STOP:" not in proc.stdout and "DIAGNOSE:" not in proc.stdout, proc.stdout)
        with open(os.path.join(root, PLAN, "journal.md"), encoding="utf-8") as f:
            check("the verdict is journalled", "sprint 01 round 1 — verdict: fail" in f.read())

        # Recording the same verdict again must not count its issues twice.
        proc = run(root, "after-qa", "--round-dir", round_dir)
        state = read(root, state_path)
        check("recording a verdict twice does not double the summary", len(state["sprints"][0]["verdicts"]) == 1, state)
        check("recording a verdict twice does not double the count", state["repeatedIssueFingerprints"] == {"B-1": 1, "B-2": 1}, state)
        check("recording a verdict twice says so", "already recorded" in proc.stdout, proc.stdout)

        # Round 2: the orchestrator moved the run on; B-1 came back, B-2 did not.
        state.update({"phase": "revising", "currentRound": 2})
        state["sprints"][0].update({"revisions": 1, "status": "revising"})
        write(root, state_path, state)
        write(root, "app/fix.py", "y = 2\n")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "revision 1")
        write(root, f"{round_dir}/verdict.json", verdict(overall="fail", round_number=2, blocking=[issue("B-1")]))
        proc = run(root, "after-qa", "--round-dir", round_dir)
        state = read(root, state_path)
        check("an issue that came back is counted again and one that did not is dropped",
              state["repeatedIssueFingerprints"] == {"B-1": 2}, state)
        check("a second failure of the same issue asks for a diagnosis", "DIAGNOSE: B-1" in proc.stdout, proc.stdout)
        check("the previous round's scores are shown beside this round's", "functionality 2 (was 2)" in proc.stdout, proc.stdout)
        check("phase and revisions are left to the orchestrator",
              state["phase"] == "revising" and state["sprints"][0]["revisions"] == 1, state)

        # Round 3: B-1 a third time, and the revisions are used up.
        state.update({"currentRound": 3})
        state["sprints"][0].update({"revisions": 2})
        write(root, state_path, state)
        write(root, "app/fix.py", "y = 3\n")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "revision 2")
        write(root, f"{round_dir}/verdict.json", verdict(overall="fail", round_number=3, blocking=[issue("B-1")]))
        proc = run(root, "after-qa", "--round-dir", round_dir)
        check("three verdicts with the same issue stop the loop", "STOP: B-1 has been a blocking issue in 3 verdicts" in proc.stdout, proc.stdout)
        check("revisions over the cap stop the loop", "over maxRevisionsPerSprint (2)" in proc.stdout, proc.stdout)

        # A pass clears the counts.
        write(root, "app/fix.py", "y = 4\n")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "revision 3")
        write(root, f"{round_dir}/verdict.json", verdict(overall="pass", round_number=4))
        proc = run(root, "after-qa", "--round-dir", round_dir)
        state = read(root, state_path)
        check("a pass clears the counts", proc.returncode == 0 and state["repeatedIssueFingerprints"] == {}, proc.stdout + proc.stderr)
        check("a pass names no stopping rule", "STOP:" not in proc.stdout, proc.stdout)
        check("every round is in the trend", [v["overall"] for v in state["sprints"][0]["verdicts"]] == ["fail", "fail", "fail", "pass"])
        check("the proposal beside the verdict was collected",
              any(e.get("kind") == "item" for e in lines_of(root, f"{PLAN}/backlog.jsonl")))
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_after_qa_degraded_and_evidence():
    root, base = new_project(harness={"browserVerification": True})
    round_dir = f"{PLAN}/sprints/01"
    state_path = f"{PLAN}/state.json"
    try:
        degraded = verdict(overall="fail", mode="degraded", blocking=[issue("B-env")])
        write(root, f"{round_dir}/verdict.json", degraded)
        proc = run(root, "after-qa", "--round-dir", round_dir)
        check("one degraded verdict does not stop the loop", proc.returncode == 0 and "STOP:" not in proc.stdout, proc.stdout + proc.stderr)
        state = read(root, state_path)
        state.update({"currentRound": 2})
        write(root, state_path, state)
        write(root, "app/fix.py", "y = 2\n")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "revision 1")
        again = copy.deepcopy(degraded)
        again["round"] = 2
        again["blockingIssues"] = [issue("B-env2")]
        write(root, f"{round_dir}/verdict.json", again)
        proc = run(root, "after-qa", "--round-dir", round_dir)
        check("two degraded verdicts in a row stop the loop", "STOP: the last two verdicts were both degraded" in proc.stdout, proc.stdout)

        # A rules list beside the verdict is passed to the validator without being asked for.
        write(root, f"{round_dir}/rules-to-check.json", {"base": base, "head": base, "rulesTotal": 1, "rules": [
            {"id": "R-1", "title": "t", "check": "c", "origin": [], "matchedPaths": ["app/notes.py"], "matchedKeywords": []}]})
        state = read(root, state_path)
        state.update({"currentRound": 3})
        write(root, state_path, state)
        write(root, f"{round_dir}/verdict.json", verdict(overall="pass", mode="browser", round_number=3))
        proc = run(root, "after-qa", "--round-dir", round_dir)
        check("a verdict that ignores a triggered rule is rejected", proc.returncode == 2 and "R-1" in proc.stdout, proc.stdout + proc.stderr)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_after_qa_final():
    root, _ = new_project(harness={"maxFinalQaRounds": 2}, sprints=[{"index": 1, "status": "passed", "revisions": 0}],
                          phase="final-qa", currentSprint=None, currentRound=1)
    state_path = f"{PLAN}/state.json"
    try:
        write(root, f"{PLAN}/final/01/verdict.json", verdict(overall="fail", phase="final", blocking=[issue("B-1")]))
        proc = run(root, "after-qa", "--round-dir", f"{PLAN}/final/01")
        state = read(root, state_path)
        check("a final verdict is appended to finalRounds",
              proc.returncode == 0 and len(state["finalRounds"]) == 1 and state["finalRounds"][0]["assessment"] == 1,
              proc.stdout + proc.stderr + json.dumps(state))
        check("one failed final round is under the cap", "STOP:" not in proc.stdout, proc.stdout)

        state.update({"phase": "final-qa", "currentRound": 2})
        write(root, state_path, state)
        write(root, "app/fix.py", "y = 2\n")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "final fix")
        write(root, f"{PLAN}/final/02/verdict.json", verdict(overall="fail", phase="final", round_number=2, blocking=[issue("B-2")]))
        proc = run(root, "after-qa", "--round-dir", f"{PLAN}/final/02")
        state = read(root, state_path)
        check("the second final round joins the same assessment", [r["assessment"] for r in state["finalRounds"]] == [1, 1], state)
        check("final rounds over the cap stop the loop", "another would exceed maxFinalQaRounds (2)" in proc.stdout, proc.stdout)
        check("the report is titled by the final round", "final round 02: FAIL" in proc.stdout, proc.stdout)

        write(root, f"{PLAN}/final/02/verdict.json", verdict(overall="pass", phase="sprint", sprint=1, round_number=2))
        proc = run(root, "after-qa", "--round-dir", f"{PLAN}/final/02")
        check("a sprint verdict in a final round directory is rejected", proc.returncode == 2 and "$.phase" in proc.stdout, proc.stdout)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_after_qa_unlisted_sprint():
    root, _ = new_project(sprints=[], currentSprint=2)
    try:
        write(root, f"{PLAN}/sprints/02/verdict.json", verdict(overall="pass", sprint=2))
        proc = run(root, "after-qa", "--round-dir", f"{PLAN}/sprints/02")
        state = read(root, f"{PLAN}/state.json")
        check("a verdict for a sprint state.json never listed is still recorded",
              proc.returncode == 0 and state["sprints"] == [{"index": 2, "status": "qa", "verdicts": state["sprints"][0]["verdicts"]}]
              and state["sprints"][0]["verdicts"][0]["overall"] == "pass", proc.stdout + proc.stderr + json.dumps(state))
    finally:
        shutil.rmtree(root, ignore_errors=True)


def main():
    test_settings()
    test_settings_command()
    test_before_qa()
    test_before_qa_codex_unavailable()
    test_after_qa_sprint()
    test_after_qa_degraded_and_evidence()
    test_after_qa_final()
    test_after_qa_unlisted_sprint()
    print()
    if FAILURES:
        print(f"{len(FAILURES)} failing case(s): {', '.join(FAILURES)}")
        return 1
    print(f"all {COUNT} round cases pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
