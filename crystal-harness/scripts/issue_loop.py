#!/usr/bin/env python3
"""The issue loop: GitHub issues in, one plan and one draft pull request each.

`/crystal-harness:loop` builds what the project's GitHub issues ask for, one
issue at a time, each as a plan of its own on a branch of its own. This script
is the loop's whole view of GitHub. It decides what a turn of the loop does,
and it is the only thing that changes a label, posts a comment or opens a pull
request — the orchestrating command never calls `gh` itself.

Where the loop stands is kept on GitHub, in four labels, because a branch
cannot be trusted to know what happened on another branch:

    <prefix>:approved      a human put this on an issue: build it. That label is
                           the approval a plan's spec otherwise waits for.
    <prefix>:in-progress   the loop took the issue; its plan is being built
    <prefix>:review        the plan passed; a draft pull request is open
    <prefix>:blocked       the plan stopped on a stopping rule, or the pull
                           request was closed unmerged; a human has to decide

Nothing here adds the approved label. An agent that could approve an issue
would be choosing its own work.

Usage:

    issue_loop.py labels                       create the four labels if they are missing
    issue_loop.py next                         what this turn of the loop does
    issue_loop.py claim N --out FILE           take issue N: write its text to FILE, relabel, comment
    issue_loop.py pr N                         open the draft pull request for issue N's branch
    issue_loop.py block N --reason-file FILE   mark issue N blocked, with the reason as a comment

`next` prints one word, then one line of JSON, and exits 0:

    stop     an issue is blocked. The loop ends until a human clears it
    resume   an issue is in progress: go on building its plan on its branch
    wait     a draft pull request is open and not merged. Nothing to do this turn
    take     the oldest approved issue; `claim` it
    idle     no approved issue. Nothing to do this turn

One issue is in flight at a time. The next is taken only when the pull request
of the one before it has been merged, so every plan starts from a base that
holds the plans before it and `plans.json` never forks.

Configuration, all optional, under `harness.issueLoop` in `.harness/config.json`:

    labelPrefix   "harness"   the labels are <prefix>:approved and so on
    repo          null        "owner/name"; null reads it from the `origin` remote
    baseBranch    null        null uses the repository's default branch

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
    return f"harness/issue-{number}"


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


# ---------------------------------------------------------------- next


def decide(gh, labels, base):
    """(word, facts) — what this turn of the loop does. See the module docstring."""
    blocked = gh.issues_with(labels["blocked"])
    if blocked:
        first = blocked[0]
        return "stop", {
            "issue": first["number"], "title": first.get("title"), "branch": branch_for(first["number"]),
            "reason": f"issue #{first['number']} carries {labels['blocked']}. The loop takes nothing while an issue "
                      f"is blocked: resolve it and remove the label",
        }
    working = gh.issues_with(labels["in-progress"])
    if working:
        first = working[0]
        return "resume", {"issue": first["number"], "title": first.get("title"),
                          "branch": branch_for(first["number"]), "base": base}
    for issue in gh.issues_with(labels["review"]):
        number = issue["number"]
        pulls = gh.pulls_for(branch_for(number))
        opened = [p for p in pulls if p.get("state") == "open"]
        if opened:
            return "wait", {"issue": number, "title": issue.get("title"), "pullRequest": opened[0].get("number"),
                            "url": opened[0].get("html_url"),
                            "reason": f"pull request #{opened[0].get('number')} for issue #{number} is open. The next "
                                      f"issue is taken once it is merged"}
        if any(p.get("merged_at") for p in pulls):
            # Merged, and the issue is still open: the merge did not close it
            # (a base other than the default branch does not). The work is in.
            gh.call("DELETE", f"issues/{number}/labels/{labels['review']}")
            gh.call("PATCH", f"issues/{number}", body={"state": "closed", "state_reason": "completed"})
            continue
        gh.relabel(number, [labels["review"]], labels["blocked"])
        why = ("its pull request was closed without being merged" if pulls else
               f"it carries {labels['review']} and no pull request exists for {branch_for(number)}")
        gh.comment(number, f"The loop stopped here: {why}. Decide what becomes of this issue, then remove "
                           f"`{labels['blocked']}` — and put `{labels['approved']}` back to have it built again.")
        return "stop", {"issue": number, "title": issue.get("title"), "branch": branch_for(number),
                        "reason": f"issue #{number}: {why}. It is now {labels['blocked']}"}
    approved = gh.issues_with(labels["approved"])
    if approved:
        first = approved[0]
        return "take", {"issue": first["number"], "title": first.get("title"), "branch": branch_for(first["number"]),
                        "base": base, "waiting": len(approved) - 1}
    return "idle", {"reason": f"no open issue carries {labels['approved']}"}


def cmd_next(args, gh, section):
    labels = labels_for(section)
    word, facts = decide(gh, labels, base_branch(gh, section))
    print(word)
    print(json.dumps(facts, ensure_ascii=False))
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


def cmd_claim(args, gh, section):
    labels = labels_for(section)
    issue = gh.issue(args.issue)
    names = label_names(issue)
    if issue.get("state") != "open":
        raise Refused(f"issue #{args.issue} is not open")
    if labels["approved"] not in names:
        raise Refused(f"issue #{args.issue} does not carry {labels['approved']}; only a human's label makes an issue "
                      f"the loop's to build")
    others = sorted(names & {labels[s] for s in ("in-progress", "review", "blocked")})
    if others:
        raise Refused(f"issue #{args.issue} already carries {', '.join(others)}")
    if not str(issue.get("title") or "").strip():
        raise Refused(f"issue #{args.issue} has no title")
    idea = idea_from(issue)
    if len(idea.strip()) > MAX_IDEA:
        raise Refused(f"issue #{args.issue} is {len(idea.strip())} characters; a plan's idea may be at most "
                      f"{MAX_IDEA}. It is not cut to fit — shorten the issue, or split it")
    out = os.path.abspath(args.out)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        f.write(idea)
    gh.relabel(args.issue, [labels["approved"]], labels["in-progress"])
    gh.comment(args.issue, f"crystal-harness took this issue. It is being planned and built on "
                           f"`{branch_for(args.issue)}`; a draft pull request follows when its final assessment "
                           f"passes. Only the title and description as they stand now are used — later edits and "
                           f"comments are not read.")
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
        "This is a draft: the evaluator's pass is evidence, and merging is your decision. The loop takes the next "
        "approved issue once this is merged. To have something changed first, check this branch out and use "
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
                               f"#{pull['number']}. The loop takes the next approved issue once it is merged.")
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
    gh.comment(args.issue, f"The loop stopped on this issue and takes nothing else until it is resolved.\n\n"
                           f"{reason[:6000]}\n\n"
                           f"What was built so far is on `{branch_for(args.issue)}`. Check it out and run "
                           f"`/crystal-harness:build` there to see the block and clear it. When the loop may go "
                           f"on, remove `{labels['blocked']}` — and put `{labels['in-progress']}` back to have "
                           f"the loop finish this issue and open its pull request.")
    print(f"issue #{args.issue} is {labels['blocked']}")
    return 0


def main():
    parser = argparse.ArgumentParser(description="crystal-harness issue loop")
    sub = parser.add_subparsers(dest="command", required=True)
    for name, text in (("labels", "create the loop's labels if they are missing"),
                       ("next", "say what this turn of the loop does")):
        p = sub.add_parser(name, help=text)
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
    commands = {"labels": cmd_labels, "next": cmd_next, "claim": cmd_claim, "pr": cmd_pr, "block": cmd_block}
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
