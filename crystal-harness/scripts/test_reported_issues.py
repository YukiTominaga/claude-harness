#!/usr/bin/env python3
"""Regression tests for reported issues (scripts/reported_issues.py).

A report from the human fails quietly in two ways: it is dropped — never handed
to a round, or handed and never answered for — or it is closed on somebody's say-so
rather than an evaluator's finding. The hand-over, the statuses derived from the
log, and what a verdict's results do to them are tested here.

No framework — run it directly:

    python3 crystal-harness/scripts/test_reported_issues.py

Exits 0 when every case passes, 1 otherwise.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "reported_issues.py")

FAILURES = []
COUNT = 0


def check(name, condition, detail=""):
    global COUNT
    COUNT += 1
    if not condition:
        FAILURES.append(name)
    print(f"{'PASS' if condition else 'FAIL'}  {name}{'' if condition else '  <- ' + str(detail)[:600]}")


def new_project(state=None):
    root = tempfile.mkdtemp(prefix="reported-test-")
    os.makedirs(os.path.join(root, ".harness"))
    if state is not None:
        with open(os.path.join(root, ".harness", "state.json"), "w", encoding="utf-8") as f:
            json.dump(state, f)
    return root


def write(root, rel, content):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content if isinstance(content, str) else json.dumps(content))
    return path


def run(root, *args):
    return subprocess.run(["python3", SCRIPT, *args, "--project-dir", root], capture_output=True, text=True)


def listing(root, status=None):
    args = ["list", "--json"] + (["--status", status] if status else [])
    return json.loads(run(root, *args).stdout)


def by_id(root):
    return {i["id"]: i for i in listing(root)["issues"]}


def lines(root):
    path = os.path.join(root, ".harness", "reported-issues.jsonl")
    if not os.path.isfile(path):
        return []
    with open(path, "r", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def verdict(root, name, results, phase="sprint", sprint=2, round_number=1):
    return write(root, f"fixtures/{name}.json", {
        "phase": phase, "sprint": sprint, "round": round_number,
        "environment": {"reportedIssues": results},
    })


STATE = {"schemaVersion": 3, "phase": "qa", "currentSprint": 2, "currentRound": 1}


def test_add():
    root = new_project(STATE)
    try:
        hostile = "Saving a note with `code` in it shows $(whoami); the title says \"it's saved\" but it is not.\n\nSeen twice."
        path = write(root, ".harness/artifacts/reported-issue.txt", hostile)
        proc = run(root, "add", "--text-file", path)
        state = by_id(root)
        check("add records a report as it was written, quotes and all",
              proc.returncode == 0 and "human/H-1" in proc.stdout and state["H-1"]["text"] == hostile, proc.stdout + proc.stderr)
        check("a new report is open and named with its scope",
              state["H-1"]["status"] == "open" and state["H-1"]["ref"] == "human/H-1", state)
        check("it remembers what the run was doing when it was reported", state["H-1"]["reportedDuring"] == "sprint 2 round 1", state["H-1"])

        proc = run(root, "add", "--text", "  saving a NOTE with `code` in it shows $(whoami); the title says \"it's saved\" but it is not.  seen twice. ")
        check("the same report reworded only in case and spacing adds nothing",
              proc.returncode == 0 and "already records" in proc.stdout and len(lines(root)) == 1, proc.stdout)
        run(root, "add", "--text", "The export button does nothing")
        check("ids count up", sorted(by_id(root)) == ["H-1", "H-2"])

        before = len(lines(root))
        check("an empty report is refused", run(root, "add", "--text", "  ").returncode == 1)
        check("an over-long report is refused", run(root, "add", "--text", "x" * 4001).returncode == 1)
        check("--text and --text-file together are refused", run(root, "add", "--text", "a", "--text-file", path).returncode == 1)
        check("a missing text file is refused", run(root, "add", "--text-file", os.path.join(root, "nope.txt")).returncode == 1)
        check("add with no text at all is refused", run(root, "add").returncode == 1 and len(lines(root)) == before)
    finally:
        shutil.rmtree(root, ignore_errors=True)

    bare = tempfile.mkdtemp(prefix="reported-test-bare-")
    try:
        proc = run(bare, "add", "--text", "anything")
        check("add outside a run exits 1 and writes nothing", proc.returncode == 1 and not os.path.exists(os.path.join(bare, ".harness")), proc.stderr)
        check("list outside a run says there is nothing", run(bare, "list").returncode == 0)
    finally:
        shutil.rmtree(bare, ignore_errors=True)


def test_hand_and_record():
    root = new_project(STATE)
    try:
        out = os.path.join(root, ".harness", "sprints", "02", "reported-issues.json")
        write(root, ".harness/sprints/02/reported-issues.json", {"issues": [{"ref": "human/H-9"}]})
        proc = run(root, "hand", "--out", out)
        check("nothing open: hand writes no file and removes a stale one",
              proc.returncode == 0 and proc.stdout.startswith("0 reported issue(s)") and not os.path.exists(out), proc.stdout)

        run(root, "add", "--text", "Deleting a note leaves it in the list until reload")   # H-1
        run(root, "add", "--text", "The export button does nothing")                       # H-2
        run(root, "add", "--text", "Sorting by date is oldest first")                      # H-3
        proc = run(root, "hand", "--out", out)
        handed = json.load(open(out, encoding="utf-8"))
        check("hand writes every open report", proc.returncode == 0
              and [i["ref"] for i in handed["issues"]] == ["human/H-1", "human/H-2", "human/H-3"], handed)
        check("a report nobody has looked at yet carries no earlier finding", handed["issues"][0]["lastSeen"] is None, handed["issues"][0])

        v1 = verdict(root, "v1", [
            {"ref": "human/H-1", "result": "fixed", "evidence": "DELETE /notes/3 then GET /notes: gone without a reload"},
            {"ref": "human/H-2", "result": "present", "evidence": "POST /export returns 200 with an empty body", "issueId": "B-2"},
            {"ref": "human/H-3", "result": "returned", "evidence": "spec.md 'Behaviour and states' says the list is oldest first"},
        ])
        proc = run(root, "record", v1)
        state = by_id(root)
        check("record takes each report's result from the verdict",
              proc.returncode == 0 and (state["H-1"]["status"], state["H-2"]["status"], state["H-3"]["status"]) == ("resolved", "open", "returned"),
              proc.stdout + proc.stderr)
        check("a result keeps its evidence, its round and the issue it was filed as",
              state["H-2"]["lastResult"]["issueId"] == "B-2" and state["H-2"]["lastResult"]["where"] == "sprint 2 round 1"
              and "empty body" in state["H-2"]["lastResult"]["evidence"], state["H-2"])
        before = len(lines(root))
        run(root, "record", v1)
        check("recording the same verdict again adds nothing", len(lines(root)) == before)

        proc = run(root, "hand", "--out", out)
        handed = json.load(open(out, encoding="utf-8"))
        check("only what is still open is handed again — not what was fixed, and not what went back to the human",
              [i["ref"] for i in handed["issues"]] == ["human/H-2"], handed)
        check("a report that is still there carries what the last evaluator saw",
              handed["issues"][0]["lastSeen"]["result"] == "present" and handed["issues"][0]["lastSeen"]["issueId"] == "B-2", handed["issues"][0])

        # The same sprint's next round: a revision fixed H-2 and broke H-1 again.
        v2 = verdict(root, "v2", [
            {"ref": "human/H-1", "result": "present", "evidence": "the row is back after the revision", "issueId": "B-3"},
            {"ref": "human/H-2", "result": "fixed", "evidence": "export returns the CSV"},
            {"ref": "human/H-3", "result": "returned", "evidence": "as specified"},
        ], round_number=2)
        run(root, "record", v2)
        state = by_id(root)
        check("the last result wins: a report found present after it was fixed is open again",
              (state["H-1"]["status"], state["H-2"]["status"]) == ("open", "resolved"), state)

        counts = listing(root)["counts"]
        check("counts by status", counts == {"open": 1, "returned": 1, "resolved": 1, "withdrawn": 0}, counts)
        only = listing(root, "returned")
        check("--status filters the list and leaves the counts whole", [i["id"] for i in only["issues"]] == ["H-3"] and only["counts"] == counts, only)
        text = run(root, "list").stdout
        check("the first line of list stands on its own",
              text.splitlines()[0] == "3 reported issue(s): 1 open, 1 returned to you, 1 resolved, 0 withdrawn", text)
        check("list says what the evaluator found and where",
              "still present in sprint 2 round 2" in text and "as B-3" in text and "fixed in sprint 2 round 2" in text
              and "/crystal-harness:backlog" in text, text)

        final = verdict(root, "f1", [{"ref": "human/H-1", "result": "fixed", "evidence": "gone"}], phase="final", sprint=None, round_number=4)
        run(root, "record", final)
        check("a final round's result is named as one", by_id(root)["H-1"]["lastResult"]["where"] == "final round 4", by_id(root)["H-1"])
        proc = run(root, "add", "--text", "deleting a note leaves it in the list until reload")
        check("a resolved defect reported again is a new report — it came back",
              proc.returncode == 0 and by_id(root).get("H-4", {}).get("status") == "open", proc.stdout)
        proc = run(root, "add", "--text", "sorting by date is oldest first")
        state = by_id(root)
        check("a returned report made again is a new report, and the returned one stays as it was",
              proc.returncode == 0 and state.get("H-5", {}).get("status") == "open" and state["H-3"]["status"] == "returned", proc.stdout)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_record_refuses_what_it_cannot_place():
    root = new_project(STATE)
    try:
        run(root, "add", "--text", "One")
        before = len(lines(root))
        proc = run(root, "record", verdict(root, "unknown", [
            {"ref": "human/H-1", "result": "fixed", "evidence": "e"},
            {"ref": "human/H-7", "result": "fixed", "evidence": "e"},
        ]))
        check("a result for a report that does not exist records nothing at all",
              proc.returncode == 1 and "human/H-7" in proc.stderr and len(lines(root)) == before, proc.stderr)
        proc = run(root, "record", verdict(root, "bad", [{"ref": "human/H-1", "result": "probably"}]))
        check("a result that is not one of the three is refused", proc.returncode == 1 and len(lines(root)) == before, proc.stderr)
        proc = run(root, "record", write(root, "fixtures/none.json", {"phase": "final", "round": 1, "environment": {}}))
        check("a verdict that was handed nothing records nothing and is not an error",
              proc.returncode == 0 and proc.stdout.startswith("0 reported issue(s)") and len(lines(root)) == before, proc.stdout)
        check("something that is not a verdict is refused", run(root, "record", write(root, "fixtures/x.json", {"phase": "final"})).returncode == 1)
        check("a missing verdict is refused", run(root, "record", os.path.join(root, "nope.json")).returncode == 1)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_withdraw():
    root = new_project(STATE)
    try:
        for text in ("One", "Two", "Three"):
            run(root, "add", "--text", text)
        run(root, "record", verdict(root, "v", [
            {"ref": "human/H-2", "result": "returned", "evidence": "as specified"},
            {"ref": "human/H-3", "result": "fixed", "evidence": "works"},
        ]))
        note = write(root, ".harness/artifacts/reported-note.txt", "It was my `config`, not a bug")
        proc = run(root, "withdraw", "H-1", "human/H-2", "--note-file", note)
        state = by_id(root)
        check("the human can take back an open or a returned report, by id or by ref",
              proc.returncode == 0 and state["H-1"]["status"] == "withdrawn" and state["H-2"]["status"] == "withdrawn", proc.stdout + proc.stderr)
        check("the reason stays with it, as written", state["H-1"]["note"] == "It was my `config`, not a bug", state["H-1"])

        before = len(lines(root))
        proc = run(root, "withdraw", "H-3")
        check("a resolved report cannot be withdrawn", proc.returncode == 1 and "already resolved" in proc.stderr and len(lines(root)) == before, proc.stderr)
        check("a report cannot be withdrawn twice", run(root, "withdraw", "H-1").returncode == 1 and len(lines(root)) == before)
        run(root, "add", "--text", "Four")
        proc = run(root, "withdraw", "H-4", "H-9")
        check("an unknown id fails the whole call and withdraws nothing",
              proc.returncode == 1 and by_id(root)["H-4"]["status"] == "open", proc.stderr)

        run(root, "record", verdict(root, "late", [{"ref": "human/H-1", "result": "present", "evidence": "e", "issueId": "B-1"}], round_number=2))
        check("a withdrawal is final, whatever a later verdict says", by_id(root)["H-1"]["status"] == "withdrawn")
        out = os.path.join(root, ".harness", "final", "01", "reported-issues.json")
        run(root, "hand", "--out", out)
        check("a withdrawn report is never handed over",
              [i["ref"] for i in json.load(open(out, encoding="utf-8"))["issues"]] == ["human/H-4"])
        proc = run(root, "add", "--text", "one")
        check("a withdrawn report made again is a new report", proc.returncode == 0 and "H-5" in by_id(root), proc.stdout)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_damaged_log():
    root = new_project(STATE)
    try:
        run(root, "add", "--text", "First")
        with open(os.path.join(root, ".harness", "reported-issues.jsonl"), "a", encoding="utf-8") as f:
            f.write("{ torn line\n")
            f.write('["not", "an", "entry"]\n')
            f.write('{"kind": "report", "id": "not-an-id", "text": "ignored"}\n')
            f.write('{"kind": "result", "ref": "human/H-1", "result": "maybe"}\n')
        proc = run(root, "add", "--text", "Second")
        state = by_id(root)
        check("damaged lines are skipped and the log stays usable",
              proc.returncode == 0 and sorted(state) == ["H-1", "H-2"] and state["H-1"]["status"] == "open", state)
    finally:
        shutil.rmtree(root, ignore_errors=True)
    empty = new_project(STATE)
    try:
        check("an empty log says so", "No reported issues" in run(empty, "list").stdout)
    finally:
        shutil.rmtree(empty, ignore_errors=True)


def main():
    for test in (
        test_add,
        test_hand_and_record,
        test_record_refuses_what_it_cannot_place,
        test_withdraw,
        test_damaged_log,
    ):
        test()
    print()
    if FAILURES:
        print(f"{len(FAILURES)} failing case(s): {', '.join(FAILURES)}")
        return 1
    print(f"all {COUNT} reported-issue cases pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
