"""SessionStart context injection for the crystal-harness plugin.

Reads a SessionStart hook event on stdin. If the working directory has a
harness plan (`.harness/plans/<current>/state.json`, or `.harness/state.json`
for a run started before 0.23.0), a harness run already exists here, and the plugin
should say so up front — without depending on the user's own CLAUDE.md to
remember it. Silence otherwise: a directory with no .harness/ is not a
harness project, and injecting noise there would just teach people to ignore
this context.

Contract: always exits 0. This hook only adds context; it never blocks a
session, so a read/parse failure means "say nothing," not "fail loudly."
"""

import json
import os
import sys

import plan_paths as pp


def emit(text):
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "SessionStart",
                    "additionalContext": text,
                }
            }
        )
    )


def main():
    try:
        event = json.load(sys.stdin)
    except Exception:  # noqa: BLE001 - unreadable event, say nothing
        sys.exit(0)

    if not isinstance(event, dict):
        sys.exit(0)

    cwd = event.get("cwd") or os.getcwd()
    kind = pp.layout(cwd)
    if kind == "none":
        sys.exit(0)

    try:
        index = pp.load_index(cwd)
        plan_dir = pp.plan_rel(cwd)
    except pp.BadIndex:
        emit(
            "crystal-harness: this directory has a .harness/plans.json that could not be "
            "used. Load the crystal-harness:harness-protocol skill and inspect it before "
            "doing anything else here."
        )
        sys.exit(0)
    except pp.NoPlan:
        emit(
            "crystal-harness: this directory is initialized for the harness (.harness/config.json) "
            "and has no plan yet. If the user has asked for something specific, do that — this "
            "note is background, not a task. Otherwise /crystal-harness:plan <idea> starts the first plan."
        )
        sys.exit(0)

    state_path = os.path.join(cwd, *plan_dir.split("/"), "state.json")
    try:
        with open(state_path, "r", encoding="utf-8") as f:
            state = json.load(f)
    except Exception:  # noqa: BLE001 - absent or unreadable; still flag it
        emit(
            f"crystal-harness: this directory has a harness run whose {plan_dir}/state.json could "
            "not be read. Load the crystal-harness:harness-protocol skill and "
            "inspect it before doing anything else here."
        )
        sys.exit(0)

    if not isinstance(state, dict):
        sys.exit(0)

    phase = state.get("phase", "unknown")
    sprint = state.get("currentSprint")

    if phase == "blocked":
        action = (
            "The run is BLOCKED, waiting on a human decision. Do not resume it "
            "yourself. If the user has asked for something specific, do that; "
            "otherwise use the crystal-harness:status skill to show the current "
            "state and the blocking issue, then wait for the user's call."
        )
    elif phase == "done":
        action = (
            "This plan is DONE: its final assessment passed. If the user has asked for "
            "something specific, do that — this note is background, not a task. Otherwise: "
            "a further feature is its own plan (crystal-harness:plan <idea>), a small "
            "addition to this one goes through crystal-harness:backlog, a defect through "
            "crystal-harness:issue, and crystal-harness:status shows where things stand."
        )
    else:
        action = (
            "If the user has asked for something specific, do that — this note is "
            "background, not a task. Otherwise the crystal-harness:status skill shows "
            "where the run stands, and crystal-harness:resume continues it (e.g. after "
            "a crash or /clear)."
        )

    finished = len(index["plans"]) - 1 if index else 0
    earlier = f" {finished} earlier plan(s) are finished and read-only." if finished > 0 else ""
    emit(
        f"crystal-harness: an existing harness run was found in this directory "
        f"({plan_dir}/state.json — phase={phase!r}, sprint={sprint!r}).{earlier} {action}"
    )
    sys.exit(0)


if __name__ == "__main__":
    main()
