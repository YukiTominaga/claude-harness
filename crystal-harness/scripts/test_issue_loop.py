#!/usr/bin/env python3
"""Regression tests for the issue loop's view of GitHub (scripts/issue_loop.py).

The loop builds what an issue says with no human reading the spec first, so the
quiet failures are the ones that matter: taking an issue nobody approved,
taking a second one while the first is unmerged, going on past a block, opening
a pull request for a plan that did not pass, or cutting an issue's text to fit.

GitHub is a fake `gh` here — a small program that answers `gh api` from a JSON
file and records every write — reached through `CRYSTAL_HARNESS_GH`.

No framework — run it directly:

    python3 crystal-harness/scripts/test_issue_loop.py

Exits 0 when every case passes, 1 otherwise.
"""

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
FAILURES = []
COUNT = 0

FAKE_GH = r'''#!/usr/bin/env python3
import json, os, sys
from urllib.parse import unquote

world_path = os.environ["FAKE_GH_WORLD"]
with open(world_path) as f:
    world = json.load(f)
argv = sys.argv[1:]
assert argv[0] == "api", argv
method, path, fields, body = "GET", None, {}, None
i = 1
while i < len(argv):
    a = argv[i]
    if a == "-X":
        method = argv[i + 1]; i += 2
    elif a == "-f":
        k, v = argv[i + 1].split("=", 1); fields[k] = v; i += 2
    elif a == "--input":
        body = json.loads(sys.stdin.read()); i += 2
    else:
        path = a; i += 1
if world.get("fail"):
    sys.stderr.write("gh: " + world["fail"] + "\n"); sys.exit(1)
prefix = "repos/" + world["repo"]
assert path.startswith(prefix), path
rest = path[len(prefix):].strip("/")
parts = rest.split("/") if rest else []
world.setdefault("log", []).append([method, rest, fields, body])

def save(out=None):
    with open(world_path, "w") as f:
        json.dump(world, f)
    if out is not None:
        print(json.dumps(out))
    sys.exit(0)

def find(n):
    for it in world["issues"]:
        if it["number"] == int(n):
            return it
    sys.stderr.write("gh: Not Found (HTTP 404)\n"); sys.exit(1)

def shown(it):
    out = dict(it); out["labels"] = [{"name": n} for n in it["labels"]]; return out

if not parts:
    save({"default_branch": world.get("default_branch", "main")})
if parts == ["labels"] and method == "GET":
    save([{"name": n} for n in world.get("repo_labels", [])])
if parts == ["labels"] and method == "POST":
    world.setdefault("repo_labels", []).append(body["name"]); save({"name": body["name"]})
if parts == ["issues"] and method == "GET":
    page, per = int(fields.get("page", "1")), int(fields.get("per_page", "30"))
    hits = [shown(it) for it in sorted(world["issues"], key=lambda x: x["number"])
            if it["state"] == fields.get("state", "open") and fields["labels"] in it["labels"]]
    save(hits[(page - 1) * per: page * per])
if parts[0] == "issues" and len(parts) == 2 and method == "GET":
    save(shown(find(parts[1])))
if parts[0] == "issues" and len(parts) == 2 and method == "PATCH":
    find(parts[1]).update(body); save({})
if parts[0] == "issues" and parts[2:] == ["labels"] and method == "POST":
    it = find(parts[1])
    for n in body["labels"]:
        if n not in it["labels"]:
            it["labels"].append(n)
    save([])
if parts[0] == "issues" and len(parts) == 4 and parts[2] == "labels" and method == "DELETE":
    it, name = find(parts[1]), unquote(parts[3])
    if name not in it["labels"]:
        with open(world_path, "w") as f:
            json.dump(world, f)
        sys.stderr.write("gh: Label does not exist (HTTP 404)\n"); sys.exit(1)
    it["labels"].remove(name); save([])
if parts[0] == "issues" and parts[2:] == ["comments"] and method == "POST":
    find(parts[1]).setdefault("comments", []).append(body["body"]); save({})
if parts == ["pulls"] and method == "GET":
    head = fields["head"].split(":", 1)[1]
    save([p for p in world.get("pulls", []) if p["head"] == head])
if parts == ["pulls"] and method == "POST":
    n = 100 + len(world.setdefault("pulls", []))
    pull = {"number": n, "state": "open", "merged_at": None, "head": body["head"], "base": body["base"],
            "draft": body.get("draft"), "title": body["title"], "body": body["body"],
            "html_url": "https://example.test/pull/%d" % n}
    world["pulls"].append(pull); save(pull)
sys.stderr.write("fake gh: unhandled %s %s\n" % (method, rest)); sys.exit(2)
'''


def check(name, condition, detail=""):
    global COUNT
    COUNT += 1
    if not condition:
        FAILURES.append(name)
    print(f"{'PASS' if condition else 'FAIL'}  {name}{'' if condition else '  <- ' + str(detail)}")


def write(root, rel, content):
    path = os.path.join(root, *rel.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content if isinstance(content, str) else json.dumps(content))
    return path


def issue(number, labels, title=None, body="", state="open", pull_request=False):
    item = {"number": number, "title": title or f"Issue {number}", "body": body, "state": state,
            "labels": list(labels), "comments": []}
    if pull_request:
        item["pull_request"] = {}
    return item


class World:
    def __init__(self, tools, issues, pulls=None, config=None, **extra):
        self.root = tempfile.mkdtemp(prefix="issue-loop-test-")
        self.tools = tools
        section = {"repo": "acme/app"}
        section.update(config or {})
        write(self.root, ".harness/config.json", {"harness": {"issueLoop": section}})
        self.path = os.path.join(self.root, "world.json")
        world = {"repo": section.get("repo") or "acme/app", "issues": issues, "pulls": pulls or []}
        world.update(extra)
        with open(self.path, "w") as f:
            json.dump(world, f)

    def run(self, *args):
        env = dict(os.environ, CRYSTAL_HARNESS_GH=os.path.join(self.tools, "gh"), FAKE_GH_WORLD=self.path)
        return subprocess.run(["python3", os.path.join(HERE, "issue_loop.py"), *args, "--project-dir", self.root],
                              capture_output=True, text=True, env=env)

    def next(self):
        proc = self.run("next")
        lines = proc.stdout.splitlines()
        return (lines[0] if lines else None), (json.loads(lines[1]) if len(lines) > 1 else {}), proc

    def data(self):
        with open(self.path) as f:
            return json.load(f)

    def issue(self, number):
        return next(i for i in self.data()["issues"] if i["number"] == number)

    def writes(self):
        return [entry for entry in self.data().get("log", []) if entry[0] != "GET"]

    def plan(self, idea, phase="done", final=None):
        """Give the project one current plan started from `idea`."""
        plan_id = "01-thing"
        write(self.root, ".harness/plans.json", {"schemaVersion": 1, "current": plan_id, "plans": [
            {"id": plan_id, "number": 1, "title": idea.splitlines()[0], "idea": idea,
             "createdAt": "2026-12-01T00:00:00Z", "baseCommit": None}]})
        rounds = final if final is not None else [
            {"round": 1, "overall": "fail", "verificationMode": "headless", "scores": {"functionality": 2}},
            {"round": 2, "overall": "pass", "verificationMode": "headless",
             "scores": {"functionality": 4, "design": None}}]
        write(self.root, f".harness/plans/{plan_id}/state.json", {
            "schemaVersion": 3, "plan": plan_id, "phase": phase, "currentSprint": None, "currentRound": None,
            "sprints": [{"index": 1, "status": "passed"}, {"index": 2, "status": "passed"}],
            "finalRounds": rounds, "lastGoodCommit": None, "updatedAt": "2026-12-01T00:00:00Z"})


A, W, R, B = "harness:approved", "harness:in-progress", "harness:review", "harness:blocked"


def main():
    tools = tempfile.mkdtemp(prefix="issue-loop-gh-")
    gh = os.path.join(tools, "gh")
    with open(gh, "w") as f:
        f.write(FAKE_GH)
    os.chmod(gh, os.stat(gh).st_mode | stat.S_IEXEC)
    worlds = []

    def world(*args, **kwargs):
        w = World(tools, *args, **kwargs)
        worlds.append(w)
        return w

    try:
        # ------------------------------------------------ next: which issue, if any
        w = world([issue(1, []), issue(2, ["bug"])])
        word, facts, proc = w.next()
        check("nothing approved: idle", word == "idle" and proc.returncode == 0, proc.stderr)
        check("idle changes nothing on GitHub", w.writes() == [])

        w = world([issue(7, [A]), issue(3, [A]), issue(5, []), issue(2, [A], pull_request=True)])
        word, facts, _ = w.next()
        check("approved issues: take the oldest", word == "take" and facts["issue"] == 3, facts)
        check("take names the branch and the base", facts["branch"] == "harness/issue-3" and facts["base"] == "main")
        check("take says how many more are waiting, pull requests not counted", facts["waiting"] == 1, facts)
        check("next does not relabel the issue it names", w.issue(3)["labels"] == [A] and w.writes() == [])

        w = world([issue(1, [A])], config={"baseBranch": "develop"})
        check("baseBranch from the config wins over the default branch", w.next()[1]["base"] == "develop")
        w = world([issue(1, [A])], default_branch="trunk")
        check("without one, the repository's default branch is the base", w.next()[1]["base"] == "trunk")

        w = world([issue(1, ["ship:approved"]), issue(2, [A])], config={"labelPrefix": "ship"})
        word, facts, _ = w.next()
        check("labelPrefix changes which label approves", word == "take" and facts["issue"] == 1, facts)

        w = world([issue(1, [A], state="closed")])
        check("a closed issue is never taken", w.next()[0] == "idle")

        many = [issue(n, ["other"]) for n in range(1, 151)] + [issue(200, [A])]
        w = world(many)
        check("an approved issue is found among many others", w.next()[1].get("issue") == 200)
        w = world([issue(n, [A]) for n in range(1, 131)])
        check("more than a page of approved issues is counted in full", w.next()[1]["waiting"] == 129)

        # ------------------------------------------------ next: one issue in flight at a time
        w = world([issue(1, [A]), issue(4, [W])])
        word, facts, _ = w.next()
        check("an issue in progress is resumed before anything is taken",
              word == "resume" and facts["issue"] == 4 and facts["branch"] == "harness/issue-4", facts)

        w = world([issue(1, [A]), issue(4, [R])],
                  pulls=[{"number": 9, "state": "open", "merged_at": None, "head": "harness/issue-4",
                          "html_url": "u"}])
        word, facts, _ = w.next()
        check("an open pull request: wait, even with an approved issue behind it",
              word == "wait" and facts["issue"] == 4 and facts["pullRequest"] == 9, facts)
        check("waiting changes nothing on GitHub", w.writes() == [])

        w = world([issue(1, [A]), issue(4, [R])],
                  pulls=[{"number": 9, "state": "closed", "merged_at": "2026-12-01T00:00:00Z",
                          "head": "harness/issue-4"}])
        word, facts, _ = w.next()
        check("a merged pull request frees the loop to take the next issue", word == "take" and facts["issue"] == 1)
        check("an issue the merge left open is closed and loses the review label",
              w.issue(4)["state"] == "closed" and R not in w.issue(4)["labels"], w.issue(4))

        w = world([issue(1, [A]), issue(4, [R])],
                  pulls=[{"number": 9, "state": "closed", "merged_at": None, "head": "harness/issue-4"}])
        word, facts, _ = w.next()
        check("a pull request closed unmerged stops the loop", word == "stop" and facts["issue"] == 4, facts)
        check("…and the issue becomes blocked, with a comment saying why",
              w.issue(4)["labels"] == [B] and "closed without being merged" in w.issue(4)["comments"][0], w.issue(4))
        check("…and the next turn still stops there", w.next()[0] == "stop")
        check("…without commenting a second time", len(w.issue(4)["comments"]) == 1)

        w = world([issue(1, [A]), issue(4, [R])])
        check("a review label with no pull request stops the loop", w.next()[0] == "stop")

        w = world([issue(1, [A]), issue(2, [W]), issue(6, [B])])
        word, facts, _ = w.next()
        check("a blocked issue stops the loop before anything else", word == "stop" and facts["issue"] == 6, facts)
        check("stopping changes nothing on GitHub", w.writes() == [])

        # ------------------------------------------------ claim
        w = world([issue(3, [A, "bug"], title="  Export   to CSV ", body="Line one\r\n\r\n$(rm -rf /) `x`\n")])
        out = os.path.join(w.root, ".harness", "artifacts", "plan-idea.txt")
        proc = w.run("claim", "3", "--out", out)
        check("claim succeeds on an approved issue", proc.returncode == 0, proc.stderr)
        text = open(out, encoding="utf-8").read() if os.path.exists(out) else ""
        check("the idea's first line is the title and the issue number", text.splitlines()[0] == "Export to CSV (#3)",
              text)
        check("the body is carried character for character", "Line one\n\n$(rm -rf /) `x`" in text, text)
        check("claim swaps approved for in-progress and keeps other labels",
              sorted(w.issue(3)["labels"]) == sorted([W, "bug"]), w.issue(3)["labels"])
        check("claim says on the issue that later edits are not read",
              len(w.issue(3)["comments"]) == 1 and "harness/issue-3" in w.issue(3)["comments"][0]
              and "later edits" in w.issue(3)["comments"][0])
        check("after a claim, next resumes that issue", w.next()[0] == "resume")
        check("an issue cannot be claimed twice", w.run("claim", "3", "--out", out).returncode == 1)

        w = world([issue(3, ["bug"])])
        out = os.path.join(w.root, "idea.txt")
        proc = w.run("claim", "3", "--out", out)
        check("an issue nobody approved is refused", proc.returncode == 1 and "harness:approved" in proc.stderr)
        check("…and nothing is written or changed", not os.path.exists(out) and w.writes() == [])

        w = world([issue(3, [A, B])])
        check("an approved issue that is also blocked is refused",
              w.run("claim", "3", "--out", os.path.join(w.root, "i.txt")).returncode == 1 and w.writes() == [])
        w = world([issue(3, [A], state="closed")])
        check("a closed issue is refused", w.run("claim", "3", "--out", os.path.join(w.root, "i.txt")).returncode == 1)
        w = world([issue(3, [A], pull_request=True)])
        check("a pull request is not an issue to claim",
              w.run("claim", "3", "--out", os.path.join(w.root, "i.txt")).returncode == 1)
        w = world([issue(3, [A], body="x" * 9000)])
        out = os.path.join(w.root, "i.txt")
        proc = w.run("claim", "3", "--out", out)
        check("an issue longer than a plan's idea is refused, not cut",
              proc.returncode == 1 and "not cut" in proc.stderr and not os.path.exists(out) and w.writes() == [],
              proc.stderr)
        w = world([issue(3, [A], title="Only a title", body=None)])
        out = os.path.join(w.root, "i.txt")
        check("an issue with no description is claimed on its title",
              w.run("claim", "3", "--out", out).returncode == 0 and open(out).read() == "Only a title (#3)\n")

        # ------------------------------------------------ pr
        w = world([issue(3, [W], title="Export to CSV")])
        w.plan("Export to CSV (#3)\n\nbody")
        proc = w.run("pr", "3")
        pulls = w.data()["pulls"]
        check("pr opens one pull request for a done plan", proc.returncode == 0 and len(pulls) == 1, proc.stderr)
        pull = pulls[0] if pulls else {}
        check("it is a draft from the issue's branch into the base",
              pull.get("draft") is True and pull.get("head") == "harness/issue-3" and pull.get("base") == "main", pull)
        check("its body closes the issue and names the plan and the spec",
              "Closes #3" in pull.get("body", "") and "01-thing" in pull["body"]
              and ".harness/plans/01-thing/spec.md" in pull["body"], pull.get("body"))
        check("its body reports the round that passed, not the one that failed",
              "final round 2" in pull.get("body", "") and "functionality 4" in pull["body"]
              and "design waived" in pull["body"] and "`headless`" in pull["body"], pull.get("body"))
        check("the issue moves to review and is told the pull request's number",
              w.issue(3)["labels"] == [R] and "#100" in w.issue(3)["comments"][-1], w.issue(3))
        check("after pr, next waits for the merge", w.next()[0] == "wait")

        w = world([issue(3, [W])],
                  pulls=[{"number": 9, "state": "open", "merged_at": None, "head": "harness/issue-3",
                          "html_url": "u"}])
        w.plan("Issue 3 (#3)\n")
        proc = w.run("pr", "3")
        check("pr run again finds the open pull request instead of opening another",
              proc.returncode == 0 and len(w.data()["pulls"]) == 1 and w.issue(3)["labels"] == [R]
              and w.issue(3)["comments"] == [], proc.stderr)

        w = world([issue(3, [W])])
        w.plan("Issue 3 (#3)\n", phase="blocked")
        proc = w.run("pr", "3")
        check("a plan that is not done gets no pull request",
              proc.returncode == 1 and w.data()["pulls"] == [] and w.issue(3)["labels"] == [W], proc.stderr)
        w = world([issue(3, [W])])
        w.plan("Issue 3 (#3)\n", final=[{"round": 1, "overall": "fail"}])
        check("a done phase with no passing final round gets no pull request",
              w.run("pr", "3").returncode == 1 and w.data()["pulls"] == [])
        w = world([issue(3, [W])])
        w.plan("Something else (#33)\n")
        proc = w.run("pr", "3")
        check("a plan started from another issue gets no pull request for this one",
              proc.returncode == 1 and w.data()["pulls"] == [], proc.stderr)
        w = world([issue(3, [A])])
        w.plan("Issue 3 (#3)\n")
        check("an issue the loop did not take gets no pull request",
              w.run("pr", "3").returncode == 1 and w.data()["pulls"] == [])
        w = world([issue(3, [W])])
        check("pr without any plan is refused", w.run("pr", "3").returncode == 1 and w.data()["pulls"] == [])

        # ------------------------------------------------ block
        w = world([issue(3, [W, "bug"])])
        reason = write(w.root, "reason.txt", "revisions exhausted in sprint 2: B-1 came back three times")
        proc = w.run("block", "3", "--reason-file", reason)
        check("block swaps in-progress for blocked and keeps other labels",
              proc.returncode == 0 and sorted(w.issue(3)["labels"]) == sorted([B, "bug"]), proc.stderr)
        check("the reason is posted on the issue, with the branch",
              "B-1 came back three times" in w.issue(3)["comments"][0] and "harness/issue-3" in w.issue(3)["comments"][0])
        check("after block, next stops", w.next()[0] == "stop")
        w = world([issue(3, ["bug"])])
        reason = write(w.root, "reason.txt", "why")
        check("an issue outside the loop cannot be blocked by it",
              w.run("block", "3", "--reason-file", reason).returncode == 1 and w.writes() == [])
        w = world([issue(3, [W])])
        check("block without a reason is refused",
              w.run("block", "3", "--reason-file", write(w.root, "reason.txt", "  \n")).returncode == 1
              and w.writes() == [])

        # ------------------------------------------------ labels
        w = world([], repo_labels=["bug", A])
        proc = w.run("labels")
        check("labels creates the missing ones and leaves the existing one",
              proc.returncode == 0 and sorted(w.data()["repo_labels"]) == sorted(["bug", A, W, R, B])
              and f"exists   {A}" in proc.stdout and f"created  {B}" in proc.stdout, proc.stdout + proc.stderr)
        check("labels run again creates nothing", w.run("labels").returncode == 0 and len(w.data()["repo_labels"]) == 5)

        # ------------------------------------------------ no command can approve
        source = open(os.path.join(HERE, "issue_loop.py"), encoding="utf-8").read()
        check("no code path adds the approved label to an issue",
              'labels["approved"])' not in source.replace('issues_with(labels["approved"])', ""), "relabel target")

        # ------------------------------------------------ configuration and failures
        w = world([issue(1, [A])], fail="HTTP 401: Bad credentials")
        proc = w.run("next")
        check("GitHub refusing is exit 1 with its message, and no decision is printed",
              proc.returncode == 1 and "Bad credentials" in proc.stderr and proc.stdout == "", proc.stdout)
        w = world([issue(1, [A])], config={"labelPrefix": "bad prefix"})
        check("a label prefix with a space is refused", w.run("next").returncode == 1)
        w = world([issue(1, [A])], config={"repo": "not-a-repo"})
        check("a repo that is not owner/name is refused", w.run("next").returncode == 1)

        bare = tempfile.mkdtemp(prefix="issue-loop-test-")
        proc = subprocess.run(["python3", os.path.join(HERE, "issue_loop.py"), "next", "--project-dir", bare],
                              capture_output=True, text=True)
        check("not a harness project: refused, pointing at init",
              proc.returncode == 1 and "/crystal-harness:init" in proc.stderr)
        shutil.rmtree(bare, ignore_errors=True)

        # the repository is read from the origin remote when the config names none
        for url, expected in (("git@github.com:acme/app.git", "acme/app"),
                              ("https://github.com/acme/app", "acme/app"),
                              ("http://proxy@127.0.0.1:8080/git/acme/app", "acme/app")):
            w = world([issue(1, [A])])
            write(w.root, ".harness/config.json", {"harness": {}})
            subprocess.run(["git", "init", "-q", w.root], capture_output=True)
            subprocess.run(["git", "-C", w.root, "remote", "add", "origin", url], capture_output=True)
            word, facts, proc = w.next()
            check(f"repo from the remote {url}", word == "take", proc.stderr)
        w = world([issue(1, [A])])
        write(w.root, ".harness/config.json", {"harness": {}})
        proc = w.run("next")
        check("no remote and no configured repo: refused, naming the setting",
              proc.returncode == 1 and "harness.issueLoop.repo" in proc.stderr, proc.stderr)
        w = world([issue(1, [A])])
        env = dict(os.environ, CRYSTAL_HARNESS_GH=os.path.join(tools, "no-such-gh"), FAKE_GH_WORLD=w.path)
        proc = subprocess.run(["python3", os.path.join(HERE, "issue_loop.py"), "next", "--project-dir", w.root],
                              capture_output=True, text=True, env=env)
        check("gh missing: refused with a sentence, not a traceback",
              proc.returncode == 1 and "GitHub CLI" in proc.stderr and "Traceback" not in proc.stderr, proc.stderr)
    finally:
        for w in worlds:
            shutil.rmtree(w.root, ignore_errors=True)
        shutil.rmtree(tools, ignore_errors=True)

    print()
    if FAILURES:
        print(f"{len(FAILURES)} failing case(s): {', '.join(FAILURES)}")
        return 1
    print(f"all {COUNT} issue-loop cases pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
