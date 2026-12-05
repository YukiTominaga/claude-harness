#!/usr/bin/env python3
"""The issue loop: GitHub issues in, one plan and one draft pull request each.

`/crystal-harness:loop` builds what the project's GitHub issues ask for, several
at a time, each as a plan of its own in a worktree and a session of its own.
This script is the loop's whole view of GitHub. It decides what a turn of the
loop does, and it is the only thing that changes a label, posts a comment or
opens a pull request — no command calls `gh` itself.

Where the loop stands is kept on GitHub, in four labels, because a branch
cannot be trusted to know what happened on another branch:

    <prefix>:approved      a human put this on an issue: build it. That label is
                           the approval a plan's spec otherwise waits for.
    <prefix>:in-progress   the loop took the issue; a worker is building its plan
    <prefix>:review        the plan passed; a draft pull request is open
    <prefix>:blocked       this issue stopped — a stopping rule, a conflict, a
                           pull request closed unmerged; a human has to decide

Nothing here adds the approved label. An agent that could approve an issue
would be choosing its own work.

**Order comes from GitHub's issue dependencies.** An approved issue is taken
only when every issue it is marked "blocked by" is closed as completed — which,
for an issue the loop built, means its pull request was merged. So a chain of
dependent issues is built one after another, each on a base that holds the one
before, and issues that do not depend on each other are built at the same time.

Usage:

    issue_loop.py labels                       create the four labels if they are missing
    issue_loop.py dispatch [--dry-run]         one turn of the loop: start, restart and refresh workers
    issue_loop.py base                         print the branch plans start from and pull requests go into
    issue_loop.py claim N --out FILE           take issue N: write its text to FILE, relabel, comment
    issue_loop.py pr N                         open the draft pull request for issue N's branch
    issue_loop.py block N --reason-file FILE   mark issue N blocked, with the reason as a comment

`dispatch` prints one JSON object and exits 0. What it does, in this order,
while fewer than `maxParallel` workers are running:

    refresh   an open pull request whose branch does not hold the base
              branch's tip gets a worker that merges the base in and runs the
              project's tests (`/crystal-harness:loop refresh N`)
    restart   an issue in progress whose worker is gone gets its worker back
    take      the oldest approved issue with no open dependency gets a
              worktree, is claimed, and gets a worker (`/crystal-harness:loop work N`)

and, whatever the capacity: an issue whose pull request was merged is closed
and its worktree removed; one whose pull request was closed unmerged, or whose
worker has been started three times without finishing, is marked blocked. A
blocked issue stops itself and whatever depends on it. Nothing else waits.

Configuration, all optional but the worker's permission mode, under
`harness.issueLoop` in `.harness/config.json`:

    labelPrefix            "harness"   the labels are <prefix>:approved and so on
    repo                   null        "owner/name"; null reads it from the `origin` remote
    baseBranch             null        null uses the repository's default branch
    maxParallel            5           workers running at once, 1 to 10
    workerPermissionMode   —           see scripts/issue_workers.py; required to start a worker
    worktreeDir            null        see scripts/issue_workers.py

Everything goes through `gh api` (REST), so it works wherever `gh` is
authenticated. The program run is `$CRYSTAL_HARNESS_GH` when set, else `gh`.

Exit codes: 0 done, 1 refused or GitHub could not be reached (stderr says why).
"""

import argparse
import json
import os
import re
import subprocess
import sys

import issue_workers as workers
import plan_paths as pp

# plans.py refuses a longer idea; an issue that would be cut is not taken.
MAX_IDEA = 8000
STATES = ("approved", "in-progress", "review", "blocked")
LABEL_INFO = {
    "approved": ("0e8a16", "crystal-harness: a human approved this issue — the loop builds it"),
    "in-progress": ("fbca04", "crystal-harness: the loop is building this issue's plan"),
    "review": ("1d76db", "crystal-harness: built and assessed — a draft pull request is open"),
    "blocked": ("d93f0b", "crystal-harness: the loop stopped on this issue — a human has to decide"),
}
PREFIX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,30}$")
REPO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9_.-]+$")
BRANCH = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_./-]*$")
MARK = "<!-- crystal-harness:loop -->"


class Refused(Exception):
    """`str()` is a sentence for the human."""


class TooLong(Refused):
    """The issue's text does not fit a plan's idea. It is the issue's to fix, not a passing condition."""


# ---------------------------------------------------------------- configuration


def load_config(project_dir):
    path = os.path.join(pp.harness_dir(project_dir), "config.json")
    try:
        with open(path, "r", encoding="utf-8") as f:
            config = json.load(f)
    except OSError as exc:
        raise Refused(f"{pp.HARNESS}/config.json could not be read — run /crystal-harness:init first") from exc
    except ValueError as exc:
        raise Refused(f"{pp.HARNESS}/config.json is not JSON") from exc
    harness = config.get("harness") if isinstance(config, dict) else None
    section = harness.get("issueLoop") if isinstance(harness, dict) else None
    return section if isinstance(section, dict) else {}


def label_prefix(section):
    prefix = section.get("labelPrefix") or "harness"
    if not isinstance(prefix, str) or not PREFIX.match(prefix):
        raise Refused("harness.issueLoop.labelPrefix must be 1-31 characters of letters, digits, '_', '.' and '-'")
    return prefix


def labels_for(section):
    prefix = label_prefix(section)
    return {state: f"{prefix}:{state}" for state in STATES}


def branch_for(number):
    return workers.branch_for(number)


def repo_from_remote(project_dir):
    try:
        proc = subprocess.run(["git", "-C", project_dir, "remote", "get-url", "origin"],
                              capture_output=True, text=True)
    except OSError:
        return None
    url = proc.stdout.strip()
    if proc.returncode != 0 or not url:
        return None
    # git@host:owner/name.git, https://host/owner/name(.git), or a proxy URL
    # whose path ends in owner/name — the last two path segments in each.
    path = url.split("://", 1)[-1]
    path = path.split(":", 1)[-1] if "://" not in url and ":" in path else path
    parts = [p for p in path.split("/") if p]
    if len(parts) < 2:
        return None
    name = parts[-1][:-4] if parts[-1].endswith(".git") else parts[-1]
    candidate = f"{parts[-2]}/{name}"
    return candidate if REPO.match(candidate) else None


def repo_for(project_dir, section):
    repo = section.get("repo")
    if repo is None:
        repo = repo_from_remote(project_dir)
        if repo is None:
            raise Refused("the GitHub repository could not be read from the `origin` remote — "
                          "set harness.issueLoop.repo to \"owner/name\"")
    if not isinstance(repo, str) or not REPO.match(repo):
        raise Refused("harness.issueLoop.repo must be \"owner/name\"")
    return repo


# ---------------------------------------------------------------- GitHub


class GitHub:
    """`gh api` and nothing else. Every value travels as an argument, never through a shell."""

    def __init__(self, repo):
        self.repo = repo
        self.program = os.environ.get("CRYSTAL_HARNESS_GH") or "gh"

    def call(self, method, path, fields=None, body=None):
        argv = [self.program, "api", "-X", method, f"repos/{self.repo}/{path}" if path else f"repos/{self.repo}"]
        for key, value in (fields or {}).items():
            argv += ["-f", f"{key}={value}"]
        stdin = None
        if body is not None:
            argv += ["--input", "-"]
            stdin = json.dumps(body)
        try:
            proc = subprocess.run(argv, input=stdin, capture_output=True, text=True)
        except OSError as exc:
            raise Refused(f"`{self.program}` could not be run ({type(exc).__name__}) — the loop needs the GitHub CLI, "
                          "installed and authenticated") from exc
        if proc.returncode != 0:
            detail = (proc.stderr.strip() or proc.stdout.strip()).splitlines()
            raise Refused(f"GitHub refused {method} {path or 'repository'}: {detail[-1] if detail else 'no message'}")
        if not proc.stdout.strip():
            return None
        try:
            return json.loads(proc.stdout)
        except ValueError as exc:
            raise Refused(f"GitHub's answer to {method} {path} was not JSON") from exc

    def issues_with(self, label):
        """Open issues carrying `label`, oldest first. Pull requests are not issues here."""
        found, page = [], 1
        while True:
            batch = self.call("GET", "issues", {"state": "open", "labels": label, "sort": "created",
                                                "direction": "asc", "per_page": "100", "page": str(page)})
            if not isinstance(batch, list):
                raise Refused("GitHub's issue list was not a list")
            found += [item for item in batch if isinstance(item, dict) and "pull_request" not in item]
            if len(batch) < 100:
                return found
            page += 1

    def issue(self, number):
        item = self.call("GET", f"issues/{number}")
        if not isinstance(item, dict) or "pull_request" in item:
            raise Refused(f"#{number} is not an issue")
        return item

    def pulls_for(self, branch):
        owner = self.repo.split("/", 1)[0]
        pulls = self.call("GET", "pulls", {"state": "all", "head": f"{owner}:{branch}", "per_page": "100"})
        return [p for p in pulls if isinstance(p, dict)] if isinstance(pulls, list) else []

    def relabel(self, number, remove, add):
        for label in remove:
            try:
                self.call("DELETE", f"issues/{number}/labels/{label}")
            except Refused:
                pass  # it was not there; what matters is the label added below
        self.call("POST", f"issues/{number}/labels", body={"labels": [add]})

    def comment(self, number, text):
        self.call("POST", f"issues/{number}/comments", body={"body": f"{text}\n\n{MARK}"})

    def default_branch(self):
        info = self.call("GET", "")
        branch = info.get("default_branch") if isinstance(info, dict) else None
        if not isinstance(branch, str) or not branch:
            raise Refused("GitHub did not say what the repository's default branch is")
        return branch


def label_names(issue):
    return {l.get("name") for l in issue.get("labels", []) if isinstance(l, dict)}


def base_branch(gh, section):
    branch = section.get("baseBranch") or gh.default_branch()
    if not isinstance(branch, str) or not BRANCH.match(branch):
        raise Refused("harness.issueLoop.baseBranch is not a branch name")
    return branch


# ---------------------------------------------------------------- dispatch


def max_parallel(section):
    value = section.get("maxParallel", 5)
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 10:
        raise Refused("harness.issueLoop.maxParallel must be a whole number from 1 to 10")
    return value


def open_dependencies(gh, number):
    """What still stands between an approved issue and being built: (waiting, dead).

    `waiting` are blockers that are open. `dead` are blockers closed without
    being completed — the thing this issue was waiting for is not coming, and
    only a human can say what that means for it.
    """
    waiting, dead, page = [], [], 1
    while True:
        batch = gh.call("GET", f"issues/{number}/dependencies/blocked_by", {"per_page": "100", "page": str(page)})
        if not isinstance(batch, list):
            raise Refused(f"GitHub's dependency list for #{number} was not a list")
        for item in batch:
            if not isinstance(item, dict):
                continue
            ref = f"#{item.get('number')}"
            home = str(item.get("repository_url") or "")
            if home and not home.lower().endswith("/repos/" + gh.repo.lower()):
                ref = home.rsplit("/repos/", 1)[-1] + ref
            if item.get("state") != "closed":
                waiting.append(ref)
            elif item.get("state_reason") not in (None, "completed"):
                dead.append(ref)
        if len(batch) < 100:
            return waiting, dead
        page += 1


def holds_base(project_dir, base, branch):
    """Whether origin's `branch` already contains origin's `base` tip. None when it cannot be told."""
    root = workers.main_root(project_dir)
    for name in (base, branch):
        if workers.git(root, "fetch", "--quiet", "origin", f"+refs/heads/{name}:refs/remotes/origin/{name}",
                       check=False).returncode != 0:
            return None
    code = workers.git(root, "merge-base", "--is-ancestor", f"origin/{base}", f"origin/{branch}",
                       check=False).returncode
    return True if code == 0 else False if code == 1 else None


def can_start_plan(worktree):
    """(ok, sentence): whether a plan can be started in a fresh worktree of the base."""
    proc = subprocess.run([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "plans.py"),
                           "check", "--project-dir", worktree], capture_output=True, text=True)
    lines = proc.stdout.splitlines()
    if proc.returncode == 0 and lines and lines[0] in ("first", "next"):
        return True, ""
    return False, (lines[1] if len(lines) > 1 else proc.stderr.strip() or "plans.py check failed")


def tail_of(path, limit=1500):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read()[-limit:].strip()
    except OSError:
        return ""


class Turn:
    """One turn of the loop. Collects what was done; changes nothing when `dry`."""

    def __init__(self, gh, section, project_dir, dry):
        self.gh, self.section, self.project_dir, self.dry = gh, section, project_dir, dry
        self.labels = labels_for(section)
        self.base = base_branch(gh, section)
        self.limit = max_parallel(section)
        self.out = {"base": self.base, "maxParallel": self.limit, "dryRun": dry, "running": [], "started": [],
                    "restarted": [], "refreshing": [], "waitingForMerge": [], "waitingForDependency": [],
                    "waitingForCapacity": [], "merged": [], "blocked": [], "problems": []}
        self.live = sum(1 for r in workers.all_records(project_dir) if workers.alive(r))

    def room(self):
        return self.live < self.limit

    def brief(self, issue, **more):
        entry = {"issue": issue["number"], "title": issue.get("title")}
        entry.update(more)
        return entry

    def block(self, issue, held, reason):
        """Mark an issue blocked from here: no worker session is needed to say a worker cannot go on."""
        number = issue["number"]
        self.out["blocked"].append(self.brief(issue, reason=reason, new=True))
        if self.dry:
            return
        self.gh.relabel(number, [held], self.labels["blocked"])
        self.gh.comment(number, f"The loop stopped on this issue. Issues that do not depend on it go on.\n\n"
                                f"{reason}\n\nWhen it is settled, remove `{self.labels['blocked']}` and put "
                                f"`{held}` back; the next `/crystal-harness:loop` picks it up from there. To have "
                                f"it built from scratch instead, delete the branch `{branch_for(number)}` and put "
                                f"`{self.labels['approved']}` on it.")

    def start(self, issue, mode, bucket):
        number = issue["number"]
        record = workers.read_record(self.project_dir, number)
        key = None
        if mode == "refresh":  # one refresh job per tip of the base branch
            key = workers.git(workers.main_root(self.project_dir), "rev-parse", f"origin/{self.base}",
                              check=False).stdout.strip() or None
        if workers.launches(record, mode, key) >= workers.MAX_LAUNCHES:
            held = self.labels["in-progress" if mode == "work" else "review"]
            log = tail_of(record.get("log", ""))
            self.block(issue, held, f"Its worker was started {workers.MAX_LAUNCHES} times for the same job "
                                    f"({mode}) and ended each time without finishing ({workers.describe(record)})."
                                    + (f"\n\nThe end of its log:\n\n```\n{log}\n```" if log else ""))
            return
        if not self.dry:
            try:
                workers.prepare(self.project_dir, self.section, number, self.base, fresh=False)
            except workers.Refused as exc:
                held = self.labels["in-progress" if mode == "work" else "review"]
                self.block(issue, held, f"Its worker could not be started: {exc}.")
                return
            workers.launch(self.project_dir, self.section, number, mode, key)
        self.out[bucket].append(self.brief(issue, job=mode, branch=branch_for(number)))
        self.live += 1

    def retire(self, issue):
        """A merged issue: close it if the merge did not, and take its worktree away."""
        number = issue["number"]
        self.out["merged"].append(self.brief(issue))
        if self.dry:
            return
        self.gh.call("DELETE", f"issues/{number}/labels/{self.labels['review']}")
        self.gh.call("PATCH", f"issues/{number}", body={"state": "closed", "state_reason": "completed"})
        self.cleanup(number)

    def cleanup(self, number):
        try:
            workers.remove(self.project_dir, self.section, number)
        except workers.Refused as exc:
            self.out["problems"].append(f"#{number}: worktree kept — {exc}")

    # -- the four kinds of issue, in the order the turn handles them

    def blocked(self):
        for issue in self.gh.issues_with(self.labels["blocked"]):
            self.out["blocked"].append(self.brief(issue, new=False))

    def review(self):
        for issue in self.gh.issues_with(self.labels["review"]):
            number, branch = issue["number"], branch_for(issue["number"])
            pulls = self.gh.pulls_for(branch)
            opened = [p for p in pulls if p.get("state") == "open"]
            record = workers.read_record(self.project_dir, number)
            if not opened:
                if any(p.get("merged_at") for p in pulls):
                    self.retire(issue)
                else:
                    self.block(issue, self.labels["review"],
                               "Its pull request was closed without being merged." if pulls else
                               f"It carries `{self.labels['review']}` and no pull request exists for `{branch}`.")
                continue
            pull = {"pullRequest": opened[0].get("number"), "url": opened[0].get("html_url")}
            if record and workers.alive(record):
                self.out["running"].append(self.brief(issue, job=record.get("mode"), **pull))
                continue
            current = holds_base(self.project_dir, self.base, branch)
            if current is False and self.room():
                self.start(issue, "refresh", "refreshing")
            elif current is False:
                self.out["waitingForCapacity"].append(self.brief(issue, job="refresh", **pull))
            else:
                self.out["waitingForMerge"].append(self.brief(issue, **pull))

    def in_progress(self):
        for issue in self.gh.issues_with(self.labels["in-progress"]):
            record = workers.read_record(self.project_dir, issue["number"])
            if record and workers.alive(record):
                self.out["running"].append(self.brief(issue, job=record.get("mode")))
            elif self.room():
                self.start(issue, "work", "restarted")
            else:
                self.out["waitingForCapacity"].append(self.brief(issue, job="work"))

    def approved(self):
        unstartable = None
        for issue in self.gh.issues_with(self.labels["approved"]):
            number = issue["number"]
            waiting, dead = open_dependencies(self.gh, number)
            if waiting or dead:
                self.out["waitingForDependency"].append(self.brief(issue, blockedBy=waiting, closedUnbuilt=dead))
                continue
            if unstartable or not self.room():
                self.out["waitingForCapacity"].append(self.brief(issue, job="work"))
                continue
            if self.dry:
                self.out["started"].append(self.brief(issue, job="work", branch=branch_for(number)))
                self.live += 1
                continue
            try:
                path = workers.prepare(self.project_dir, self.section, number, self.base, fresh=True)
            except workers.Refused as exc:
                self.block(issue, self.labels["approved"], f"It could not be started: {exc}.")
                continue
            ok, why = can_start_plan(path)
            if not ok:
                # Not this issue's fault, and true of every issue this turn: the base is not
                # somewhere a plan can start. Nothing is claimed; the label stays.
                unstartable = why
                self.cleanup(number)
                workers.git(workers.main_root(self.project_dir), "branch", "-D", branch_for(number), check=False)
                self.out["problems"].append(f"no issue can be started from {self.base}: {why}")
                self.out["waitingForCapacity"].append(self.brief(issue, job="work"))
                continue
            idea = os.path.join(path, pp.HARNESS, "artifacts", "plan-idea.txt")
            try:
                claim(self.gh, self.labels, number, idea)
            except Refused as exc:
                self.cleanup(number)
                workers.git(workers.main_root(self.project_dir), "branch", "-D", branch_for(number), check=False)
                if isinstance(exc, TooLong):
                    self.block(issue, self.labels["approved"], f"{exc}.")
                else:
                    self.out["problems"].append(f"#{number}: not taken — {exc}")
                continue
            workers.launch(self.project_dir, self.section, number, "work")
            self.live += 1
            self.out["started"].append(self.brief(issue, job="work", branch=branch_for(number), worktree=path))

    def leftovers(self):
        """Worktrees of issues that are closed: the work is merged or abandoned, the checkout is not needed."""
        if self.dry:
            return
        known = {e["issue"] for key in ("running", "started", "restarted", "refreshing", "waitingForMerge",
                                        "waitingForCapacity", "blocked", "merged") for e in self.out[key]}
        for record in workers.all_records(self.project_dir):
            number = record.get("issue")
            if number in known or workers.alive(record):
                continue
            try:
                if self.gh.issue(number).get("state") == "closed":
                    self.cleanup(number)
            except Refused:
                pass


def cmd_dispatch(args, gh, section):
    project_dir = os.path.abspath(args.project_dir)
    try:
        if not args.dry_run:
            workers.permission_mode(section)  # refuse before anything is claimed, not after
        turn = Turn(gh, section, project_dir, args.dry_run)
        turn.blocked()
        turn.review()
        turn.in_progress()
        turn.approved()
        turn.leftovers()
    except workers.Refused as exc:
        raise Refused(str(exc)) from exc
    turn.out["active"] = turn.live
    print(json.dumps(turn.out, indent=2, ensure_ascii=False))
    return 0


def cmd_base(args, gh, section):
    print(base_branch(gh, section))
    return 0


# ---------------------------------------------------------------- labels


def cmd_labels(args, gh, section):
    labels = labels_for(section)
    existing, page = set(), 1
    while True:
        batch = gh.call("GET", "labels", {"per_page": "100", "page": str(page)})
        batch = batch if isinstance(batch, list) else []
        existing |= {l.get("name") for l in batch if isinstance(l, dict)}
        if len(batch) < 100:
            break
        page += 1
    for state in STATES:
        name = labels[state]
        if name in existing:
            print(f"exists   {name}")
            continue
        color, description = LABEL_INFO[state]
        gh.call("POST", "labels", body={"name": name, "color": color, "description": description})
        print(f"created  {name}")
    print(f"\nPut {labels['approved']} on an issue to have the loop build it. The other three are the loop's.")
    return 0


# ---------------------------------------------------------------- claim


def idea_from(issue):
    title = " ".join(str(issue.get("title") or "").split())
    body = str(issue.get("body") or "").replace("\r\n", "\n").strip()
    first = f"{title} (#{issue['number']})"
    return f"{first}\n\n{body}\n" if body else f"{first}\n"


def claim(gh, labels, number, out):
    """Take an approved issue: its text to `out`, its label to in-progress, a comment saying so."""
    issue = gh.issue(number)
    names = label_names(issue)
    if issue.get("state") != "open":
        raise Refused(f"issue #{number} is not open")
    if labels["approved"] not in names:
        raise Refused(f"issue #{number} does not carry {labels['approved']}; only a human's label makes an issue "
                      f"the loop's to build")
    others = sorted(names & {labels[s] for s in ("in-progress", "review", "blocked")})
    if others:
        raise Refused(f"issue #{number} already carries {', '.join(others)}")
    if not str(issue.get("title") or "").strip():
        raise Refused(f"issue #{number} has no title")
    idea = idea_from(issue)
    if len(idea.strip()) > MAX_IDEA:
        raise TooLong(f"issue #{number} is {len(idea.strip())} characters; a plan's idea may be at most "
                      f"{MAX_IDEA}. It is not cut to fit — shorten the issue, or split it")
    out = os.path.abspath(out)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        f.write(idea)
    gh.relabel(number, [labels["approved"]], labels["in-progress"])
    gh.comment(number, f"crystal-harness took this issue. It is being planned and built on "
                       f"`{branch_for(number)}`; a draft pull request follows when its final assessment "
                       f"passes. Only the title and description as they stand now are used — later edits and "
                       f"comments are not read.")


def cmd_claim(args, gh, section):
    claim(gh, labels_for(section), args.issue, args.out)
    print(f"claimed #{args.issue}: idea written to {args.out}, branch {branch_for(args.issue)}")
    return 0


# ---------------------------------------------------------------- pr


def last_passed_round(state):
    rounds = state.get("finalRounds") if isinstance(state.get("finalRounds"), list) else []
    for entry in reversed(rounds):
        if isinstance(entry, dict) and entry.get("overall") == "pass":
            return entry
    return None


def pr_body(number, plan_rel, state, final):
    lines = [
        f"Closes #{number}",
        "",
        f"Built by `/crystal-harness:loop` as plan `{state.get('plan') or os.path.basename(plan_rel)}`.",
        "",
        f"- **Spec**: `{plan_rel}/spec.md` — written from the issue and built without a second approval; the "
        f"label on the issue was the approval. Read its open questions and the assumptions made for them first.",
    ]
    sprints = state.get("sprints") if isinstance(state.get("sprints"), list) else []
    passed = sum(1 for s in sprints if isinstance(s, dict) and s.get("status") == "passed")
    lines.append(f"- **Sprints**: {passed} of {len(sprints)} passed")
    if final:
        mode = final.get("verificationMode") or "unknown"
        where = f"final round {final.get('round')}" if final.get("round") is not None else "the final assessment"
        lines.append(f"- **Final assessment**: passed in {where}, verification mode `{mode}`")
        scores = final.get("scores")
        if isinstance(scores, dict) and scores:
            shown = ", ".join(f"{k} {'waived' if v is None else v}" for k, v in scores.items())
            lines.append(f"- **Scores**: {shown}")
    lines += [
        f"- **Record**: `{plan_rel}/` holds the contracts, verdicts, journal and cost ledger",
        "",
        "This is a draft: the evaluator's pass is evidence, and merging is your decision. Issues marked as "
        "blocked by this one are taken once it is merged. When the base branch moves, the loop merges it into "
        "this branch and runs the tests again. To have something changed first, check this branch out and use "
        "`/crystal-harness:issue` (a defect) or `/crystal-harness:backlog` (something the spec lacks), then "
        "`/crystal-harness:build`.",
        "",
        MARK,
    ]
    return "\n".join(lines)


def cmd_pr(args, gh, section):
    labels = labels_for(section)
    project_dir = os.path.abspath(args.project_dir)
    issue = gh.issue(args.issue)
    if labels["in-progress"] not in label_names(issue):
        raise Refused(f"issue #{args.issue} does not carry {labels['in-progress']}; the loop did not take it")
    try:
        plan_rel = pp.plan_rel(project_dir)
    except pp.NoPlan as exc:
        raise Refused(str(exc)) from exc
    state = pp.read_state(project_dir)
    if state is None:
        raise Refused(f"{plan_rel}/state.json could not be read")
    final = last_passed_round(state)
    if state.get("phase") != "done" or final is None:
        raise Refused(f"the current plan is not done (phase {state.get('phase')!r}). A pull request is opened only "
                      f"for a plan whose final assessment passed")
    index = pp.load_index(project_dir) or {}
    entry = next((p for p in index.get("plans", []) if p.get("id") == index.get("current")), {})
    first_line = next(iter(str(entry.get("idea") or "").splitlines()), "")
    if not first_line.rstrip().endswith(f"(#{args.issue})"):
        raise Refused(f"the current plan was not started from issue #{args.issue}; check out "
                      f"{branch_for(args.issue)} first")
    branch = branch_for(args.issue)
    existing = [p for p in gh.pulls_for(branch) if p.get("state") == "open"]
    if existing:
        pull = existing[0]
    else:
        title = " ".join(str(issue.get("title") or f"Issue #{args.issue}").split())
        pull = gh.call("POST", "pulls", body={
            "title": title, "head": branch, "base": base_branch(gh, section), "draft": True,
            "body": pr_body(args.issue, plan_rel, state, final),
        })
        if not isinstance(pull, dict) or not pull.get("number"):
            raise Refused("GitHub did not return the pull request it was asked to open")
    gh.relabel(args.issue, [labels["in-progress"]], labels["review"])
    if not existing:
        gh.comment(args.issue, f"The plan for this issue passed its final assessment. Draft pull request: "
                               f"#{pull['number']}. Issues that are blocked by this one are taken once it is merged.")
    print(f"pull request #{pull['number']} {'already open' if existing else 'opened as a draft'}: "
          f"{pull.get('html_url') or ''}".rstrip())
    return 0


# ---------------------------------------------------------------- block


def cmd_block(args, gh, section):
    labels = labels_for(section)
    try:
        with open(args.reason_file, "r", encoding="utf-8") as f:
            reason = f.read().strip()
    except OSError as exc:
        raise Refused(f"{args.reason_file} could not be read ({type(exc).__name__})") from exc
    if not reason:
        raise Refused("the reason file is empty; a blocked issue says why")
    issue = gh.issue(args.issue)
    held = label_names(issue) & {labels[s] for s in ("approved", "in-progress", "review")}
    if not held and labels["blocked"] not in label_names(issue):
        raise Refused(f"issue #{args.issue} carries none of the loop's labels; it is not the loop's to block")
    gh.relabel(args.issue, sorted(held), labels["blocked"])
    back = next((l for l in (labels["review"], labels["in-progress"], labels["approved"]) if l in held), None)
    restore = (f"remove `{labels['blocked']}` and put `{back}` back; the next `/crystal-harness:loop` picks it up "
               f"from there" if back else f"remove `{labels['blocked']}`")
    gh.comment(args.issue, f"The loop stopped on this issue. Issues that do not depend on it go on.\n\n"
                           f"{reason[:6000]}\n\n"
                           f"What was built so far is on `{branch_for(args.issue)}`. Check it out and run "
                           f"`/crystal-harness:build` there to see a block and clear it. When it is settled, "
                           f"{restore}.")
    print(f"issue #{args.issue} is {labels['blocked']}")
    return 0


def main():
    parser = argparse.ArgumentParser(description="crystal-harness issue loop")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("labels", help="create the loop's labels if they are missing")
    p.add_argument("--project-dir", default=os.getcwd())
    p = sub.add_parser("base", help="print the base branch")
    p.add_argument("--project-dir", default=os.getcwd())
    p = sub.add_parser("dispatch", help="one turn of the loop")
    p.add_argument("--dry-run", action="store_true", help="say what the turn would do; change nothing")
    p.add_argument("--project-dir", default=os.getcwd())
    p = sub.add_parser("claim", help="take an approved issue")
    p.add_argument("issue", type=int)
    p.add_argument("--out", required=True, help="where to write the issue's text, the plan's idea")
    p.add_argument("--project-dir", default=os.getcwd())
    p = sub.add_parser("pr", help="open the draft pull request for an issue whose plan is done")
    p.add_argument("issue", type=int)
    p.add_argument("--project-dir", default=os.getcwd())
    p = sub.add_parser("block", help="mark an issue blocked")
    p.add_argument("issue", type=int)
    p.add_argument("--reason-file", required=True)
    p.add_argument("--project-dir", default=os.getcwd())
    args = parser.parse_args()
    commands = {"labels": cmd_labels, "dispatch": cmd_dispatch, "base": cmd_base, "claim": cmd_claim, "pr": cmd_pr, "block": cmd_block}
    try:
        project_dir = os.path.abspath(args.project_dir)
        section = load_config(project_dir)
        gh = GitHub(repo_for(project_dir, section))
        return commands[args.command](args, gh, section)
    except Refused as exc:
        print(f"issue_loop: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
