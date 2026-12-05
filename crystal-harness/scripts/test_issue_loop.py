#!/usr/bin/env python3
"""Regression tests for the issue loop (scripts/issue_loop.py, scripts/issue_workers.py).

The loop builds what an issue says with no human reading the spec first, and
several at once, so the quiet failures are the ones that matter: taking an
issue nobody approved, building one before what it depends on is merged,
starting more sessions than allowed, two builds sharing a tree, going on past a
block, opening a pull request for a plan that did not pass, a plan lost from
`plans.json` when two branches meet, or cutting an issue's text to fit.

GitHub is a fake `gh` — a small program that answers `gh api` from a JSON file
and records every write — reached through `CRYSTAL_HARNESS_GH`. A worker's
session is a fake `claude`, reached through `CRYSTAL_HARNESS_CLAUDE`. The git
repositories, worktrees and processes are real.

No framework — run it directly:

    python3 crystal-harness/scripts/test_issue_loop.py

Exits 0 when every case passes, 1 otherwise.
"""

import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time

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
if parts[0] == "issues" and parts[2:] == ["dependencies", "blocked_by"] and method == "GET":
    out = []
    for dep in find(parts[1]).get("blocked_by", []):
        if isinstance(dep, dict):
            out.append(dep)
        else:
            out.append({"number": dep, "state": find(dep)["state"], "state_reason": find(dep).get("state_reason"),
                        "repository_url": "https://api.example.test/repos/" + world["repo"]})
    save(out)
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

FAKE_CLAUDE = r'''#!/usr/bin/env python3
import json, os, sys, time
with open(os.environ["FAKE_CLAUDE_LOG"], "a") as f:
    f.write(json.dumps({"argv": sys.argv[1:], "cwd": os.getcwd(),
                        "ceiling": os.environ.get("CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS")}) + "\n")
time.sleep(float(os.environ.get("FAKE_CLAUDE_SLEEP", "0")))
print("fake session output")
sys.exit(int(os.environ.get("FAKE_CLAUDE_EXIT", "0")))
'''


def git(cwd, *args):
    proc = subprocess.run(["git", "-C", cwd, "-c", "user.email=t@example.test", "-c", "user.name=t", *args],
                          capture_output=True, text=True)
    assert proc.returncode == 0, (args, proc.stderr)
    return proc.stdout.strip()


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


def issue(number, labels, title=None, body="", state="open", pull_request=False, blocked_by=(),
          state_reason=None):
    item = {"number": number, "title": title or f"Issue {number}", "body": body, "state": state,
            "labels": list(labels), "comments": [], "blocked_by": list(blocked_by),
            "state_reason": state_reason or ("completed" if state == "closed" else None)}
    if pull_request:
        item["pull_request"] = {}
    return item


def read_json(root, rel):
    with open(os.path.join(root, *rel.split("/")), "r", encoding="utf-8") as f:
        return json.load(f)


class World:
    def __init__(self, tools, issues, pulls=None, config=None, **extra):
        self.root = tempfile.mkdtemp(prefix="issue-loop-test-")
        self.tools = tools
        section = {"repo": "acme/app", "workerPermissionMode": "acceptEdits"}
        section.update(config or {})
        write(self.root, ".harness/config.json", {"harness": {"issueLoop": section}})
        self.path = os.path.join(self.root, "world.json")
        world = {"repo": section.get("repo") or "acme/app", "issues": issues, "pulls": pulls or []}
        world.update(extra)
        with open(self.path, "w") as f:
            json.dump(world, f)

    def env(self, **more):
        env = dict(os.environ, CRYSTAL_HARNESS_GH=os.path.join(self.tools, "gh"), FAKE_GH_WORLD=self.path,
                   CRYSTAL_HARNESS_CLAUDE=os.path.join(self.tools, "claude"),
                   FAKE_CLAUDE_LOG=os.path.join(self.root, "..", os.path.basename(self.root) + ".claude.log"),
                   GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.test",
                   GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.test")
        env.pop("FAKE_CLAUDE_SLEEP", None)
        env.pop("FAKE_CLAUDE_EXIT", None)
        env.update(more)
        return env

    def run(self, *args, script="issue_loop.py", cwd=None, **more):
        return subprocess.run(["python3", os.path.join(HERE, script), *args, "--project-dir", cwd or self.root],
                              capture_output=True, text=True, env=self.env(**more))

    def dispatch(self, *args, **more):
        proc = self.run("dispatch", *args, **more)
        try:
            return json.loads(proc.stdout), proc
        except ValueError:
            return {}, proc

    def sessions(self):
        try:
            with open(self.env()["FAKE_CLAUDE_LOG"]) as f:
                return [json.loads(line) for line in f if line.strip()]
        except OSError:
            return []

    def workers(self):
        proc = self.run("status", "--json", script="issue_workers.py")
        return {row["issue"]: row for row in json.loads(proc.stdout)} if proc.returncode == 0 else {}

    def settle(self, number, timeout=10.0):
        """Wait until issue `number`'s worker has ended."""
        end = time.time() + timeout
        while time.time() < end:
            row = self.workers().get(number)
            if row and row["state"] != "running":
                return row
            time.sleep(0.05)
        return self.workers().get(number)

    def worktree(self, number):
        return os.path.join(os.path.dirname(self.root), os.path.basename(self.root) + "-worktrees",
                            f"issue-{number}")

    def repo(self, plans=None):
        """Make the project a real repository with an `origin` whose `main` holds .harness/."""
        self.origin = self.root + ".origin.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", self.origin], check=True)
        write(self.root, ".harness/plans.json", plans or {"schemaVersion": 1, "current": None, "plans": []})
        write(self.root, ".gitignore", "world.json\n.harness/artifacts/\n")
        write(self.root, "app.txt", "one\n")
        git(self.root, "init", "-q", "-b", "main")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "init")
        git(self.root, "remote", "add", "origin", self.origin)
        git(self.root, "push", "-q", "-u", "origin", "main")
        return self

    def push_branch(self, number, files=None, plan=None):
        """Give origin a branch harness/issue-<n>, as a worker that built a plan would have."""
        branch = f"harness/issue-{number}"
        git(self.root, "checkout", "-q", "-b", branch, "origin/main")
        for rel, content in (files or {f"feature-{number}.txt": "x\n"}).items():
            write(self.root, rel, content)
        if plan:
            index = read_json(self.root, ".harness/plans.json")
            index["plans"].append({"id": plan, "number": len(index["plans"]) + 1, "title": plan,
                                   "idea": f"{plan} (#{number})", "createdAt": "t", "baseCommit": None})
            index["current"] = plan
            write(self.root, ".harness/plans.json", json.dumps(index, indent=2) + "\n")
            write(self.root, f".harness/plans/{plan}/spec.md", "# spec\n")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", f"build {number}")
        git(self.root, "push", "-q", "origin", branch)
        git(self.root, "checkout", "-q", "main")
        git(self.root, "branch", "-q", "-D", branch)

    def move_base(self, files):
        for rel, content in files.items():
            write(self.root, rel, content)
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "base moves")
        git(self.root, "push", "-q", "origin", "main")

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
    fake_claude = os.path.join(tools, "claude")
    with open(fake_claude, "w") as f:
        f.write(FAKE_CLAUDE)
    os.chmod(fake_claude, os.stat(fake_claude).st_mode | stat.S_IEXEC)
    worlds = []

    def world(*args, **kwargs):
        w = World(tools, *args, **kwargs)
        worlds.append(w)
        return w

    try:

        def names(out, key):
            return [e["issue"] for e in out.get(key, [])]

        # ------------------------------------------------ dispatch: what is taken
        w = world([issue(1, []), issue(2, ["bug"])]).repo()
        out, proc = w.dispatch()
        check("nothing approved: nothing started", proc.returncode == 0 and out.get("active") == 0
              and names(out, "started") == [], proc.stderr)
        check("an idle turn changes nothing on GitHub and starts no session", w.writes() == [] and w.sessions() == [])

        w = world([issue(7, [A]), issue(3, [A]), issue(5, []), issue(2, [A], pull_request=True)]).repo()
        out, proc = w.dispatch("--dry-run")
        check("a dry run names what it would start, oldest first, pull requests left out",
              names(out, "started") == [3, 7] and out["dryRun"] is True, proc.stderr or out)
        check("a dry run claims nothing, makes no worktree and starts no session",
              w.writes() == [] and w.sessions() == [] and not os.path.exists(w.worktree(3)))

        out, proc = w.dispatch(FAKE_CLAUDE_SLEEP="2")
        check("every approved issue with no dependency is started", names(out, "started") == [3, 7]
              and out["active"] == 2, proc.stderr or out)
        check("each is claimed: in-progress, and told so", w.issue(3)["labels"] == [W] and w.issue(7)["labels"] == [W]
              and len(w.issue(3)["comments"]) == 1)
        check("each has a worktree of its own, on its own branch from the base",
              git(w.worktree(3), "branch", "--show-current") == "harness/issue-3"
              and git(w.worktree(7), "branch", "--show-current") == "harness/issue-7"
              and git(w.worktree(3), "rev-parse", "HEAD") == git(w.root, "rev-parse", "origin/main"))
        check("the main checkout stays on its branch", git(w.root, "branch", "--show-current") == "main")
        idea = os.path.join(w.worktree(3), ".harness", "artifacts", "plan-idea.txt")
        check("the issue's text is in its own worktree, not the main checkout",
              os.path.exists(idea) and open(idea).read().startswith("Issue 3 (#3)")
              and not os.path.exists(os.path.join(w.root, ".harness", "artifacts", "plan-idea.txt")))
        check("the worktree is clean apart from that ignored file",
              git(w.worktree(3), "status", "--porcelain") == "")
        time.sleep(0.6)
        sessions = sorted(w.sessions(), key=lambda x: x["cwd"])
        check("one session per issue, started in its worktree",
              [os.path.realpath(x["cwd"]) for x in sessions]
              == [os.path.realpath(w.worktree(3)), os.path.realpath(w.worktree(7))], sessions)
        first = sessions[0] if sessions else {"argv": []}
        check("the session is headless and runs the loop's worker command for that issue",
              first["argv"][:2] == ["-p", "/crystal-harness:loop work 3"], first)
        check("it runs in the configured permission mode",
              first["argv"][first["argv"].index("--permission-mode") + 1] == "acceptEdits")
        check("it is told not to end its own background agents", first.get("ceiling") == "0")
        check("a running worker reads as running", w.workers()[3]["state"] == "running", w.workers())
        out, proc = w.dispatch(FAKE_CLAUDE_SLEEP="2")
        check("a second turn while they run starts nothing again",
              names(out, "running") == [3, 7] and names(out, "started") == [] and names(out, "restarted") == []
              and len(w.sessions()) == 2, out)
        w.settle(3), w.settle(7)
        check("a worker that ended reads as exited with its code", w.workers()[3]["state"] == "exited 0", w.workers())

        # ------------------------------------------------ dispatch: dependencies
        w = world([issue(1, [A]), issue(2, [A], blocked_by=[1]), issue(3, [A], blocked_by=[2]),
                   issue(4, [A])]).repo()
        out, _ = w.dispatch()
        check("an issue blocked by an open issue is not started; independent ones are",
              names(out, "started") == [1, 4] and names(out, "waitingForDependency") == [2, 3], out)
        check("the waiting issue is told what it waits for and keeps its label",
              out["waitingForDependency"][0]["blockedBy"] == ["#1"] and w.issue(2)["labels"] == [A])
        w.settle(1), w.settle(4)

        w = world([issue(1, [], state="closed"), issue(2, [A], blocked_by=[1]), issue(3, [A], blocked_by=[2])]).repo()
        out, _ = w.dispatch()
        check("once the blocker is closed as completed, its dependent is started — and only that link of the chain",
              names(out, "started") == [2] and names(out, "waitingForDependency") == [3], out)
        w.settle(2)

        w = world([issue(1, [], state="closed", state_reason="not_planned"), issue(2, [A], blocked_by=[1])]).repo()
        out, _ = w.dispatch()
        check("a blocker closed as not planned does not release its dependent",
              names(out, "started") == [] and out["waitingForDependency"][0]["closedUnbuilt"] == ["#1"], out)

        w = world([issue(2, [A], blocked_by=[{"number": 9, "state": "open",
                                             "repository_url": "https://api.example.test/repos/other/lib"}])]).repo()
        out, _ = w.dispatch()
        check("a blocker in another repository counts, and is named with its repository",
              out["waitingForDependency"][0]["blockedBy"] == ["other/lib#9"], out)

        w = world([issue(1, [B]), issue(2, [A], blocked_by=[1]), issue(3, [A])]).repo()
        out, _ = w.dispatch()
        check("a blocked issue stops what depends on it and nothing else",
              names(out, "blocked") == [1] and names(out, "waitingForDependency") == [2]
              and names(out, "started") == [3], out)
        w.settle(3)

        # ------------------------------------------------ dispatch: capacity
        w = world([issue(n, [A]) for n in range(1, 9)]).repo()
        out, _ = w.dispatch(FAKE_CLAUDE_SLEEP="3")
        check("five workers at most by default", names(out, "started") == [1, 2, 3, 4, 5]
              and names(out, "waitingForCapacity") == [6, 7, 8] and out["active"] == 5, out)
        check("an issue waiting for capacity keeps its approved label", w.issue(6)["labels"] == [A])
        out, _ = w.dispatch(FAKE_CLAUDE_SLEEP="3")
        check("while five run, the next turn starts none", names(out, "started") == [] and out["active"] == 5, out)
        for n in range(1, 6):
            w.run("stop", str(n), script="issue_workers.py")

        w = world([issue(n, [A]) for n in range(1, 4)], config={"maxParallel": 1}).repo()
        out, _ = w.dispatch(FAKE_CLAUDE_SLEEP="3")
        check("maxParallel 1 builds one at a time", names(out, "started") == [1] and len(w.sessions()) == 1, out)
        check("stop ends a running worker", w.run("stop", "1", script="issue_workers.py").returncode == 0
              and w.workers()[1]["state"] != "running", w.workers())
        check("a stopped worker's issue is still in progress", w.issue(1)["labels"] == [W])
        w = world([issue(1, [A])], config={"maxParallel": 0}).repo()
        check("maxParallel outside 1-10 is refused", w.dispatch()[1].returncode == 1)

        # ------------------------------------------------ dispatch: the permission mode is the human's
        w = world([issue(1, [A])], config={"workerPermissionMode": None}).repo()
        out, proc = w.dispatch()
        check("without a permission mode nothing is claimed or started",
              proc.returncode == 1 and "workerPermissionMode" in proc.stderr and w.writes() == []
              and w.sessions() == [], proc.stderr)
        check("…though a dry run still says what would happen", names(w.dispatch("--dry-run")[0], "started") == [1])
        w = world([issue(1, [A])], config={"workerPermissionMode": "yolo"}).repo()
        check("an unknown permission mode is refused", w.dispatch()[1].returncode == 1 and w.writes() == [])

        # ------------------------------------------------ dispatch: a worker that is gone
        w = world([issue(4, [W])]).repo()
        w.push_branch(4)
        out, _ = w.dispatch()
        check("an issue in progress with no worker gets one, on the branch that exists",
              names(out, "restarted") == [4] and os.path.exists(os.path.join(w.worktree(4), "feature-4.txt")), out)
        w.settle(4)
        check("the restarted session is the worker command again",
              w.sessions()[-1]["argv"][1] == "/crystal-harness:loop work 4")
        w.dispatch(), w.settle(4)
        out, _ = w.dispatch()
        w.settle(4)
        check("three launches that all ended are as many as it gets", w.workers()[4]["launches"] == 3, w.workers())
        out, _ = w.dispatch()
        check("the fourth turn blocks the issue instead, with the end of its log",
              names(out, "blocked") == [4] and w.issue(4)["labels"] == [B]
              and "started 3 times" in w.issue(4)["comments"][-1]
              and "fake session output" in w.issue(4)["comments"][-1] and len(w.sessions()) == 3, w.issue(4))

        w = world([issue(4, [W])]).repo()
        out, _ = w.dispatch()
        check("an issue in progress whose branch exists nowhere is blocked, not rebuilt from nothing",
              names(out, "blocked") == [4] and w.issue(4)["labels"] == [B] and w.sessions() == [], out)

        w = world([issue(4, [A])]).repo()
        w.push_branch(4)
        out, _ = w.dispatch()
        check("an approved issue whose branch already exists is blocked, not built over it",
              names(out, "blocked") == [4] and w.issue(4)["labels"] == [B] and w.sessions() == []
              and "already exists" in w.issue(4)["comments"][-1], out)

        # ------------------------------------------------ dispatch: a base that cannot start a plan
        busy = {"schemaVersion": 1, "current": "01-thing", "plans": [
            {"id": "01-thing", "number": 1, "title": "t", "idea": "t", "createdAt": "t", "baseCommit": None}]}
        w = world([issue(1, [A]), issue(2, [A])])
        write(w.root, ".harness/plans/01-thing/state.json", {
            "schemaVersion": 3, "plan": "01-thing", "phase": "building", "currentSprint": 1, "currentRound": 1,
            "sprints": [{"index": 1, "status": "building"}], "finalRounds": [], "lastGoodCommit": None,
            "updatedAt": "t"})
        w.repo(plans=busy)
        out, _ = w.dispatch()
        check("a base with a plan under way: nothing is claimed, and the turn says why",
              names(out, "started") == [] and w.writes() == [] and w.sessions() == []
              and any("no issue can be started" in p for p in out["problems"]), out)
        check("…and no worktree or branch is left behind",
              not os.path.exists(w.worktree(1)) and git(w.root, "branch", "--list", "harness/*") == "")

        # ------------------------------------------------ dispatch: pull requests
        def pull(number, n, state="open", merged=None):
            return {"number": number, "state": state, "merged_at": merged, "head": f"harness/issue-{n}",
                    "html_url": f"https://example.test/pull/{number}"}

        w = world([issue(1, [A]), issue(4, [R])], pulls=[pull(9, 4)]).repo()
        w.push_branch(4)
        out, _ = w.dispatch()
        check("an open pull request on a current base only waits for its merge",
              names(out, "waitingForMerge") == [4] and out["waitingForMerge"][0]["pullRequest"] == 9, out)
        check("…and does not hold back an independent issue", names(out, "started") == [1], out)
        w.settle(1)

        w = world([issue(4, [R])], pulls=[pull(9, 4)]).repo()
        w.push_branch(4)
        w.move_base({"app.txt": "two\n"})
        out, _ = w.dispatch()
        w.settle(4)
        check("when the base moves, the pull request's branch gets a refresh worker",
              names(out, "refreshing") == [4] and w.sessions()[-1]["argv"][1] == "/crystal-harness:loop refresh 4",
              out)
        check("the refresh leaves the issue's label alone", w.issue(4)["labels"] == [R])
        for text in ("three\n", "four\n", "five\n"):
            w.move_base({"app.txt": text})
            out, _ = w.dispatch()
            w.settle(4)
        check("each move of the base is a new refresh job: the fourth is started, not blocked",
              names(out, "refreshing") == [4] and w.workers()[4]["launches"] == 1 and w.issue(4)["labels"] == [R],
              out)
        w.dispatch(), w.settle(4), w.dispatch(), w.settle(4)
        out, _ = w.dispatch()
        check("…but three refreshes for the same base that never brought it in block the issue",
              names(out, "blocked") == [4] and w.issue(4)["labels"] == [B], out)
        check("base prints the branch plans start from", w.run("base").stdout.strip() == "main")

        w = world([issue(1, [A], blocked_by=[4]), issue(4, [R])],
                  pulls=[pull(9, 4, "closed", "2026-12-01T00:00:00Z")]).repo()
        w.push_branch(4)
        out, _ = w.dispatch()
        check("a merged pull request closes its issue and drops the review label",
              names(out, "merged") == [4] and w.issue(4)["state"] == "closed" and R not in w.issue(4)["labels"],
              w.issue(4))
        check("…and the issue that waited on it is started in the same turn", names(out, "started") == [1], out)
        w.settle(1)

        w = world([issue(1, [A]), issue(4, [R])], pulls=[pull(9, 4, "closed")]).repo()
        out, _ = w.dispatch()
        check("a pull request closed unmerged blocks its issue, with a comment",
              names(out, "blocked") == [4] and w.issue(4)["labels"] == [B]
              and "closed without being merged" in w.issue(4)["comments"][0], out)
        check("…and the loop goes on with the others", names(out, "started") == [1], out)
        w.settle(1)
        out, _ = w.dispatch()
        check("a blocked issue is reported each turn and not commented on again",
              names(out, "blocked") == [4] and len(w.issue(4)["comments"]) == 1, out)

        w = world([issue(4, [R])]).repo()
        check("a review label with no pull request blocks the issue",
              names(w.dispatch()[0], "blocked") == [4] and w.issue(4)["labels"] == [B])

        # ------------------------------------------------ dispatch: worktrees of finished issues
        w = world([issue(3, [A])]).repo()
        w.dispatch()
        w.settle(3)
        data = w.data()
        data["issues"][0].update({"state": "closed", "labels": []})
        json.dump(data, open(w.path, "w"))
        w.dispatch()
        check("the worktree of a closed issue is removed", not os.path.exists(w.worktree(3)) and 3 not in w.workers())

        w = world([issue(3, [A])]).repo()
        w.dispatch()
        w.settle(3)
        write(w.worktree(3), "unsaved.txt", "work")
        data = w.data()
        data["issues"][0].update({"state": "closed", "labels": []})
        json.dump(data, open(w.path, "w"))
        out, _ = w.dispatch()
        check("…but never over uncommitted work", os.path.exists(os.path.join(w.worktree(3), "unsaved.txt"))
              and any("worktree kept" in p for p in out["problems"]), out)

        # ------------------------------------------------ sync: two branches' plans meet
        one = {"schemaVersion": 1, "current": "01-first", "plans": [
            {"id": "01-first", "number": 1, "title": "f", "idea": "f", "createdAt": "t", "baseCommit": None}]}
        w = world([issue(4, [R]), issue(5, [R])],
                  pulls=[pull(8, 4, "closed", "2026-12-01T00:00:00Z"), pull(9, 5)])
        write(w.root, ".harness/plans/01-first/spec.md", "# first\n")
        w.repo(plans=one)
        w.push_branch(4, plan="02-issue-4-export")
        w.push_branch(5, plan="02-issue-5-import")
        # issue 4 is merged into main
        git(w.root, "merge", "-q", "--no-ff", "-m", "merge 4", "origin/harness/issue-4")
        git(w.root, "push", "-q", "origin", "main")
        out, _ = w.dispatch()
        w.settle(5)
        check("the unmerged branch is the one refreshed", names(out, "refreshing") == [5], out)
        proc = w.run("sync", "--base", "main", script="issue_workers.py", cwd=w.worktree(5))
        index = read_json(w.worktree(5), ".harness/plans.json")
        check("sync merges the base in although both branches added a plan", proc.returncode == 0
              and proc.stdout.startswith("merged"), proc.stdout + proc.stderr)
        check("no plan is lost: the base's first, then this branch's own",
              [p["id"] for p in index["plans"]] == ["01-first", "02-issue-4-export", "02-issue-5-import"], index)
        check("the branch's own plan stays current", index["current"] == "02-issue-5-import")
        check("the merge is committed and the tree is clean",
              git(w.worktree(5), "status", "--porcelain") == ""
              and os.path.exists(os.path.join(w.worktree(5), "feature-4.txt")))
        check("the other plan's files came with it",
              os.path.exists(os.path.join(w.worktree(5), ".harness/plans/02-issue-4-export/spec.md")))
        check("plans.py still resolves the current plan after the merge",
              w.run("current", script="plans.py", cwd=w.worktree(5)).stdout.strip()
              == ".harness/plans/02-issue-5-import")
        proc = w.run("sync", "--base", "main", script="issue_workers.py", cwd=w.worktree(5))
        check("sync again has nothing to do", proc.returncode == 0 and proc.stdout.startswith("up to date"))
        git(w.worktree(5), "push", "-q", "origin", "harness/issue-5")
        out, _ = w.dispatch()
        check("once refreshed and pushed, the pull request only waits for its merge",
              names(out, "waitingForMerge") == [5] and names(out, "refreshing") == [], out)

        w = world([issue(4, [R])], pulls=[pull(9, 4)]).repo()
        w.push_branch(4, files={"app.txt": "ours\n"})
        w.move_base({"app.txt": "theirs\n"})
        w.dispatch()
        w.settle(4)
        head = git(w.worktree(4), "rev-parse", "HEAD")
        proc = w.run("sync", "--base", "main", script="issue_workers.py", cwd=w.worktree(4))
        check("a conflict in the product's own files is not resolved: exit 2, naming the file",
              proc.returncode == 2 and "app.txt" in proc.stdout.splitlines(), proc.stdout + proc.stderr)
        check("…and the worktree is put back exactly as it was",
              git(w.worktree(4), "rev-parse", "HEAD") == head and git(w.worktree(4), "status", "--porcelain") == ""
              and open(os.path.join(w.worktree(4), "app.txt")).read() == "ours\n")
        write(w.worktree(4), "half.txt", "x")
        check("sync refuses to merge over uncommitted changes",
              w.run("sync", "--base", "main", script="issue_workers.py", cwd=w.worktree(4)).returncode == 1)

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
        check("the comment says which label to put back", "`harness:in-progress` back" in w.issue(3)["comments"][0])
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
              not re.search(r'relabel\([^)]*,\s*(self\.)?labels\["approved"\]\)', source)
              and '"labels": [labels["approved"]]' not in source, "relabel target")

        # ------------------------------------------------ configuration and failures
        w = world([issue(1, [A])], fail="HTTP 401: Bad credentials")
        proc = w.run("labels")
        check("GitHub refusing is exit 1 with its message, and no decision is printed",
              proc.returncode == 1 and "Bad credentials" in proc.stderr and proc.stdout == "", proc.stdout)
        w = world([issue(1, [A])], config={"labelPrefix": "bad prefix"})
        check("a label prefix with a space is refused", w.run("labels").returncode == 1)
        w = world([issue(1, [A])], config={"repo": "not-a-repo"})
        check("a repo that is not owner/name is refused", w.run("labels").returncode == 1)

        bare = tempfile.mkdtemp(prefix="issue-loop-test-")
        proc = subprocess.run(["python3", os.path.join(HERE, "issue_loop.py"), "labels", "--project-dir", bare],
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
            proc = w.run("labels")
            check(f"repo from the remote {url}", proc.returncode == 0, proc.stderr)
        w = world([issue(1, [A])])
        write(w.root, ".harness/config.json", {"harness": {}})
        proc = w.run("labels")
        check("no remote and no configured repo: refused, naming the setting",
              proc.returncode == 1 and "harness.issueLoop.repo" in proc.stderr, proc.stderr)
        w = world([issue(1, [A])])
        env = dict(os.environ, CRYSTAL_HARNESS_GH=os.path.join(tools, "no-such-gh"), FAKE_GH_WORLD=w.path)
        proc = subprocess.run(["python3", os.path.join(HERE, "issue_loop.py"), "labels", "--project-dir", w.root],
                              capture_output=True, text=True, env=env)
        check("gh missing: refused with a sentence, not a traceback",
              proc.returncode == 1 and "GitHub CLI" in proc.stderr and "Traceback" not in proc.stderr, proc.stderr)
    finally:
        for w in worlds:
            for number in list(w.workers()):
                w.run("stop", str(number), script="issue_workers.py")
            for path in (w.root, w.root + "-worktrees", w.root + ".origin.git"):
                shutil.rmtree(path, ignore_errors=True)
            if os.path.exists(w.root + ".claude.log"):
                os.remove(w.root + ".claude.log")
        shutil.rmtree(tools, ignore_errors=True)

    print()
    if FAILURES:
        print(f"{len(FAILURES)} failing case(s): {', '.join(FAILURES)}")
        return 1
    print(f"all {COUNT} issue-loop cases pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
