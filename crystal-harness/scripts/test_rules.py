#!/usr/bin/env python3
"""Regression tests for scripts/rules.py.

Project rules are how a defect the evaluator missed once stops being missable.
That only works if the plumbing is exact: an issue log that doubles or drops
rounds proposes the wrong rules, and a matcher that fails to trigger a rule
means the evaluator is never asked the question the rule exists to ask — with
nothing to show that it was skipped.

No framework — run it directly:

    python3 crystal-harness/scripts/test_rules.py

Exits 0 when every case passes, 1 otherwise.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "rules.py")

FAILURES = []
COUNT = 0


def check(name, condition, detail=""):
    global COUNT
    COUNT += 1
    if not condition:
        FAILURES.append(name)
    print(f"{'PASS' if condition else 'FAIL'}  {name}{'' if condition else '  <- ' + str(detail)[:500]}")


def run(root, *args):
    return subprocess.run(["python3", SCRIPT, *args, "--project-dir", root], capture_output=True, text=True, cwd=root)


def git(root, *args):
    return subprocess.run(["git", "-C", root, *args], check=True, capture_output=True, text=True).stdout.strip()


def write(root, path, content):
    full = os.path.join(root, path)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w", encoding="utf-8") as f:
        f.write(content if isinstance(content, str) else json.dumps(content))
    return full


def fixture(root, name, content):
    """A verdict or proposed-rule file, kept outside the repo so `git add -A` never commits it."""
    return write(root + "-fixtures", name, content)


def issue(issue_id, file="app/notes.py", summary="delete does not commit", **extra):
    return {"id": issue_id, "summary": summary, "repro": ["x"], "observed": "o", "expected": "e",
            "cause": {"file": file, "line": 4, "mechanism": "handler never commits"}, **extra}


def verdict(round_number, blocking=(), non_blocking=(), phase="final", sprint=None):
    return {"phase": phase, "sprint": sprint, "round": round_number, "overall": "fail" if blocking else "pass",
            "blockingIssues": list(blocking), "nonBlockingIssues": list(non_blocking)}


def new_project():
    root = tempfile.mkdtemp(prefix="rules-test-")
    git(root, "init", "-q")
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "user.name", "t")
    write(root, ".harness/state.json", "{}")
    write(root, "app/notes.py", "def delete(conn, nid):\n    conn.execute('delete from notes where id=?', (nid,))\n")
    write(root, "web/page.html", "<p>notes</p>\n")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "base")
    return root, git(root, "rev-parse", "HEAD")


def log_lines(root):
    path = os.path.join(root, ".harness", "issues.jsonl")
    if not os.path.isfile(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def issues(root):
    return [e for e in log_lines(root) if "id" in e]


def rounds(root):
    return [e for e in log_lines(root) if e.get("kind") == "round"]


def commit(root, text):
    """A new commit, so that two recorded rounds do not share one."""
    write(root, "app/notes.py", text)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "change")
    return git(root, "rev-parse", "HEAD")


def history(root):
    return json.loads(run(root, "issues", "--json").stdout)


def test_assessments():
    """A run that goes back to sprints for backlog items is assessed again, and the
    second assessment's ids are not the first's."""
    root, _ = new_project()
    try:
        run(root, "record", fixture(root, "s1.json", verdict(1, [], [issue("N-1", summary="slow list")], phase="sprint", sprint=1)))
        run(root, "record", fixture(root, "f1.json", verdict(1, [issue("B-1")])))
        commit(root, "# fix one\n")
        run(root, "record", fixture(root, "f2.json", verdict(2)))
        first = [e.get("assessment") for e in log_lines(root) if e.get("phase") == "final"]
        check("final rounds that follow one sprint loop are one assessment", first == [1, 1, 1], first)
        check("a sprint line carries no assessment", all("assessment" not in e for e in log_lines(root) if e.get("phase") == "sprint"))

        # Backlog items are built in a new sprint; then the product is assessed again.
        commit(root, "# sprint two\n")
        run(root, "record", fixture(root, "s2.json", verdict(1, phase="sprint", sprint=2)))
        commit(root, "# after sprint two\n")
        proc = run(root, "record", fixture(root, "f3.json", verdict(3, [issue("B-1", summary="export writes an empty file", file="app/export.py")])))
        third = [e.get("assessment") for e in log_lines(root) if e.get("phase") == "final" and e.get("round") == 3]
        check("a final round recorded after a later sprint starts a new assessment",
              third == [2, 2] and "final-2 round 3" in proc.stdout, (third, proc.stdout))

        report = history(root)
        status = {h["ref"]: h["status"] for h in report["issues"]}
        check("the same id in two assessments is two issues, named apart",
              status.get("final/B-1") == "resolved" and status.get("final-2/B-1") == "open", status)
        candidates = json.loads(run(root, "candidates", "--json").stdout)
        check("an id reused by a later assessment is not an issue that came back",
              not [c for c in candidates if c["kind"] == "recurring-issue"], candidates)
        second = next(h for h in report["issues"] if h["ref"] == "final-2/B-1")
        check("an assessment's issue says which assessment, and no sprint", second["assessment"] == 2 and second["sprint"] is None, second)

        commit(root, "# fix export\n")
        run(root, "record", fixture(root, "f4.json", verdict(4, [issue("B-1", summary="export writes an empty file", file="app/export.py")])))
        fourth = [e.get("assessment") for e in log_lines(root) if e.get("phase") == "final" and e.get("round") == 4]
        check("the next final round continues that assessment", fourth == [2, 2], fourth)
        candidates = json.loads(run(root, "candidates", "--json").stdout)
        check("an issue that survives inside one assessment still counts as recurring",
              [c["issues"] for c in candidates if c["kind"] == "recurring-issue"] == [["final-2/B-1"]], candidates)
        run(root, "record", fixture(root, "f4.json", verdict(4, [issue("B-1", summary="export writes an empty file", file="app/export.py")])))
        again = [e.get("assessment") for e in log_lines(root) if e.get("phase") == "final" and e.get("round") == 4]
        check("recording a round again keeps it in its assessment", again == [2, 2], again)
        run(root, "record", fixture(root, "f3.json", verdict(3, [issue("B-1", summary="export writes an empty file", file="app/export.py")])))
        moved = sorted({e.get("assessment") for e in log_lines(root) if e.get("phase") == "final" and e.get("round") in (3, 4)})
        check("re-recording the first round of an assessment does not start a third", moved == [2], moved)

        proc = run(root, "carry", "--sprint", "3", "--out", os.path.join(root, ".harness/sprints/03/known-issues.json"))
        carried = json.load(open(os.path.join(root, ".harness/sprints/03/known-issues.json"), encoding="utf-8"))
        check("carry names a later assessment's issue with its assessment",
              proc.returncode == 0 and sorted(i["ref"] for i in carried["issues"]) == ["final-2/B-1", "sprint-01/N-1"], carried)
        text = run(root, "issues").stdout
        check("the text form names both assessments", "final-2/B-1" in text and "final/B-1" in text, text)
    finally:
        shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(root + "-fixtures", ignore_errors=True)


def main():
    test_assessments()
    root, base = new_project()
    try:
        # ---- record and candidates
        v1 = fixture(root, "v1.json", verdict(1, [issue("B-api-1")], [issue("N-api-1", file="app/cli.py", summary="slow list")]))
        proc = run(root, "record", v1)
        log = issues(root)
        check("record appends every issue of a verdict", proc.returncode == 0 and [e["id"] for e in log] == ["B-api-1", "N-api-1"], proc.stdout + proc.stderr)
        check("a recorded issue keeps its round, cause and blocking flag",
              log and log[0]["round"] == 1 and log[0]["file"] == "app/notes.py" and log[0]["blocking"] is True and log[1]["blocking"] is False, log[:1])
        check("a recorded issue keeps what a later reader needs to try it again",
              log and log[0]["repro"] == ["x"] and log[0]["observed"] == "o" and log[0]["expected"] == "e" and log[0]["line"] == 4, log[:1])
        check("record writes one line for the round itself",
              [(r["phase"], r["round"], r["overall"], r["blocking"], r["nonBlocking"]) for r in rounds(root)] == [("final", 1, "fail", 1, 1)], rounds(root))
        run(root, "record", v1)
        check("recording the same round again replaces it rather than doubling it",
              len(issues(root)) == 2 and len(rounds(root)) == 1, log_lines(root))

        proc = run(root, "candidates")
        check("nothing has come back after one round", proc.returncode == 0 and "No candidates" in proc.stdout, proc.stdout)

        v2 = fixture(root, "v2.json", verdict(2, [issue("B-api-1"), issue("B-api-2", summary="delete of unknown id returns 204", preExisting=True)]))
        run(root, "record", v2)
        check("a pre-existing mark is kept in the log", [e["preExisting"] for e in issues(root) if e["id"] == "B-api-2"] == [True])
        proc = run(root, "candidates", "--json")
        candidates = json.loads(proc.stdout)
        kinds = {c["kind"]: c for c in candidates}
        check("an issue seen in two rounds is a candidate, named with where it was raised",
              "recurring-issue" in kinds and kinds["recurring-issue"]["issues"] == ["final/B-api-1"], candidates)
        check("a file blamed by two distinct issues is a candidate",
              "repeat-offender-file" in kinds and kinds["repeat-offender-file"]["files"] == ["app/notes.py"]
              and kinds["repeat-offender-file"]["issues"] == ["final/B-api-1", "final/B-api-2"], candidates)
        check("a file blamed once is not", all("app/cli.py" not in c["files"] for c in candidates))
        sprint = fixture(root, "v3.json", verdict(1, [issue("B-9", file="x.py")], phase="sprint", sprint=2))
        run(root, "record", sprint)
        check("a sprint round with the same number does not replace a final round", len([e for e in issues(root) if e["round"] == 1]) == 3, issues(root))
        proc = run(root, "record", fixture(root, "bad.json", "{ nope"))
        check("an unreadable verdict is an error", proc.returncode == 1, proc.stderr)

        # ---- add and list
        good = {"title": "Writes must commit", "check": "For every handler that writes, confirm the row is there from a second connection.",
                "paths": ["app/**"], "keywords": ["conn.execute"], "origin": ["B-api-1"]}
        proc = run(root, "add", "--file", fixture(root, "r1.json", good))
        rules = json.load(open(os.path.join(root, ".harness/rules.json")))["rules"]
        check("add stores an approved rule under the next id", proc.returncode == 0 and rules[0]["id"] == "R-1" and rules[0]["origin"] == ["B-api-1"], proc.stdout + proc.stderr)
        proc = run(root, "add", "--file", fixture(root, "r2.json", [{"title": "Pages escape titles", "check": "Render a title containing <b>.", "paths": ["web/*.html"]},
                                                                  {"title": "No bare except", "check": "Look at each new except.", "keywords": ["except:"]}]))
        rules = json.load(open(os.path.join(root, ".harness/rules.json")))["rules"]
        check("add takes several rules and numbers them on", proc.returncode == 0 and [r["id"] for r in rules] == ["R-1", "R-2", "R-3"], proc.stdout)

        def refused(name, rule, needle):
            before = open(os.path.join(root, ".harness/rules.json")).read()
            proc = run(root, "add", "--file", fixture(root, "bad-rule.json", rule))
            check(name, proc.returncode == 1 and needle in proc.stdout and open(os.path.join(root, ".harness/rules.json")).read() == before, proc.stdout)

        refused("a rule with no trigger is refused", {"title": "Be careful", "check": "Check everything."}, "needs a trigger")
        refused("a rule that matches every file is refused", {"title": "x", "check": "y", "paths": ["**"]}, "every file")
        refused("a rule with no check is refused", {"title": "x", "paths": ["a/**"]}, "`check`")
        refused("a rule with an unknown key is refused", {"title": "x", "check": "y", "paths": ["a/**"], "severity": "high"}, "unexpected key")
        refused("one bad rule in a batch stores none of them",
                [{"title": "ok", "check": "ok", "paths": ["a/**"]}, {"title": "bad", "check": "bad"}], "rule 2")
        proc = run(root, "list")
        check("list shows each rule with its trigger and check", proc.returncode == 0 and "R-2: Pages escape titles" in proc.stdout and "paths web/*.html" in proc.stdout, proc.stdout)

        # ---- match
        out = os.path.join(root, ".harness/final/03/rules-to-check.json")
        proc = run(root, "match", "--base", base, "--out", out)
        check("an unchanged tree triggers no rule", proc.returncode == 0 and json.loads(proc.stdout)["rules"] == [], proc.stdout)

        write(root, "app/notes.py", "def delete(conn, nid):\n    conn.execute('delete from notes where id=?', (nid,))\n    conn.commit()\n")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "fix")
        report = json.loads(run(root, "match", "--base", base, "--out", out).stdout)
        check("a changed file under a rule's path triggers it", [r["id"] for r in report["rules"]] == ["R-1"] and report["rules"][0]["matchedPaths"] == ["app/notes.py"], report)
        check("the report says how many rules exist in all, and --out writes it",
              report["rulesTotal"] == 3 and json.load(open(out)) == report)

        write(root, "worker/job.py", "try:\n    run()\nexcept:\n    pass\n")
        write(root, "web/page.html", "<p>{{ title }}</p>\n")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "more")
        report = json.loads(run(root, "match", "--base", base).stdout)
        by_id = {r["id"]: r for r in report["rules"]}
        check("a keyword in an added line triggers a rule with no path", by_id.get("R-3", {}).get("matchedKeywords") == ["except:"], report)
        check("a glob over a single directory level matches", by_id.get("R-2", {}).get("matchedPaths") == ["web/page.html"], report)
        check("all three rules are now triggered", sorted(by_id) == ["R-1", "R-2", "R-3"])
        head = git(root, "rev-parse", "HEAD")
        report = json.loads(run(root, "match", "--base", head).stdout)
        check("a keyword already in the file before the round does not trigger", report["rules"] == [], report)

        proc = run(root, "match", "--base", "no-such-commit", "--out", out)
        check("an unknown base exits 1 and removes a stale list", proc.returncode == 1 and not os.path.exists(out), proc.stderr)

        write(root, ".harness/rules.json", "{ nope")
        check("an unreadable rules file is an error, not zero rules", run(root, "match", "--base", base).returncode == 1)
    finally:
        shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(root + "-fixtures", ignore_errors=True)

    root, base = new_project()
    try:
        proc = run(root, "match", "--base", base)
        check("a project with no rules file triggers nothing", proc.returncode == 0 and json.loads(proc.stdout)["rulesTotal"] == 0, proc.stdout)
        proc = run(root, "list")
        check("list says so when there are no rules", "No rules yet" in proc.stdout)
    finally:
        shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(root + "-fixtures", ignore_errors=True)

    # ---- an issue id belongs to one sprint, or to the final assessment
    root, base = new_project()
    try:
        run(root, "record", fixture(root, "s1.json", verdict(1, [issue("B-1", file="app/a.py", summary="save does not persist")], phase="sprint", sprint=1)))
        run(root, "record", fixture(root, "s2.json", verdict(1, [issue("B-1", file="app/b.py", summary="cards cannot be dragged")], phase="sprint", sprint=2)))
        run(root, "record", fixture(root, "f1.json", verdict(1, [issue("B-1", file="app/c.py", summary="export is empty")])))
        candidates = json.loads(run(root, "candidates", "--json").stdout)
        check("the same id in two sprints and in the final assessment is three issues, not one that came back",
              candidates == [], candidates)
        check("each is listed under its own sprint or the final assessment",
              sorted(h["ref"] for h in history(root)["issues"]) == ["final/B-1", "sprint-01/B-1", "sprint-02/B-1"], history(root))

        run(root, "record", fixture(root, "s2b.json", verdict(1, [issue("B-1", file="app/a.py", summary="cards cannot be dragged")], phase="sprint", sprint=2)))
        candidates = json.loads(run(root, "candidates", "--json").stdout)
        check("two issues that share an id still count as two against the file they share",
              [(c["kind"], c["issues"]) for c in candidates] == [("repeat-offender-file", ["sprint-01/B-1", "sprint-02/B-1"])], candidates)

        run(root, "record", fixture(root, "s2c.json", verdict(2, [issue("B-1", file="app/a.py")], phase="sprint", sprint=2)))
        candidates = json.loads(run(root, "candidates", "--json").stdout)
        check("an id seen in two rounds of one sprint has come back",
              [c["issues"] for c in candidates if c["kind"] == "recurring-issue"] == [["sprint-02/B-1"]], candidates)
        proc = run(root, "candidates")
        check("the text form names the sprint too", "sprint-02/B-1 appeared in 2 rounds" in proc.stdout, proc.stdout)
    finally:
        shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(root + "-fixtures", ignore_errors=True)

    # ---- what became of each issue
    root, base = new_project()
    try:
        proc = run(root, "issues")
        check("issues says so when nothing is recorded", proc.returncode == 0 and "No issues recorded" in proc.stdout, proc.stdout)

        run(root, "record", fixture(root, "r1.json", verdict(
            1, [issue("B-1", summary="delete does not commit"), issue("B-2", summary="rename loses the note", preExisting=True)],
            [issue("N-1", file="app/cli.py", summary="slow list")], phase="sprint", sprint=1)))
        by_ref = {h["ref"]: h for h in history(root)["issues"]}
        check("everything in the latest round is open",
              {h["status"] for h in by_ref.values()} == {"open"} and len(by_ref) == 3, by_ref)

        second = commit(root, "def delete(conn, nid):\n    conn.execute('delete from notes where id=?', (nid,))\n    conn.commit()\n")
        run(root, "record", fixture(root, "r2.json", verdict(2, [issue("B-2", summary="rename loses the note")], phase="sprint", sprint=1)))
        by_ref = {h["ref"]: h for h in history(root)["issues"]}
        check("a blocking issue a later round no longer has is resolved, with the round and commit that showed it",
              by_ref["sprint-01/B-1"]["status"] == "resolved" and by_ref["sprint-01/B-1"]["goneInRound"] == 2
              and by_ref["sprint-01/B-1"]["goneAtCommit"] == second and by_ref["sprint-01/B-1"]["firstCommit"] == base, by_ref)
        check("a blocking issue that survived stays open and lists both rounds",
              by_ref["sprint-01/B-2"]["status"] == "open" and by_ref["sprint-01/B-2"]["rounds"] == [1, 2]
              and by_ref["sprint-01/B-2"]["preExisting"] is True, by_ref)
        check("a non-blocking issue that was not reported again is unconfirmed, never resolved",
              by_ref["sprint-01/N-1"]["status"] == "unconfirmed" and by_ref["sprint-01/N-1"]["goneInRound"] == 2, by_ref)

        third = commit(root, "def delete(conn, nid):\n    conn.execute('delete from notes where id=?', (nid,))\n    conn.commit()\n# rename fixed\n")
        run(root, "record", fixture(root, "r3.json", verdict(3, phase="sprint", sprint=1)))
        report = history(root)
        by_ref = {h["ref"]: h for h in report["issues"]}
        check("a round that raised nothing still clears the blocking issue before it",
              by_ref["sprint-01/B-2"]["status"] == "resolved" and by_ref["sprint-01/B-2"]["goneInRound"] == 3
              and by_ref["sprint-01/B-2"]["goneAtCommit"] == third, by_ref)
        check("the counts add up, and every round here left its own line",
              report["counts"] == {"total": 3, "openBlocking": 0, "openNonBlocking": 0, "unconfirmed": 1, "resolved": 2}
              and report["unmarkedRounds"] == 0, report["counts"])

        run(root, "record", fixture(root, "f1.json", verdict(1, [issue("B-api-1", summary="export is empty")], [issue("N-api-1", summary="no empty state")])))
        report = history(root)
        check("a later final round does not close or reopen a sprint's issues",
              {h["ref"]: h["status"] for h in report["issues"]} == {
                  "final/B-api-1": "open", "final/N-api-1": "open",
                  "sprint-01/B-1": "resolved", "sprint-01/B-2": "resolved", "sprint-01/N-1": "unconfirmed"}, report["issues"])
        check("open issues come first, blocking before non-blocking",
              [h["ref"] for h in report["issues"]][:3] == ["final/B-api-1", "final/N-api-1", "sprint-01/N-1"], [h["ref"] for h in report["issues"]])
        check("the last sighting's repro travels with the issue", report["issues"][0]["repro"] == ["x"] and report["issues"][0]["expected"] == "e")

        proc = run(root, "issues")
        lines = proc.stdout.splitlines()
        check("the first line of the text form is the whole tally",
              lines and lines[0] == "5 issue(s) recorded: 1 open blocking, 1 open non-blocking, 1 unconfirmed, 2 resolved", lines[:1])
        check("the text form says where each issue went",
              f"sprint-01/B-1  blocking  round 1; gone in round 2 at {second[:7]}" in proc.stdout
              and f"sprint-01/B-2  blocking, pre-existing  rounds 1, 2; gone in round 3 at {third[:7]}" in proc.stdout
              and "sprint-01/N-1  non-blocking  round 1; not in round 2" in proc.stdout
              and f"final/B-api-1  blocking  round 1; last at {third[:7]}" in proc.stdout
              and "cause: app/notes.py:4 — handler never commits" in proc.stdout and "Note:" not in proc.stdout, proc.stdout)

        run(root, "record", fixture(root, "f2.json", verdict(2, [issue("B-api-2", summary="import drops rows")])))
        run(root, "record", fixture(root, "f3.json", verdict(3, [issue("B-api-1", summary="export is empty")])))
        by_ref = {h["ref"]: h for h in history(root)["issues"]}
        check("an issue that went away and came back is open again",
              by_ref["final/B-api-1"]["status"] == "open" and by_ref["final/B-api-1"]["rounds"] == [1, 3]
              and by_ref["final/B-api-2"]["status"] == "resolved", by_ref)
    finally:
        shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(root + "-fixtures", ignore_errors=True)

    # ---- handing known issues to the next sprint, and closing the ones it takes
    root, base = new_project()
    try:
        def criteria(**results):
            return [{"id": cid.replace("_", "-"), "text": "t", "result": result, "evidence": "e"} for cid, result in results.items()]

        def sprint_verdict(sprint, round_number, blocking=(), non_blocking=(), **results):
            return dict(verdict(round_number, blocking, non_blocking, phase="sprint", sprint=sprint), criteria=criteria(**results))

        def record_sprint(sprint, round_number, contract_text=None, **kwargs):
            """Record a verdict from the sprint's own directory, where its contract sits."""
            directory = f".harness/sprints/{sprint:02d}"
            if contract_text is not None:
                write(root, f"{directory}/contract.md", contract_text)
            return run(root, "record", write(root, f"{directory}/verdict.json", sprint_verdict(sprint, round_number, **kwargs)))

        def carry(sprint):
            out = os.path.join(root, f".harness/sprints/{sprint:02d}/known-issues.json")
            proc = run(root, "carry", "--sprint", str(sprint), "--out", out)
            return proc, json.load(open(out))

        proc, handed = carry(1)
        check("the first sprint is handed an empty list, not no file", proc.returncode == 0 and handed == {"sprint": 1, "issues": []}, handed)

        record_sprint(1, 1, blocking=[issue("B-1", summary="delete does not commit")],
                      non_blocking=[issue("N-1", file="app/cli.py", summary="slow list"), issue("N-2", file="web/page.html", summary="no empty state")])
        proc, handed = carry(1)
        check("a sprint is not handed its own issues", handed["issues"] == [], handed)
        commit(root, "# fixed delete\n")
        record_sprint(1, 2, non_blocking=[issue("N-2", file="web/page.html", summary="no empty state")])

        proc, handed = carry(2)
        check("the next sprint is handed what nobody has shown fixed — open and unconfirmed, not resolved",
              [(i["ref"], i["status"]) for i in handed["issues"]] == [("sprint-01/N-2", "open"), ("sprint-01/N-1", "unconfirmed")]
              and "2 known issue(s) handed to sprint 2: 0 blocking, 2 non-blocking" in proc.stdout, (handed, proc.stdout))
        check("each handed issue carries what is needed to try it again",
              handed["issues"][0]["repro"] == ["x"] and handed["issues"][0]["expected"] == "e" and handed["issues"][0]["file"] == "web/page.html", handed["issues"][0])

        contract_text = ("# Sprint 02 contract\n\n## Acceptance criteria\n- **AC-1** — a\n- **AC-2** — b\n- **AC-3** — c\n\n"
                         "## Known issues\n- sprint-01/N-2 — taken: AC-2, AC-3\n- sprint-01/N-1 — left: not in the code this sprint opens\n"
                         "- sprint-01/B-1 — taken: AC-1\n- sprint-09/N-9 — taken: AC-1\n")
        record_sprint(2, 1, contract_text, blocking=[issue("B-1", file="app/b.py", summary="cards cannot be dragged")], AC_1="pass", AC_2="pass", AC_3="fail")
        by_ref = {h["ref"]: h for h in history(root)["issues"]}
        check("a taken issue stays open while one of its criteria fails", by_ref["sprint-01/N-2"]["status"] == "open" and by_ref["sprint-01/N-2"]["closedBy"] is None, by_ref["sprint-01/N-2"])

        closing = commit(root, "# empty state added\n")
        proc = record_sprint(2, 2, AC_1="pass", AC_2="pass", AC_3="pass")
        by_ref = {h["ref"]: h for h in history(root)["issues"]}
        check("when every criterion named for it passes, the sprint that took it has closed it",
              by_ref["sprint-01/N-2"]["status"] == "resolved" and by_ref["sprint-01/N-2"]["goneAtCommit"] == closing
              and by_ref["sprint-01/N-2"]["closedBy"] == {"scope": "sprint-02", "round": 2, "criteria": ["AC-2", "AC-3"]}
              and "sprint-01/N-2 closed by AC-2, AC-3" in proc.stdout, (by_ref["sprint-01/N-2"], proc.stdout))
        check("an issue the contract left is not closed", by_ref["sprint-01/N-1"]["status"] == "unconfirmed", by_ref["sprint-01/N-1"])
        closures = [e for e in log_lines(root) if e.get("kind") == "closure"]
        check("an issue the log does not know gets no closure, and each round keeps its own",
              [(c["round"], c["ref"]) for c in closures] == [(1, "sprint-01/B-1"), (2, "sprint-01/N-2"), (2, "sprint-01/B-1")], closures)
        check("an issue its own sprint already resolved keeps that account of it",
              by_ref["sprint-01/B-1"]["closedBy"] is None and by_ref["sprint-01/B-1"]["goneInRound"] == 2, by_ref["sprint-01/B-1"])
        proc = run(root, "issues")
        check("the text form says which sprint closed it, and by what",
              f"sprint-01/N-2  non-blocking  rounds 1, 2; taken by sprint-02 as AC-2, AC-3, passed in round 2 at {closing[:7]}" in proc.stdout, proc.stdout)
        proc, handed = carry(3)
        check("a closed issue is not handed on; a left one is",
              [i["ref"] for i in handed["issues"]] == ["sprint-01/N-1"], handed)

        record_sprint(2, 2, AC_1="pass", AC_2="pass", AC_3="pass")
        check("recording the closing round again does not double its closures",
              len([e for e in log_lines(root) if e.get("kind") == "closure"]) == 3, [e for e in log_lines(root) if e.get("kind") == "closure"])
        record_sprint(2, 3, AC_1="pass", AC_2="fail", AC_3="pass")
        by_ref = {h["ref"]: h for h in history(root)["issues"]}
        check("if a later round of that sprint fails the criterion, the issue is open again",
              by_ref["sprint-01/N-2"]["status"] == "open" and by_ref["sprint-01/N-2"]["closedBy"] is None, by_ref["sprint-01/N-2"])

        run(root, "record", fixture(root, "final.json", dict(verdict(1), criteria=criteria(SPEC_1="pass"))))
        check("a final round closes nothing, with or without a contract beside it",
              len([e for e in log_lines(root) if e.get("kind") == "closure" and e.get("phase") == "final"]) == 0)
        proc = run(root, "carry", "--out", os.path.join(root, "x.json"))
        check("carry needs to know which sprint it is for", proc.returncode != 0)
    finally:
        shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(root + "-fixtures", ignore_errors=True)

    # ---- a log written before rounds had their own line
    root, base = new_project()
    try:
        old = [{"ts": "2026-11-20T00:00:00Z", "phase": "final", "sprint": None, "round": r, "commit": base, "id": i,
                "blocking": True, "preExisting": False, "dimension": None, "criterionId": None,
                "summary": "s", "file": "app/notes.py", "mechanism": "m"} for r, i in ((1, "B-1"), (1, "B-2"), (2, "B-2"))]
        write(root, ".harness/issues.jsonl", "".join(json.dumps(e) + "\n" for e in old))
        report = history(root)
        check("an old log is still read: rounds are taken from the issues they raised",
              {h["ref"]: h["status"] for h in report["issues"]} == {"final/B-1": "resolved", "final/B-2": "open"}
              and report["unmarkedRounds"] == 2, report)
        proc = run(root, "issues")
        check("and the text form says what such a log cannot show", "Note: 2 round(s) were recorded before" in proc.stdout, proc.stdout)
        check("an old entry with no line number or repro prints without one",
              "cause: app/notes.py — m" in proc.stdout and proc.returncode == 0, proc.stdout)
        candidates = json.loads(run(root, "candidates", "--json").stdout)
        check("candidates reads an old log the same way", [c["issues"] for c in candidates if c["kind"] == "recurring-issue"] == [["final/B-2"]], candidates)
    finally:
        shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(root + "-fixtures", ignore_errors=True)

    print()
    if FAILURES:
        print(f"{len(FAILURES)} failing case(s): {', '.join(FAILURES)}")
        return 1
    print(f"all {COUNT} rules cases pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
