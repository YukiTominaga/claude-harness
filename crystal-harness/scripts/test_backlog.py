#!/usr/bin/env python3
"""Regression tests for the backlog (scripts/backlog.py).

The backlog is how something the spec never covered reaches the spec. It fails
quietly in two directions: an agent's proposal that becomes part of the spec
without a human ever approving it, and an approved item that is recorded as
written into the spec when the spec never took it up. Both are tested here,
along with the derived statuses everything else reads.

No framework — run it directly:

    python3 crystal-harness/scripts/test_backlog.py

Exits 0 when every case passes, 1 otherwise.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile

BACKLOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "backlog.py")

FAILURES = []
COUNT = 0


def check(name, condition, detail=""):
    global COUNT
    COUNT += 1
    if not condition:
        FAILURES.append(name)
    print(f"{'PASS' if condition else 'FAIL'}  {name}{'' if condition else '  <- ' + str(detail)}")


def new_project(state=None):
    root = tempfile.mkdtemp(prefix="backlog-test-")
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
    return subprocess.run(["python3", BACKLOG, *args, "--project-dir", root], capture_output=True, text=True)


def items(root, status=None):
    args = ["list", "--json"] + (["--status", status] if status else [])
    return json.loads(run(root, *args).stdout)


def by_id(root):
    return {i["id"]: i for i in items(root)["items"]}


def lines(root):
    path = os.path.join(root, ".harness", "backlog.jsonl")
    if not os.path.isfile(path):
        return []
    with open(path, "r", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


STATE = {"schemaVersion": 3, "phase": "building", "currentSprint": 2, "currentRound": 1}
PROPOSAL = {"title": "Empty history", "text": "The history view needs an empty state.",
            "why": "spec.md 'Surfaces' describes the list but not what shows with no sessions.",
            "assumption": "Rendered a one-line 'No sessions yet' message."}


def test_add():
    root = new_project(STATE)
    try:
        proc = run(root, "add", "--text", "Export a session history as CSV")
        state = by_id(root)
        check("add records a human item", proc.returncode == 0 and "BL-1" in proc.stdout and list(state) == ["BL-1"], proc.stdout + proc.stderr)
        check("a human item is approved by being asked for", state["BL-1"]["status"] == "approved" and state["BL-1"]["source"] == "human", state)
        check("add stamps where the run was", (state["BL-1"]["phase"], state["BL-1"]["sprint"], state["BL-1"]["round"]) == ("building", 2, 1), state)

        proc = run(root, "add", "--text", "  export a   SESSION history as csv ")
        check("the same request reworded only in case and spacing adds nothing",
              proc.returncode == 0 and "already records" in proc.stdout and len(lines(root)) == 1, proc.stdout)
        proc = run(root, "add", "--text", "Dark mode", "--title", "Theme")
        check("ids count up", proc.returncode == 0 and by_id(root)["BL-2"]["title"] == "Theme", proc.stdout)

        hostile = "Show `uptime` and $(whoami) in the footer; say \"it's live\"\n\nOn two lines."
        path = write(root, ".harness/artifacts/backlog-item.txt", hostile)
        proc = run(root, "add", "--text-file", path)
        check("text from a file is recorded as written, quotes and all",
              proc.returncode == 0 and by_id(root)["BL-3"]["text"] == hostile, proc.stdout + proc.stderr)
        run(root, "decide", "--reject", "BL-3", "--note-file", path)
        check("a note from a file is recorded as written", by_id(root)["BL-3"]["note"] == hostile, by_id(root)["BL-3"])
        before = len(lines(root))
        check("--text and --text-file together are refused", run(root, "add", "--text", "a", "--text-file", path).returncode == 1)
        check("a missing text file is refused", run(root, "add", "--text-file", os.path.join(root, "nope.txt")).returncode == 1)
        check("add with no text at all is refused", run(root, "add").returncode == 1 and len(lines(root)) == before)
        check("an empty text is refused", run(root, "add", "--text", "   ").returncode == 1 and len(lines(root)) == before)
        check("an over-long text is refused", run(root, "add", "--text", "x" * 4001).returncode == 1 and len(lines(root)) == before)
    finally:
        shutil.rmtree(root, ignore_errors=True)

    bare = tempfile.mkdtemp(prefix="backlog-test-bare-")
    try:
        proc = run(bare, "add", "--text", "anything")
        check("add outside a run exits 1 and writes nothing", proc.returncode == 1 and not os.path.exists(os.path.join(bare, ".harness")), proc.stderr)
        check("list outside a run says there is nothing", run(bare, "list").returncode == 0)
    finally:
        shutil.rmtree(bare, ignore_errors=True)


def test_collect():
    root = new_project(STATE)
    try:
        proc = run(root, "collect", ".harness/sprints/02")
        check("no proposals directory is not an error", proc.returncode == 0 and "0 proposal(s) recorded" in proc.stdout, proc.stdout + proc.stderr)

        write(root, ".harness/sprints/02/proposals/generator.json", {"proposals": [PROPOSAL]})
        write(root, ".harness/sprints/02/proposals/evaluator-api.json", {"proposals": [
            {"text": "DELETE of an unknown id should be 404, the spec does not say.", "why": "spec.md 'Behaviour' lists only the happy path."},
        ]})
        proc = run(root, "collect", ".harness/sprints/02")
        state = by_id(root)
        check("collect records one item per proposal", proc.returncode == 0 and sorted(state) == ["BL-1", "BL-2"], proc.stdout + proc.stderr)
        gen = next(i for i in state.values() if i["source"] == "harness-generator")
        ev = next(i for i in state.values() if i["source"] == "harness-evaluator")
        check("an agent's proposal waits for a human", gen["status"] == "proposed" and ev["status"] == "proposed", state)
        check("the file name says who proposed it, and through which lens", ev["lens"] == "api" and gen["lens"] is None, (gen, ev))
        check("a sprint proposal is stamped with its sprint and the round in state.json",
              (gen["sprint"], gen["round"]) == (2, 1) and gen["file"] == ".harness/sprints/02/proposals/generator.json", gen)
        check("the proposal keeps its evidence and what was assumed meanwhile",
              gen["why"] == PROPOSAL["why"] and gen["assumption"] == PROPOSAL["assumption"] and gen["title"] == "Empty history", gen)

        proc = run(root, "collect", ".harness/sprints/02")
        check("collecting the same round again adds nothing", proc.returncode == 0 and "2 already known" in proc.stdout and len(by_id(root)) == 2, proc.stdout)

        write(root, ".harness/final/03/proposals/evaluator.json", {"proposals": [
            {"text": "The spec never says what a refresh mid-session does.", "why": "Refreshing during a running timer loses the session."},
            {"text": "the history view needs an EMPTY state.", "why": "seen again in the final assessment"},
        ]})
        proc = run(root, "collect", ".harness/final/03")
        state = by_id(root)
        check("a proposal already raised by another agent is not recorded twice",
              proc.returncode == 0 and len(state) == 3 and "1 already known" in proc.stdout, proc.stdout)
        check("a final-round proposal is stamped with its round and no sprint",
              (state["BL-3"]["phase"], state["BL-3"]["sprint"], state["BL-3"]["round"]) == ("final", None, 3), state["BL-3"])

        check("something that is not a round directory is refused",
              run(root, "collect", ".harness/sprints").returncode == 1 and run(root, "collect", "src").returncode == 1
              and run(root, "collect", ".harness/sprints/../../src/01").returncode == 1)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_collect_rejects_malformed_files():
    root = new_project(STATE)
    try:
        d = ".harness/sprints/02/proposals"
        write(root, f"{d}/generator.json", "{ not json")
        write(root, f"{d}/evaluator.json", {"proposals": [
            {"text": "A valid one.", "why": "seen"},
            {"text": "No evidence."},
        ]})
        write(root, f"{d}/evaluator-code.json", {"proposals": [{"text": "Kept.", "why": "seen in app/db.py"}]})
        write(root, f"{d}/planner.json", {"proposals": [{"text": "From nobody.", "why": "x"}]})
        write(root, f"{d}/evaluator-tests.json", {"proposals": [{"text": "t", "why": "w", "status": "approved"}]})
        proc = run(root, "collect", ".harness/sprints/02")
        state = by_id(root)
        check("a rejected file makes collect exit 2", proc.returncode == 2, proc.stdout + proc.stderr)
        check("unreadable JSON is reported, not guessed at", "generator.json: not readable as JSON" in proc.stdout, proc.stdout)
        check("a proposal with no evidence rejects its whole file",
              "evaluator.json: proposals[2].why" in proc.stdout and not any(i["text"] == "A valid one." for i in state.values()), proc.stdout)
        check("a file nobody owns is ignored and named", "planner.json: not a name anybody writes" in proc.stdout
              and not any(i["text"] == "From nobody." for i in state.values()), proc.stdout)
        check("an agent cannot hand in its own status", "evaluator-tests.json: proposals[1] has unknown field(s): status" in proc.stdout
              and not any(i["text"] == "t" for i in state.values()), proc.stdout)
        check("a sound file beside rejected ones is still recorded",
              [i["text"] for i in state.values()] == ["Kept."] and state["BL-1"]["lens"] == "code", state)

        write(root, f"{d}/generator.json", {"proposals": "none"})
        check("proposals must be an array", "must be an object with a \"proposals\" array" in run(root, "collect", ".harness/sprints/02").stdout)
        write(root, f"{d}/generator.json", {"proposals": ["just text"]})
        check("each proposal must be an object", "proposals[1] must be an object" in run(root, "collect", ".harness/sprints/02").stdout)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_decide_and_statuses():
    root = new_project(STATE)
    try:
        run(root, "add", "--text", "Human item one")                       # BL-1
        write(root, ".harness/sprints/02/proposals/generator.json", {"proposals": [
            PROPOSAL, {"text": "Second proposal.", "why": "seen"}, {"text": "Third proposal.", "why": "seen"},
        ]})
        run(root, "collect", ".harness/sprints/02")                         # BL-2, BL-3, BL-4

        proc = run(root, "decide", "--approve", "BL-2", "--reject", "BL-3", "--note", "out of scope for this product")
        state = by_id(root)
        check("decide records approval and rejection", proc.returncode == 0
              and (state["BL-2"]["status"], state["BL-3"]["status"], state["BL-4"]["status"]) == ("approved", "rejected", "proposed"), state)
        check("the note stays with the decision", state["BL-3"]["note"] == "out of scope for this product", state["BL-3"])

        before = len(lines(root))
        proc = run(root, "decide", "--approve", "BL-4", "BL-99")
        check("an unknown id fails the whole call and records nothing",
              proc.returncode == 1 and "BL-99 is not in the backlog" in proc.stderr and len(lines(root)) == before
              and by_id(root)["BL-4"]["status"] == "proposed", proc.stderr)
        check("naming nothing is refused", run(root, "decide").returncode == 1)
        check("one id under both flags is refused", run(root, "decide", "--approve", "BL-4", "--reject", "BL-4").returncode == 1
              and by_id(root)["BL-4"]["status"] == "proposed")

        run(root, "decide", "--reject", "BL-2")
        check("the last decision wins", by_id(root)["BL-2"]["status"] == "rejected")
        run(root, "decide", "--approve", "BL-2")
        check("…in both directions", by_id(root)["BL-2"]["status"] == "approved")
        run(root, "decide", "--reject", "BL-1")
        check("a human can withdraw an item of their own", by_id(root)["BL-1"]["status"] == "rejected")
        proc = run(root, "add", "--text", "human item ONE")
        check("a rejected item asked for again is a new item", proc.returncode == 0 and by_id(root).get("BL-5", {}).get("status") == "approved", proc.stdout)

        write(root, ".harness/final/01/proposals/evaluator.json", {"proposals": [{"text": "second proposal.", "why": "again"}]})
        run(root, "collect", ".harness/final/01")
        check("a rejected proposal an agent raises again stays rejected and is not re-recorded",
              len(by_id(root)) == 5 and by_id(root)["BL-3"]["status"] == "rejected")

        counts = items(root)["counts"]
        check("counts by status", counts == {"proposed": 1, "held": 0, "approved": 2, "specified": 0, "rejected": 2}, counts)
        only = items(root, "proposed")
        check("--status filters the items and leaves the counts whole", [i["id"] for i in only["items"]] == ["BL-4"] and only["counts"] == counts, only)

        text = run(root, "list").stdout
        check("the first line of list stands on its own",
              text.splitlines()[0] == "5 backlog item(s): 1 waiting for approval, 0 approved and held, 2 approved and not yet in the spec, 0 in the spec, 2 rejected", text)
        check("list shows who raised an item, its evidence and what was assumed",
              "BL-2  generator, sprint 2 round 1 — Empty history" in text and "why: spec.md 'Surfaces'" in text
              and "meanwhile: Rendered a one-line" in text and "BL-5  human" in text, text)
    finally:
        shutil.rmtree(root, ignore_errors=True)

    empty = new_project(STATE)
    try:
        check("an empty backlog says so", "No backlog items" in run(empty, "list").stdout)
    finally:
        shutil.rmtree(empty, ignore_errors=True)


def test_pending_and_specified():
    root = new_project(STATE)
    try:
        out = os.path.join(root, ".harness", "sprints", "03", "backlog-items.json")
        write(root, ".harness/sprints/03/backlog-items.json", {"sprint": 3, "items": [{"id": "BL-9"}]})
        proc = run(root, "pending", "--sprint", "3", "--out", out)
        check("nothing approved: pending writes no file and removes a stale one",
              proc.returncode == 0 and proc.stdout.startswith("0 backlog item(s)") and not os.path.exists(out), proc.stdout)

        run(root, "add", "--text", "Export a session history as CSV")       # BL-1 approved
        write(root, ".harness/sprints/02/proposals/generator.json", {"proposals": [PROPOSAL, {"text": "Unapproved.", "why": "seen"}]})
        run(root, "collect", ".harness/sprints/02")                         # BL-2, BL-3 proposed
        run(root, "decide", "--approve", "BL-2")

        proc = run(root, "pending", "--sprint", "3", "--out", out)
        handed = json.load(open(out, encoding="utf-8"))
        check("pending hands over approved items only — never an undecided proposal",
              proc.returncode == 0 and handed["sprint"] == 3 and [i["id"] for i in handed["items"]] == ["BL-1", "BL-2"], handed)
        check("each handed item says who raised it and carries its evidence",
              handed["items"][0]["raised"] == "human" and handed["items"][1]["raised"] == "generator, sprint 2 round 1"
              and handed["items"][1]["why"] == PROPOSAL["why"] and handed["items"][1]["assumption"] == PROPOSAL["assumption"], handed)

        check("specified without a spec exits 1", run(root, "specified", "--file", out).returncode == 1)
        write(root, ".harness/spec.md", "# Timer\n\n## Feature ordering\n11. CSV export of the history (BL-1)\n12. See BL-20 and BL-21.\n")
        before = len(lines(root))
        proc = run(root, "specified", "--file", out)
        # The spec names BL-20 and BL-21, which must not count as naming BL-2.
        check("an item the spec does not name is not recorded as written in",
              proc.returncode == 2 and "BL-2 is not named anywhere" in proc.stdout and "BL-1 is not" not in proc.stdout
              and len(lines(root)) == before and by_id(root)["BL-1"]["status"] == "approved", proc.stdout)

        write(root, ".harness/spec.md", "# Timer\n\n## Feature ordering\n11. CSV export of the history (BL-1)\n12. Empty state for the history view (BL-2)\n")
        proc = run(root, "specified", "--file", out)
        state = by_id(root)
        check("once the spec names every item, they are in the spec",
              proc.returncode == 0 and state["BL-1"]["status"] == "specified" and state["BL-2"]["status"] == "specified"
              and state["BL-1"]["specifiedBeforeSprint"] == 3 and state["BL-3"]["status"] == "proposed", state)
        check("recording the same hand-over twice adds nothing", run(root, "specified", "--file", out).returncode == 0
              and sum(1 for line in lines(root) if line.get("kind") == "specified") == 1)

        proc = run(root, "decide", "--reject", "BL-1")
        check("a decision cannot undo an item that is already in the spec",
              proc.returncode == 1 and "already in spec.md" in proc.stderr and by_id(root)["BL-1"]["status"] == "specified", proc.stderr)
        proc = run(root, "pending", "--sprint", "4", "--out", out)
        check("a specified item is not handed over again", proc.stdout.startswith("0 backlog item(s)") and not os.path.exists(out), proc.stdout)
        proc = run(root, "add", "--text", "export a session history as csv")
        check("asking again for what the spec already has adds nothing", "already records this (specified)" in proc.stdout, proc.stdout)

        write(root, ".harness/sprints/04/backlog-items.json", {"sprint": 4, "items": []})
        check("a hand-over file with no items is refused", run(root, "specified", "--file", os.path.join(root, ".harness/sprints/04/backlog-items.json")).returncode == 1)
        check("a missing hand-over file is refused", run(root, "specified", "--file", os.path.join(root, "nope.json")).returncode == 1)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_hold_and_record():
    """Approving is three things: build it, hold it, or write down what the build already does."""
    root = new_project(STATE)
    try:
        out = os.path.join(root, ".harness", "sprints", "03", "backlog-items.json")
        write(root, ".harness/final/02/proposals/evaluator.json", {"proposals": [
            {"text": "A refresh discards a running session.", "why": "seen", "built": True},      # BL-1
            {"text": "A refresh restores a running session.", "why": "seen", "built": False},     # BL-2
            {"text": "The history is capped at 500 rows.", "why": "seen"},                        # BL-3
        ]})
        proc = run(root, "collect", ".harness/final/02")
        state = by_id(root)
        check("a proposal carries its proposer's claim about the build",
              proc.returncode == 0 and (state["BL-1"]["built"], state["BL-2"]["built"], state["BL-3"]["built"]) == (True, False, None), state)
        text = run(root, "list").stdout
        check("list shows that claim on an undecided proposal",
              "the build already does this, its proposer says" in text and "the build does not do this yet" in text
              and "did not say whether the build already does this" in text, text)

        write(root, ".harness/sprints/02/proposals/generator.json", {"proposals": [{"text": "Bad.", "why": "seen", "built": "yes"}]})
        proc = run(root, "collect", ".harness/sprints/02")
        check("built must be a boolean", proc.returncode == 2 and "built must be true, false, or absent" in proc.stdout
              and len(by_id(root)) == 3, proc.stdout)

        proc = run(root, "decide", "--record", "BL-1", "--hold", "BL-2")
        state = by_id(root)
        check("decide records a spec-only approval and a hold",
              proc.returncode == 0 and (state["BL-1"]["status"], state["BL-1"]["mode"]) == ("approved", "record")
              and (state["BL-2"]["status"], state["BL-2"]["mode"]) == ("held", None) and "NOTE" not in proc.stdout, (state, proc.stdout))
        check("one id under two flags is refused", run(root, "decide", "--record", "BL-3", "--hold", "BL-3").returncode == 1
              and by_id(root)["BL-3"]["status"] == "proposed")

        proc = run(root, "pending", "--sprint", "3", "--out", out)
        handed = json.load(open(out, encoding="utf-8"))
        check("a held item is not handed over, and spec-only items need no sprint",
              [(i["id"], i["mode"]) for i in handed["items"]] == [("BL-1", "record")] and handed["needsSprint"] is False
              and "needsSprint: false" in proc.stdout.splitlines()[1], (handed, proc.stdout))

        write(root, ".harness/spec.md", "# Timer\n\n## Behaviour and states\nA refresh discards the session.\n\n"
                                        "## Feature ordering\n1. Timer\n12. Refresh behaviour (BL-1)\n\n## Amendments\n- BL-1 …\n")
        before = len(lines(root))
        proc = run(root, "specified", "--file", out)
        check("a spec-only item that became a feature-ordering entry is refused",
              proc.returncode == 2 and "BL-1 is a `record` item" in proc.stdout and len(lines(root)) == before, proc.stdout)
        write(root, ".harness/spec.md", "# Timer\n\n## Behaviour and states\nA refresh discards the session.\n\n"
                                        "## Feature ordering\n1. Timer\n\n## Amendments\n- BL-1 (evaluator, recorded): refresh …\n")
        proc = run(root, "specified", "--file", out)
        state = by_id(root)
        check("named only outside the feature ordering, it is in the spec — and still known as spec only",
              proc.returncode == 0 and (state["BL-1"]["status"], state["BL-1"]["mode"]) == ("specified", "record"), (state, proc.stdout))
        check("list says nothing was built for it", "spec only: the build already does this" in run(root, "list").stdout)

        proc = run(root, "pending", "--sprint", "3", "--out", out)
        check("with only a held item left, nothing is handed", proc.stdout.startswith("0 backlog item(s)") and not os.path.exists(out), proc.stdout)
        run(root, "decide", "--approve", "BL-2")
        proc = run(root, "decide", "--record", "BL-3")
        check("recording what nobody said is built warns, and still records the human's decision",
              proc.returncode == 0 and "NOTE  BL-3" in proc.stdout and by_id(root)["BL-3"]["mode"] == "record", proc.stdout)
        proc = run(root, "pending", "--sprint", "3", "--out", out)
        handed = json.load(open(out, encoding="utf-8"))
        check("a held item approved again is handed, and one item to build means a sprint",
              [(i["id"], i["mode"]) for i in handed["items"]] == [("BL-2", "build"), ("BL-3", "record")]
              and handed["needsSprint"] is True and "needsSprint: true" in proc.stdout, (handed, proc.stdout))
        counts = items(root)["counts"]
        check("counts include held", counts == {"proposed": 0, "held": 0, "approved": 2, "specified": 1, "rejected": 0}, counts)

        # A decision line written before modes existed approved an item to be built.
        with open(os.path.join(root, ".harness", "backlog.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps({"kind": "decision", "id": "BL-3", "decision": "approved", "note": None}) + "\n")
        check("an approval with no mode means build", by_id(root)["BL-3"]["mode"] == "build")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_damaged_log():
    root = new_project(STATE)
    try:
        run(root, "add", "--text", "First")
        with open(os.path.join(root, ".harness", "backlog.jsonl"), "a", encoding="utf-8") as f:
            f.write("{ torn line\n")
            f.write('["not", "an", "entry"]\n')
            f.write('{"kind": "item", "id": "not-an-id", "text": "ignored"}\n')
            f.write('{"kind": "decision", "id": "BL-1", "decision": "maybe"}\n')
        proc = run(root, "add", "--text", "Second")
        state = by_id(root)
        check("damaged lines are skipped and the log stays usable",
              proc.returncode == 0 and sorted(state) == ["BL-1", "BL-2"] and state["BL-1"]["status"] == "approved", state)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def main():
    for test in (
        test_add,
        test_collect,
        test_collect_rejects_malformed_files,
        test_decide_and_statuses,
        test_pending_and_specified,
        test_hold_and_record,
        test_damaged_log,
    ):
        test()
    print()
    if FAILURES:
        print(f"{len(FAILURES)} failing case(s): {', '.join(FAILURES)}")
        return 1
    print(f"all {COUNT} backlog cases pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
