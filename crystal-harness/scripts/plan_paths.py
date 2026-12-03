"""Where a plan's files live — the one place that knows.

A project's `.harness/` holds any number of plans, one after another. A plan is
one unit of development: its own spec, its own sprints, its own final
assessment, its own backlog and issue logs.

    .harness/
    ├── config.json, rules.json          the project's, shared by every plan
    ├── plans.json                       which plans exist, and which is current
    ├── split.json, artifacts/, captures/    scratch of whatever is running now
    └── plans/
        ├── 01-kanban-board/             a finished plan: read-only from here on
        └── 02-csv-export/               the current plan
            ├── spec.md, state.json, handoff.md, journal.md
            ├── ledger.jsonl, issues.jsonl, backlog.jsonl, reported-issues.jsonl
            ├── sprints/NN/
            └── final/NN/

Every script asks this module for the plan directory instead of joining
`.harness` itself. Three layouts exist:

- `plans`  — `.harness/plans.json` exists. The plan directory is
  `.harness/plans/<current>`; there is none between init and the first plan.
- `legacy` — no `plans.json`, but `.harness/state.json`: a run started before
  0.23.0, whose one plan lives directly in `.harness/`. It keeps working as it
  is; `plans.py migrate` moves it into `plans/01-…` once it is done.
- `none`   — not a harness project.

Imported by the other scripts, which are run as files, so it is found beside
them without any path set-up.
"""

import json
import os
import re

HARNESS = ".harness"
PLANS = "plans"
INDEX = "plans.json"
# NN-slug. The number orders the plans; the slug is for the human reading `ls`.
PLAN_ID = re.compile(r"^[0-9]{2,}-[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?$")
# What belongs to one plan. Everything else directly under .harness/ is the
# project's (config.json, rules.json) or scratch (split.json, artifacts/, captures/).
PLAN_FILES = (
    "spec.md", "state.json", "handoff.md", "journal.md",
    "ledger.jsonl", "issues.jsonl", "backlog.jsonl", "reported-issues.jsonl",
)
PLAN_DIRS = ("sprints", "final")


class NoPlan(Exception):
    """There is no plan directory to resolve. `str()` is a sentence for the human."""


class BadIndex(NoPlan, ValueError):
    """`plans.json` exists and cannot be used — so no plan can be resolved either."""


def harness_dir(project_dir):
    return os.path.join(project_dir, HARNESS)


def index_path(project_dir):
    return os.path.join(harness_dir(project_dir), INDEX)


def load_index(project_dir):
    """The parsed `plans.json`, or None when the file does not exist.

    Raises BadIndex when it exists and cannot be used: a caller that went on
    to guess a plan directory would write one plan's records into another.
    """
    path = index_path(project_dir)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            index = json.load(f)
    except Exception as exc:  # noqa: BLE001
        raise BadIndex(f"{HARNESS}/{INDEX} could not be read as JSON ({type(exc).__name__})") from exc
    if not isinstance(index, dict) or not isinstance(index.get("plans"), list):
        raise BadIndex(f"{HARNESS}/{INDEX} must be an object with a `plans` array")
    current = index.get("current")
    if current is not None and not (isinstance(current, str) and PLAN_ID.match(current)):
        raise BadIndex(f"{HARNESS}/{INDEX}: `current` must be a plan id or null")
    ids = []
    for entry in index["plans"]:
        if not isinstance(entry, dict) or not isinstance(entry.get("id"), str) or not PLAN_ID.match(entry["id"]):
            raise BadIndex(f"{HARNESS}/{INDEX}: every plan needs an `id` of the form NN-slug")
        ids.append(entry["id"])
    if current is not None and current not in ids:
        raise BadIndex(f"{HARNESS}/{INDEX}: `current` names {current}, which is not in `plans`")
    return index


def layout(project_dir):
    """'plans', 'legacy' or 'none'."""
    if os.path.isfile(index_path(project_dir)):
        return "plans"
    if os.path.isfile(os.path.join(harness_dir(project_dir), "state.json")):
        return "legacy"
    return "none"


def current_id(project_dir):
    """The current plan's id; None in the legacy layout and before the first plan."""
    index = load_index(project_dir)
    return index.get("current") if index else None


def plan_rel(project_dir, plan=None):
    """The plan directory, relative to the project, with forward slashes.

    `plan` names a plan other than the current one — for reading a finished
    plan's records. Raises NoPlan when there is nothing to resolve.
    """
    index = load_index(project_dir)
    if index is None:
        if layout(project_dir) == "legacy":
            if plan is not None:
                raise NoPlan(f"this run was started before plans existed and has only one; there is no plan {plan}. "
                             "Leave --plan out.")
            return HARNESS
        raise NoPlan(f"{harness_dir(project_dir)} holds no harness run — run /crystal-harness:init first")
    if plan is None:
        plan = index.get("current")
        if plan is None:
            raise NoPlan("this project has no plan yet — run /crystal-harness:plan <idea> first")
    elif plan not in [entry["id"] for entry in index["plans"]]:
        known = ", ".join(entry["id"] for entry in index["plans"]) or "none"
        raise NoPlan(f"there is no plan {plan} (plans: {known})")
    return f"{HARNESS}/{PLANS}/{plan}"


def plan_path(project_dir, *names, plan=None):
    """An absolute path inside the plan directory. Raises NoPlan like plan_rel."""
    return os.path.join(project_dir, *plan_rel(project_dir, plan).split("/"), *names)


def require_run(project_dir, plan=None):
    """None when the plan has a state.json; otherwise the sentence saying why not."""
    try:
        state = plan_path(project_dir, "state.json", plan=plan)
    except NoPlan as exc:
        return str(exc)
    if not os.path.isfile(state):
        return f"{state} does not exist — this is not a harness run"
    return None


def read_state(project_dir, plan=None):
    """The plan's state.json as a dict, or None when there is none to read."""
    try:
        with open(plan_path(project_dir, "state.json", plan=plan), "r", encoding="utf-8") as f:
            state = json.load(f)
    except Exception:  # noqa: BLE001 - no plan, no file, not JSON: all mean "unknown"
        return None
    return state if isinstance(state, dict) else None


def run_position(project_dir, plan=None):
    """(phase, sprint, round) from the plan's state.json, each None when unavailable."""
    state = read_state(project_dir, plan)
    if state is None:
        return None, None, None

    def int_or_none(value):
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    phase = state.get("phase") if isinstance(state.get("phase"), str) else None
    return phase, int_or_none(state.get("currentSprint")), int_or_none(state.get("currentRound"))


def strip_plan(parts):
    """Split project-relative path parts into (plan id or None, parts as if directly under .harness/).

    `.harness/plans/02-x/sprints/03/qa.md` → ("02-x", [".harness", "sprints", "03", "qa.md"]).
    A path that is not under `.harness/plans/<something>/` comes back unchanged
    with None — which is also what a legacy run's paths look like.
    """
    if len(parts) >= 3 and parts[0] == HARNESS and parts[1] == PLANS:
        return parts[2], [HARNESS] + list(parts[3:])
    return None, list(parts)


def round_dir_parts(project_dir, round_dir):
    """('sprints'|'final', 'NN') if `round_dir` is a round directory of the current plan, else None."""
    try:
        base = plan_rel(project_dir)
    except NoPlan:
        return None
    # realpath on both sides: on macOS /var is a symlink to /private/var, and a
    # path given through the symlink would otherwise appear to lie outside.
    root = os.path.realpath(project_dir)
    rel = os.path.relpath(os.path.realpath(os.path.join(root, round_dir)), root)
    parts = rel.replace(os.sep, "/").split("/")
    prefix = base.split("/")
    if parts[:len(prefix)] != prefix:
        return None
    rest = parts[len(prefix):]
    if len(rest) == 2 and rest[0] in PLAN_DIRS and rest[1].isdigit():
        return rest[0], rest[1]
    return None


def round_dir_rel(project_dir, round_dir):
    """The project-relative round directory with forward slashes, or None if it is not one of the current plan."""
    located = round_dir_parts(project_dir, round_dir)
    return f"{plan_rel(project_dir)}/{located[0]}/{located[1]}" if located else None


def round_dir_help(project_dir):
    """How a round directory is spelled in this project, for an error message."""
    try:
        base = plan_rel(project_dir)
    except NoPlan:
        base = "<plan>"
    return f"{base}/sprints/NN or {base}/final/NN"
