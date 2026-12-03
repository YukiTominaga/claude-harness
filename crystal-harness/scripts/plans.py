#!/usr/bin/env python3
"""Plans: the units of development a harness project is built in.

A plan is one idea taken from spec to a passing final assessment. When it is
done, the next feature starts a new plan rather than growing the old one: its
own `spec.md` saying only what it adds or changes, its own sprints numbered
from 01, its own backlog and issue logs — so what was asked for, built and
found in one unit of work can be read apart from the others.

`.harness/plans.json` names the plans and which one is current. Only this
script writes it, and only this script creates a plan directory, because
everything else — the ownership guard, the ledger hook, every other script —
takes "the current plan" from it.

Usage:

    plans.py init                         write an empty plans.json (run by /crystal-harness:init)
    plans.py current                      print the current plan's directory
    plans.py list [--json]                every plan, and where each stands
    plans.py check                        may a new plan be started here, and how
    plans.py new --idea-file F --slug S   start the next plan
    plans.py migrate --slug S             move a pre-0.23.0 run into plans/01-S

`current` prints one line, a project-relative path, and exits 0. It exits 3
when the project has no plan yet and 1 when it is not a harness project.

`check` prints one word and a sentence, and exits 0:

    first     no plan exists yet; `new` starts plan 01
    next      the current plan is done; `new` starts the one after it
    replan    the current plan has not started building; plan it again in place
    migrate   a pre-0.23.0 run that is done; `migrate`, then `new`
    busy      the current plan is still being built; `new` would be refused

Exit codes otherwise: 0 done, 1 refused (stderr says why).
"""

import argparse
import datetime
import json
import os
import re
import shutil
import subprocess
import sys

import plan_paths as pp

SLUG = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?$")
MAX_IDEA = 8000


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def fail(message):
    print(f"plans: {message}", file=sys.stderr)
    return 1


def head_commit(project_dir):
    try:
        proc = subprocess.run(["git", "-C", project_dir, "rev-parse", "HEAD"], capture_output=True, text=True)
        return proc.stdout.strip() if proc.returncode == 0 and proc.stdout.strip() else None
    except OSError:
        return None


def write_json(path, value):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(value, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)


def started_building(state):
    """Whether a plan has anything built or assessed under it."""
    return bool(state.get("sprints")) or bool(state.get("finalRounds"))


def title_of(text, limit=80):
    first = next((line.strip() for line in str(text).splitlines() if line.strip()), "")
    return first if len(first) <= limit else first[: limit - 1].rstrip() + "…"


def read_text_arg(args, name):
    """(text, problem) from --<name> or --<name>-file."""
    inline, path = getattr(args, name), getattr(args, f"{name}_file")
    if path:
        try:
            with open(path, "r", encoding="utf-8") as f:
                inline = f.read()
        except OSError as exc:
            return None, f"{path} could not be read ({type(exc).__name__})"
    text = inline.strip() if isinstance(inline, str) else ""
    if not text:
        return None, f"--{name} or --{name}-file must give a non-empty text"
    if len(text) > MAX_IDEA:
        return None, f"the {name} is longer than {MAX_IDEA} characters"
    return text, None


# ---------------------------------------------------------------- where things stand


def situation(project_dir):
    """(word, sentence): what starting a plan here would mean. See the module docstring."""
    kind = pp.layout(project_dir)
    if kind == "none":
        if os.path.isfile(os.path.join(pp.harness_dir(project_dir), "config.json")):
            return "first", "no plan exists yet; `new` starts plan 01"
        return "none", f"{pp.harness_dir(project_dir)} holds no harness project — run /crystal-harness:init first"
    if kind == "legacy":
        state = pp.read_state(project_dir)
        if state is None:
            return "error", f"{pp.HARNESS}/state.json could not be read"
        phase = state.get("phase")
        if phase == "done":
            return "migrate", ("this run was started before plans existed and is done; `migrate` moves it into "
                               "plans/01-<slug>, then `new` starts plan 02")
        if not started_building(state):
            return "replan", "this run was started before plans existed and has not started building; plan it again in place"
        return "busy", (f"this run was started before plans existed and is not finished (phase {phase!r}). "
                        "A new plan starts only after a final assessment has passed")
    index = pp.load_index(project_dir)
    current = index.get("current")
    if current is None:
        return "first", "no plan exists yet; `new` starts plan 01"
    state = pp.read_state(project_dir)
    if state is None:
        return "error", f"{pp.plan_rel(project_dir)}/state.json could not be read"
    phase = state.get("phase")
    if phase == "done":
        return "next", f"plan {current} is done; `new` starts the one after it"
    if not started_building(state):
        return "replan", f"plan {current} has not started building; plan it again in place"
    return "busy", (f"plan {current} is not finished (phase {phase!r}). A new plan starts only after its final "
                    "assessment has passed")


def cmd_check(args):
    try:
        word, sentence = situation(os.path.abspath(args.project_dir))
    except ValueError as exc:
        return fail(str(exc))
    if word in ("none", "error"):
        return fail(sentence)
    print(f"{word}\n{sentence}")
    return 0


def cmd_current(args):
    project_dir = os.path.abspath(args.project_dir)
    try:
        print(pp.plan_rel(project_dir))
    except ValueError as exc:
        return fail(str(exc))
    except pp.NoPlan as exc:
        print(f"plans: {exc}", file=sys.stderr)
        return 3 if pp.layout(project_dir) == "plans" else 1
    return 0


def cmd_init(args):
    """Write the empty index that makes this a harness project with no plan yet."""
    project_dir = os.path.abspath(args.project_dir)
    if not os.path.isfile(os.path.join(pp.harness_dir(project_dir), "config.json")):
        return fail(f"{pp.HARNESS}/config.json does not exist — write the confirmed config first")
    kind = pp.layout(project_dir)
    if kind == "legacy":
        return fail("this project holds a run started before plans existed; it keeps working as it is. "
                    "Nothing to initialize")
    if kind == "plans":
        try:
            pp.load_index(project_dir)
        except ValueError as exc:
            return fail(str(exc))
        print(f"{pp.HARNESS}/{pp.INDEX} already exists; left as it is")
        return 0
    write_json(pp.index_path(project_dir), {"schemaVersion": 1, "current": None, "plans": []})
    print(f"{pp.HARNESS}/{pp.INDEX} written: no plan yet")
    return 0


# ---------------------------------------------------------------- list


def plan_rows(project_dir):
    kind = pp.layout(project_dir)
    if kind == "legacy":
        entries, current = [{"id": None, "title": None, "legacy": True}], None
    else:
        index = pp.load_index(project_dir) or {"plans": [], "current": None}
        entries, current = index["plans"], index.get("current")
    rows = []
    for entry in entries:
        state = pp.read_state(project_dir, entry["id"]) or {}
        sprints = state.get("sprints") if isinstance(state.get("sprints"), list) else []
        finals = state.get("finalRounds") if isinstance(state.get("finalRounds"), list) else []
        rows.append({
            "id": entry["id"],
            "title": entry.get("title"),
            "directory": pp.HARNESS if entry.get("legacy") else f"{pp.HARNESS}/{pp.PLANS}/{entry['id']}",
            "current": bool(entry.get("legacy")) or entry["id"] == current,
            "phase": state.get("phase"),
            "sprints": len(sprints),
            "sprintsPassed": sum(1 for s in sprints if isinstance(s, dict) and s.get("status") == "passed"),
            "finalRounds": len(finals),
            "createdAt": entry.get("createdAt"),
            "baseCommit": entry.get("baseCommit", state.get("baseCommit")),
        })
    return rows


def cmd_list(args):
    project_dir = os.path.abspath(args.project_dir)
    if pp.layout(project_dir) == "none" and not os.path.isfile(os.path.join(pp.harness_dir(project_dir), "config.json")):
        return fail(f"{pp.harness_dir(project_dir)} holds no harness project")
    try:
        rows = plan_rows(project_dir)
    except ValueError as exc:
        return fail(str(exc))
    if args.json:
        print(json.dumps(rows, indent=2, ensure_ascii=False))
        return 0
    if not rows:
        print("No plan yet. /crystal-harness:plan <idea> starts the first one.")
        return 0
    print("| | Plan | Phase | Sprints passed | Final rounds | Title |")
    print("| --- | --- | --- | --- | --- | --- |")
    for row in rows:
        name = row["id"] or "(pre-0.23.0 run, directly in .harness/)"
        print(f"| {'→' if row['current'] else ''} | {name} | {row['phase'] or 'unknown'} | "
              f"{row['sprintsPassed']}/{row['sprints']} | {row['finalRounds']} | {row['title'] or ''} |")
    print("\n→ is the current plan: the one /crystal-harness:build, :backlog and :issue act on. "
          "The others are finished and read-only.")
    return 0


# ---------------------------------------------------------------- new


def create_plan(project_dir, index, slug, idea, title):
    number = max([int(entry["id"].split("-", 1)[0]) for entry in index["plans"]] + [0]) + 1
    plan_id = f"{number:02d}-{slug}"
    if any(entry["id"].split("-", 1)[1] == slug for entry in index["plans"]):
        raise ValueError(f"a plan with the slug {slug!r} already exists; give this one its own name")
    directory = os.path.join(pp.harness_dir(project_dir), pp.PLANS, plan_id)
    if os.path.exists(directory):
        raise ValueError(f"{directory} already exists")
    head, now = head_commit(project_dir), now_iso()
    for sub in pp.PLAN_DIRS:
        os.makedirs(os.path.join(directory, sub))
        with open(os.path.join(directory, sub, ".gitkeep"), "w", encoding="utf-8"):
            pass
    write_json(os.path.join(directory, "state.json"), {
        "schemaVersion": 3,
        "plan": plan_id,
        "phase": "planning",
        "currentSprint": None,
        "currentRound": None,
        "sprints": [],
        "finalRounds": [],
        "repeatedIssueFingerprints": {},
        "lastGoodCommit": head,
        "baseCommit": head,
        "updatedAt": now,
    })
    earlier = [entry["id"] for entry in index["plans"]]
    with open(os.path.join(directory, "journal.md"), "w", encoding="utf-8") as f:
        f.write(f"## {now} — plan {plan_id} started\n")
        f.write(f"Idea: {title}\n")
        f.write(f"Base commit: {head or 'none (no commit yet)'}. "
                f"Earlier plans: {', '.join(earlier) if earlier else 'none — this is the first'}.\n")
    index["plans"].append({
        "id": plan_id, "number": number, "title": title, "idea": idea, "createdAt": now, "baseCommit": head,
    })
    index["current"] = plan_id
    write_json(pp.index_path(project_dir), index)
    return plan_id


def cmd_new(args):
    project_dir = os.path.abspath(args.project_dir)
    if not SLUG.match(args.slug or ""):
        return fail("--slug must be 1-40 characters of a-z, 0-9 and hyphens, starting and ending with a letter or digit")
    idea, problem = read_text_arg(args, "idea")
    if problem:
        return fail(problem)
    try:
        word, sentence = situation(project_dir)
        if word not in ("first", "next"):
            return fail(sentence if word in ("none", "error", "busy") else
                        f"{sentence}. `new` does not apply here.")
        index = pp.load_index(project_dir) or {"schemaVersion": 1, "current": None, "plans": []}
        plan_id = create_plan(project_dir, index, args.slug, idea, args.title or title_of(idea))
    except ValueError as exc:
        return fail(str(exc))
    print(f"{pp.HARNESS}/{pp.PLANS}/{plan_id}")
    return 0


# ---------------------------------------------------------------- migrate


def cmd_migrate(args):
    """Move a pre-0.23.0 run, which lives directly in .harness/, into plans/01-<slug>."""
    project_dir = os.path.abspath(args.project_dir)
    if not SLUG.match(args.slug or ""):
        return fail("--slug must be 1-40 characters of a-z, 0-9 and hyphens, starting and ending with a letter or digit")
    if pp.layout(project_dir) != "legacy":
        return fail("nothing to migrate: this project already keeps its plans under .harness/plans/, "
                    "or holds no harness run")
    state = pp.read_state(project_dir)
    if state is None:
        return fail(f"{pp.HARNESS}/state.json could not be read")
    # Moving a run that is mid-sprint would leave a handoff and a contract
    # naming paths that no longer exist. A finished run has nothing in flight.
    if state.get("phase") != "done":
        return fail(f"this run is not finished (phase {state.get('phase')!r}). It keeps working where it is; "
                    "migrate it once its final assessment has passed")
    harness = pp.harness_dir(project_dir)
    if os.path.exists(os.path.join(harness, "split.json")):
        return fail(f"{pp.HARNESS}/split.json exists — a team build is active. Finish or deactivate it first")
    plan_id = f"01-{args.slug}"
    directory = os.path.join(harness, pp.PLANS, plan_id)
    if os.path.exists(os.path.join(harness, pp.PLANS)):
        return fail(f"{pp.HARNESS}/{pp.PLANS} already exists; refusing to mix it with a pre-0.23.0 run")
    os.makedirs(directory)
    moved = []
    for name in pp.PLAN_FILES + pp.PLAN_DIRS:
        source = os.path.join(harness, name)
        if os.path.exists(source):
            shutil.move(source, os.path.join(directory, name))
            moved.append(name)
    state["plan"] = plan_id
    state["updatedAt"] = now_iso()
    write_json(os.path.join(directory, "state.json"), state)
    title = args.title or title_of(first_heading(os.path.join(directory, "spec.md")) or plan_id)
    with open(os.path.join(directory, "journal.md"), "a", encoding="utf-8") as f:
        f.write(f"\n## {now_iso()} — moved into {pp.HARNESS}/{pp.PLANS}/{plan_id}\n"
                f"This run was started before plans existed and lived directly in {pp.HARNESS}/. Its files "
                f"({', '.join(moved)}) were moved here unchanged so that the next plan gets a directory of its own. "
                f"Paths written in earlier entries and in handoff.md are relative to the old location.\n")
    write_json(pp.index_path(project_dir), {
        "schemaVersion": 1,
        "current": plan_id,
        "plans": [{
            "id": plan_id, "number": 1, "title": title, "idea": None,
            "createdAt": state.get("updatedAt"), "baseCommit": state.get("baseCommit"),
        }],
    })
    print(f"{pp.HARNESS}/{pp.PLANS}/{plan_id}")
    return 0


def first_heading(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("#"):
                    return line.lstrip("#").strip()
    except OSError:
        pass
    return None


def main():
    parser = argparse.ArgumentParser(description="crystal-harness plans")
    sub = parser.add_subparsers(dest="command", required=True)
    for name, text in (("init", "write an empty plans.json"),
                       ("current", "print the current plan's directory"),
                       ("check", "say whether a new plan may be started here, and how")):
        p = sub.add_parser(name, help=text)
        p.add_argument("--project-dir", default=os.getcwd())
    p = sub.add_parser("list", help="every plan and where it stands")
    p.add_argument("--json", action="store_true")
    p.add_argument("--project-dir", default=os.getcwd())
    p = sub.add_parser("new", help="start the next plan")
    p.add_argument("--slug", required=True, help="short kebab-case name for the plan's directory")
    p.add_argument("--idea", default=None)
    p.add_argument("--idea-file", default=None, help="a file holding the idea, verbatim")
    p.add_argument("--title", default=None, help="defaults to the idea's first line")
    p.add_argument("--project-dir", default=os.getcwd())
    p = sub.add_parser("migrate", help="move a finished pre-0.23.0 run into plans/01-<slug>")
    p.add_argument("--slug", required=True)
    p.add_argument("--title", default=None)
    p.add_argument("--project-dir", default=os.getcwd())
    args = parser.parse_args()
    commands = {"init": cmd_init, "current": cmd_current, "check": cmd_check, "list": cmd_list, "new": cmd_new, "migrate": cmd_migrate}
    return commands[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
