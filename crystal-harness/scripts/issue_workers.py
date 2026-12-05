#!/usr/bin/env python3
"""Workers of the issue loop: one git worktree and one Claude Code session per issue.

`/crystal-harness:loop` builds several issues at once. Each gets a worktree of
its own — a second checkout of the same repository, on the branch
`harness/issue-<n>` — and a session of its own: a headless `claude -p` that
runs `/crystal-harness:loop work <n>` there and exits. Two builds never share
a working tree, a `.harness/`, an application port file or a context.

This module is everything the loop does to a worktree or a process. The
dispatching command never runs `git worktree` or `claude` itself.

    issue_workers.py status [--json]        every worker this repository knows of
    issue_workers.py stop N                 stop issue N's worker, if one is running
    issue_workers.py sync --base B          in a worktree: merge origin/B in, keeping plans.json whole
    issue_workers.py remove N               remove issue N's worktree, if it is clean and idle

`scripts/issue_loop.py dispatch` uses the rest as a library: it prepares a
worktree, launches a worker, and asks which workers are alive.

What is kept, and where. A record per issue lives in
`<git common dir>/crystal-harness/workers/issue-<n>.json`, beside its log. That
directory belongs to the repository, not to any checkout: every worktree sees
the same records, nothing there is ever committed, and a `git clean` cannot
take it.

A worker is a wrapper process (`issue_workers.py _run`) that starts the
session, waits for it and writes its exit code into the record. A record whose
wrapper is gone and which has no exit code is a worker that was killed.

Configuration, under `harness.issueLoop` in `.harness/config.json`:

    workerPermissionMode   required to launch. The permission mode each worker
                           session runs in: "auto", "acceptEdits", "dontAsk" or
                           "bypassPermissions". A worker is unattended, so
                           anything its mode would ask about is refused. There
                           is no default: how much an unattended session may do
                           is the human's decision, made once, in writing.
    worktreeDir            where worktrees go. Default: a directory beside the
                           repository, `<repository>-worktrees/`.

The program started is `$CRYSTAL_HARNESS_CLAUDE` when set, else `claude`.

Exit codes: 0 done, 1 refused (stderr says why), 2 `sync` met a conflict it may
not resolve (stdout lists the files).
"""

import argparse
import datetime
import json
import os
import signal
import subprocess
import sys
import time

import plan_paths as pp

PERMISSION_MODES = ("auto", "acceptEdits", "dontAsk", "bypassPermissions")
MODES = ("work", "refresh")
# A worker that has been started this many times for the same job and is not
# running is not going to finish by being started again.
MAX_LAUNCHES = 3
INDEX_REL = f"{pp.HARNESS}/{pp.INDEX}"


class Refused(Exception):
    """`str()` is a sentence for the human."""


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def branch_for(number):
    return f"harness/issue-{number}"


def git(cwd, *args, check=True):
    try:
        proc = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True)
    except OSError as exc:
        raise Refused(f"git could not be run ({type(exc).__name__})") from exc
    if check and proc.returncode != 0:
        detail = (proc.stderr.strip() or proc.stdout.strip()).splitlines()
        raise Refused(f"git {' '.join(args[:2])} failed: {detail[-1] if detail else 'no message'}")
    return proc


# ---------------------------------------------------------------- where things are


def common_dir(project_dir):
    out = git(project_dir, "rev-parse", "--git-common-dir").stdout.strip()
    return os.path.abspath(os.path.join(project_dir, out))


def main_root(project_dir):
    """The repository's main checkout — the one worktrees are added to."""
    common = common_dir(project_dir)
    if os.path.basename(common) != ".git":
        raise Refused("this repository has no main checkout (a bare repository); the loop needs one")
    return os.path.dirname(common)


def state_dir(project_dir):
    path = os.path.join(common_dir(project_dir), "crystal-harness", "workers")
    os.makedirs(path, exist_ok=True)
    return path


def worktree_root(project_dir, section):
    root = main_root(project_dir)
    configured = section.get("worktreeDir")
    if configured is None:
        return os.path.join(os.path.dirname(root), os.path.basename(root) + "-worktrees")
    if not isinstance(configured, str) or not configured.strip():
        raise Refused("harness.issueLoop.worktreeDir must be a path")
    path = os.path.abspath(os.path.join(root, os.path.expanduser(configured)))
    if path == root or (path + os.sep).startswith(os.path.join(root, pp.HARNESS) + os.sep):
        raise Refused("harness.issueLoop.worktreeDir may not be the repository itself or inside .harness/")
    return path


def worktree_path(project_dir, section, number):
    return os.path.join(worktree_root(project_dir, section), f"issue-{number}")


def permission_mode(section):
    mode = section.get("workerPermissionMode")
    if mode not in PERMISSION_MODES:
        raise Refused("harness.issueLoop.workerPermissionMode is not set. A worker is an unattended session, and "
                      "how much it may do without asking is yours to decide: set it to one of "
                      + ", ".join(f'"{m}"' for m in PERMISSION_MODES))
    return mode


# ---------------------------------------------------------------- worktrees


def is_worktree(project_dir, path):
    listed = git(project_dir, "worktree", "list", "--porcelain").stdout
    wanted = os.path.realpath(path)
    return any(line.startswith("worktree ") and os.path.realpath(line[9:]) == wanted for line in listed.splitlines())


def local_branch(project_dir, branch):
    return git(project_dir, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}", check=False).returncode == 0


def remote_branch(project_dir, branch):
    """Whether origin has the branch, fetching it if so. A repository with no origin has none."""
    proc = git(project_dir, "fetch", "--quiet", "origin", f"+refs/heads/{branch}:refs/remotes/origin/{branch}",
               check=False)
    return proc.returncode == 0


def fetch_base(project_dir, base):
    git(project_dir, "fetch", "--quiet", "origin", f"+refs/heads/{base}:refs/remotes/origin/{base}")


def prepare(project_dir, section, number, base, fresh):
    """The worktree for issue `number`, created if it is not there. Returns its path.

    `fresh` is a take: the issue has never been worked on, so a branch of its
    name that already exists is someone's leftover and is not reused. Without
    `fresh` the worktree is rebuilt from the branch that exists.
    """
    root = main_root(project_dir)
    path, branch = worktree_path(project_dir, section, number), branch_for(number)
    if os.path.exists(path):
        if not is_worktree(root, path):
            raise Refused(f"{path} exists and is not a worktree of this repository")
        if fresh:
            raise Refused(f"a worktree for issue #{number} already exists at {path}")
        return path
    has_local, has_remote = local_branch(root, branch), remote_branch(root, branch)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if fresh:
        if has_local or has_remote:
            raise Refused(f"the branch {branch} already exists; issue #{number} was started before and left")
        fetch_base(root, base)
        git(root, "worktree", "add", "--quiet", "-b", branch, path, f"origin/{base}")
    elif has_local:
        git(root, "worktree", "add", "--quiet", path, branch)
    elif has_remote:
        git(root, "worktree", "add", "--quiet", "--track", "-b", branch, path, f"origin/{branch}")
    else:
        raise Refused(f"the branch {branch} exists nowhere; nothing of issue #{number} was kept")
    return path


def remove(project_dir, section, number):
    """Remove the worktree and the record. Refuses over uncommitted work or a live worker."""
    record = read_record(project_dir, number)
    if record and alive(record):
        raise Refused(f"issue #{number}'s worker is running")
    root = main_root(project_dir)
    path = worktree_path(project_dir, section, number)
    if os.path.exists(path) and is_worktree(root, path):
        dirty = [l for l in git(path, "status", "--porcelain").stdout.splitlines()
                 if not l[3:].startswith(f"{pp.HARNESS}/artifacts/")]
        if dirty:
            raise Refused(f"{path} has uncommitted changes; it is left as it is")
        git(root, "worktree", "remove", "--force", path)  # --force: untracked artifacts only, checked above
    for name in (record_name(number),):
        target = os.path.join(state_dir(project_dir), name)
        if os.path.exists(target):
            os.remove(target)
    return path


# ---------------------------------------------------------------- records and processes


def record_name(number):
    return f"issue-{number}.json"


def read_record(project_dir, number):
    try:
        with open(os.path.join(state_dir(project_dir), record_name(number)), "r", encoding="utf-8") as f:
            record = json.load(f)
        return record if isinstance(record, dict) else None
    except (OSError, ValueError):
        return None


def write_record(project_dir, record):
    path = os.path.join(state_dir(project_dir), record_name(record["issue"]))
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(record, f, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def all_records(project_dir):
    records = []
    for name in sorted(os.listdir(state_dir(project_dir))):
        if name.startswith("issue-") and name.endswith(".json"):
            number = name[len("issue-"):-len(".json")]
            if number.isdigit():
                record = read_record(project_dir, int(number))
                if record:
                    records.append(record)
    return sorted(records, key=lambda r: r.get("issue", 0))


def alive(record):
    """Whether the worker's wrapper process is still there — and is still ours.

    A pid alone is not evidence: the wrapper may have died and its number been
    given to something else. Its command line has to name this script.
    """
    pid = record.get("pid")
    if not isinstance(pid, int) or record.get("exitCode") is not None:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return False
    except OSError:
        return False
    try:
        proc = subprocess.run(["ps", "-p", str(pid), "-o", "command="], capture_output=True, text=True)
        command = proc.stdout.strip()
    except OSError:
        return True  # no ps to ask; the pid exists
    return "issue_workers.py" in command and f"_run {record.get('issue')} " in command + " "


def describe(record):
    """running | exited <code> | killed — where a worker stands."""
    if alive(record):
        return "running"
    code = record.get("exitCode")
    return f"exited {code}" if code is not None else "killed"


def launches(record, mode, key=None):
    """How many times this job has been started. A new job starts the count again.

    `key` tells one job from the next of the same kind: a refresh is for one
    tip of the base branch, and when the base moves again that is a new job.
    """
    same = record and record.get("mode") == mode and record.get("key") == key
    return record.get("launches", 0) if same else 0


def launch(project_dir, section, number, mode, key=None):
    """Start a worker session for issue `number` in its worktree. Returns the record."""
    if mode not in MODES:
        raise Refused(f"a worker's job is one of {', '.join(MODES)}")
    permission = permission_mode(section)
    path = worktree_path(project_dir, section, number)
    if not os.path.isdir(path):
        raise Refused(f"issue #{number} has no worktree at {path}")
    previous = read_record(project_dir, number)
    if previous and alive(previous):
        raise Refused(f"issue #{number}'s worker is already running")
    log = os.path.join(state_dir(project_dir), f"issue-{number}.log")
    record = {
        "issue": number, "mode": mode, "worktree": path, "branch": branch_for(number),
        "permissionMode": permission, "launches": launches(previous, mode, key) + 1, "key": key,
        "startedAt": now_iso(), "finishedAt": None, "exitCode": None, "pid": None, "log": log,
    }
    with open(log, "a", encoding="utf-8") as out:
        out.write(f"\n===== {record['startedAt']} — {mode}, launch {record['launches']} =====\n")
        out.flush()
        try:
            proc = subprocess.Popen(
                [sys.executable, os.path.abspath(__file__), "_run", str(number), mode,
                 "--project-dir", path, "--permission-mode", permission],
                cwd=path, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
        except OSError as exc:
            raise Refused(f"the worker could not be started ({type(exc).__name__})") from exc
    record["pid"] = proc.pid
    write_record(project_dir, record)
    return record


def cmd_run(args):
    """The wrapper: run one session to its end and record how it ended."""
    project_dir = os.path.abspath(args.project_dir)
    program = os.environ.get("CRYSTAL_HARNESS_CLAUDE") or "claude"
    env = dict(os.environ)
    # Without this a headless session ends its own background subagents ten
    # minutes after its last turn, and an evaluator started that way never writes.
    env.setdefault("CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS", "0")
    argv = [program, "-p", f"/crystal-harness:loop {args.mode} {args.issue}",
            "--permission-mode", args.permission_mode, "--output-format", "json"]
    try:
        code = subprocess.run(argv, cwd=project_dir, env=env, stdin=subprocess.DEVNULL).returncode
    except OSError as exc:
        print(f"issue_workers: `{program}` could not be run ({type(exc).__name__})", flush=True)
        code = 127
    record = read_record(project_dir, args.issue) or {"issue": args.issue, "mode": args.mode}
    if record.get("pid") in (None, os.getpid()):
        record.update({"exitCode": code, "finishedAt": now_iso()})
        write_record(project_dir, record)
    return 0


def stop(project_dir, number):
    record = read_record(project_dir, number)
    if not record or not alive(record):
        return False
    try:
        os.killpg(record["pid"], signal.SIGTERM)  # the wrapper leads its own process group
    except OSError:
        return False
    for _ in range(50):
        if not alive(record):
            break
        time.sleep(0.1)
    record.update({"exitCode": 143, "finishedAt": now_iso()})
    write_record(project_dir, record)
    return True


# ---------------------------------------------------------------- sync


def merged_index(ours, theirs):
    """One plans.json from two: every plan either side knows, and our plan current.

    Two issues built at the same time each add a plan to the index they started
    from, so git sees both branches change the same lines. Nothing is in
    conflict: the plans are different plans. The base's come first, in the
    base's order — they are what this branch now builds on — then this
    branch's own, and `current` stays the plan this branch is building.
    """
    plans, seen = [], set()
    for entry in list(theirs.get("plans", [])) + list(ours.get("plans", [])):
        if isinstance(entry, dict) and entry.get("id") not in seen:
            seen.add(entry.get("id"))
            plans.append(entry)
    current = ours.get("current") if ours.get("current") in seen else theirs.get("current")
    return {"schemaVersion": 1, "current": current, "plans": plans}


def index_at(project_dir, ref):
    proc = git(project_dir, "show", f"{ref}:{INDEX_REL}", check=False)
    if proc.returncode != 0:
        return None
    try:
        index = json.loads(proc.stdout)
    except ValueError as exc:
        raise Refused(f"{INDEX_REL} at {ref} is not JSON") from exc
    if not isinstance(index, dict) or not isinstance(index.get("plans"), list):
        raise Refused(f"{INDEX_REL} at {ref} is not a plan index")
    return index


def cmd_sync(args):
    """Merge origin/<base> into the worktree's branch. plans.json is rebuilt, never hand-merged."""
    project_dir = os.path.abspath(args.project_dir)
    if git(project_dir, "rev-parse", "--verify", "--quiet", "MERGE_HEAD", check=False).returncode == 0:
        git(project_dir, "merge", "--abort")  # an earlier sync was cut off mid-merge
    dirty = [l for l in git(project_dir, "status", "--porcelain").stdout.splitlines()
             if not l[3:].startswith(f"{pp.HARNESS}/artifacts/")]
    if dirty:
        raise Refused("the worktree has uncommitted changes; nothing is merged over them")
    fetch_base(project_dir, args.base)
    theirs_ref = f"origin/{args.base}"
    if git(project_dir, "merge-base", "--is-ancestor", theirs_ref, "HEAD", check=False).returncode == 0:
        print(f"up to date: {theirs_ref} is already in this branch")
        return 0
    ours, theirs = index_at(project_dir, "HEAD"), index_at(project_dir, theirs_ref)
    merge = git(project_dir, "merge", "--no-ff", "--no-commit", theirs_ref, check=False)
    conflicted = git(project_dir, "diff", "--name-only", "--diff-filter=U").stdout.split("\n")
    conflicted = [name for name in conflicted if name and name != INDEX_REL]
    if conflicted:
        git(project_dir, "merge", "--abort", check=False)
        print(f"conflict: merging {theirs_ref} conflicts in {len(conflicted)} file(s) only a person or a build "
              "can settle")
        for name in conflicted:
            print(name)
        return 2
    if merge.returncode != 0 and git(project_dir, "rev-parse", "--verify", "--quiet", "MERGE_HEAD",
                                     check=False).returncode != 0:
        detail = (merge.stderr.strip() or merge.stdout.strip()).splitlines()
        raise Refused(f"git merge failed: {detail[-1] if detail else 'no message'}")
    if ours is not None and theirs is not None:
        path = os.path.join(project_dir, *INDEX_REL.split("/"))
        with open(path, "w", encoding="utf-8") as f:
            json.dump(merged_index(ours, theirs), f, indent=2, ensure_ascii=False)
            f.write("\n")
        git(project_dir, "add", "--", INDEX_REL)
    git(project_dir, "commit", "--quiet", "--no-edit", "-m",
        f"harness: merge {theirs_ref} into {git(project_dir, 'branch', '--show-current').stdout.strip()}")
    print(f"merged: {theirs_ref} is in this branch; {INDEX_REL} holds every plan of both")
    return 0


# ---------------------------------------------------------------- CLI


def load_section(project_dir):
    path = os.path.join(pp.harness_dir(project_dir), "config.json")
    try:
        with open(path, "r", encoding="utf-8") as f:
            config = json.load(f)
    except (OSError, ValueError) as exc:
        raise Refused(f"{pp.HARNESS}/config.json could not be read — run /crystal-harness:init first") from exc
    harness = config.get("harness") if isinstance(config, dict) else None
    section = harness.get("issueLoop") if isinstance(harness, dict) else None
    return section if isinstance(section, dict) else {}


def cmd_status(args):
    project_dir = os.path.abspath(args.project_dir)
    rows = [{"issue": r.get("issue"), "job": r.get("mode"), "state": describe(r), "launches": r.get("launches"),
             "startedAt": r.get("startedAt"), "finishedAt": r.get("finishedAt"), "worktree": r.get("worktree"),
             "log": r.get("log")} for r in all_records(project_dir)]
    if args.json:
        print(json.dumps(rows, indent=2))
        return 0
    if not rows:
        print("No worker has been started in this repository.")
        return 0
    print("| Issue | Job | State | Launches | Started | Worktree |")
    print("| --- | --- | --- | --- | --- | --- |")
    for row in rows:
        print(f"| #{row['issue']} | {row['job']} | {row['state']} | {row['launches']} | {row['startedAt']} | "
              f"{row['worktree']} |")
    print("\nEach worker's output is in its log: " + os.path.join(state_dir(project_dir), "issue-<n>.log"))
    return 0


def cmd_stop(args):
    project_dir = os.path.abspath(args.project_dir)
    if stop(project_dir, args.issue):
        print(f"stopped issue #{args.issue}'s worker. Its worktree and its issue's label are as they were; the next "
              f"/crystal-harness:loop starts it again")
        return 0
    print(f"issue #{args.issue} has no running worker")
    return 0


def cmd_remove(args):
    project_dir = os.path.abspath(args.project_dir)
    path = remove(project_dir, load_section(project_dir), args.issue)
    print(f"removed {path}")
    return 0


def main():
    parser = argparse.ArgumentParser(description="crystal-harness issue-loop workers")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("status", help="every worker and where it stands")
    p.add_argument("--json", action="store_true")
    p.add_argument("--project-dir", default=os.getcwd())
    for name, text in (("stop", "stop an issue's worker"), ("remove", "remove an issue's worktree")):
        p = sub.add_parser(name, help=text)
        p.add_argument("issue", type=int)
        p.add_argument("--project-dir", default=os.getcwd())
    p = sub.add_parser("sync", help="merge origin/<base> into this worktree's branch")
    p.add_argument("--base", required=True)
    p.add_argument("--project-dir", default=os.getcwd())
    p = sub.add_parser("_run")
    p.add_argument("issue", type=int)
    p.add_argument("mode", choices=MODES)
    p.add_argument("--permission-mode", required=True, choices=PERMISSION_MODES)
    p.add_argument("--project-dir", default=os.getcwd())
    args = parser.parse_args()
    commands = {"status": cmd_status, "stop": cmd_stop, "remove": cmd_remove, "sync": cmd_sync, "_run": cmd_run}
    try:
        return commands[args.command](args)
    except Refused as exc:
        print(f"issue_workers: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
